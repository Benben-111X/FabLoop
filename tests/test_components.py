"""BOM / 贴装坐标 / 钢网开口的回归测试。

真值来自 555 原板的一次只读抽取，已固化在 tests/data/：
- components_555_raw.json：`extract_comp.js` 的原始载荷（11 器件 / 30 焊盘）
- outline_555_snapshot.json：同一次会话抽取的板框 bbox（mm）

这些数字带来源标签 —— 它们是「工具读到了什么」，不是「板子实测是什么」。
测试只锁住能从载荷确定推出的结论，不把假设（钢网厚度、JLC 旋转口径）写成事实。
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model import bom as bom_mod        # noqa: E402
from model import centroid as cent_mod  # noqa: E402
from model import stencil as stencil_mod  # noqa: E402

DATA = pathlib.Path(__file__).resolve().parent / "data"


@pytest.fixture(scope="module")
def raw_555() -> dict:
    return json.loads((DATA / "components_555_raw.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def bbox_555() -> dict:
    return json.loads((DATA / "outline_555_snapshot.json").read_text(encoding="utf-8"))["bbox_mm"]


def test_bom_555_comment_comes_from_value_not_expression(raw_555):
    """Comment 只能来自 otherProperty.Value；`={Value}` 是占位符不是值。"""
    b = bom_mod.build(raw_555["components"])
    doc = b.to_doc()
    assert doc["counts"] == {"lines": 10, "parts": 11, "basic": 1, "extended": 9}
    assert all("={" not in line["comment"] for line in doc["lines"])
    assert any(line["comment"] == "100nF" for line in doc["lines"])
    assert any("上料费" in w for w in doc["warnings"])


def test_bom_keeps_excluded_components_visible():
    """AddIntoBom=false 的器件不进 BOM，但必须单列，不能凭空消失。"""
    comps = [
        {"designator": "R1", "addIntoBom": True, "layer": 1,
         "props": {"value": "10k"}, "footprint": {"name": "R0603"}},
        {"designator": "TP1", "addIntoBom": False, "layer": 1,
         "props": {"value": "TEST"}, "footprint": {"name": "TESTPOINT"}},
    ]
    b = bom_mod.build(comps)
    assert [l.designators for l in b.lines] == [["R1"]]
    assert len(b.excluded) == 1 and b.excluded[0]["designator"] == "TP1"


def test_bom_merges_by_value_and_footprint():
    """只按 Value 合并会把 0603 与 0805 混成一行，采购会买错封装。"""
    comps = [
        {"designator": "R1", "addIntoBom": True, "props": {"value": "10k"},
         "footprint": {"name": "R0603"}},
        {"designator": "R2", "addIntoBom": True, "props": {"value": "10k"},
         "footprint": {"name": "R0805"}},
    ]
    b = bom_mod.build(comps)
    assert len(b.lines) == 2


def test_rotation_is_normalized():
    """-90.00000000000001 必须写成 270.0，不能让贴片机读到负角度。"""
    assert cent_mod.normalize_rotation(-90.00000000000001) == 270.0
    assert cent_mod.normalize_rotation(360) == 0.0
    assert cent_mod.normalize_rotation(None) == 0.0


def test_centroid_555_all_smt_inside_board(raw_555, bbox_555):
    """555 的 9 个贴片件全部落在板框内；坐标已经过 Y 取反修正的检验。"""
    c = cent_mod.build(raw_555["components"], raw_555["pinsByComponent"], bbox_555)
    assert len(c.smt) == 9
    assert len(c.tht) == 2
    assert not any("板框外" in w for w in c.warnings)
    for p in c.smt:
        assert bbox_555["x_min"] <= p.x_mm <= bbox_555["x_max"]
        assert bbox_555["y_min"] <= p.y_mm <= bbox_555["y_max"]
    assert abs(min(p.y_mm for p in c.smt) - (-24.7712)) < 1e-6


def test_centroid_excludes_through_hole_by_pad_hole():
    """插件件按「焊盘有孔」判定，不靠封装名猜。"""
    comps = [{
        "designator": "J1", "layer": 1, "x_mil": 1000, "y_mil": 2000,
        "rotation": 0, "footprint": {"name": "MYSTERY_CONNECTOR"},
        "addIntoBom": True,
    }]
    pins = {"J1": [{"padNumber": "1", "hole": ["ROUND", 100]}]}
    c = cent_mod.build(comps, pins)
    assert len(c.smt) == 0 and len(c.tht) == 1
    assert c.tht[0].designator == "J1"


def test_stencil_555_sentinel_is_treated_as_no_expansion(raw_555):
    """U1 的 8 个焊盘读到约 -100 mm 的助焊扩展，是哨兵，不能算成负开口。"""
    st = stencil_mod.build(raw_555["pads"])
    assert len(st.rows) == 24
    assert all(r.w_mm > 0 and r.h_mm > 0 for r in st.rows)
    assert sum(1 for r in st.rows if r.verdict == "ok") == 24
    assert any("哨兵" in w for w in st.warnings)
    assert st.thickness_mm == stencil_mod.DEFAULT_THICKNESS_MM
    assert st.to_doc()["thicknessAssumed"] is True


def test_stencil_area_ratio_drives_thickness_suggestion():
    """面积比不达标时给出具体减薄厚度，而不是只说「钢网太厚」。"""
    pads = [{
        "id": "p1", "layer": 1, "padNumber": "1", "hole": None,
        "pad": ["RECT", 3.94, 3.94, 0], "mask": {},
    }]
    st = stencil_mod.build(pads, thickness_mm=0.20)
    assert st.rows[0].verdict == "area_ratio_low"
    sug = st.suggest_thickness()
    assert sug is not None and 0 < sug < 0.20


def test_unsupported_shape_is_flagged_not_silently_accepted():
    """多边形焊盘给保守值，但必须标出来，不能让读者以为面积是准的。"""
    m = stencil_mod.shape_metrics(["POLYGON", 20, 20])
    assert m and m["supported"] is False


# --------------------------------------------------------------------------
# 形状几何：面积比的分母，错一点就会把「不达标」算成「达标」

def test_circle_input_is_not_treated_as_polygon():
    """CIRCLE 必须走圆面积；落到外接矩形会偏大 27%，等于放过不合格开口。"""
    m = stencil_mod.shape_metrics(["CIRCLE", 100])          # 100 mil -> 2.54 mm
    assert m is not None and m["supported"] is True
    assert m["kind"] == "CIRCLE"
    assert m["area"] == pytest.approx(math.pi * 1.27 ** 2, rel=1e-9)


def test_square_ellipse_is_reported_as_circle():
    m = stencil_mod.shape_metrics(["ELLIPSE", 100, 100])
    assert m["kind"] == "CIRCLE"
    assert m["area"] == pytest.approx(math.pi * 1.27 ** 2, rel=1e-9)


def test_ellipse_area_uses_both_axes():
    m = stencil_mod.shape_metrics(["ELLIPSE", 100, 200])    # 2.54 x 5.08 mm
    assert m["kind"] == "ELLIPSE"
    assert m["area"] == pytest.approx(math.pi * 1.27 * 2.54, rel=1e-9)
    assert m["short"] == pytest.approx(2.54)


def test_capsule_area_is_not_rectangle():
    """胶囊形 = 矩形 + 两个半圆；按矩形算会高估。"""
    m = stencil_mod.shape_metrics(["OVAL", 100, 200])
    short, long_ = 2.54, 5.08
    expect = (long_ - short) * short + math.pi * (short / 2) ** 2
    assert m["kind"] == "OVAL"
    assert m["area"] == pytest.approx(expect, rel=1e-9)


def test_rounded_rect_corner_is_deducted():
    m = stencil_mod.shape_metrics(["RECT", 100, 100, 10])   # 圆角 0.254 mm
    r = 0.254
    expect = 2.54 * 2.54 - (4 - math.pi) * r * r
    assert m["area"] == pytest.approx(expect, rel=1e-9)


def test_ngon_and_bad_input_are_explicit():
    assert stencil_mod.shape_metrics(["NGON", 100, 100])["supported"] is False
    assert stencil_mod.shape_metrics(None) is None
    assert stencil_mod.shape_metrics([]) is None
    assert stencil_mod.shape_metrics(["RECT", "not-a-number", 1]) is None
    assert stencil_mod.shape_metrics(["RECT", 100, 100], expand_mil=-200) is None
