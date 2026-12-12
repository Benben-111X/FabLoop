"""板厂规则集的解析与取值优先级。

核心被测对象只有一个问题：**修到多少算够**。
所以测试围绕「板厂值 vs 我的基准档，谁更严听谁的」和「哨兵值不能当物理量」写。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from model import rules

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "tests" / "data" / "rules_jlcpcb_twolayer_raw.json"
DOC = ROOT / "cases" / "demo_fab" / "rules.json"


def _raw() -> dict:
    return json.loads(RAW.read_text(encoding="utf-8"))


# ==========================================================================
# 1. 从平台原始载荷解析
# ==========================================================================

def test_parses_track_width_and_via_limits():
    r = rules.build(_raw())
    assert r.source == "JLCPCB Capability(Two Layers Board)"
    assert r.track_min_width_mm == pytest.approx(0.127)
    assert r.via_min_outer_mm == pytest.approx(0.5, abs=1e-4)
    assert r.via_min_inner_mm == pytest.approx(0.3, abs=1e-4)
    assert r.hole_to_hole_mm == pytest.approx(0.3, abs=1e-4)


def test_parses_track_to_track_spacing_matrix():
    """间距矩阵是下三角，第一格是 Track–Track。"""
    assert rules.build(_raw()).track_to_track_mm == pytest.approx(0.102, abs=1e-4)


def test_zero_paste_expansion_is_kept_as_zero_not_none():
    """0 与「不知道」必须分开：0 表示开口与焊盘等大，None 表示没读到。"""
    r = rules.build(_raw())
    assert r.paste_expansion_mm == 0.0
    assert r.mask_expansion_mm == pytest.approx(0.0508)


# ==========================================================================
# 2. 哨兵值：-1 英寸那种数不能当扩展量
# ==========================================================================

def test_huge_negative_expansion_is_treated_as_sentinel():
    """规则集里 via 的阻焊扩展写成 -1 英寸（= 不开窗）。

    直接当数值用会得到「缩了 25 毫米」这种物理上不存在的东西；
    钢网/阻焊开口都会算成负的。
    """
    raw = _raw()
    raw["raw"]["config"]["Expansion"]["Paste Mask Expansion"]["pasteMaskExpansion"]["form"][
        "padToplayerExpansion"] = -25.4
    r = rules.build(raw)
    assert r.paste_expansion_mm is None
    assert any("哨兵" in w for w in r.warnings)


def test_sane_expansion_passes_through():
    assert rules.sane_expansion(0.05) == 0.05
    assert rules.sane_expansion(-0.05) == -0.05
    assert rules.sane_expansion(2.0) is None


# ==========================================================================
# 3. 未配置的规则必须被点名
# ==========================================================================

def test_unconfigured_rules_are_named():
    """这套 JLCPCB 能力表里孔环规则是空数组（未配置）。

    报告必须能说「官方没查孔环」—— 否则读者会把「DRC 通过」理解为全覆盖。
    """
    r = rules.build(_raw())
    assert any("Pad Hole Ring" in u for u in r.unconfigured)
    assert any("未配置" in w for w in r.warnings)


# ==========================================================================
# 4. 谁更严听谁的
# ==========================================================================

def test_fab_floor_wins_when_stricter_than_baseline():
    """上一轮翻车点：基准档 0.100，板厂 0.127，修到 0.1016 就以为完了。"""
    r = rules.build(_raw())
    floor, why = r.floor_track_width(0.100)
    assert floor == pytest.approx(0.127)
    assert "板厂" in why and "更严" in why


def test_baseline_wins_when_stricter_than_fab():
    r = rules.build(_raw())
    floor, why = r.floor_track_width(0.200)
    assert floor == pytest.approx(0.200)
    assert "基准档" in why


def test_no_rules_falls_back_to_baseline_with_visible_reason():
    floor, why = rules.FabRules().floor_track_width(0.1)
    assert floor == 0.1
    assert "未给" in why


# ==========================================================================
# 5. 过孔：外径要同时满足下限与孔环
# ==========================================================================

def test_via_outer_needed_covers_both_constraints():
    r = rules.build(_raw())
    # 孔 0.30226、环要 0.130 -> 外径至少 0.56226；板厂外径下限 0.5 更松，取前者
    assert rules.via_outer_needed(r, 0.30226, 0.13) == pytest.approx(0.56226)
    # 环要求很松时，板厂外径下限 0.5 起作用
    assert rules.via_outer_needed(r, 0.30226, 0.01) == pytest.approx(0.5)


def test_drill_below_fab_min_detects_undrillable_hole():
    r = rules.build(_raw())
    assert rules.drill_below_fab_min(r, 0.254) is True
    assert rules.drill_below_fab_min(r, 0.3) is False
    assert rules.drill_below_fab_min(r, 0.35) is False


# ==========================================================================
# 6. 存下的 rules.json 能还原（让修复计划脱离会话复现）
# ==========================================================================

def test_from_doc_round_trip():
    r = rules.build(_raw())
    back = rules.from_doc(json.loads(DOC.read_text(encoding="utf-8")))
    for attr in ("track_min_width_mm", "via_min_outer_mm", "via_min_inner_mm",
                 "hole_to_hole_mm", "track_to_track_mm", "mask_expansion_mm"):
        assert getattr(back, attr) == pytest.approx(getattr(r, attr)), attr
    assert back.source == r.source


def test_empty_doc_warns_instead_of_inventing_numbers():
    r = rules.from_doc(None)
    assert r.track_min_width_mm is None
    assert r.warnings
