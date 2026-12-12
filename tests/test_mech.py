"""
E4 结构与固定接口（板框 / 安装孔 / 连接器）的测试。

两类证据，分开写清楚：

1. **纯函数**（几何拼接、面积、孔分类、多边形源解析）—— 用手算得出的小几何，
   期望值是算出来的，不是跑出来抄下来的。
2. **真板载荷**（`tests/data/mech_board_*.json`）—— 在一块**新工程**里造的真值板：
   60 × 40 mm 矩形板框、四角 M3 安装孔（钻孔 3.2 mm / 焊盘 6.0 mm / 非金属化，
   孔心距板边 4 mm → 焊盘外缘净距 1 mm）、两个 XH2.54 连接器、一个金属化焊盘诱饵。
   期望值是**设计时写死的**，不是从输出里回抄的 —— 否则测试只会证明代码没变。

   反面场景在同一块板上加料得到：H5 焊盘距板边 0.05 mm、H6 孔心在板框外；
   另一份载荷是删掉板框之后取的（板框层为空）。

平台侧的可写脚本留在 `tools/build_e4_board.js` / `tools/e4_bad_holes.js` /
`tools/e4_lines_outline.js`，全部只在临时工程里跑、用完删工程。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import mech                       # noqa: E402
from tools import extract                    # noqa: E402

DATA = ROOT / "tests" / "data"
TRUTH_BOARD = DATA / "mech_board_truth.json"
BAD_HOLES = DATA / "mech_board_badholes.json"
NO_OUTLINE = DATA / "mech_board_nooutline.json"


def load_board(path: Path) -> dict:
    return extract.read_payload(path)


def mech_of(path: Path) -> dict:
    """走完整 assemble（不是只调 normalize_mech）：连接器要用 E3 的分类结果，
    只测半边会把「分类没接上」这类错漏过去。"""
    doc = extract.assemble(load_board(path))
    return doc["mech"]


# ==========================================================================
# 1. 多边形源解析
# ==========================================================================

# 这是从真值板上读回来的原文（`getState_Polygon().getSource()`），
# 注意 Y 是**负数** —— 多边形源用 SVG 坐标系，与图元坐标方向相反。
REAL_OUTLINE_SOURCE = [2000, -2000, "L", 4362.2047, -2000,
                       4362.2047, -3574.8031, 2000, -3574.8031, 2000, -2000]


def test_parse_real_outline_source():
    pts, arcs, notes = mech.parse_polygon_source(REAL_OUTLINE_SOURCE)
    assert len(pts) == 5, "四点矩形 + 显式闭合点"
    assert arcs == 0
    assert notes == []
    assert pts[0] == (2000.0, -2000.0)
    assert pts[-1] == pts[0], "首尾必须重合，否则接不成闭环"


def test_parse_arc_mode_takes_endpoint():
    # `startX startY ARC arcAngle endX endY`：角度不是坐标，不能当点用
    pts, arcs, _ = mech.parse_polygon_source([0, 0, "ARC", 90, 10, 10])
    assert pts == [(0.0, 0.0), (10.0, 10.0)]
    assert arcs == 1, "圆弧数量要报出来，上层才能标 approx"


def test_parse_rect_and_circle_modes():
    rect, arcs_r, _ = mech.parse_polygon_source(["R", 0, 0, 10, 20, 0, 0])
    assert len(rect) == 4 and arcs_r == 0
    assert set(rect) == {(0.0, 0.0), (10.0, 0.0), (10.0, 20.0), (0.0, 20.0)}

    circle, arcs_c, notes_c = mech.parse_polygon_source(["CIRCLE", 0, 0, 5])
    assert len(circle) == 16 and arcs_c == 1
    assert any("近似" in n for n in notes_c)


def test_parse_empty_source_is_reported_not_silent():
    pts, arcs, notes = mech.parse_polygon_source(None)
    assert pts == [] and arcs == 0
    assert notes, "空源必须留下说明，不能安静地返回空"


# ==========================================================================
# 2. 几何
# ==========================================================================

def rect_loop(w=60.0, h=40.0, x0=0.0, y0=0.0):
    return [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]


def test_area_and_bbox():
    loop = rect_loop()
    assert mech.polygon_area(loop) == pytest.approx(2400.0)
    (x0, y0), (x1, y1) = mech.bbox([loop])
    assert (x1 - x0, y1 - y0) == pytest.approx((60.0, 40.0))


def test_area_is_orientation_free():
    loop = rect_loop()
    assert mech.polygon_area(loop) == pytest.approx(mech.polygon_area(list(reversed(loop))))


def test_stitch_four_segments_into_one_loop():
    loop = rect_loop()
    segs = [(loop[i], loop[(i + 1) % 4]) for i in range(4)]
    loops, leftovers = mech.stitch_loops(segs)
    assert len(loops) == 1 and not leftovers
    assert mech.polygon_area(loops[0]) == pytest.approx(2400.0)


def test_stitch_handles_reversed_segment_direction():
    # 真实板的线段方向不统一：其中一条反着画也必须能接上
    loop = rect_loop()
    segs = [(loop[0], loop[1]), (loop[2], loop[1]),      # 第二条反向
            (loop[2], loop[3]), (loop[0], loop[3])]
    loops, _ = mech.stitch_loops(segs)
    assert len(loops) == 1
    assert mech.polygon_area(loops[0]) == pytest.approx(2400.0)


def test_stitch_reports_open_outline_instead_of_pretending_closed():
    loop = rect_loop()
    segs = [(loop[i], loop[(i + 1) % 4]) for i in range(3)]     # 少一条边
    loops, leftovers = mech.stitch_loops(segs)
    assert loops == []
    assert len(leftovers) == 3, "三条边要原样留在 leftovers 里，才能报「未闭合」"


def test_point_in_polygon_inside_outside_and_on_edge():
    loop = rect_loop()
    assert mech.point_in_polygon((30.0, 20.0), loop) is True
    assert mech.point_in_polygon((-1.0, 20.0), loop) is False
    assert mech.point_in_polygon((0.0, 20.0), loop) is True, "边界上的点算在板内"


def test_distance_to_edge():
    loop = rect_loop()
    assert mech.dist_point_to_loop((5.0, 20.0), loop) == pytest.approx(5.0)
    assert mech.dist_point_to_loop((-3.0, 20.0), loop) == pytest.approx(3.0)


# ==========================================================================
# 3. 孔
# ==========================================================================

def test_parse_hole_forms():
    assert mech.parse_hole(["ROUND", 125.9843]) == (125.9843, "ROUND")
    assert mech.parse_hole(["SLOT", 40, 80]) == (40.0, "SLOT")
    assert mech.parse_hole(None) == (None, None)
    assert mech.parse_hole({"diameter": 3.2}) == (3.2, None)


def test_pad_diameter_takes_larger_side():
    assert mech.pad_diameter(["ELLIPSE", 236.2, 236.2]) == 236.2
    assert mech.pad_diameter(["RECT", 51.2, 157.5, 0]) == 157.5


@pytest.mark.parametrize("plated,net,on_component,expect", [
    (False, None, False, "mounting"),      # 非金属化 + 无网络 = 结构孔
    (True, None, False, "plated"),         # 金属化 = 电连接孔
    (False, "GND", False, "plated"),       # 有网络就是电连接，哪怕没金属化
    (False, None, True, "component"),      # 器件焊盘不参与板级结构判定
])
def test_classify_hole(plated, net, on_component, expect):
    assert mech.classify_hole(plated, net, on_component) == expect


# ==========================================================================
# 4. 真值板：数值必须等于设计值
# ==========================================================================

def test_truth_board_outline_is_60x40():
    m = mech_of(TRUTH_BOARD)
    o = m["outline"]
    assert o["found"] is True and o["closed"] is True
    assert o["loops"] == 1
    assert o["width_mm"] == pytest.approx(60.0, abs=0.01)
    assert o["height_mm"] == pytest.approx(40.0, abs=0.01)
    assert o["area_mm2"] == pytest.approx(2400.0, abs=1.0)
    assert o["approx"] is None, "纯直线板框不该带近似标注"


def test_truth_board_mounting_holes():
    m = mech_of(TRUTH_BOARD)
    holes = {h["designator"]: h for h in m["holes"]}
    for name in ("H1", "H2", "H3", "H4"):
        h = holes[name]
        assert h["kind"] == "mounting"
        assert h["plated"] is False and h["net"] is None
        assert h["drill_mm"] == pytest.approx(3.2, abs=0.01)
        assert h["pad_mm"] == pytest.approx(6.0, abs=0.01)
        assert h["outside_board"] is False
        # 设计值：孔心距板边 4.0 mm，焊盘半径 3.0 mm -> 净距 1.0 mm
        assert h["edge_clearance_mm"] == pytest.approx(1.0, abs=0.01)
    assert m["_counts"]["mounting_holes"] == 4


def test_plated_pad_is_not_counted_as_mounting_hole():
    """诱饵 TP1：金属化 + 接 GND + 0.8 mm 孔。它是电连接孔，不是安装孔 ——
    「所有带孔的焊盘都算安装孔」是这类工具最常见的假阳性。"""
    m = mech_of(TRUTH_BOARD)
    holes = {h["designator"]: h for h in m["holes"]}
    assert holes["TP1"]["kind"] == "plated"
    assert holes["TP1"]["net"] == "GND"
    assert m["_counts"]["mounting_holes"] == 4, "5 个孔里只有 4 个是安装孔"


def test_truth_board_connectors():
    m = mech_of(TRUTH_BOARD)
    conns = {c["designator"]: c for c in m["connectors"]}
    assert set(conns) == {"CN1", "CN2"}
    assert conns["CN1"]["nets"] == ["GND", "VBUS_IN"]
    assert conns["CN2"]["nets"] == ["MOT_U", "MOT_V"]
    # XH2.54-2P 封装有 4 个焊盘（2 信号 + 2 固定），只有 2 个接了网络
    assert conns["CN1"]["pins"] == 4
    assert conns["CN1"]["connected_pins"] == 2


def test_truth_board_has_no_findings():
    """好板子不能报问题。发现清单一旦在正例上开火，人就会开始忽略它。"""
    assert mech_of(TRUTH_BOARD)["findings"] == []


# ==========================================================================
# 5. 反面：孔贴边 / 孔出界 / 无板框
# ==========================================================================

def test_hole_near_edge_is_flagged():
    m = mech_of(BAD_HOLES)
    codes = {f["code"] for f in m["findings"]}
    assert "hole_near_edge" in codes
    h5 = {h["designator"]: h for h in m["holes"]}["H5"]
    assert h5["edge_clearance_mm"] == pytest.approx(0.05, abs=0.01)


def test_hole_outside_board_is_flagged():
    m = mech_of(BAD_HOLES)
    codes = {f["code"] for f in m["findings"]}
    assert "hole_outside_board" in codes
    h6 = {h["designator"]: h for h in m["holes"]}["H6"]
    assert h6["outside_board"] is True


def test_missing_outline_is_serious_and_not_a_zero_size_board():
    """没有板框时，尺寸必须是 None/缺失 + 一条 serious，
    **不能**渲染成 0 × 0 的板 —— 「以为板子是 0 面积」比「没抽到」有害得多。"""
    m = mech_of(NO_OUTLINE)
    o = m["outline"]
    assert o["found"] is False and o["closed"] is False
    assert "width_mm" not in o and "height_mm" not in o
    assert any(f["code"] == "outline_missing" and f["severity"] == "serious"
               for f in m["findings"])


def test_no_outline_does_not_break_hole_records():
    """板框缺失时孔照样要报出来，只是不带板边距离。"""
    m = mech_of(NO_OUTLINE)
    assert m["_counts"]["holes"] >= 4
    assert all("edge_clearance_mm" not in h for h in m["holes"])


# ==========================================================================
# 6. 阶段账目：E1~E5 都已实现，缺的只能是「载荷没带」
# ==========================================================================

def test_stage_bookkeeping_is_honest():
    doc = extract.assemble(load_board(TRUTH_BOARD))
    paths = {m["path"] for m in doc["_missing"]}
    assert "mech" not in paths, "E4 已实现，不该再挂「未实现」"
    # 这份载荷是 E5 之前录的，没有 dfm_raw：缺的应该是「没问过官方 DFM」，
    # 而不是「E5 没写」。两者对应的补法完全不同。
    assert "dfm.issues" in paths
    assert "E4" in doc["_stage"] and "E5" in doc["_stage"]


# ==========================================================================
# 7. 渲染：Markdown 粗体不能漏进 HTML
# ==========================================================================

def test_html_report_renders_mech_without_markdown_leak():
    """板框那段文案是 Markdown/HTML 共用的，最容易把 `**` 原样漏进 HTML。
    评审第一眼就看这一节，漏一次就等于「报告是脚本拼的」。"""
    from tools import report as rp

    doc = extract.assemble(load_board(BAD_HOLES))
    computed = rp.compute(doc, {})
    html = rp.to_html(computed, rp.to_markdown(computed))
    assert "**" not in html
    assert "60.00 × 40.00 mm" in html
    assert "孔心在板外" in html
