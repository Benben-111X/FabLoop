"""
power_spec 内核校验 / validation against published reference points

原则：每一个公式都必须对着**外部已知答案**校一遍，不能自己跟自己对。
参考点全部来自业界通用对照表与 IPC-2221 原式，注释里写出出处与量级。
"""

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model import power_spec as ps  # noqa: E402


# --------------------------------------------------------------------------
# 铜厚换算
# --------------------------------------------------------------------------

def test_oz_to_um_nominal():
    assert ps.oz_to_um(1.0) == pytest.approx(34.798)
    assert ps.oz_to_um(2.0) == pytest.approx(69.596)


def test_nearest_oz_snaps_to_nominal():
    assert ps.nearest_oz(35.0) == 1.0
    assert ps.nearest_oz(68.0) == 2.0
    assert ps.nearest_oz(18.0) == 0.5


# --------------------------------------------------------------------------
# 载流：对着业界对照表校验
# --------------------------------------------------------------------------

def test_1oz_1a_10c_external_matches_industry_table():
    """1 oz 外层、温升 10 degC、1 A -> 业界通用表 0.3 mm（12 mil）"""
    w = ps.required_width_mm(1.0, ps.oz_to_um(1.0), 10.0, "external")
    assert 0.25 <= w <= 0.35, f"实得 {w:.3f} mm，偏离业界 0.3 mm 过多"


def test_1oz_2a_10c_external_matches_industry_table():
    """1 oz 外层、2 A、10 degC -> 业界表约 0.78 mm"""
    w = ps.required_width_mm(2.0, ps.oz_to_um(1.0), 10.0, "external")
    assert 0.70 <= w <= 0.90, f"实得 {w:.3f} mm"


def test_internal_area_is_2_6x_external():
    """
    内层散热差。按 IPC-2221 原式，k 由 0.048 降到 0.024，
    指数 1/0.725，故截面积需求倍数为 2^(1/0.725) ≈ 2.60 倍
    （业界常说的"内层要 2 倍"是粗略口语，实际公式给 2.6）。
    """
    we = ps.required_width_mm(2.0, 34.798, 10, "external")
    wi = ps.required_width_mm(2.0, 34.798, 10, "internal")
    assert wi / we == pytest.approx(2.0 ** (1 / 0.725), rel=0.01)


def test_ampacity_is_monotonic_in_width_and_dt():
    a1 = ps.trace_ampacity(0.5, 34.798, 10)
    a2 = ps.trace_ampacity(1.0, 34.798, 10)
    assert a2 > a1
    b1 = ps.trace_ampacity(1.0, 34.798, 10)
    b2 = ps.trace_ampacity(1.0, 34.798, 30)
    assert b2 > b1


def test_roundtrip_current_width_current():
    """反算-正算闭合：误差应远小于 1%"""
    for i in (0.5, 1.0, 3.0, 8.0):
        w = ps.required_width_mm(i, 34.798, 10, "external")
        back = ps.trace_ampacity(w, 34.798, 10, "external")
        assert back == pytest.approx(i, rel=0.01)


# --------------------------------------------------------------------------
# 过孔
# --------------------------------------------------------------------------

def test_via_ampacity_03mm_is_about_1a():
    """0.3 mm 钻孔 / 25 um 镀铜 / 10 degC -> 业界经验值约 1 A/孔"""
    a = ps.via_ampacity(0.3, 25.0, 10.0)
    assert 0.75 <= a <= 1.10, f"实得 {a:.3f} A"


def test_via_thermal_resistance_03mm_in_range():
    """0.3 mm 钻孔 / 25 um / 板厚 1.6 mm -> 业界 100~200 K/W"""
    r = ps.via_thermal_resistance(0.3, 25.0, 1.6)
    assert 100 <= r <= 220, f"实得 {r:.1f} K/W"


def test_via_thermal_parallel_halves():
    r = ps.via_thermal_resistance(0.3, 25.0, 1.6)
    assert ps.parallel_thermal_resistance(r, 10) == pytest.approx(r / 10)


def test_vias_needed_rounds_up():
    assert ps.vias_needed_for_current(0.8, 0.3) == 1
    assert ps.vias_needed_for_current(2.0, 0.3) >= 2


# --------------------------------------------------------------------------
# 电气间隙 <-> 电压
# --------------------------------------------------------------------------

def test_spacing_known_bands():
    assert ps.min_spacing_mm(12.0) == pytest.approx(0.05)
    assert ps.min_spacing_mm(40.0) == pytest.approx(0.10)
    assert ps.min_spacing_mm(120.0) == pytest.approx(0.20)
    assert ps.min_spacing_mm(400.0) == pytest.approx(0.25)


def test_spacing_extrapolates_above_500v():
    assert ps.min_spacing_mm(600.0) > ps.min_spacing_mm(500.0)


def test_voltage_upper_bound_inverts_spacing():
    """
    间距反推电压上限。注意：0.05 mm 同时满足 0-15V 与 16-30V 两档，
    因此 0.05 mm 的上限是 30 V 而不是 15 V —— 反推取"最宽松"的合法档位。
    """
    assert ps.voltage_upper_bound(0.05) == pytest.approx(30.0)
    assert ps.voltage_upper_bound(0.10) == pytest.approx(100.0)
    assert ps.voltage_upper_bound(0.15) == pytest.approx(100.0)
    assert ps.voltage_upper_bound(0.20) == pytest.approx(300.0)
    assert ps.voltage_upper_bound(0.25) == pytest.approx(500.0)


def test_voltage_bound_extrapolates_above_500v():
    """超过 500 V 段按 0.0025 mm/V 外推"""
    v = ps.voltage_upper_bound(0.30)
    assert v > 500.0
    assert v == pytest.approx(500.0 + (0.30 - 0.25) / 0.0025)


def test_voltage_bound_is_conservative_below_table_floor():
    """间距小于表内最小要求时，上限应降到 0 而非报错"""
    assert ps.voltage_upper_bound(0.02) == 0.0


# --------------------------------------------------------------------------
# 网名电压推定
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name,expect", [
    ("+24V", 24.0),
    ("12V", 12.0),
    ("5V0", 5.0),
    ("3V3", 3.3),
    ("V1P8", 1.8),
    ("VCC_3.3V", 3.3),
    ("48V_IN", 48.0),
])
def test_parse_explicit_voltage_names(name, expect):
    h = ps.parse_net_voltage(name)
    assert h.voltage == pytest.approx(expect)
    assert h.confidence == "I-强"


@pytest.mark.parametrize("name", ["VBUS", "VIN", "VM", "HV", "VCC", "PWR"])
def test_weak_power_names_yield_no_value(name):
    """弱命名绝不能猜出数字 —— 猜了就是在报告里撒谎"""
    h = ps.parse_net_voltage(name)
    assert h.voltage is None
    assert h.confidence == "I-弱"
    assert h.evidence


def test_unknown_name_is_unknown():
    h = ps.parse_net_voltage("N$42")
    assert h.voltage is None
    assert h.confidence == "U"


def test_parse_does_not_false_positive_on_designators():
    """'L1V2' 这类位号不应被当成 1.2V"""
    h = ps.parse_net_voltage("N$L1V2X")
    assert h.confidence == "U"


# --------------------------------------------------------------------------
# 叠层汇总
# --------------------------------------------------------------------------

def test_stackup_summary_4_layer():
    layers = [
        {"layerName": "Top", "kind": "copper", "thickness": 0.035, "zIndex": 1},
        {"layerName": "PP1", "kind": "dielectric", "thickness": 0.20, "material": "FR-4", "zIndex": 2},
        {"layerName": "Inner1", "kind": "copper", "thickness": 0.0175, "zIndex": 3},
        {"layerName": "Core", "kind": "dielectric", "thickness": 1.065, "material": "FR-4", "zIndex": 4},
        {"layerName": "Inner2", "kind": "copper", "thickness": 0.0175, "zIndex": 5},
        {"layerName": "PP2", "kind": "dielectric", "thickness": 0.20, "material": "FR-4", "zIndex": 6},
        {"layerName": "Bottom", "kind": "copper", "thickness": 0.035, "zIndex": 7},
    ]
    s = ps.summarize_stackup(layers)
    assert s.copper_layer_count == 4
    assert s.outer_copper_um[0] == pytest.approx(35.0)
    assert len(s.inner_copper_um) == 2
    assert s.min_copper_um == pytest.approx(17.5)
    assert s.nominal_oz == 0.5
    assert s.asymmetric is False
    assert s.total_thickness_mm == pytest.approx(1.57, abs=0.02)
    # 最薄铜 < 1oz 必须出提示
    assert any("低于 1 oz" in n for n in s.notes)


def test_stackup_flags_asymmetric_outer_copper():
    layers = [
        {"layerName": "Top", "kind": "copper", "thickness": 0.070, "zIndex": 1},
        {"layerName": "Core", "kind": "dielectric", "thickness": 1.4, "zIndex": 2},
        {"layerName": "Bottom", "kind": "copper", "thickness": 0.035, "zIndex": 3},
    ]
    s = ps.summarize_stackup(layers)
    assert s.asymmetric is True
    assert any("翘曲" in n for n in s.notes)


# --------------------------------------------------------------------------
# 木桶效应与余量
# --------------------------------------------------------------------------

def test_dominant_limit_picks_the_tightest():
    limits = [
        ps.CurrentLimit("trace", 3.0, "2mm 走线"),
        ps.CurrentLimit("via", 0.9, "单个 0.3mm 过孔"),
        ps.CurrentLimit("connector", 2.0, "XH2.54"),
    ]
    assert ps.dominant_limit(limits).kind == "via"


def test_dominant_limit_empty():
    assert ps.dominant_limit([
        ps.CurrentLimit("trace", 0, "zero"),
        ps.CurrentLimit("via", 0, "zero"),
    ]) is None


@pytest.mark.parametrize("cap,req,verdict", [
    (1.0, 2.0, "FAIL"),
    (1.1, 1.0, "WARN"),
    (2.0, 1.0, "PASS"),
    (5.0, 1.0, "PASS+"),
])
def test_current_margin_verdicts(cap, req, verdict):
    assert ps.current_margin(req, cap)["verdict"] == verdict


# --------------------------------------------------------------------------
# 峰值电流：Onderdonk 绝热式
# --------------------------------------------------------------------------

def test_pulse_current_decreases_with_duration():
    """脉冲越长，可承载峰值越低（绝热假设下 I ∝ 1/sqrt(t)）"""
    i1 = ps.pulse_current(1.0, 34.798, 0.001)
    i2 = ps.pulse_current(1.0, 34.798, 0.010)
    assert i1 > i2
    assert i1 / i2 == pytest.approx(math.sqrt(10), rel=0.01)


def test_pulse_current_always_exceeds_continuous():
    """峰值承载必须显著大于稳态载流，否则模型搞反了"""
    cont = ps.trace_ampacity(1.0, 34.798, 10)
    peak10ms = ps.pulse_current(1.0, 34.798, 0.010)
    assert peak10ms > cont * 3


def test_pulse_current_scales_with_width():
    assert ps.pulse_current(2.0, 34.798, 0.01) == pytest.approx(
        ps.pulse_current(1.0, 34.798, 0.01) * 2, rel=0.01)


def test_pulse_current_reference_point():
    """
    1 oz 铜、0.3 mm 宽、10 ms 脉冲、25 -> 150 degC：
    Onderdonk 与绝热能量法都应落在 10~20 A 量级。
    （同一截面积稳态只有约 1 A —— 脉冲与稳态差一个数量级，这是物理事实。）
    """
    i = ps.pulse_current(0.3, 34.798, 0.010)
    assert 10.0 <= i <= 20.0, f"Onderdonk 实得 {i:.2f} A"


def test_two_independent_pulse_methods_agree():
    """
    互校断言：Onderdonk 经验式 与 绝热能量法 是两条完全独立的路，
    在 10 ms 量级若给出相近结果，说明"峰值电流"这个数不是拍出来的。

    这是本模块最重要的一个测试 —— 因为它同时校验了两套推导。
    """
    for width in (0.3, 1.0, 3.0):
        for dur in (0.001, 0.010):
            a = ps.pulse_current(width, 34.798, dur)
            b = ps.adiabatic_pulse_current_trace(width, 34.798, dur)
            rel = abs(a - b) / b
            assert rel < 0.30, f"w={width}mm t={dur}s 两种方法偏差 {rel*100:.0f}% 过大"


def test_adiabatic_upper_bound_is_above_onderdonk_at_short_pulse():
    """极短脉冲下绝热法（无散热）应不低于经验式"""
    assert ps.adiabatic_pulse_current_trace(1.0, 34.798, 0.0001) >= \
        ps.pulse_current(1.0, 34.798, 0.0001) * 0.9


def test_pulse_current_rejects_bad_temp():
    with pytest.raises(ValueError):
        ps.onderdonk_pulse_current(16.0, 0.01, 150.0, 150.0)
