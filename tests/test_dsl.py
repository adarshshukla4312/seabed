"""Unit tests for the compact Action DSL, streaming LineParser, JSON parser, and reflex matcher."""

from __future__ import annotations

from src.dsl import LineParser, match_reflex_command, parse_dsl_line, parse_json_actions


def test_parse_dsl_lines() -> None:
    c = parse_dsl_line("C 401 481 Deploy App")
    assert c is not None and c.kind == "click" and c.x == 401 and c.y == 481 and c.label == "Deploy App"

    d = parse_dsl_line("D 1200 -5 Clamped")
    assert d is not None and d.kind == "double_click" and d.x == 1000 and d.y == 0

    t = parse_dsl_line("T scogo")
    assert t is not None and t.kind == "type" and t.text == "scogo"

    k = parse_dsl_line("K ctrl+l")
    assert k is not None and k.kind == "key" and k.key == "ctrl+l"

    s = parse_dsl_line("S 500 400 -300")
    assert s is not None and s.kind == "scroll" and s.dy == -300

    assert parse_dsl_line("DONE") is not None and parse_dsl_line("DONE").kind == "done"
    assert parse_dsl_line("# comment") is None
    assert parse_dsl_line("```") is None


def test_streaming_line_parser_emits_on_newline() -> None:
    lp = LineParser()
    assert lp.feed("C 50") == []
    assert lp.feed("0 347 Work") == []
    out = lp.feed("space\nT sco")
    assert len(out) == 1
    assert out[0].kind == "click" and out[0].x == 500 and out[0].y == 347
    out2 = lp.feed("go\r\nC 401 481 Deploy\nDONE\n")
    assert [a.kind for a in out2] == ["type", "click", "done"]
    assert out2[0].text == "scogo"


def test_json_baseline_parser() -> None:
    raw = '```json\n{"analysis":"found","actions":[{"type":"click","x":350,"y":500,"label":"Deploy"},{"type":"type","text":"scogo"}]}\n```'
    acts = parse_json_actions(raw)
    assert len(acts) == 2
    assert acts[0].kind == "click" and acts[0].x == 350 and acts[0].y == 500
    assert acts[1].kind == "type" and acts[1].text == "scogo"


def test_reflex_matcher_anchored() -> None:
    assert match_reflex_command("scroll down").kind == "scroll"
    assert match_reflex_command("press enter").key == "enter"
    assert match_reflex_command("click the green deploy button") is None
