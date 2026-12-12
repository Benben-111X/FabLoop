"""DRC 复核的判定测试。

这个模块的每一行都在防同一类错：**把「没查」当成「没问题」**。
所以测试也围绕这一点写，而不是围绕字段解析。
"""
from __future__ import annotations

import json
from pathlib import Path

from model import drc

ROOT = Path(__file__).resolve().parent.parent


def _case_drc() -> dict:
    return json.loads((ROOT / "cases" / "demo_fab" / "drc.json").read_text(encoding="utf-8"))


# ==========================================================================
# 1. 门禁：五个 state 各归哪一档
# ==========================================================================

def test_not_checked_is_never_a_pass():
    """`notChecked` 必须判「未检查」。

    实测 `getDrcResult()` 在没跑过 DRC 的板上返回
    `{state:'notChecked', totalCount:0, violations:[]}` ——
    这里若返回 PASS，一块从没检查过的板子会拿到绿色结论。
    """
    assert drc.gate_of("notChecked", 0) == drc.GATE_UNCHECKED
    assert drc.gate_of("notChecked", None) == drc.GATE_UNCHECKED
    assert drc.gate_of(None, 0) == drc.GATE_UNCHECKED


def test_failed_items_outranks_passed():
    """有规则没跑成时，就算 state 写 passed 也只能记「不完整」。"""
    assert drc.gate_of("passed", 3) == drc.GATE_INCOMPLETE
    assert drc.gate_of("failed", 1) == drc.GATE_INCOMPLETE


def test_passed_and_failed_map_straight():
    assert drc.gate_of("passed", 0) == drc.GATE_PASS
    assert drc.gate_of("failed", 0) == drc.GATE_FAIL
    assert drc.gate_of("incomplete", 0) == drc.GATE_INCOMPLETE


def test_unknown_state_is_unchecked_not_pass():
    """平台将来新增一个 state，不能默认成通过。"""
    assert drc.gate_of("somethingNew", 0) == drc.GATE_UNCHECKED


# ==========================================================================
# 2. 空载荷 / 旧载荷
# ==========================================================================

def test_empty_payload_gives_unchecked_with_reason():
    r = drc.build(None)
    assert r.gate == drc.GATE_UNCHECKED
    assert "不含 DRC" in r.probe_note


def test_summary_of_unchecked_does_not_say_zero_violations_is_fine():
    """「未检查」的措辞里必须出现「不代表没有违例」。"""
    text = drc.build({"detailed": {"state": "notChecked", "totalCount": 0}}).summary_zh()
    assert "不代表" in text
    assert "未执行" in text or "未检查" in text


def test_summary_of_incomplete_warns_against_pass():
    text = drc.build({"detailed": {"state": "passed", "failedItems": 2,
                                   "totalCount": 0}}).summary_zh()
    assert "不完整" in text
    assert "不得当作通过" in text


# ==========================================================================
# 3. 成因分类：工艺 / 连通性 / 电气
# ==========================================================================

def test_track_and_via_errors_are_manufacturing():
    assert drc.categorize("Track Error") == drc.CAT_MANUFACTURE
    assert drc.categorize("Via Size") == drc.CAT_MANUFACTURE
    assert drc.categorize("Clearance Error") == drc.CAT_MANUFACTURE


def test_no_connection_is_unfinished_not_manufacturing():
    """555 原板实测 28 条全是 No Connection。

    那是「还没画完」，不是「画错了」。混进工艺类会让用户以为板子做不出来。
    """
    assert drc.categorize("No Connection") == drc.CAT_CONNECTIVITY
    assert drc.categorize("Netlist Error") == drc.CAT_CONNECTIVITY


def test_differential_pair_and_creepage_are_electrical():
    assert drc.categorize("Differential Pair Error") == drc.CAT_ELECTRICAL
    assert drc.categorize("Creepage Distance") == drc.CAT_ELECTRICAL


def test_unknown_error_type_stays_unknown():
    assert drc.categorize("Some Future Rule") == drc.CAT_UNKNOWN


# ==========================================================================
# 4. 真实载荷
# ==========================================================================

def test_real_case_is_passed_and_carries_rule_source():
    """cases/demo_fab：修完后跑出来的真实结果。

    规则集名要留下来 —— 报告里「谁判的」比「判了几条」更重要。
    """
    r = drc.build({
        "ruleConfigName": _case_drc().get("source"),
        "detailed": _case_drc(),
    })
    assert r.gate == drc.GATE_PASS
    assert r.total == 0
    assert r.source == "JLCPCB Capability(Two Layers Board)"


def test_violations_keep_primitive_id():
    """违例的 obj1 是图元 ID —— 修复要能按它定位，不能只剩一句人话。"""
    raw = {"detailed": {"state": "failed", "totalCount": 1, "failedItems": 0,
                        "violations": [{"ruleName": "viaSize", "errorType": "Via Size",
                                        "obj1": "1b957d5b82ab7edb",
                                        "position": {"x": 1, "y": 2}}]}}
    r = drc.build(raw)
    assert r.violations[0].obj1 == "1b957d5b82ab7edb"
    assert r.violations[0].category == drc.CAT_MANUFACTURE
    assert r.blocking and r.blocking[0].rule == "viaSize"


# ==========================================================================
# 5. 与预检的类别对照
# ==========================================================================

def test_cross_check_marks_both_sides():
    r = drc.build({"detailed": {"state": "failed", "totalCount": 1,
                                "violations": [{"errorType": "Track Error",
                                                "ruleName": "copperThickness1oz"}]}})
    cross = drc.cross_check(r, [{"code": "trace_below_baseline"}])
    row = cross["rows"][0]
    assert row["verdict"] == "both"
    assert row["drcCount"] == 1 and row["precheckCount"] == 1


def test_cross_check_exposes_what_precheck_missed():
    """只有官方报的时候必须明说 —— 这正是上一轮翻车的现场。

    线宽修到 0.1016，我的预检 0 条，官方 DRC 1 条（板厂要 0.127）。
    """
    r = drc.build({"detailed": {"state": "failed", "totalCount": 1,
                                "violations": [{"errorType": "Track Error"}]}})
    cross = drc.cross_check(r, [])
    assert cross["rows"][0]["verdict"] == "drc_only"


def test_cross_check_lists_unpaired_drc_types():
    """官方报了、预检根本没这一类的，要单独列出来。"""
    r = drc.build({"detailed": {"state": "failed", "totalCount": 1,
                                "violations": [{"errorType": "Silk Screen Error"}]}})
    cross = drc.cross_check(r, [])
    assert cross["drcOnlyTypes"] == {"Silk Screen Error": 1}


def test_cross_check_note_forbids_value_comparison():
    """对照表比的是类别条数，不是数值 —— 这条写在返回里，防止被误读成「数字对不上」。"""
    r = drc.build({"detailed": {"state": "failed", "totalCount": 0}})
    assert "类别不是数值" in drc.cross_check(r, [])["_note"]
