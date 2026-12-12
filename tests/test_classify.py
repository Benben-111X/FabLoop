"""E3 器件分类与三相聚类的单测。

这些测试不需要编辑器 —— 这正是把它们从 extract.js 里拆出来的理由。
夹具 `tests/data/board_3ph_truth.json` 是一块**真板**抽出来的，
器件、位号、焊盘网络都是平台给的，不是我编的。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from model import classify as cl

DATA = Path(__file__).parent / "data"
TRUTH_BOARD = DATA / "board_3ph_truth.json"


# ---------------------------------------------------------------- 阻值解析

@pytest.mark.parametrize("text,expect", [
    ("0.005R(0.5mR)鏮铜丝", 0.005),   # 位置最前的 0.005R 说了算，不能被 0.5mR 抢走
    ("5mΩ", 0.005),
    ("5mR", 0.005),
    ("R005", 0.005),
    ("0R005", 0.005),
    ("0.5Ω", 0.5),
    ("10kΩ", 10000.0),
    ("4.7k", 4700.0),
    ("10k", 10000.0),
])
def test_parse_ohms(text, expect):
    assert cl.parse_ohms(text) == pytest.approx(expect)


def test_parse_ohms_does_not_eat_inductance():
    """`4.7uH 3A` 是电感，4.7 不是欧姆。误判会让电容电感变成采样电阻。"""
    assert cl.parse_ohms("4.7uH 3A") is None
    assert cl.parse_ohms("100nH") is None
    assert cl.parse_ohms("10uF/16V") is None


def test_parse_ohms_refuses_garbage():
    assert cl.parse_ohms(None) is None
    assert cl.parse_ohms("") is None
    assert cl.parse_ohms("16P8/0603*8 排阻") is None


@pytest.mark.parametrize("text,expect", [
    ("50A", 50.0),
    ("4.7uH 3A", 3.0),
    ("数量:1个N沟道;连续漏极电流(Id):50A;", 50.0),
])
def test_parse_amps(text, expect):
    assert cl.parse_amps(text) == pytest.approx(expect)


def test_parse_amps_ignores_voltage_and_capacitance():
    assert cl.parse_amps("耐压:40V") is None
    assert cl.parse_amps("2.89nF") is None


def test_fmt_ohms_is_human_readable():
    """报告里写 5 mΩ 而不是 0.005 Ω —— 工程师的书写习惯，也让数量级一眼可辨。"""
    assert cl.fmt_ohms(0.005) == "5 mΩ"
    assert cl.fmt_ohms(10000) == "10 kΩ"
    assert cl.fmt_ohms(None) == "?"


# ---------------------------------------------------------------- 分类

def comp(des, fp="", name="", props=None, nets=()):
    return cl.Component(designator=des, footprint=fp, name=name,
                        props=props or {},
                        pads=[cl.Pad(str(i + 1), n) for i, n in enumerate(nets)])


def test_mosfet_classified_by_library_props_not_name():
    """真实板上 getState_Name() 返回 "={Manufacturer Part}"，靠名字分类会全灭。"""
    c = comp("Q1", fp="TO-252-2_L6.6-W6.1",
             props={"type": "N沟道", "idRating": "50A", "vds": "40V"})
    j = cl.classify(c)
    assert j.kind == cl.KIND_MOSFET
    assert j.confidence == "high"
    assert any("N沟道" in e for e in j.evidence)


def test_designator_prefix_alone_is_not_enough():
    """位号前缀只算一票弱证据：平台往空板放器件时会给电感分配 U1。"""
    c = comp("L1", fp="RES-SMD_L15.2", props={"lcscPartName": "10k"})
    j = cl.classify(c)
    # 封装 RES + 阻值 10k 两票（3+2）压过位号 L 一票
    assert j.kind == cl.KIND_RESISTOR
    assert j.confidence == "high"


def test_conflict_is_reported_not_hidden():
    """证据打平时要说出来，不能悄悄按最高分取。

    造一个真冲突：封装说电感（IND），库属性却是 MOSFET 的 Id/Vds，且没有
    `Type` 文本可仲裁 —— 两边各 3 分，正是需要人来判的情形。
    """
    c = comp("U1", fp="IND-SMD_L7.3", props={"idRating": "50A", "vds": "40V"})
    j = cl.classify(c)
    assert j.kind == cl.KIND_MOSFET      # 稳序取先出现的最高分
    assert j.confidence == "low"
    assert j.conflicts and "证据冲突" in j.conflicts[0]


def test_connector_needs_more_than_two_pads():
    c = comp("P1", fp="CONN-SMD_2P", props={}, nets=["A", "B"])
    j = cl.classify(c)
    # 只有 2 个焊盘，扣分后仍应为连接器但置信度不冒进
    assert j.kind == cl.KIND_CONNECTOR


@pytest.mark.parametrize("des,fp,props,n_pads,expect", [
    ("C1", "C_0603", {"lcscPartName": "100nF"}, 2, cl.KIND_CAPACITOR),
    ("C2", "CAP-SMD_4P", {}, 4, cl.KIND_CAPACITOR),
    ("D1", "SOD-323", {"lcscPartName": "1N4148W"}, 2, cl.KIND_DIODE),
    ("LED1", "LED_0603", {}, 2, cl.KIND_DIODE),
    ("SW1", "SW-SMD_4P", {}, 4, cl.KIND_SWITCH),
    ("U1", "SOP-8_L4.9", {}, 8, cl.KIND_IC),
])
def test_passive_and_ic_kinds_are_recognized(des, fp, props, n_pads, expect):
    """这些不参与相识别，但必须认得出来 —— 否则「未分类」会淹没真正可疑的器件。"""
    c = cl.Component(designator=des, footprint=fp, name="", props=props,
                     pads=[cl.Pad(str(i + 1), "") for i in range(n_pads)])
    assert cl.classify(c).kind == expect


def test_small_transistor_is_not_mistaken_for_ic():
    """SOT-23-3 也是 SOP 家族的字面近亲，但 3 个脚必须是管子不是 IC。"""
    c = cl.Component("Q1", footprint="SOT-23-3_L2.9", name="",
                     props={"type": "N沟道", "idRating": "5A", "vds": "30V"},
                     pads=[cl.Pad(str(i + 1), "") for i in range(3)])
    assert cl.classify(c).kind == cl.KIND_MOSFET


# ---------------------------------------------------------------- 相名

@pytest.mark.parametrize("net,expect", [
    ("PH_U", "U"), ("PH_V", "V"), ("PHASE_B", "B"),
    ("OUT_U", "U"), ("SW_W", "W"), ("PH_3", "3"),
])
def test_phase_name_from_net_family(net, expect):
    name, src = cl.phase_name_of(net)
    assert name == expect
    assert net in src


@pytest.mark.parametrize("net", ["N12", "GND", "VBUS", "X1"])
def test_phase_name_falls_back_when_net_is_meaningless(net):
    name, src = cl.phase_name_of(net)
    assert name is None
    assert "不含相标识" in src


# ---------------------------------------------------------------- 真板聚类

def load_truth_board():
    raw = json.loads(TRUTH_BOARD.read_text(encoding="utf-8"))
    comps = [
        cl.Component(
            designator=c["designator"], footprint=c["footprint"] or "",
            name=c["name"] or "", props={k: v for k, v in (c["props"] or {}).items() if v},
            pads=[cl.Pad(str(p["n"]), p["net"]) for p in c["pads"]],
        )
        for c in raw["components"]
    ]
    nets = {n["name"]: {"min_width_mm": (n["min_width"] or 0) * 0.0254 or None,
                        "vias": n["vias"], "via_drill_mm": None}
            for n in raw["nets"]}
    return comps, nets


def test_truth_board_has_exactly_three_phases():
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    assert [p.name for p in res.phases] == ["U 相", "B 相", "CH1"]


def test_truth_board_phase_binding_is_correct():
    """相 → 开关节点 → 管子 → 采样电阻 的绑定必须逐项对上。"""
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    by_net = {p.switching_net: p for p in res.phases}
    assert set(by_net) == {"PH_U", "PHASE_B", "N12"}

    assert by_net["PH_U"].switch == "Q1/Q2"
    assert by_net["PH_U"].inductor == "L1"
    assert "R1" in by_net["PH_U"].shunt
    assert by_net["PHASE_B"].switch == "Q3/Q4"
    assert "R2" in by_net["PHASE_B"].shunt
    assert by_net["N12"].switch == "Q5/Q6"
    assert "R3" in by_net["N12"].shunt


def test_truth_board_widths_follow_switching_net_not_output_net():
    """线宽必须绑在开关节点上。三相同宽时这条测不出东西，所以真值板刻意做得不同宽。"""
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    w = {p.switching_net: p.min_width_mm for p in res.phases}
    assert w["PH_U"] == pytest.approx(2.032, abs=1e-3)
    assert w["PHASE_B"] == pytest.approx(1.524, abs=1e-3)
    assert w["N12"] == pytest.approx(1.016, abs=1e-3)


def test_truth_board_device_ratings_come_from_library_props():
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    for p in res.phases:
        assert p.mosfet_limit_a == pytest.approx(50.0)   # Id=50A，从库属性读
        assert p.inductor_sat_a == pytest.approx(3.0)    # 4.7uH 3A


def test_ferrite_bead_on_bus_is_not_a_phase():
    """L4 串在 VBUS 上，一端是母线。母线上挂着 4 个管子，误判会把整板算成一相。"""
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    assert all(p.inductor != "L4" for p in res.phases)
    assert any("VBUS" in n for n in res.notes)


def test_ferrite_bead_rail_to_rail_is_not_a_phase():
    """L4 两端都是电源轨（VBUS / VBUS_IN）。在更早一步就被母线规则挡掉，比逐管判角色更省事。"""
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    assert all(p.inductor != "L4" for p in res.phases)
    l4_msg = [x for x in res.problems if "L4" in x]
    assert l4_msg and "母线" in l4_msg[0]


def test_reverse_polarity_mosfet_on_plain_net_is_not_a_phase():
    """网络名不像电源（NODE_A）时，母线规则失效，只能靠「跨母线又跨地」这条角色判据拦住。"""
    prot = comp("Q9", fp="TO-252",
                props={"type": "N沟道", "idRating": "30A", "vds": "30V"},
                nets=["GND", "VBUS", "NODE_A"])
    bead = comp("L9", fp="IND-SMD", props={"lcscPartName": "1uH"}, nets=["NODE_A", "NODE_B"])
    res = cl.build_phases([prot, bead], {})
    assert res.phases == []
    assert any("保护管" in x or "不构成半桥" in x for x in res.problems)


def test_resistor_array_without_value_is_not_shunt():
    """R4 是 16 脚排阻、阻值读不出。默认当成采样电阻会让每相多出一个假采样点。"""
    comps, nets = load_truth_board()
    res = cl.build_phases(comps, nets)
    assert all("R4" not in p.shunt for p in res.phases)
    assert any("R4" in n for n in res.notes)


def test_high_value_resistor_is_not_shunt():
    c_phase = comp("Q2", fp="TO-252", props={"type": "N沟道", "idRating": "50A", "vds": "40V"},
                   nets=["PH_U", "GATE_UL", "SHUNT_U"])
    c_hi = comp("Q1", fp="TO-252", props={"type": "N沟道", "idRating": "50A", "vds": "40V"},
                nets=["VBUS", "GATE_UH", "PH_U"])
    ind = comp("L1", fp="IND-SMD", props={"lcscPartName": "4.7uH 3A"}, nets=["PH_U", "MOT_U"])
    r10k = comp("R1", fp="RES-SMD", props={"lcscPartName": "10kΩ"}, nets=["SHUNT_U", "GND"])

    res = cl.build_phases([c_hi, c_phase, ind, r10k], {})
    assert len(res.phases) == 1
    assert res.phases[0].shunt == ""


def test_no_inductor_means_no_phase_and_says_so():
    """555 那种没有电感的板：不能崩，也不能编出空相，要明确说为什么。"""
    comps = [comp("Q1", fp="TO-252", props={"type": "N沟道"}, nets=["A", "B", "C"])]
    res = cl.build_phases(comps, {})
    assert res.phases == []
    assert res.judgements[0].kind == cl.KIND_MOSFET


def test_duplicate_phase_names_are_reported():
    """两个电感并联在同一相上时，会出现两个「U 相」—— 必须提示，不能静默。"""
    mos = lambda d, nets: comp(d, fp="TO-252",
                               props={"type": "N沟道", "idRating": "50A", "vds": "40V"}, nets=nets)
    comps = [
        mos("Q1", ["VBUS", "G1", "PH_U"]), mos("Q2", ["PH_U", "G2", "SH1"]),
        comp("L1", fp="IND-SMD", props={"lcscPartName": "4.7uH"}, nets=["PH_U", "MOT_A"]),
        comp("L2", fp="IND-SMD", props={"lcscPartName": "4.7uH"}, nets=["PH_U", "MOT_B"]),
    ]
    res = cl.build_phases(comps, {})
    assert len(res.phases) == 2
    assert any("都叫" in x for x in res.problems)


def test_single_low_side_chopper_with_shunt_is_a_phase():
    """单管斩波（只有低端管子 + 采样电阻）也应识别，不能被半桥条件误杀。"""
    comps = [
        comp("Q1", fp="TO-252", props={"type": "N沟道", "idRating": "20A", "vds": "30V"},
             nets=["GATE", "SW_NODE", "SHUNT"]),
        comp("L1", fp="IND-SMD", props={"lcscPartName": "10uH 5A"}, nets=["SW_NODE", "OUT"]),
        comp("R1", fp="RES-SMD", props={"lcscPartName": "0.01R"}, nets=["SHUNT", "GND"]),
    ]
    res = cl.build_phases(comps, {})
    assert len(res.phases) == 1
    assert res.phases[0].switch == "Q1"
    assert "R1" in res.phases[0].shunt


def test_missing_net_data_leaves_values_none_not_zero():
    """没有网络数据时线宽是 None。写 0 会让载流算出「需要 0mm 线宽」。"""
    comps, _ = load_truth_board()
    res = cl.build_phases(comps, {})
    assert all(p.min_width_mm is None for p in res.phases)
