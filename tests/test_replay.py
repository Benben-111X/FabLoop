"""AC-08 复现校验器自身的测试。

这里测两件事，缺一不可：
1. 比对逻辑对不对（用构造的报告，快、可穷举）；
2. 真实案例跑出来的结果与基准是否一致（慢，但那是门禁真正要看的东西）。

第 2 项如果只测第 1 项就会漏：比对逻辑写得再对，
基准文件本身过期了，门禁照样是绿的假象。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import replay

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"


def _report(**over) -> dict:
    """一份最小可用报告，字段与 emit.to_dict 的真实形状对齐。"""
    base = {
        "schema": "fabiloop.report/1",
        "generatedAt": "2026-12-13T22:00:00+08:00",
        "case": "demo_x",
        "board": {"size_mm": [60.0, 45.0], "layers": 4, "quantity": 5},
        "verdict": {"stateKey": "conditional", "score": 89, "grade": "B",
                    "total": 5, "counts": {"must_fix": 0}},
        "items": [{"id": "V1", "fingerprint": "abc", "rule": "R",
                   "severity": "serious", "bucket": "should_fix", "note": "易变"}],
        "recommended": {"key": "T1_fine", "customerCny": 123.0},
        "alternatives": [{"key": "T0_standard"}],
        "baselines": {"allRepair": {}, "allUpgrade": {}},
        "gate": {"level": "serious", "passed": True, "exitCode": 0},
    }
    base.update(over)
    return base


# ==========================================================================
# 1. 稳定投影：什么该进基准
# ==========================================================================

def test_projection_ignores_timestamp():
    """同一块板跑两次，时间不同，基准必须一致。"""
    a = _report(generatedAt="2026-01-01T00:00:00")
    b = _report(generatedAt="2027-06-06T12:00:00")
    assert replay.stable_projection(a) == replay.stable_projection(b)


def test_projection_ignores_item_notes_and_money():
    """逐条说明与金额是附注，不是判定；它们变化不该让门禁红。"""
    a = _report()
    b = _report()
    b["items"][0]["note"] = "换了一段说明"
    b["recommended"]["customerCny"] = 999.0
    assert replay.stable_projection(a) == replay.stable_projection(b)


def test_projection_keeps_verdict_and_items():
    """判定与逐条指纹必须进基准 —— 那才是「结果一致」的实体。"""
    p = replay.stable_projection(_report())
    assert p["verdict"]["score"] == 89
    assert p["items"][0]["fingerprint"] == "abc"
    assert p["gate"]["passed"] is True


# ==========================================================================
# 2. 比对逻辑：五种不一致都得拦
# ==========================================================================

def _exp_from(report: dict, exit_code: int = 0) -> dict:
    return {"schema": replay.SCHEMA, "case": "demo_x", "gate": "serious",
            "expect_exit": exit_code, "expect_report": exit_code == 0,
            "report": replay.stable_projection(report) if exit_code == 0 else None,
            "expect_refusal_reason": None if exit_code == 0 else "NOT_PRIVATE"}


def test_compare_accepts_identical_result():
    r = _report()
    assert replay.compare(_exp_from(r), 0, r, None) == []


def test_compare_flags_exit_code_change():
    r = _report()
    diffs = replay.compare(_exp_from(r), 1, r, None)
    assert any("退出码" in d for d in diffs)


def test_compare_flags_missing_report():
    r = _report()
    diffs = replay.compare(_exp_from(r), 0, None, None)
    assert any("没有产出" in d for d in diffs)


def test_compare_flags_verdict_drift():
    r = _report()
    drift = _report(verdict={"stateKey": "not_ready", "score": 40, "grade": "D",
                             "total": 9, "counts": {"must_fix": 3}})
    diffs = replay.compare(_exp_from(r), 0, drift, None)
    assert any("verdict" in d for d in diffs)


def test_compare_flags_report_emitted_on_refusal():
    """最要紧的一条：拒绝放行时如果还产出报告，说明「拒绝」被架空。

    一份半成品报告落到评审手里，比不给报告危险得多 ——
    它看起来像结论，但少了官方判定这一层。
    """
    exp = {"schema": replay.SCHEMA, "case": "demo_x", "gate": "serious",
           "expect_exit": 3, "expect_report": False,
           "expect_refusal_reason": "NOT_PRIVATE"}
    diffs = replay.compare(exp, 3, _report(), "NOT_PRIVATE")
    assert any("产出" in d for d in diffs)


def test_compare_flags_reason_change():
    exp = {"schema": replay.SCHEMA, "case": "demo_x", "gate": "serious",
           "expect_exit": 3, "expect_report": False,
           "expect_refusal_reason": "NOT_PRIVATE"}
    diffs = replay.compare(exp, 3, None, "OTHER")
    assert any("拒绝原因" in d for d in diffs)


# ==========================================================================
# 3. 真实案例：基准必须在位且能复现
# ==========================================================================

def test_every_case_has_expected_json():
    """AC-08 的「输出与 expected.json 一致」前提是它得存在。

    这个测试是为了防止新增案例时忘了建基准 —— 那种情况下
    复现校验会静默跳过，看起来全绿，其实一半案例没被覆盖。
    """
    dirs = sorted(d for d in CASES.iterdir() if d.is_dir())
    assert dirs, "cases/ 下没有案例目录"
    missing = [d.name for d in dirs if not (d / "expected.json").exists()]
    assert not missing, f"缺 expected.json：{missing}"


def test_expected_json_declares_consistent_shape():
    """基准文件自身要自洽：expect_report 与 expect_exit 不能互相矛盾。"""
    for d in sorted(p for p in CASES.iterdir() if p.is_dir()):
        exp = json.loads((d / "expected.json").read_text(encoding="utf-8"))
        assert exp["case"] == d.name
        assert exp["schema"] == replay.SCHEMA
        if exp["expect_exit"] == 0:
            assert exp["expect_report"] is True and exp.get("report")
        else:
            assert exp["expect_report"] is False and exp.get("expect_refusal_reason")


def test_all_cases_reproduce():
    """端到端：真跑 CLI，与基准逐字段比对。这是 AC-08 本体。"""
    dirs = sorted(d for d in CASES.iterdir() if d.is_dir())
    bad: dict[str, list[str]] = {}
    for d in dirs:
        exp = json.loads((d / "expected.json").read_text(encoding="utf-8"))
        code, report, reason = replay.run_case(d)
        diffs = replay.compare(exp, code, report, reason)
        if diffs:
            bad[d.name] = diffs
    assert not bad, f"以下案例与基准不一致：{bad}"
