"""Gerber 反算的单元测试：用合成样本，不依赖 out/ 里的真实产物。

真实产物在 `out/`（被 .gitignore 排除），所以测试必须是自足的——
否则 clone 下来 CI 就红，而那和代码质量无关。
"""

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from tools import verify_gerber as vg  # noqa: E402

# 最小可解析的 Gerber：一支圆盘（D10，闪光 2 次）、一支线宽（D11，画线 1 次）、
# 一支定义了但没用到的（D12）—— 第三支正是「假差异」的来源。
GERBER_A = """G04 test*
%FSLAX45Y45*%
%MOMM*%
%ADD10C,0.508*%
%ADD11C,2.032*%
%ADD12C,1.9095*%
G54D10*
G01X100000Y100000D03*
G01X200000Y100000D03*
G54D11*
G01X100000Y200000D01*
M02*
"""

# 与 A 的差别只有一处：0.508 -> 0.5588。未使用定义换成了另一个数（真实平台就是这样）。
GERBER_B = """G04 test*
%FSLAX45Y45*%
%MOMM*%
%ADD10C,0.5588*%
%ADD11C,2.032*%
%ADD12C,0.8146*%
G54D10*
G01X100000Y100000D03*
G01X200000Y100000D03*
G54D11*
G01X100000Y200000D01*
M02*
"""

DRILL = """M48
METRIC,LZ,0000.00000
T01C0.25400
T02C3.20000
%
G05
G90
T01
X1.0Y1.0
T02
X5.0Y5.0
X5.0Y45.0
M30
"""


def _inv(copper: str, drill: str = DRILL) -> dict:
    ap = vg.parse_apertures(copper)
    use = vg.count_usage(copper)
    drawn, unused = {}, {}
    for code, (shape, size) in ap.items():
        u = use.get(code, {"flash": 0, "draw": 0, "move": 0})
        if u["flash"] or u["draw"]:
            drawn[(shape, size)] = {"code": code, "count": u["flash"] + u["draw"]}
        else:
            unused[(shape, size)] = code
    return {
        "apertures": ap,
        "drawn": drawn,
        "unused": unused,
        "via_drills": vg.parse_drill(drill),
        "npth_drills": vg.parse_drill(drill),
    }


def test_parse_apertures_reads_shape_and_size():
    ap = vg.parse_apertures(GERBER_A)
    assert ap["10"] == ("C", "0.508")
    assert ap["11"] == ("C", "2.032")


def test_count_usage_separates_flash_from_draw():
    """只数 D03 会把走线孔径当成「未使用定义」，这是最容易犯的错。"""
    use = vg.count_usage(GERBER_A)
    assert use["10"]["flash"] == 2 and use["10"]["draw"] == 0
    assert use["11"]["draw"] == 1 and use["11"]["flash"] == 0
    assert "12" not in use  # 定义了但没画


def test_unused_aperture_is_reported_not_counted_as_change():
    """A 里多一个未使用的 1.9095、B 里是未使用的 0.8146 —— 不算差异。"""
    inv_a, inv_b = _inv(GERBER_A), _inv(GERBER_B)
    assert ("C", "1.9095") in inv_a["unused"]
    assert ("C", "1.9095") not in inv_a["drawn"]

    lines, n = vg.diff_drawn(inv_a, inv_b)
    assert n == 1, f"未使用定义不该算差异，实际报了 {n} 处：{lines}"
    assert "替换" in lines[0]


def test_diff_counts_identical_versions_as_zero():
    inv = _inv(GERBER_A)
    lines, n = vg.diff_drawn(inv, _inv(GERBER_A))
    assert n == 0 and lines == []


def test_diff_reports_count_change_on_same_aperture():
    inv_a = _inv(GERBER_A)
    more = GERBER_A.replace(
        "G01X200000Y100000D03*", "G01X200000Y100000D03*\nG01X300000Y100000D03*"
    )
    lines, n = vg.diff_drawn(inv_a, _inv(more))
    assert n == 1
    assert "2 → 3" in lines[0]


def test_design_check_finds_missing_and_passes_when_present():
    design = {
        "traces": {"PH_U": 2.032},
        "vias": {"N12": {"drill_mm": 0.254, "ring_mm": 0.127}},
        "mounting_holes": {"count": 4, "drill_mm": 3.2},
    }
    # A 版：盘径 0.508 = 0.254 + 2×0.127，钻孔 0.254 与 3.2 都在 -> 全对
    assert vg.check_against_design(_inv(GERBER_A), design) == []

    bad = {"traces": {"PH_U": 1.5}}  # 文件里没有 1.5 mm 的线
    assert vg.check_against_design(_inv(GERBER_A), bad)


def test_expected_from_design_derives_pad_from_drill_and_ring():
    design = {"vias": {"N12": {"drill_mm": 0.254, "ring_mm": 0.1524}}}
    exp = vg.expected_from_design(design)
    pads = [v for k, v, _ in exp if k == "C"]
    assert pads == [pytest.approx(0.5588)]  # 22 mil 盘径
