"""Configuration, pinned model defaults, ablation ladder presets (R0-R7), and DPI setup."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Literal

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

ProviderName = Literal["groq", "gemini", "openrouter", "cloudflare", "isoquant", "openai_compat", "mock"]
RungName = Literal["R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7"]

# Pinned model snapshots — identical across R0..R7 for fair ablation!
DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.5-flash-lite",
    "groq": "qwen/qwen3.8-27b",
    "openrouter": "google/gemini-3.1-flash-lite",
    "cloudflare": "@cf/meta/llama-4-scout-17b-16e-instruct",
    "isoquant": "deepseek-v4.1-flash",
    "openai_compat": "default",
    "mock": "mock/gemini-3.1-flash-lite-sim",
}

# Ordered fast failover candidates (provider, model, reasoning_effort, supports_vision).
# Preserves DEFAULT_MODELS untouched for benchmark parity.
FAST_FAILOVER_MODELS: tuple[tuple[str, str, str, bool], ...] = (
    ("isoquant", "deepseek-v4.1-flash", "none", True),
    ("gemini", "gemini-3.5-flash-lite", "none", True),
    ("groq", "openai/gpt-oss-120b", "low", False),
    ("groq", "openai/gpt-oss-20b", "low", False),
)

TEXT_ONLY_MODEL_SUBSTRINGS: tuple[str, ...] = ("gpt-oss",)


def model_supports_vision(model: str) -> bool:
    low = (model or "").lower()
    return not any(tok in low for tok in TEXT_ONLY_MODEL_SUBSTRINGS)


def default_reasoning_effort(model: str, fallback: str = "none") -> str:
    low = (model or "").lower()
    if "gpt-oss" in low:
        return "low"
    return fallback

# Approximate list pricing ($ per 1M tokens) for cost-burn telemetry estimation.
# Note: Free tiers report $0.00 actual spend; we also track notional equivalent $/hr.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite-preview": (0.25, 1.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "qwen/qwen3.8-27b": (0.20, 0.40),
    "openai/gpt-oss-20b": (0.10, 0.30),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "google/gemini-3.1-flash-lite": (0.25, 1.50),
    "@cf/meta/llama-4-scout-17b-16e-instruct": (0.10, 0.30),
    "deepseek-v4.1-flash": (0.06, 0.39),
    "mock/gemini-3.5-flash-lite-sim": (0.30, 2.50),
    "mock/qwen3.8-27b-sim": (0.20, 0.40),
}

# Token budget/resolution constants
BASELINE_WIDTH = 1280
BASELINE_HEIGHT = 720
OPT_WIDTH = 768
OPT_HEIGHT = 768
OPT_JPEG_QUALITY = 72

# Staleness guard thresholds
ROI_SIZE = 64
ROI_BLUR_KSIZE = 3
ROI_MAD_THRESHOLD = 12.0  # out of 255

# Idle visual diff gate thresholds (160x90 thumbnail)
THUMB_WIDTH = 160
THUMB_HEIGHT = 90
PIXEL_DIFF_THRESHOLD = 18  # per-pixel absdiff threshold after 3x3 blur (ignores subpixel/cursor noise)
CHANGED_RATIO_THRESHOLD = 0.015  # 1.5% changed pixels required to wake VLM when no active voice intent

# Idle exponential backoff (seconds)
IDLE_BACKOFF_SCHEDULE = (0.5, 1.0, 2.0, 5.0)

# Barge-in constants
MOUSE_DEADBAND_PX = 10
VAD_DEBOUNCE_CHUNKS = 2  # 2 x 32ms = 64ms speech confirmation rejects clicks/coughs
SPECULATIVE_STABLE_MS = 120.0

# Static byte-identical prompts (NEVER insert timestamps, UUIDs, or frame IDs!)
SYSTEM_PROMPT_BASE = (
    "You are a computer-use GUI automation agent. Analyze the screenshot carefully, "
    "describe the visible UI layout and why you selected each target element, then return "
    "a single valid JSON object matching this schema:\n"
    '{"analysis": "<observation of screen elements and reasoning>", '
    '"actions": [{"type": "click"|"double_click"|"right_click"|"type"|"key"|"scroll"|"wait", '
    '"x": <integer 0..1000>, "y": <integer 0..1000>, "label": "<target name>", '
    '"text": "<text for type>", "key": "<key combo>", "dy": <scroll delta>}], '
    '"confidence": <float 0..1>}\n'
    "Coordinates are normalized integers from 0 to 1000 (x: left=0..right=1000, y: top=0..1000). "
    "Output valid JSON only."
)

SYSTEM_PROMPT_OPT = (
    "GUI action planner. Coords 0..1000 (x:left..right, y:top..bottom). "
    "Reply ONLY with DSL lines (no markdown):\n"
    "C <x> <y> <label>\nT <text>\nK <key>\nS <x> <y> <dy>\nDONE\n"
    "Ex: C 500 347 Input\nT scogo\nC 401 481 Deploy\nDONE"
)


def init_dpi_awareness() -> bool:
    """Enable per-monitor DPI awareness on Windows so SendInput matches capture coords.

    No-op on Linux/macOS. Returns True if Windows DPI API succeeded.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return True
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
            return True
        except Exception:
            return False


def resolve_browser_launch_kwargs() -> dict:
    """Return cross-platform Playwright Chromium launch kwargs (Windows/macOS/Linux)."""
    import shutil

    kwargs: dict = {"args": ["--no-sandbox", "--disable-gpu"] if sys.platform.startswith("linux") else []}
    if sys.platform.startswith("linux"):
        for cand in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
            if os.path.exists(cand) or shutil.which(cand):
                kwargs["executable_path"] = cand
                break
    elif sys.platform == "win32":
        for cand in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ):
            if os.path.exists(cand):
                kwargs["executable_path"] = cand
                break
    return kwargs


@dataclass(frozen=True)
class ProviderConfig:
    """VLM provider routing configuration. Secrets are always read from env at call time."""

    provider: ProviderName = "gemini"
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    timeout_s: float = 15.0
    temperature: float = 0.0
    reasoning_effort: str = "none"
    thinking_level: str = "MINIMAL"

    def resolved_model(self) -> str:
        return self.model or DEFAULT_MODELS.get(self.provider, "mock/gemini-3.5-flash-lite-sim")

    def resolved_base_url(self) -> str:
        if self.base_url:
            return self.base_url.rstrip("/")
        if self.provider == "gemini":
            return "https://generativelanguage.googleapis.com/v1beta"
        if self.provider == "groq":
            return "https://api.groq.com/openai/v1"
        if self.provider == "openrouter":
            return "https://openrouter.ai/api/v1"
        if self.provider == "cloudflare":
            acct = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
            return f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/v1"
        if self.provider == "isoquant":
            return "https://api.isoquant.ai/v1"
        if self.provider == "openai_compat":
            return os.environ.get("OPENAI_COMPAT_BASE_URL", "http://127.0.0.1:8770/v1").rstrip("/")
        return "http://127.0.0.1:8770/v1"

    def resolved_api_key_env(self) -> str:
        if self.api_key_env:
            return self.api_key_env
        if self.provider == "gemini":
            for cand in ("GOOGLE_AI_STUDIO_API", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
                if os.environ.get(cand):
                    return cand
            return "GOOGLE_AI_STUDIO_API"
        return {
            "groq": "GROQ_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "cloudflare": "CLOUDFLARE_API_TOKEN",
            "isoquant": "ISOQUANT_API_KEY",
            "openai_compat": "OPENAI_COMPAT_API_KEY",
            "mock": "",
        }.get(self.provider, "")

    def get_api_key(self) -> str:
        env_name = self.resolved_api_key_env()
        if not env_name:
            return "mock-key"
        return os.environ.get(env_name, "")

    def estimate_cost_usd(self, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float:
        p_rate, c_rate = MODEL_PRICING_PER_1M.get(self.resolved_model(), (0.30, 2.50))
        uncached = max(0, prompt_tokens - cached_tokens)
        # Cached tokens typically bill at ~75% discount on Gemini / ~50% on OpenAI-compat
        disc = 0.25 if self.provider == "gemini" else 0.50
        return (uncached * p_rate + cached_tokens * p_rate * disc + completion_tokens * c_rate) / 1_000_000.0

    @classmethod
    def from_env(
        cls,
        provider_override: str | None = None,
        mock_url: str | None = None,
        model_override: str | None = None,
        reasoning_effort: str | None = None,
    ) -> "ProviderConfig":
        env_prov = os.environ.get("CUA_PROVIDER", "gemini").lower()
        prov = (provider_override or env_prov).lower()
        if prov == "mock":
            return cls(provider="mock", model=model_override or DEFAULT_MODELS["mock"], base_url=mock_url or "http://127.0.0.1:8770/v1")
        if model_override:
            model = model_override
        elif not provider_override or prov == env_prov:
            model = os.environ.get("CUA_MODEL", "") or DEFAULT_MODELS.get(prov, "")
        else:
            model = DEFAULT_MODELS.get(prov, "")
        re_eff = reasoning_effort if reasoning_effort is not None else default_reasoning_effort(model, "none")
        return cls(provider=prov, model=model, reasoning_effort=re_eff)  # type: ignore[arg-type]


@dataclass(frozen=True)
class AblationConfig:
    """Feature flags corresponding exactly to cumulative ablation rungs R0 -> R7."""

    rung: RungName
    description: str
    # R1: Transport
    persistent_http2: bool = False
    tcp_nodelay: bool = False
    warmup: bool = False
    # R2: Prompt Caching
    static_prefix_cache: bool = False
    # R3: Image Encoding, Cropping & Media Resolution
    use_jpeg_crop: bool = False
    media_resolution: str = "MEDIA_RESOLUTION_UNSPECIFIED"  # MEDIA_RESOLUTION_LOW in R3+
    image_width: int = BASELINE_WIDTH
    image_height: int = BASELINE_HEIGHT
    jpeg_quality: int = OPT_JPEG_QUALITY
    # R4: Output Format
    use_compact_dsl: bool = False
    # R5: Streaming Execution
    stream_partial_cmds: bool = False
    # R6: Backpressure & Idle Gating
    use_frame_slot: bool = False
    pre_encode_on_observe: bool = False
    enable_idle_gating: bool = False
    # R7: Safety, Barge-In & Speculation
    enable_staleness_guard: bool = False
    enable_bargein_fence: bool = False
    enable_speculative_stt: bool = False
    # Separate optional fast-path (MUST stay False in VLM benchmarks!)
    enable_local_reflex: bool = False
    # Execution knobs
    max_tokens_base: int = 256
    max_tokens_dsl: int = 64
    extra: dict = field(default_factory=dict)

    @property
    def max_tokens(self) -> int:
        return self.max_tokens_dsl if self.use_compact_dsl else self.max_tokens_base

    @property
    def system_prompt(self) -> str:
        if self.extra.get("system_prompt"):
            return str(self.extra["system_prompt"])
        return SYSTEM_PROMPT_OPT if self.use_compact_dsl else SYSTEM_PROMPT_BASE

    @classmethod
    def for_rung(cls, rung: str) -> "AblationConfig":
        r = rung.upper()
        if r == "R0":
            return cls(
                rung="R0",
                description="Traditional sequential baseline (fresh conn, PNG, verbose JSON, wait full)",
            )
        if r == "R1":
            return cls(
                rung="R1",
                description="+ Persistent HTTP/2 keep-alive, TCP_NODELAY & warmup",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
            )
        if r == "R2":
            return cls(
                rung="R2",
                description="+ Static-prefix prompt caching & pruned history",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
                static_prefix_cache=True,
            )
        if r == "R3":
            return cls(
                rung="R3",
                description="+ 768x768 Q72 RGB JPEG + MEDIA_RESOLUTION_LOW (-75% vision tokens)",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
                static_prefix_cache=True,
                use_jpeg_crop=True,
                media_resolution="MEDIA_RESOLUTION_LOW",
                image_width=OPT_WIDTH,
                image_height=OPT_HEIGHT,
                jpeg_quality=OPT_JPEG_QUALITY,
            )
        if r == "R4":
            return cls(
                rung="R4",
                description="+ Compact line-oriented Action DSL",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
                static_prefix_cache=True,
                use_jpeg_crop=True,
                media_resolution="MEDIA_RESOLUTION_LOW",
                image_width=OPT_WIDTH,
                image_height=OPT_HEIGHT,
                jpeg_quality=OPT_JPEG_QUALITY,
                use_compact_dsl=True,
            )
        if r == "R5":
            return cls(
                rung="R5",
                description="+ Incremental \\n streaming partial-command execution",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
                static_prefix_cache=True,
                use_jpeg_crop=True,
                media_resolution="MEDIA_RESOLUTION_LOW",
                image_width=OPT_WIDTH,
                image_height=OPT_HEIGHT,
                jpeg_quality=OPT_JPEG_QUALITY,
                use_compact_dsl=True,
                stream_partial_cmds=True,
            )
        if r == "R6":
            return cls(
                rung="R6",
                description="+ FrameSlot overwrite, pre-encode & blurred diff idle gating",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
                static_prefix_cache=True,
                use_jpeg_crop=True,
                media_resolution="MEDIA_RESOLUTION_LOW",
                image_width=OPT_WIDTH,
                image_height=OPT_HEIGHT,
                jpeg_quality=OPT_JPEG_QUALITY,
                use_compact_dsl=True,
                stream_partial_cmds=True,
                use_frame_slot=True,
                pre_encode_on_observe=True,
                enable_idle_gating=True,
            )
        if r == "R7":
            return cls(
                rung="R7",
                description="+ ui_epoch barge-in fence, speculative STT & 2-tier staleness guard",
                persistent_http2=True,
                tcp_nodelay=True,
                warmup=True,
                static_prefix_cache=True,
                use_jpeg_crop=True,
                media_resolution="MEDIA_RESOLUTION_LOW",
                image_width=OPT_WIDTH,
                image_height=OPT_HEIGHT,
                jpeg_quality=OPT_JPEG_QUALITY,
                use_compact_dsl=True,
                stream_partial_cmds=True,
                use_frame_slot=True,
                pre_encode_on_observe=True,
                enable_idle_gating=True,
                enable_staleness_guard=True,
                enable_bargein_fence=True,
                enable_speculative_stt=True,
            )
        raise ValueError(f"Unknown ablation rung: {rung!r}. Expected R0..R7.")
