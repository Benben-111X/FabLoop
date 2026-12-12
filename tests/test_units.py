"""
R0 单位体系的测试：**防的就是「差 25.4 倍但看起来正常」。**

这里的期望值不是凑出来的，全部来自 2026-12-12 的一次真实实测
（`tools/probe_units.js` 在临时空板上写入再读回，原始数据见 `docs/NOTES_units.md`）：

    板厚 62.993112  ->  1.6000 mm   （1.6mm 标准板厚）
    铜厚  1.3789524 ->  0.0350 mm   （1oz）
    阻焊  0.3937007 ->  0.0100 mm   （10µm）
    焊盘  ['ELLIPSE', 60, 60]       （官方示例注释：直径 60mil）

如果哪天平台改了单位，这四条会同时红 —— 这正是我们要的报警方式。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import units  # noqa: E402

# ---- 实测原始值（mil），不要改这些数字 ----
M_MAIN_THICKNESS = 62.99311199999999
M_COPPER_OZ1 = 1.3789524499999999
M_SOLDERMASK = 0.3937007
M_PAD_60MIL_W = 60.0


# --------------------------------------------------------------------------
# 基本换算

def test_mil_to_mm() -> None:
    assert units.to_mm(60, "mil") == pytest.approx(1.524)
    assert units.to_mm(1000, "mil") == pytest.approx(25.4)


def test_to_um_and_back() -> None:
    assert units.to_um(1, "mil") == pytest.approx(25.4)
    assert units.to_um(1, "mm") == pytest.approx(1000.0)
    assert units.from_mm(units.to_mm(37, "mil"), "mil") == pytest.approx(37)


def test_none_passes_through() -> None:
    """缺失就是缺失。绝不把 None 变成 0 —— 0 会在下游伪装成「量测结果」。"""
    assert units.to_mm(None) is None
    assert units.to_um(None) is None
    assert units.from_mm(None) is None


def test_unknown_unit_raises() -> None:
    """未知单位必须炸，不能默认当 mm。"""
    with pytest.raises(units.UnitError):
        units.to_mm(1.0, "thou")
    with pytest.raises(units.UnitError):
        units.to_mm(1.0, "")


def test_all_esys_units_covered() -> None:
    """ESYS_Unit 枚举的取值必须全部能换算，漏一个就会在真实板子上炸。"""
    for u in ("mm", "cm", "dm", "m", "inch", "in", "mil"):
        assert units.normalize(u) in units.MM_PER_UNIT


# --------------------------------------------------------------------------
# 实测值回归：四条标准工艺常量必须对得上

@pytest.mark.parametrize("raw_mil,expect_mm,tol,what", [
    (M_MAIN_THICKNESS, 1.600, 0.002, "1.6mm 标准板厚"),
    (M_COPPER_OZ1, 0.0350, 0.0005, "1oz 铜厚"),
    (M_SOLDERMASK, 0.0100, 0.0001, "10µm 阻焊"),
    (M_PAD_60MIL_W, 1.524, 0.001, "60mil 焊盘"),
])
def test_measured_values_match_process_constants(raw_mil, expect_mm, tol, what) -> None:
    got = units.to_mm(raw_mil, "mil")
    assert got == pytest.approx(expect_mm, abs=tol), f"{what} 对不上：{got}"


def test_if_unit_were_centimm_it_would_be_absurd() -> None:
    """
    反证：把 62.99 当 0.01mm 解读，板厚只有 0.63mm；
    当 mm 解读，板厚 63mm。两种都荒谬 —— 所以 mil 是唯一解。
    这条测试是给未来的人看的：结论不是选出来的，是排除出来的。
    """
    assert units.to_mm(M_MAIN_THICKNESS, "mm") > 10        # 63mm 板厚不可能
    as_centimm = M_MAIN_THICKNESS * 0.01
    assert as_centimm < 1.0                                # 0.63mm 板厚不可能


# --------------------------------------------------------------------------
# 量级自检：能不能抓住 25.4 倍错误

def test_resolve_accepts_mil_when_plausible() -> None:
    d = units.resolve_unit({"board_w": 2000.0, "board_h": 1200.0,
                            "min_line": 6.0, "via_drill": 12.0})
    assert d.unit == "mil"
    assert d.warnings == []


def test_resolve_catches_mm_read_as_mil() -> None:
    """
    经典事故：抽取把 mm 数值当成 mil。60mm 的板宽被读成 60，
    按 mil 算 = 1.52mm —— 一块 1.5mm 的板子。必须自动改判并留警告。
    """
    d = units.resolve_unit({"board_w": 60.0, "board_h": 45.0})
    assert d.unit == "mm"
    assert d.suspect
    assert "已改用 mm" in d.warnings[0]


def test_resolve_keeps_declared_when_both_absurd() -> None:
    """两种单位都解释不通时只报警、不改判 —— 猜一个只会埋掉问题。"""
    d = units.resolve_unit({"board_w": 0.05})
    assert d.unit == "mil"
    assert d.suspect
    assert "请人工确认" in d.warnings[0]


def test_resolve_ignores_unknown_metrics() -> None:
    """不认识的指标不参与投票，也不该让函数崩。"""
    d = units.resolve_unit({"mystery": 12345.0})
    assert d.unit == "mil" and d.warnings == []


def test_plausible_returns_none_for_unknown() -> None:
    assert units.plausible("mystery", 1.0) is None
    assert units.plausible("board_w", None) is None
    assert units.plausible("board_w", 60.0) is True
    assert units.plausible("board_w", 1.5) is False


# --------------------------------------------------------------------------
# 上下文

def test_unit_context_separates_stackup_and_primitive() -> None:
    """
    叠层与图元的单位来源不同，必须能分开记：
    叠层自带 unit 字段，图元没有。
    """
    ctx = units.UnitContext(stackup_unit="mm", primitive_unit="mil")
    assert ctx.thickness_mm(1.6) == pytest.approx(1.6)      # 按 mm
    assert ctx.geom_mm(60) == pytest.approx(1.524)          # 按 mil


def test_audit_line_is_human_readable() -> None:
    ctx = units.UnitContext(primitive_unit="mil", stackup_unit="mil")
    lines = ctx.audit()
    assert any("mil" in ln for ln in lines)
    assert any("µm" in ln or "um" in ln for ln in lines)


# --------------------------------------------------------------------------
# 全局约束：换算只许在一处发生

BARE_FACTOR = re.compile(r"(?<![\d.])(0\.0254|25\.4|39\.37)(?![\d])")


def test_no_bare_conversion_factor_outside_units() -> None:
    """
    docs/NOTES_units.md §4 的硬约束：除 units.py 外，任何文件出现裸 0.0254/25.4
    都算违规。这条测试守的是「以后有人图省事就地乘一下」。
    """
    offenders: list[str] = []
    for folder in ("model", "tools"):
        for p in (ROOT / folder).glob("*.py"):
            if p.name == "units.py":
                continue
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if BARE_FACTOR.search(line) and not line.strip().startswith("#"):
                    offenders.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not offenders, "换算系数必须走 model/units.py：\n" + "\n".join(offenders)
