"""
结构与固定接口（E4）：板框 / 安装孔 / 连接器
=============================================

这一层回答三个「能不能真的做出来」的问题，都不属于 DFM 规则引擎：

1. **板框**：外形尺寸是多少？是不是闭合的？闭合环有几个？
   没有板框就没有外形尺寸 —— 报价、拼板、外壳都无从谈起。
2. **安装孔**：板上有几个孔？是金属化还是非金属化？孔离板边多远？
   孔压到板边=铣边时铜被削掉，孔壁破口；孔在板外=根本钻不到。
3. **连接器**：有几个、几个 pin、连了哪些网络、离板边多远？
   「0 个连接器」必须能和「没抽取」区分开 —— 这是这个模块存在的理由之一。

设计取舍：

- **不做 DFM 判定**。孔到边 0.5 mm 是嘉立创的工艺规则，最终以官方 `checkDfm`
  为准。这里只报距离并标出低于常用下限的那几条，措辞是「低于常用工艺下限」，
  不是「违规」—— 因为工艺档位可以选择，且官方判定权在 DFM 引擎。
- **圆弧按端点折线近似**，并在结果里显式标注 `approx`。理由：圆角矩形的
  包围盒由直边决定，折线近似不影响宽高；只影响面积（略大）。宁可写清楚
  近似，也不去猜平台的圆弧方向约定（`getState_ArcAngle` 的正负号没有实测）。
- **不猜坐标**。缺失一律 None，由上层记 `_missing`。

纯函数，不 import 编辑器相关的东西，可以在单测里随便跑。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

Point = tuple[float, float]

# 板框层与多层层的 id（实测，见 docs/NOTES_platform.md）
LAYER_BOARD_OUTLINE = 11
LAYER_MULTI = 12

# 端点拼接容差（mm）。平台按 mil 存、按 mm 报，10 mil 读出 9.9999746，
# 差 2.5e-5 mil ≈ 6e-7 mm，这里给到 1 µm 足够，又不会把「差 0.1 mm」漏成闭合。
STITCH_TOL_MM = 0.001

# 安装孔焊盘外缘到板边的常用工艺下限（mm）。低于它只提示，不判违规。
EDGE_CLEARANCE_FLOOR_MM = 0.5

# 判定「孔属于安装孔」的孔径下限（mm）。0.3 mm 以下的孔当定位/过孔，不算安装孔。
MOUNTING_MIN_DRILL_MM = 1.0


# --------------------------------------------------------------------------
# 几何基元
# --------------------------------------------------------------------------

def dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def polygon_area(loop: Sequence[Point]) -> float:
    """鞋带公式。返回无符号面积（mm²）—— 板框顺时针逆时针都有，符号无意义。"""
    if len(loop) < 3:
        return 0.0
    s = 0.0
    for i in range(len(loop)):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % len(loop)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def bbox(loops: Iterable[Sequence[Point]]) -> tuple[Point, Point] | None:
    xs: list[float] = []
    ys: list[float] = []
    for loop in loops:
        for x, y in loop:
            xs.append(x)
            ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys)), (max(xs), max(ys))


def point_in_polygon(pt: Point, loop: Sequence[Point]) -> bool:
    """射线法。边界上的点算「在内」——孔心正好落在板边，是内还是外没有意义，
    但报「孔在板外」时必须有确定答案。"""
    x, y = pt
    n = len(loop)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = loop[i]
        xj, yj = loop[j]
        # 先判边界上
        if abs(dist((xi, yi), (xj, yj)) - dist((xi, yi), pt) - dist(pt, (xj, yj))) < 1e-9:
            return True
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def dist_point_to_segment(pt: Point, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    px, py = pt
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return dist(pt, a)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def dist_point_to_loop(pt: Point, loop: Sequence[Point]) -> float | None:
    """点到闭合折线（板边）的最短距离。"""
    if len(loop) < 2:
        return None
    best = None
    n = len(loop)
    for i in range(n):
        d = dist_point_to_segment(pt, loop[i], loop[(i + 1) % n])
        if best is None or d < best:
            best = d
    return best


# --------------------------------------------------------------------------
# 端点拼接：把散线段接成闭合环
# --------------------------------------------------------------------------

def stitch_loops(segments: Sequence[tuple[Point, Point]],
                 tol: float = STITCH_TOL_MM) -> tuple[list[list[Point]], list[tuple[Point, Point]]]:
    """
    把无序线段接成环。返回 (闭合环, 拼不上的残余线段)。

    为什么要拼：真实板框可能是 4 条独立直线、也可能是一整条折线、也可能带圆弧。
    三种都要能算尺寸，不能只支持我造数据时用的那一种。
    """
    remaining = [(tuple(a), tuple(b)) for a, b in segments if dist(a, b) > tol]
    loops: list[list[Point]] = []
    leftovers: list[tuple[Point, Point]] = []

    while remaining:
        head = remaining.pop(0)
        chain = [head[0], head[1]]

        while True:
            if len(chain) > 3 and dist(chain[0], chain[-1]) <= tol:
                break                       # 已经闭合，不必再找
            hit = False
            for i, (a, b) in enumerate(remaining):
                if dist(chain[-1], a) <= tol:
                    chain.append(b)
                elif dist(chain[-1], b) <= tol:
                    chain.append(a)
                elif dist(chain[0], b) <= tol:
                    chain.insert(0, a)
                elif dist(chain[0], a) <= tol:
                    chain.insert(0, b)
                else:
                    continue
                remaining.pop(i)
                hit = True
                break
            if not hit:
                break                       # 接不下去了

        # 首尾重合才算闭合；否则是断开的一段板框（照样报出来，但不算环）
        if len(chain) >= 4 and dist(chain[0], chain[-1]) <= tol:
            loops.append(chain[:-1])        # 去掉重复的闭合点
        else:
            for i in range(len(chain) - 1):
                leftovers.append((chain[i], chain[i + 1]))

    return loops, leftovers


# --------------------------------------------------------------------------
# 多边形源解析
# --------------------------------------------------------------------------

def parse_polygon_source(src: Any) -> tuple[list[Point], int, list[str]]:
    """
    解析 `getState_Polygon().getSource()`。

    格式（平台 `TPCB_PolygonSourceArray` 原文）：
      L      `x1 y1 L x2 y2 …`                     直线点
      ARC    `startX startY ARC arcAngle endX endY`  两点交互圆弧
      CARC   同上，中心圆弧交互
      C      `x1 y1 C x2 y2 x3 y3 x4 y4`             三阶贝塞尔（控制点对 ×3）
      R      `R x y width height rot round`          矩形
      CIRCLE `CIRCLE cx cy radius`                    圆

    **圆弧与贝塞尔只取端点**：宽高由直边决定，不受影响；面积略大。
    这个取舍是显式的 —— 返回值里带 `arcs` 计数，上层写进 `approx` 字段，
    不让读报告的人以为面积是精确值。

    **坐标系：源数组里的 (x, y) 数值就是图元坐标，不取反。**
    这一条和官方类型说明（「多边形源用 SVG 坐标系 Y 向下，其它接口是笛卡尔，
    转换需对 Y 取反」）字面相反，是拿制造文件量出来的，不是读文档读出来的：

    - 自己造的板：L 模式源写 y∈[-50, 0] mm → 导出的 Gerber 板框 Y 就是 -50..0，
      而同一包里焊盘（`getState_Y` 为正）的 Y 也是正的 —— 两边数值直接对应。
    - 真实板（555）：R 模式源 y=-365 mil → Gerber 板框 Y 上沿 -9.271 mm，分毫不差。

    之前按文档字面「写时取反、读时再取反」，两处错误在报告里互相抵消，
    所有孔到板边的检查都显示通过 —— 而真实文件里板框画在了焊盘的镜像一侧。
    坐标系这种信念，只有制造文件能证伪；本函数因此不做任何方向翻转，
    换算单位交给调用方。
    """
    if not isinstance(src, (list, tuple)) or not src:
        return [], 0, ["多边形源为空"]

    def is_num(k: int) -> bool:
        return isinstance(src[k], (int, float)) and not isinstance(src[k], bool)

    pts: list[Point] = []
    arcs = 0
    notes: list[str] = []
    mode = "L"
    i, n = 0, len(src)

    while i < n:
        tok = src[i]
        if isinstance(tok, str):
            m = tok.upper()
            i += 1
            if m == "R":
                if i + 5 < n and all(is_num(i + k) for k in range(6)):
                    x, y, w, h = (float(src[i + k]) for k in range(4))
                    # (x, y) 是 X 最小、Y 最大的那个角：矩形占 x∈[x, x+w]、**y∈[y-h, y]**，
                    # 不是 [y, y+h]。依据是 555 原板的 Gerber：源 y=-365 mil、h=755，
                    # 导出的板框 Y 范围是 -28.448..-9.271 mm（= -1120..-365 mil）。
                    # 按 [y, y+h] 算会把板框整体报到 19 mm 之外，看起来像器件全在板外。
                    # 五个点，最后一个回到起点：矩形按定义闭合，只给四角会缺一条边，
                    # 下游必然判「外形不封闭」。
                    pts.extend([(x, y), (x + w, y), (x + w, y - h), (x, y - h), (x, y)])
                    notes.append("矩形模式按四角展开（旋转与圆角忽略）")
                    i += 6
                else:
                    notes.append("R 模式参数不足，已跳过该段")
                continue
            if m == "CIRCLE":
                if i + 2 < n and all(is_num(i + k) for k in range(3)):
                    cx, cy, r = (float(src[i + k]) for k in range(3))
                    for k in range(17):          # 16 段 + 回到起点，同 R 模式的理由
                        a = 2 * math.pi * k / 16
                        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
                    arcs += 1
                    notes.append("圆形模式按 16 边形近似")
                    i += 3
                else:
                    notes.append("CIRCLE 参数不足，已跳过该段")
                continue
            mode = m
            continue

        if mode in ("ARC", "CARC"):
            if i + 2 < n and all(is_num(i + k) for k in range(3)):
                pts.append((float(src[i + 1]), float(src[i + 2])))   # angle, endX, endY
                arcs += 1
                i += 3
            else:
                notes.append("圆弧参数不完整，已截断")
                break
            continue
        if mode == "C":
            if i + 5 < n and all(is_num(i + k) for k in range(6)):
                pts.append((float(src[i + 4]), float(src[i + 5])))
                arcs += 1
                notes.append("贝塞尔段按端点近似")
                i += 6
            else:
                notes.append("贝塞尔参数不完整，已截断")
                break
            continue

        if i + 1 < n and is_num(i) and is_num(i + 1):
            pts.append((float(src[i]), float(src[i + 1])))
            i += 2
        else:
            notes.append(f"无法解析的坐标 token：{tok!r}")
            i += 1

    return pts, arcs, notes


def chains_to_segments(pts: Sequence[Point]) -> list[tuple[Point, Point]]:
    """顶点序列 -> 线段序列（相邻两点）。闭合点若重复，最后一段长度为 0 会被丢掉。"""
    return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


# --------------------------------------------------------------------------
# 孔与连接器
# --------------------------------------------------------------------------

@dataclass
class Hole:
    """一个带孔的焊盘（不含器件焊盘）。"""
    designator: str | None
    x_mm: float | None
    y_mm: float | None
    drill_mm: float | None
    pad_mm: float | None
    plated: bool
    net: str | None
    layer: int | None
    source: str = "pad"          # pad | component
    kind: str = "unknown"        # mounting | plated | hole
    edge_clearance_mm: float | None = None
    outside_board: bool | None = None


def parse_hole(raw: Any) -> tuple[float | None, str | None]:
    """`getState_Hole()` 返回 ['ROUND', 直径] / ['SLOT', 宽, 高] / null。

    尺寸是**原始单位（mil）**，换算交给调用方 —— 和叠层那条规矩一致。
    """
    if not raw:
        return None, None
    if isinstance(raw, (list, tuple)):
        if not raw:
            return None, None
        shape = str(raw[0]).upper() if not isinstance(raw[0], (int, float)) else None
        for v in raw[1:]:
            if isinstance(v, (int, float)):
                return float(v), shape
        return None, shape
    if isinstance(raw, dict):
        shape = raw.get("shape") or raw.get("type")
        for key in ("diameter", "size", "width"):
            if isinstance(raw.get(key), (int, float)):
                return float(raw[key]), shape
    if isinstance(raw, (int, float)):
        return float(raw), None
    return None, None


def pad_diameter(raw: Any) -> float | None:
    """焊盘外形 -> 代表直径（原始单位）。['ELLIPSE', w, h] 取较大边。"""
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        nums = [v for v in raw[1:] if isinstance(v, (int, float))]
        if nums:
            return float(max(nums))
    if isinstance(raw, dict):
        nums = [raw.get(k) for k in ("width", "height", "diameter", "size")
                if isinstance(raw.get(k), (int, float))]
        if nums:
            return float(max(nums))
    return None


def classify_hole(plated: bool, net: str | None, has_component: bool) -> str:
    """
    孔的三分类。判据只有「金属化 / 有没有网络 / 是不是器件上的焊盘」，
    不猜用途 —— 但这些字段足以把安装孔从「过孔式焊盘」里摘出来：
      - 器件焊盘         -> component（不是板级结构孔）
      - 金属化或有网络   -> plated（电连接孔，钻孔规则归 DFM）
      - 非金属化且无网络 -> mounting（结构孔，这是 E4 的主角）
    """
    if has_component:
        return "component"
    if plated or (net or "").strip():
        return "plated"
    return "mounting"


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------

@dataclass
class MechFinding:
    code: str
    severity: str          # serious | general | notice
    text: str
    refs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity,
                "text": self.text, "refs": list(self.refs)}


def summarize(loops: list[list[Point]], leftovers: list[tuple[Point, Point]],
              raw_outline_count: int, arcs: int, holes: list[Hole],
              connectors: list[dict], outline_missing_reason: str | None) -> dict:
    """
    把几何事实压成 extract.json 的 `mech` 段 + 发现清单。

    发现清单的措辞原则：**只报能站住的话**。
    「孔距板边 0.3 mm，低于常用工艺下限 0.5 mm」是事实 + 参照；
    「违反 DFM 规则」不是 —— 那是官方引擎的判定权。
    """
    findings: list[MechFinding] = []
    box = bbox(loops)
    outline: dict = {
        "found": bool(loops) or raw_outline_count > 0,
        "primitives": raw_outline_count,
        "arc_segments": arcs,
        "loops": len(loops),
        "closed": bool(loops),
        "unclosed_segments": len(leftovers),
        "approx": None,
        "layer": LAYER_BOARD_OUTLINE,
    }

    if not raw_outline_count:
        outline["reason"] = outline_missing_reason or "板框层（11）上没有任何图元"
        findings.append(MechFinding(
            "outline_missing", "serious",
            "板框层上没有图元：无法确定外形尺寸，也无法报价与拼板。"))
    elif not loops:
        findings.append(MechFinding(
            "outline_open", "serious",
            f"板框有 {raw_outline_count} 条线段但接不成闭合环（{len(leftovers)} 段游离）："
            f"外形不封闭，铣边与拼板都会出问题。"))

    if box:
        (x0, y0), (x1, y1) = box
        outline.update({
            "bbox_mm": {"x_min": round(x0, 4), "y_min": round(y0, 4),
                        "x_max": round(x1, 4), "y_max": round(y1, 4)},
            "width_mm": round(x1 - x0, 4),
            "height_mm": round(y1 - y0, 4),
            "area_mm2": round(sum(polygon_area(l) for l in loops), 3),
            "vertex_count": sum(len(l) for l in loops),
        })
        outline["origin_mm"] = {"x": round(x0, 4), "y": round(y0, 4)}
    if arcs:
        outline["approx"] = (f"板框含 {arcs} 段圆弧，按端点折线近似："
                             f"宽高不受影响，面积为近似值（略大）")

    if len(loops) > 1:
        findings.append(MechFinding(
            "outline_multi_loop", "notice",
            f"板框有 {len(loops)} 个闭合环：若其中有内框（开槽），确认铣槽工艺；"
            f"若只是画了多余矩形，会造成误铣。"))

    # ---- 孔 ----
    main_loop = max(loops, key=polygon_area) if loops else None
    hole_docs: list[dict] = []
    for h in holes:
        rec = {
            "designator": h.designator,
            "x_mm": None if h.x_mm is None else round(h.x_mm, 4),
            "y_mm": None if h.y_mm is None else round(h.y_mm, 4),
            "drill_mm": None if h.drill_mm is None else round(h.drill_mm, 4),
            "pad_mm": None if h.pad_mm is None else round(h.pad_mm, 4),
            "plated": h.plated,
            "net": h.net or None,
            "kind": h.kind,
            "layer": h.layer,
            "source": h.source,
        }
        if main_loop and h.x_mm is not None and h.y_mm is not None:
            d = dist_point_to_loop((h.x_mm, h.y_mm), main_loop)
            inside = point_in_polygon((h.x_mm, h.y_mm), main_loop)
            rec["outside_board"] = not inside
            if d is not None:
                # 焊盘外缘到板边的距离才是工艺关心的：孔心距离减去半径
                edge = d - (h.pad_mm or h.drill_mm or 0) / 2.0
                rec["edge_clearance_mm"] = round(edge, 4)
                h.edge_clearance_mm = edge
            h.outside_board = not inside
        hole_docs.append(rec)

    mounting = [h for h in holes if h.kind == "mounting"]
    for h, rec in zip(holes, hole_docs):
        if h.kind not in ("mounting", "hole"):
            continue
        name = h.designator or "未命名孔"
        if h.outside_board:
            findings.append(MechFinding(
                "hole_outside_board", "serious",
                f"{name} 的孔心落在板框外：这个孔钻不出来。", [name]))
        elif h.edge_clearance_mm is not None and h.edge_clearance_mm < EDGE_CLEARANCE_FLOOR_MM:
            findings.append(MechFinding(
                "hole_near_edge", "serious",
                f"{name} 焊盘外缘距板边 {h.edge_clearance_mm:.2f} mm，"
                f"低于常用工艺下限 {EDGE_CLEARANCE_FLOOR_MM} mm：铣边容易削到孔壁。", [name]))

    if loops and not mounting:
        findings.append(MechFinding(
            "no_mounting_hole", "notice",
            "板上没有非金属化安装孔：若该板靠连接器或外壳卡扣固定，可忽略；"
            "若有螺钉固定要求，说明孔没放或放成了金属化焊盘。"))

    # ---- 连接器 ----
    conn_docs: list[dict] = []
    for c in connectors:
        nets = [n for n in (c.get("nets") or []) if n]
        rec = {
            "designator": c.get("designator"),
            "footprint": c.get("footprint") or None,
            "pins": c.get("pins"),
            "connected_pins": len([n for n in (c.get("pad_nets") or []) if n]),
            "nets": nets,
            "x_mm": None if c.get("x_mm") is None else round(c["x_mm"], 4),
            "y_mm": None if c.get("y_mm") is None else round(c["y_mm"], 4),
            "rotation": c.get("rotation"),
        }
        if main_loop and c.get("x_mm") is not None and c.get("y_mm") is not None:
            d = dist_point_to_loop((c["x_mm"], c["y_mm"]), main_loop)
            if d is not None:
                rec["center_to_edge_mm"] = round(d, 4)
        if rec["connected_pins"] == 0:
            findings.append(MechFinding(
                "connector_unconnected", "notice",
                f"连接器 {rec['designator']} 没有任何引脚连到网络：可能是漏连，"
                f"也可能只是机械件。", [str(rec["designator"])]))
        conn_docs.append(rec)

    if loops and not connectors:
        findings.append(MechFinding(
            "no_connector", "notice",
            "板上没有识别到连接器：若靠焊盘/排针外接，可忽略；"
            "若应有对外接口，说明连接器没放或封装没被识别成连接器。"))

    return {
        "outline": outline,
        "holes": hole_docs,
        "connectors": conn_docs,
        "_counts": {
            "holes": len(holes),
            "mounting_holes": len(mounting),
            "connectors": len(connectors),
        },
        "findings": [f.to_dict() for f in findings],
        "_note": ("板框/孔的几何事实来自图元本身；findings 是参照常用工艺下限的提示，"
                  "不是 DFM 判定 —— 判定权在官方 checkDfm（E5）。"),
    }
