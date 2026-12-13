"""原地修复的算法侧测试。

修复会真的改板子，所以这里只测**不该出错的纯函数**：目标值怎么算、
怎么对齐存储网格、什么时候拒绝动手。真改板的验证在 out/repair/ 的实测记录里。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from tools import repair

ROOT = Path(__file__).resolve().parent.parent


# ==========================================================================
# 1. 存储网格：0.1 mil 向上对齐
# ==========================================================================

def test_quant_up_never_lands_below_request():
    """对齐后的值必须 ≥ 请求值，一条都不能漏。

    这是修复能不能成立的前提：对齐到下面去，等于「修完还是不合格」，
    而且报告上会显示「已修复」—— 比不修更糟。
    """
    for req in (0.130, 0.131, 0.514, 0.5588, 0.60, 0.0751, 0.1001, 1.016, 2.032):
        q = repair.quant_up(req)
        assert q >= req - 1e-12, f"{req} 对齐后 {q} 变小了"


def test_quant_up_leaves_grid_aligned_values_alone():
    """本身就在网格上的值不该被抬高一格。

    22 mil = 0.5588 mm 是 A 版改好之后的值，修复时如果被抬到 22.1 mil，
    那「单一变量」就破了 —— 改的就不止是盘径了。
    """
    assert repair.quant_up(0.5588) == pytest.approx(0.5588, abs=1e-9)
    assert repair.quant_up(0.508) == pytest.approx(0.508, abs=1e-9)
    assert repair.quant_up(0.254) == pytest.approx(0.254, abs=1e-9)


def test_round_to_nearest_would_fail_the_requirement():
    """反例钉住：四舍五入（平台自己的行为）会让 0.130 修不到位。

    0.130 mm = 5.1181 mil，四舍五入成 5.1 mil = 0.12954 mm，仍低于 0.130。
    所以修复必须**向上**取整到 5.2 mil = 0.13208 mm。
    """
    grid = repair.GRID_MM
    naive = round(round(0.130 / grid) * grid, 6)
    assert naive < 0.130, "如果这个断言失败，说明网格常量变了，请重新核对"
    assert repair.quant_up(0.130) > 0.130


def test_grid_constant_is_one_tenth_mil():
    """网格常量本身要钉住：它是实测出来的，不是拍的。"""
    assert repair.GRID_MM == pytest.approx(0.00254, abs=1e-12)


def test_quant_up_is_idempotent():
    """对齐两次和一次的结果必须相同。

    复核阶段会拿回读值再对齐一次做比对；如果 quant_up 不幂等，
    复核就会把「已经对好了」的值再抬一格，从而永远报不一致。
    """
    for req in (0.130, 0.514, 0.5588, 1.016, 0.0801):
        once = repair.quant_up(req)
        assert repair.quant_up(once) == pytest.approx(once, abs=1e-12)


def test_quant_up_only_moves_one_grid_step_at_most():
    """最多抬一格。抬多了等于擅自放大设计值，环宽会超出预期。"""
    for req in (0.130, 0.514, 0.5588, 1.016):
        q = repair.quant_up(req)
        assert q - req < repair.GRID_MM, f"{req} 被抬了 {q - req}，超过一格"


def test_grid_matches_recorded_measurements():
    """网格常量必须和实测记录一致 —— 防止「改了常量但没重测」。

    依据是 tests/data/repair_units_record.json（探针的原始返回）。如果哪天有人
    把这个常量从 0.1 mil 改成 0.05 mil「让修复更精确」，这里会先红：
    实测里六次回读全部落在 0.1 mil 网格上，改小只会让量化判断失效。
    """
    rec = json.loads((ROOT / "tests" / "data" / "repair_units_record.json")
                     .read_text(encoding="utf-8"))
    sizes = rec.get("sizes") or []
    assert len(sizes) >= 5, "实测样本太少，不足以支撑这个常量"

    for s in sizes:
        got = s["got_mil"]
        steps = got / 0.1
        assert abs(steps - round(steps)) < 1e-6, f"{got} mil 不在 0.1 mil 网格上"
        # 回读值换算回 mm 也要和记录里的 got_mm 对得上，否则是记录本身有问题
        assert got * 0.0254 == pytest.approx(s["got_mm"], abs=1e-6)

    # 双向都要：有被抬高的，也有被降低的 —— 这才叫四舍五入，不是单向截断
    deltas = [s["delta_mm"] for s in sizes]
    assert any(d > 0 for d in deltas) and any(d < 0 for d in deltas), \
        "实测里应当同时存在向上和向下的量化偏差，否则「四舍五入」这个判断不成立"


# ==========================================================================
# 2. 预检条目 -> 修复动作
# ==========================================================================

def _case(name: str) -> tuple[dict, dict]:
    d = ROOT / "cases" / name
    return (json.loads((d / "extract.json").read_text(encoding="utf-8")),
            json.loads((d / "dfm_issues.json").read_text(encoding="utf-8")))


def test_via_repair_never_shrinks_hole():
    """过孔修复只许把孔改大，永不许缩小。

    这条的前身是「孔环不足只加外径，孔径原样不动」。结论后来被实测推翻了一半：
    实测 Via 有专用 `setState_HoleDiameter`，孔改得动、可回读、可落盘
    （Pad 那个数组式 `setState_Hole` 才是真无效）。
    于是规则变成：**元件焊盘孔不动**（引脚是机械约束），
    **过孔孔只能在低于板厂最小钻孔时往上改**。

    但方向约束不能松：缩孔会让板厂钻头插不进去/钻不出来，
    而且到货才发现。所以这里只验一件事 —— to ≥ from。
    """
    ex, dfm = _case("demo_3ph_board")
    actions, _ = repair.build_actions(ex, dfm)
    vias = [a for a in actions if a["kind"] == "via_resize"]
    assert len(vias) == 1
    a = vias[0]
    assert a["to_hole_mm"] >= a["from_hole_mm"] - 1e-9
    assert a["to_dia_mm"] >= a["to_hole_mm"]
    # 环宽下限仍来自预检；外径至少要够 (孔 + 2×下限)
    assert a["to_dia_mm"] >= a["to_hole_mm"] + 2 * a["required_ring_mm"] - 1e-6


def test_via_repair_quantized_ring_actually_meets_floor():
    """算目标 → 对齐网格 → 再算外径，这条链每一步都要真的达标。

    反例（本文件上一版踩过）：孔 0.300 + 2×0.130 = 0.560，取整成 0.56134，
    而孔取整后是 0.30226，环 = (0.56134 − 0.30226)/2 = 0.12954 < 0.130。
    差 0.0004 mm，肉眼看不出来，报告也不报 —— 只有把取整往前传才能避免。
    """
    ex, dfm = _case("demo_3ph_board")
    actions, _ = repair.build_actions(ex, dfm)
    a = [x for x in actions if x["kind"] == "via_resize"][0]

    hole_written = repair.quant_up(a["to_hole_mm"])
    dia_written = repair.quant_up(a["to_dia_mm"])
    ring_after = (dia_written - hole_written) / 2
    assert ring_after >= a["required_ring_mm"] - 1e-9, \
        f"修完环宽 {ring_after} 仍不足 {a['required_ring_mm']}"


def test_unknown_code_is_reported_not_dropped():
    """认得的 code 才修；认不得的要列出来，不能静默跳过。

    静默跳过会让报告显示「全部已修复」，而实际上有一条根本没动。
    """
    ex = {"nets": [{"name": "N1", "min_width_mm": 0.2}]}
    dfm = {"precheck": {"items": [
        {"code": "something_new", "subject": "N1", "measured_mm": 0.2, "required_mm": 0.3},
    ]}}
    actions, skipped = repair.build_actions(ex, dfm)
    assert actions == []
    assert len(skipped) == 1 and "something_new" in skipped[0]


def test_missing_hole_diameter_blocks_ring_repair():
    """读不到孔径就拒绝修，不猜。"""
    ex = {"nets": [{"name": "N12", "via_drill_mm": None, "min_ring_mm": 0.127}]}
    dfm = {"precheck": {"items": [
        {"code": "ring_below_baseline", "subject": "N12", "measured_mm": 0.127, "required_mm": 0.13},
    ]}}
    actions, skipped = repair.build_actions(ex, dfm)
    assert actions == []
    assert any("读不到" in s for s in skipped)


def test_trace_repair_target_is_the_floor():
    """线宽修到下限即可，不多加 —— 加宽会挤占布线空间，多一 mil 都是副作用。"""
    ex, dfm = _case("demo_3ph_board")
    actions, _ = repair.build_actions(ex, dfm)
    for a in actions:
        if a["kind"] == "trace_width":
            assert a["to_mm"] == pytest.approx(a["required_mm"], abs=1e-9)


def test_payload_drops_report_only_fields():
    """交给探针的载荷不能夹带 `_why` —— 探针按白名单取字段，多传不报错但会误导维护者。"""
    ex, dfm = _case("demo_3ph_board")
    actions, _ = repair.build_actions(ex, dfm)
    payload = repair.payload_actions(actions)
    allowed = {"key", "kind", "net", "from_mm", "to_mm", "required_mm",
               "from_hole_mm", "to_hole_mm", "to_dia_mm",
               "required_ring_mm", "required_hole_mm"}
    for p in payload:
        assert "_why" not in p
        assert set(p) <= allowed


# ==========================================================================
# 3. 没有预检数据时不许动手
# ==========================================================================

def test_plan_requires_dfm_file(tmp_path, capsys):
    """缺 dfm_issues.json 时明确拒绝。

    没有预检就等于不知道哪条超差。这时候「修」只能靠猜，
    猜出来的改动会写进板子，而板子是要花钱做出来的。
    """
    case = tmp_path / "c"
    case.mkdir()
    (case / "extract.json").write_text('{"nets": []}', encoding="utf-8")

    class NS:
        pass
    ns = NS()
    ns.case = str(case)
    assert repair.cmd_plan(ns) == 2


# ==========================================================================
# 4. AC-04 拓扑不变：只该动几何，不该动「谁连谁」
# ==========================================================================

def _doc(nets):
    return {"nets": [dict(zip(("name", "pins", "vias"), n)) for n in nets]}


def test_topology_ignores_geometry_that_repair_actually_changes():
    """改线宽、改孔径是修复的**正当动作**，不能算拓扑变化。

    否则每修一次就被自己的校验拦住，这道门禁会立刻变成摆样子。
    """
    before = {"nets": [{"name": "N12", "pins": 4, "vias": 2,
                        "min_width_mm": 0.127, "via_drill_mm": 0.3}]}
    after = {"nets": [{"name": "N12", "pins": 4, "vias": 2,
                       "min_width_mm": 0.152, "via_drill_mm": 0.35}]}
    r = repair.compare_topology(before, after)
    assert r["identical"] is True
    assert r["changed"] == []


def test_topology_detects_pin_count_change():
    """引脚数变了，就是连接关系变了 —— 这正是 AC-04 要拦的。"""
    r = repair.compare_topology(_doc([("GND", 12, 0)]), _doc([("GND", 13, 0)]))
    assert r["identical"] is False
    assert r["changed"] == [{"net": "GND", "before": [12, 0], "after": [13, 0]}]


def test_topology_detects_added_and_removed_nets():
    """网络被删掉或凭空多出来，比引脚数变化更严重。"""
    r = repair.compare_topology(_doc([("A", 1, 0), ("B", 2, 0)]), _doc([("A", 1, 0)]))
    assert r["identical"] is False
    assert r["removed"] == ["B"]
    assert r["added"] == []

    r2 = repair.compare_topology(_doc([("A", 1, 0)]), _doc([("A", 1, 0), ("C", 3, 0)]))
    assert r2["identical"] is False
    assert r2["added"] == ["C"]


def test_topology_detects_via_count_change():
    """增删过孔会改变连接路径，也算拓扑变化。"""
    r = repair.compare_topology(_doc([("N1", 2, 5)]), _doc([("N1", 2, 6)]))
    assert r["identical"] is False
    assert r["changed"][0]["net"] == "N1"


def test_topology_fingerprint_is_order_insensitive():
    """同一块板两次抽取，网络顺序可能不同；指纹不能因此变化。"""
    d1 = _doc([("A", 1, 0), ("B", 2, 1)])
    d2 = _doc([("B", 2, 1), ("A", 1, 0)])
    assert repair.topology_fingerprint(repair.nets_topology(d1)) == \
        repair.topology_fingerprint(repair.nets_topology(d2))


def test_topology_empty_nets_is_not_a_pass():
    """两侧都空时指纹相同，但那是「没测到」，不是「没变化」。

    上层靠 nets_before/nets_after 判「校验不成立」，所以这两个计数必须真实。
    """
    r = repair.compare_topology({"nets": []}, {"nets": []})
    assert r["identical"] is True          # 指纹确实相同
    assert r["nets_before"] == 0 and r["nets_after"] == 0   # 但没有任何网络参与比对


def test_topology_record_is_json_serializable():
    """失败现场要落盘，明细必须能直接 json.dumps（tuple 不允许漏出去）。"""
    r = repair.compare_topology(_doc([("A", 1, 0)]), _doc([("A", 2, 0)]))
    blob = json.dumps(r, ensure_ascii=False)
    assert "AC-04" in blob and "before_fingerprint" in blob


def test_topology_survives_malformed_net_entries():
    """缺 name 或非 dict 的条目跳过，不能让整条校验崩掉。"""
    before = {"nets": [None, "junk", {"pins": 3}, {"name": "OK", "pins": 1, "vias": 0}]}
    after = {"nets": [{"name": "OK", "pins": 1, "vias": 0}]}
    r = repair.compare_topology(before, after)
    assert r["identical"] is True and r["nets_before"] == 1


# ==========================================================================
# 8. --project：写在帮助里、文档里、docstring 里的参数，必须真的能用
#
# 这里守的是一个已经发生过的事故：`--project` 在 argparse、docstring、用法示例
# 里都存在，唯独 `cmd_apply` 从来没读过它。用户按文档传了 --project，仍然掉进
# 「需要 --session」的分支 —— 文档承诺了一个不存在的功能，而且报错信息还在
# 反过来建议他用 --project。参数存在却无效，比参数不存在更伤人。
# ==========================================================================

def _apply_ns(**over):
    """造一个 cmd_apply 能吃的 namespace，默认指向有可修条目的案例。"""
    ns = argparse.Namespace(
        case=str(ROOT / "cases" / "demo_repair"),
        dry_run=False,
        plan_only=False,
        session=None,
        project=None,
        recheck_out=None,
        no_recheck=False,
        drc_before=None,
        no_drc=False,
        rules=None,
    )
    for k, v in over.items():
        setattr(ns, k, v)
    return ns


def test_ensure_session_prefers_explicit_session(monkeypatch):
    """给了 --session 就不许再开会话 —— 否则会多出一个谁也没关的无头进程。"""
    def boom(*_a, **_k):
        raise AssertionError("已有 --session 时不该再去 open_session")

    monkeypatch.setattr("tools.extract.open_session", boom)
    assert repair._ensure_session(_apply_ns(session="abc-123")) == "abc-123"


def test_ensure_session_opens_from_project(monkeypatch):
    """只给 --project 时，应当真的去开一个会话，并把 uuid 传下去。"""
    seen = {}

    def fake_open(binary, project):
        seen["args"] = (binary, project)
        return "opened-uuid"

    monkeypatch.setattr(repair, "lceda_bin", lambda: "C:/fake/lceda-pro.exe")
    monkeypatch.setattr("tools.extract.open_session", fake_open)

    got = repair._ensure_session(_apply_ns(project="C:/boards/x.eprj3"))
    assert got == "opened-uuid"
    assert seen["args"] == ("C:/fake/lceda-pro.exe", "C:/boards/x.eprj3")


def test_ensure_session_without_both_is_none():
    """两个都没给就返回 None，让调用方去报错，不要在这里静默编一个。"""
    assert repair._ensure_session(_apply_ns()) is None


def test_apply_refuses_without_session_and_says_project(capsys):
    """既没会话也没工程时必须拒跑，且报错信息要指出两条路都行。"""
    assert repair.cmd_apply(_apply_ns()) == 2
    err = capsys.readouterr().err
    assert "--session" in err and "--project" in err


def test_apply_with_project_reaches_the_repair_call(monkeypatch):
    """这是回归本体：传 --project 必须真的走到 invoke_repair，而不是返回 2。"""
    monkeypatch.setattr(repair, "lceda_bin", lambda: "C:/fake/lceda-pro.exe")
    monkeypatch.setattr("tools.extract.open_session", lambda _b, _p: "uuid-from-project")

    seen = {}

    def fake_invoke(session, _payload):
        seen["session"] = session
        return {"ok": True, "changed": 0}

    monkeypatch.setattr(repair, "invoke_repair", fake_invoke)

    rc = repair.cmd_apply(_apply_ns(project="C:/boards/x.eprj3", dry_run=True))
    assert rc == 0
    assert seen.get("session") == "uuid-from-project", \
        "--project 没有被解析成会话，又退回「需要 --session」了"
