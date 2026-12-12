"""
E5 制板 / 贴装风险的测试。

这里要钉死三件事，任何一件松了都比「没做 E5」更糟：

1. **官方条目原样**：`issues` 只来自 `checkDfm`，条数必须与官方返回一致，
   字段不能被改写。给一个已知 2 条官方结果的载荷，断言就是 2 条。
2. **「没判过」不等于「通过」**：`available=false` 时 `issues` 为空，
   但 pipeline 必须抛 `DfmUnavailable`，而不是读出「0 条违例 -> 放行」。
3. **预检不冒充判定**：预检只进 `precheck`，条目自带 `_source=fabloop_precheck`，
   且没有基准档时明确写「没跑」而不是「没问题」。

可用性数字来自实测记录 `tests/data/dfm_availability_record.json`
（本机标准构建，`available=false / reason=NOT_PRIVATE`）。这是**机器属性**，
同一构建下可回放；官方 issues 从不回放。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import dfm                    # noqa: E402
from model import pipeline as pl         # noqa: E402

DATA = ROOT / "tests" / "data"
RECORD = DATA / "dfm_availability_record.json"

# 基准档（与 data/process_tiers.json 的 T0 一致）
BASE = {"id": "T0_standard", "_label": "标准工艺",
        "trace_width_mm": 0.1, "annular_ring_mm": 0.13}


def _net(name, width=None, rings=None, lines=1, vias=0):
    return {"name": name, "min_width_mm": width, "vias": vias,
            "_lines": lines, "_rings": rings or []}


# ==========================================================================
# 1. 可用性：三种状态必须分得开
# ==========================================================================

def test_availability_not_private_is_unavailable_and_explained():
    raw = {"available": False, "reason": "NOT_PRIVATE", "buildType": "unknown"}
    available, reason, reason_zh, build = dfm.normalize_availability(raw)
    assert available is False
    assert reason == "NOT_PRIVATE"
    assert "私有化构建" in reason_zh
    assert build == "unknown"


def test_availability_true_has_no_reason_text():
    available, reason, reason_zh, _ = dfm.normalize_availability(
        {"available": True, "reason": "", "buildType": "private"})
    assert available is True
    assert reason_zh == ""


def test_missing_probe_is_not_the_same_as_engine_says_no():
    """载荷里没有 dfm 段 = 没问过；有段但 available=false = 问了说不行。
    这两种在报告里的补法完全不同，不能糊成一句。"""
    doc, missing = dfm.build(None, [], BASE)
    assert doc["available"] is False
    assert doc["reason"] == "NO_PROBE_DATA"
    assert "不含 DFM 探针数据" in doc["reason_zh"]
    assert any(m["path"] == "dfm.issues" for m in missing)


def test_recorded_availability_replays_as_not_private():
    rec = json.loads(RECORD.read_text(encoding="utf-8"))
    doc, _ = dfm.build(rec["dfm_raw"], [], BASE)
    assert doc["available"] is False
    assert doc["reason"] == "NOT_PRIVATE"
    assert doc["issues"] == []
    # 原样保留平台返回，便于复核
    assert doc["availability_raw"]["reason"] == "NOT_PRIVATE"


# ==========================================================================
# 2. 官方条目：只清洗类型，不改语义、不改条数
# ==========================================================================

OFFICIAL = {
    # 形状必须与 tools/extract.js 的 dfm_raw 一致：外层是 availability，
    # 不是 available。写成 available 会让 probed 判成「没采过」，整段静默变空。
    "availability": {"available": True, "reason": "", "buildType": "private"},
    "rules": [{"name": "SolderMaskBridgeWidth"}, {"name": "PadToPadSpacing"}],
    "check": {
        "issues": [
            {"globalIndex": "0", "ruleName": "SolderMaskBridgeWidth",
             "errorType": "error", "subtype": "bridge_too_narrow",
             "layerIds": ["TopSolderMask"], "position": {"x": 18.42, "y": 26.71},
             "obj1": "pad_1024", "obj1Type": "pad",
             "obj2": "pad_1025", "obj2Type": "pad"},
            {"globalIndex": "1", "ruleName": "PadToPadSpacing",
             "errorType": "warning", "subtype": "spacing_below_process",
             "layerIds": ["TopLayer"], "position": [12.0, 30.5],
             "obj1": "track_9", "obj1Type": "track",
             "obj2": "", "obj2Type": ""},
        ],
        "failedItems": 0,
        "warnings": [],
    },
    "attempts": [],
}


def test_official_issues_are_passed_through_verbatim():
    doc, _ = dfm.build(OFFICIAL, [], BASE)
    assert doc["available"] is True
    assert len(doc["issues"]) == 2                    # 条数不许变
    assert doc["issues"][0]["ruleName"] == "SolderMaskBridgeWidth"
    assert doc["issues"][0]["globalIndex"] == "0"
    assert doc["rules_count"] == 2


def test_position_accepts_both_object_and_array():
    """官方返回 {x, y}，DEMO 数据是 [x, y] —— 两种都得能吃，
    否则换个数据源就静默丢坐标。"""
    doc, _ = dfm.build(OFFICIAL, [], BASE)
    assert doc["issues"][0]["position"] == [18.42, 26.71]
    assert doc["issues"][1]["position"] == [12.0, 30.5]


def test_failed_items_marked_incomplete_not_pass():
    bad = json.loads(json.dumps(OFFICIAL))
    bad["check"]["failedItems"] = 3
    doc, missing = dfm.build(bad, [], BASE)
    assert doc["failed_items"] == 3
    assert any("结果不完整" in m["reason"] for m in missing)


def test_available_but_no_result_is_missing_not_zero():
    """引擎说可用却没给结果 —— 这是「没拿到」，不能当成 0 条。"""
    payload = dict(OFFICIAL)
    payload["check"] = None
    doc, missing = dfm.build(payload, [], BASE)
    assert doc["issues"] == []
    assert any(m["path"] == "dfm.issues" for m in missing)


# ==========================================================================
# 3. 预检：只报量到什么，且不混进官方 issues
# ==========================================================================

def test_trace_below_baseline_is_reported():
    nets = [_net("SIG", width=0.08), _net("PWR", width=0.5)]
    items, label, notes = dfm.run_precheck(nets, BASE)
    codes = {i["code"] for i in items}
    assert codes == {"trace_below_baseline"}
    hit = items[0]
    assert hit["subject"] == "SIG"
    assert hit["measured_mm"] == 0.08
    assert hit["required_mm"] == 0.1
    assert hit["_source"] == "fabloop_precheck"
    assert label == "标准工艺"


def test_ring_below_baseline_is_reported():
    """0.127 mm 环宽是三相真值板上真实量到的值（10 mil 孔 / 20 mil 盘），
    比标准档 0.13 差 0.003 —— 这种「差一点点」正是预检存在的理由。"""
    nets = [_net("N12", rings=[0.127], vias=1)]
    items, _, _ = dfm.run_precheck(nets, BASE)
    assert len(items) == 1
    assert items[0]["code"] == "ring_below_baseline"
    assert items[0]["measured_mm"] == 0.127
    assert items[0]["severity"] == "notice"      # 0.127 > 0.13*0.6，不到严重


def test_ring_far_below_is_serious():
    nets = [_net("X", rings=[0.05], vias=1)]
    items, _, _ = dfm.run_precheck(nets, BASE)
    assert items[0]["severity"] == "serious"


def test_precheck_never_lands_in_official_issues():
    """这是本模块最要紧的一条不变量：官方与自有永远不混。"""
    doc, _ = dfm.build(OFFICIAL, [_net("SIG", width=0.05)], BASE)
    assert len(doc["issues"]) == 2           # 官方仍是 2 条
    assert len(doc["precheck"]) == 1         # 预检 1 条，另存
    assert all(i["_source"] == "fabloop_precheck" for i in doc["precheck"])


def test_no_baseline_says_not_run_not_ok():
    """没有基准档时给空列表会被读成「没问题」。必须明说没跑。"""
    items, label, notes = dfm.run_precheck([_net("SIG", width=0.05)], None)
    assert items == []
    assert label == ""
    assert any("未执行" in n and "不是" in n for n in notes)


def test_clean_board_produces_no_precheck_items_but_says_checked():
    items, _, notes = dfm.run_precheck([_net("PWR", width=0.5, rings=[0.3], vias=1)], BASE)
    assert items == []
    assert any("未触及" in n for n in notes)


def test_nets_without_width_are_not_counted_as_violations():
    """纯焊盘 / 覆铜网络没有线宽，不该被算成 0 mm 的细线。"""
    nets = [_net("GND", width=None, lines=0), _net("SIG2", None, lines=3)]
    items, _, notes = dfm.run_precheck(nets, BASE)
    assert items == []
    assert any("读不到线宽" in n for n in notes)


# ==========================================================================
# 4. 拒绝放行：这是 E5 的产品价值所在
# ==========================================================================

def _write_case(tmp_path: Path, payload: dict) -> Path:
    d = tmp_path / "case_x"
    d.mkdir()
    (d / "dfm_issues.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return d


def test_pipeline_refuses_when_official_dfm_unavailable(tmp_path):
    d = _write_case(tmp_path, {
        "case": "x", "available": False, "reason": "NOT_PRIVATE",
        "reason_zh": "当前是标准（在线）构建，官方 DFM 引擎仅在私有化构建提供",
        "issues": [], "precheck": {"items": [{"code": "ring_below_baseline"}]},
    })
    with pytest.raises(pl.DfmUnavailable) as ei:
        pl.load_case(d)
    msg = str(ei.value)
    assert "NOT_PRIVATE" in msg
    assert "不等于「没有风险」" in msg
    assert "1 条结果" in msg          # 预检条数要报出来，别让人以为啥也没有


def test_pipeline_missing_file_is_a_different_error(tmp_path):
    """缺文件（去补）与引擎不可用（换环境）补法不同，异常类型必须不同。"""
    d = tmp_path / "empty_case"
    d.mkdir()
    with pytest.raises(FileNotFoundError):
        pl.load_case(d)


def test_pipeline_accepts_case_without_available_field(tmp_path):
    """老格式（DEMO 数据、手写用例）没有 available 字段，视为「有官方数据」。"""
    d = _write_case(tmp_path, {"case": "x", "issues": [], "board": {}})
    name, board, viols, tiers = pl.load_case(d)
    assert name == "x"
    assert viols == []


# ==========================================================================
# 5. 渲染：不把「没判定」说成「0 条」
# ==========================================================================

def test_report_summary_does_not_claim_zero_risk():
    from tools import report as rp

    doc = json.loads((ROOT / "cases" / "demo_3ph_board" / "extract.json")
                     .read_text(encoding="utf-8"))
    computed = rp.compute(doc, {})
    md = rp.to_markdown(computed)
    assert "未判定" in md
    assert "官方 DFM 未执行" in md
    # 「风险条目 | 0 条」这种写法会让人以为查过了
    assert "| 风险条目 | 0 条" not in md


def test_report_renders_precheck_hit_and_html_is_clean():
    from tools import report as rp

    doc = json.loads((ROOT / "cases" / "demo_3ph_board" / "extract.json")
                     .read_text(encoding="utf-8"))
    computed = rp.compute(doc, {})
    md = rp.to_markdown(computed)
    html = rp.to_html(computed, md)

    assert "0.127 mm" in md and "0.130 mm" in md      # 实测 vs 下限都要露出来
    assert "FabLoop 本地预检" in md
    assert "**" not in html                           # 粗体不许漏进 HTML
    assert "官方 DFM 未执行" in html


def test_dfm_file_export_keeps_invariants():
    """导出的 dfm_issues.json 自己就要能说清：issues 是官方的、precheck 是我的。"""
    path = ROOT / "cases" / "demo_3ph_board" / "dfm_issues.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["available"] is False
    assert raw["issues"] == []                       # 官方没跑，就没有条目
    assert raw["precheck"]["items"]                  # 但预检有货
    assert "不得" in raw["_invariant"]
    assert raw["board"]["size_mm"] == [60.0, 50.0]   # 板参数来自 E4 实测
    # 层数必须是铜层数：2 层板在叠层里有 9 个条目（含丝印/阻焊），
    # 直接数条目会把它写成「9 层板」—— 同一类坑在 E1 已经踩过一次。
    assert raw["board"]["layers"] == 2
    assert raw["board"]["outer_copper_um"] == pytest.approx(35.0, abs=0.1)
