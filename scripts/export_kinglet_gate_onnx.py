"""Zero-torch exporter: converts Kinglet's Apache-2.0 `gate/model.pt` into FP32 & INT8 ONNX.

Usage:
  .\\.venv\\Scripts\\python.exe scripts/export_kinglet_gate_onnx.py
"""

from __future__ import annotations

import collections
import io
import json
import math
import pickle
import zipfile
from pathlib import Path

import numpy as np

DEFAULT_PT = Path(".cache/models/kinglet_2b/gate/model.pt")
DEFAULT_OUT_DIR = Path(".cache/models/kinglet_gate")


class _FakeStorage:
    def __init__(self, dtype: str, key: str, _device: str, numel: int) -> None:
        self.dtype = dtype
        self.key = key
        self.numel = numel


class _SafeTorchUnpickler(pickle.Unpickler):
    """Safely extracts tensor metadata from a PyTorch zip pickle without importing torch."""

    def persistent_load(self, pid):  # type: ignore[override]
        _, stype, key, loc, numel = pid
        return _FakeStorage(stype, str(key), str(loc), int(numel))

    def find_class(self, module: str, name: str):  # type: ignore[override]
        if module == "torch._utils" and name == "_rebuild_tensor_v2":
            return lambda storage, offset, size, stride, _req, _hooks: (
                storage.dtype,
                storage.key,
                int(offset),
                tuple(size),
                tuple(stride),
            )
        if module == "torch._utils" and name == "_rebuild_parameter":
            return lambda data, _req, _hooks: data
        if module == "collections" and name == "OrderedDict":
            return collections.OrderedDict
        if module == "torch" and name in ("FloatStorage", "LongStorage"):
            return name
        raise RuntimeError(f"Blocked unexpected pickle global: {module}.{name}")


def load_pt_state_dict_numpy(pt_path: Path) -> dict[str, np.ndarray]:
    with zipfile.ZipFile(pt_path, "r") as zf:
        root_prefix = ""
        for nm in zf.namelist():
            if nm.endswith("/data.pkl") or nm == "data.pkl":
                root_prefix = nm[: -len("data.pkl")]
                pkl_bytes = zf.read(nm)
                break
        else:
            raise FileNotFoundError(f"No data.pkl inside {pt_path}")
        raw_sd = _SafeTorchUnpickler(io.BytesIO(pkl_bytes)).load()
        out: dict[str, np.ndarray] = {}
        for k, meta in raw_sd.items():
            dtype_s, key, offset, size, stride = meta
            np_dt = np.float32 if dtype_s == "FloatStorage" else np.int64
            raw_bytes = zf.read(f"{root_prefix}data/{key}")
            arr = np.frombuffer(raw_bytes, dtype=np_dt)
            if offset:
                arr = arr[offset:]
            numel = 1
            for d in size:
                numel *= int(d)
            if size == ():
                out[k] = np.array(float(arr[0]), dtype=np.float32)
            else:
                mat = arr[:numel].reshape(size)
                out[k] = np.ascontiguousarray(mat, dtype=np_dt)
        return out


def build_minilm_onnx(sd: dict[str, np.ndarray], out_fp32: Path) -> float:
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    hidden = 384
    num_heads = 12
    head_dim = hidden // num_heads
    num_layers = 6
    eps = 1e-12
    inv_sqrt_d = 1.0 / math.sqrt(head_dim)

    inits: list[onnx.TensorProto] = []
    nodes: list[onnx.NodeProto] = []

    def _c_arr(name: str, arr: np.ndarray) -> str:
        inits.append(numpy_helper.from_array(np.ascontiguousarray(arr), name=name))
        return name

    def _c_scalar_f(name: str, val: float) -> str:
        return _c_arr(name, np.array(val, dtype=np.float32))

    def _c_scalar_i64_vec(name: str, vals: list[int]) -> str:
        return _c_arr(name, np.array(vals, dtype=np.int64))

    def _ln(x: str, prefix: str, tag: str) -> str:
        w = _c_arr(f"{tag}_w", sd[f"{prefix}.weight"])
        b = _c_arr(f"{tag}_b", sd[f"{prefix}.bias"])
        out = f"{tag}_out"
        nodes.append(helper.make_node("LayerNormalization", [x, w, b], [out], axis=-1, epsilon=eps))
        return out

    def _linear(x: str, prefix: str, tag: str) -> str:
        # PyTorch stores (out, in); transpose once to (in, out) for MatMul.
        wt = _c_arr(f"{tag}_wt", sd[f"{prefix}.weight"].T)
        b = _c_arr(f"{tag}_b", sd[f"{prefix}.bias"])
        mm = f"{tag}_mm"
        out = f"{tag}_out"
        nodes.append(helper.make_node("MatMul", [x, wt], [mm]))
        nodes.append(helper.make_node("Add", [mm, b], [out]))
        return out

    # Inputs: input_ids [B, S] int64, attention_mask [B, S] int64
    w_emb = _c_arr("word_emb", sd["encoder.model.embeddings.word_embeddings.weight"])
    p_emb = _c_arr("pos_emb", sd["encoder.model.embeddings.position_embeddings.weight"])
    t_emb = _c_arr("type_emb", sd["encoder.model.embeddings.token_type_embeddings.weight"])

    nodes.append(helper.make_node("Gather", [w_emb, "input_ids"], ["tok_e"], axis=0))
    # Dynamic position embeddings: Slice(pos_emb, [0], [S], [0])
    nodes.append(helper.make_node("Shape", ["input_ids"], ["ids_shape"]))
    c0_v = _c_scalar_i64_vec("c0_i64_vec", [0])
    c1_v = _c_scalar_i64_vec("c_idx1", [1])
    c0_s = _c_arr("c0_i64", np.array(0, dtype=np.int64))
    nodes.append(helper.make_node("Gather", ["ids_shape", c1_v], ["seq_len_1d"], axis=0))
    nodes.append(helper.make_node("Slice", [p_emb, c0_v, "seq_len_1d", c0_v], ["pos_e"]))
    # token_type_ids is always 0 for single-segment MiniLM inputs
    nodes.append(helper.make_node("Gather", [t_emb, c0_s], ["typ_e"], axis=0))
    nodes.append(helper.make_node("Add", ["tok_e", "pos_e"], ["e_sum1"]))
    nodes.append(helper.make_node("Add", ["e_sum1", "typ_e"], ["e_sum2"]))
    x = _ln("e_sum2", "encoder.model.embeddings.LayerNorm", "emb_ln")

    # Mask: [B, S] -> [B, 1, 1, S] additive bias
    nodes.append(helper.make_node("Cast", ["attention_mask"], ["mask_f"], to=TensorProto.FLOAT))
    c1f = _c_scalar_f("c_1f", 1.0)
    c_neg = _c_scalar_f("c_neg", -10000.0)
    nodes.append(helper.make_node("Sub", [c1f, "mask_f"], ["inv_mask"]))
    nodes.append(helper.make_node("Mul", ["inv_mask", c_neg], ["mask_bias_2d"]))
    ax_12 = _c_scalar_i64_vec("ax_12", [1, 2])
    nodes.append(helper.make_node("Unsqueeze", ["mask_bias_2d", ax_12], ["attn_bias"]))

    c_scale = _c_scalar_f("attn_scale", inv_sqrt_d)
    c_sqrt2 = _c_scalar_f("gelu_sqrt2", math.sqrt(2.0))
    c_half = _c_scalar_f("gelu_half", 0.5)
    shape_heads = _c_scalar_i64_vec("shape_heads", [0, 0, num_heads, head_dim])
    shape_merge = _c_scalar_i64_vec("shape_merge", [0, 0, hidden])

    for li in range(num_layers):
        lp = f"encoder.model.encoder.layer.{li}"
        q = _linear(x, f"{lp}.attention.self.query", f"l{li}_q")
        k = _linear(x, f"{lp}.attention.self.key", f"l{li}_k")
        v = _linear(x, f"{lp}.attention.self.value", f"l{li}_v")

        for nm, src in (("q", q), ("k", k), ("v", v)):
            nodes.append(helper.make_node("Reshape", [src, shape_heads], [f"l{li}_{nm}_r"]))
            nodes.append(helper.make_node("Transpose", [f"l{li}_{nm}_r"], [f"l{li}_{nm}_h"], perm=[0, 2, 1, 3]))

        nodes.append(helper.make_node("Transpose", [f"l{li}_k_h"], [f"l{li}_kt"], perm=[0, 1, 3, 2]))
        nodes.append(helper.make_node("MatMul", [f"l{li}_q_h", f"l{li}_kt"], [f"l{li}_qk"]))
        nodes.append(helper.make_node("Mul", [f"l{li}_qk", c_scale], [f"l{li}_qks"]))
        nodes.append(helper.make_node("Add", [f"l{li}_qks", "attn_bias"], [f"l{li}_sc"]))
        nodes.append(helper.make_node("Softmax", [f"l{li}_sc"], [f"l{li}_pr"], axis=-1))
        nodes.append(helper.make_node("MatMul", [f"l{li}_pr", f"l{li}_v_h"], [f"l{li}_ctx"]))
        nodes.append(helper.make_node("Transpose", [f"l{li}_ctx"], [f"l{li}_ctxt"], perm=[0, 2, 1, 3]))
        nodes.append(helper.make_node("Reshape", [f"l{li}_ctxt", shape_merge], [f"l{li}_ctxm"]))

        ao = _linear(f"l{li}_ctxm", f"{lp}.attention.output.dense", f"l{li}_ao")
        nodes.append(helper.make_node("Add", [x, ao], [f"l{li}_res1"]))
        h = _ln(f"l{li}_res1", f"{lp}.attention.output.LayerNorm", f"l{li}_ln1")

        inter = _linear(h, f"{lp}.intermediate.dense", f"l{li}_ff1")
        nodes.append(helper.make_node("Div", [inter, c_sqrt2], [f"l{li}_gd"]))
        nodes.append(helper.make_node("Erf", [f"l{li}_gd"], [f"l{li}_ge"]))
        nodes.append(helper.make_node("Add", [f"l{li}_ge", c1f], [f"l{li}_g1"]))
        nodes.append(helper.make_node("Mul", [inter, f"l{li}_g1"], [f"l{li}_g2"]))
        nodes.append(helper.make_node("Mul", [f"l{li}_g2", c_half], [f"l{li}_act"]))

        fo = _linear(f"l{li}_act", f"{lp}.output.dense", f"l{li}_ff2")
        nodes.append(helper.make_node("Add", [h, fo], [f"l{li}_res2"]))
        x = _ln(f"l{li}_res2", f"{lp}.output.LayerNorm", f"l{li}_ln2")

    # Mean pooling over non-pad tokens
    ax_2 = _c_scalar_i64_vec("ax_2", [2])
    ax_1 = _c_scalar_i64_vec("ax_1", [1])
    nodes.append(helper.make_node("Unsqueeze", ["mask_f", ax_2], ["mask_3d"]))
    nodes.append(helper.make_node("Mul", [x, "mask_3d"], ["x_masked"]))
    nodes.append(helper.make_node("ReduceSum", ["x_masked", ax_1], ["x_sum"], keepdims=0))
    nodes.append(helper.make_node("ReduceSum", ["mask_3d", ax_1], ["m_sum"], keepdims=0))
    c_eps_pool = _c_scalar_f("c_eps_pool", 1e-9)
    nodes.append(helper.make_node("Clip", ["m_sum", c_eps_pool], ["m_den"]))
    nodes.append(helper.make_node("Div", ["x_sum", "m_den"], ["pooled"]))

    # L2 normalize
    nodes.append(helper.make_node("Mul", ["pooled", "pooled"], ["p_sq"]))
    nodes.append(helper.make_node("ReduceSum", ["p_sq", ax_1], ["p_norm2"], keepdims=1))
    nodes.append(helper.make_node("Sqrt", ["p_norm2"], ["p_norm"]))
    c_eps_n = _c_scalar_f("c_eps_norm", 1e-12)
    nodes.append(helper.make_node("Clip", ["p_norm", c_eps_n], ["p_norm_c"]))
    nodes.append(helper.make_node("Div", ["pooled", "p_norm_c"], ["embeddings"]))

    graph = helper.make_graph(
        nodes,
        "kinglet_gate_minilm",
        inputs=[
            helper.make_tensor_value_info("input_ids", TensorProto.INT64, ["batch", "seq"]),
            helper.make_tensor_value_info("attention_mask", TensorProto.INT64, ["batch", "seq"]),
        ],
        outputs=[
            helper.make_tensor_value_info("embeddings", TensorProto.FLOAT, ["batch", hidden]),
        ],
        initializer=inits,
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    out_fp32.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(out_fp32))

    log_scale = float(sd["log_scale"])
    return float(math.exp(min(log_scale, math.log(100.0))))


def verify_numpy_parity(sd: dict[str, np.ndarray], onnx_path: Path) -> float:
    import onnxruntime as ort

    ids = np.array([[101, 2469, 102, 0], [101, 2330, 12731, 102]], dtype=np.int64)
    mask = np.array([[1, 1, 1, 0], [1, 1, 1, 1]], dtype=np.int64)

    # Pure NumPy reference
    def _np_ln(a: np.ndarray, prefix: str) -> np.ndarray:
        mean = a.mean(axis=-1, keepdims=True)
        var = ((a - mean) ** 2).mean(axis=-1, keepdims=True)
        return (a - mean) / np.sqrt(var + 1e-12) * sd[f"{prefix}.weight"] + sd[f"{prefix}.bias"]

    def _gelu(a: np.ndarray) -> np.ndarray:
        from math import erf

        vec_erf = np.vectorize(erf)
        return 0.5 * a * (1.0 + vec_erf(a / math.sqrt(2.0)))

    pos = np.arange(ids.shape[1], dtype=np.int64)
    x = (
        sd["encoder.model.embeddings.word_embeddings.weight"][ids]
        + sd["encoder.model.embeddings.position_embeddings.weight"][pos]
        + sd["encoder.model.embeddings.token_type_embeddings.weight"][0]
    )
    x = _np_ln(x, "encoder.model.embeddings.LayerNorm")
    bias = (1.0 - mask[:, None, None, :]) * -10000.0
    for li in range(6):
        lp = f"encoder.model.encoder.layer.{li}"
        q = (x @ sd[f"{lp}.attention.self.query.weight"].T + sd[f"{lp}.attention.self.query.bias"]).reshape(2, 4, 12, 32).transpose(0, 2, 1, 3)
        k = (x @ sd[f"{lp}.attention.self.key.weight"].T + sd[f"{lp}.attention.self.key.bias"]).reshape(2, 4, 12, 32).transpose(0, 2, 1, 3)
        v = (x @ sd[f"{lp}.attention.self.value.weight"].T + sd[f"{lp}.attention.self.value.bias"]).reshape(2, 4, 12, 32).transpose(0, 2, 1, 3)
        sc = (q @ k.transpose(0, 1, 3, 2)) / math.sqrt(32.0) + bias
        sc = sc - sc.max(axis=-1, keepdims=True)
        pr = np.exp(sc) / np.exp(sc).sum(axis=-1, keepdims=True)
        ctx = (pr @ v).transpose(0, 2, 1, 3).reshape(2, 4, 384)
        ao = ctx @ sd[f"{lp}.attention.output.dense.weight"].T + sd[f"{lp}.attention.output.dense.bias"]
        h = _np_ln(x + ao, f"{lp}.attention.output.LayerNorm")
        inter = _gelu(h @ sd[f"{lp}.intermediate.dense.weight"].T + sd[f"{lp}.intermediate.dense.bias"])
        fo = inter @ sd[f"{lp}.output.dense.weight"].T + sd[f"{lp}.output.dense.bias"]
        x = _np_ln(h + fo, f"{lp}.output.LayerNorm")
    mf = mask[:, :, None].astype(np.float32)
    pooled = (x * mf).sum(axis=1) / np.clip(mf.sum(axis=1), 1e-9, None)
    ref = pooled / np.clip(np.linalg.norm(pooled, axis=-1, keepdims=True), 1e-12, None)

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    got = sess.run(None, {"input_ids": ids, "attention_mask": mask})[0]
    return float(np.max(np.abs(ref - got)))


def main() -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    sd = load_pt_state_dict_numpy(DEFAULT_PT)
    fp32_path = DEFAULT_OUT_DIR / "kinglet_gate_fp32.onnx"
    int8_path = DEFAULT_OUT_DIR / "kinglet_gate_int8.onnx"
    scale = build_minilm_onnx(sd, fp32_path)
    diff_fp32 = verify_numpy_parity(sd, fp32_path)
    print(f"FP32 saved: {fp32_path} ({fp32_path.stat().st_size / 1e6:.2f} MB) | max_abs_diff={diff_fp32:.2e} | scale={scale:.4f}")

    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QInt8,
        op_types_to_quantize=["MatMul"],
    )
    diff_int8 = verify_numpy_parity(sd, int8_path)
    print(f"INT8 saved: {int8_path} ({int8_path.stat().st_size / 1e6:.2f} MB) | max_abs_diff_vs_fp32={diff_int8:.2e}")

    meta = {
        "source": "sahilmahendrakar/Kinglet-2B/gate/model.pt",
        "license": "Apache-2.0",
        "scale": scale,
        "log_scale": float(sd["log_scale"]),
        "max_option_tokens": 24,
        "max_query_tokens": 40,
        "fp32_max_abs_diff": diff_fp32,
        "int8_max_abs_diff": diff_int8,
    }
    (DEFAULT_OUT_DIR / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
