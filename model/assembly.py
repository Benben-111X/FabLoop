"""
二维器件干涉（焊盘包络）/ 2D placement collision
================================================

结构干涉有三类，这里只做**能算得准**的：

1. **焊盘包络相交**：两个器件的焊盘外接矩形重叠 → 至少有一个件的焊盘被压住。
   用焊盘而不是器件本体，因为载荷里只有焊盘几何（``pad: ["RECT", w, h, r]``）；
   器件本体高度、丝印外框、3D 模型都不在载荷里。
2. **压安装孔**：焊盘包络盖住孔心 → 贴片后孔被锡/器件堵住，或螺丝拧不进去。
3. **三维高度干涉 / 外壳配合**：**不做**。需要器件高度与外壳模型，载荷里都没有。
   这条必须写进产物，否则「结构干涉已检查」会被读成「结构没问题」。

于是这里的措辞只能是「疑似」：包络相交不等于真的干涉 —— 两个 0603 贴得近，
焊盘包络可能相交而本体并不碰。定性得回 EDA 里看 3D 装配。

与项目其它预检一致的三条约束：

- **不做合格判定**。产出的是 ``conflicts``，不是 ``issues``；不进评分、不进门槛，
  除非调用方显式设闸。
- **缺数据就说缺**。有 ``pinsByComponent`` 就用它，没有就用焊盘 id 前缀兜底并在
  ``warnings`` 里写明；两者都没有则 ``available=false``，绝不返回「无干涉」。
- **单位只走 units.py**。载荷是 mil，输出一律 mm（``tests/test_units.py`` 会 grep 裸系数）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from model.centroid import FACE
from model.units import to_mm

SCHEMA = "fabiloop.assembly/1"

# 两个包络重叠小于这个面积就当边缘相接，不报（0.01 mm² ≈ 一条丝印线的宽度）
MIN_OVERLAP_MM2 = 0.01

CAVEATS = (
    "包络 = 该器件全部焊盘的外接矩形，不是器件本体：本体可能比包络大（如电感/连接器外壳），"
    "也可能比包络小。",
    "旋转按 0/90/180/270 与任意角度都计算（用旋转后矩形的最小外接框），"
    "非正交角度偏保守，会更容易报重叠。",
    "焊盘的 ``rotation`` 按**绝对角度**处理（与 ``tools/extract_comp.js`` 的导出一致）；"
    "若换厂商载荷给的是相对器件角度，包络会偏小。",
    "**不含三维干涉**：器件高度、上下层叠放、外壳/结构件配合都不在本模块能力内。",
    "相邻包络相交只说明「需要有人看一眼」，不构成「板子做不出来」的判定。",
)


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


def _half_extent(w_mm: float, h_mm: float, rot_deg: float) -> tuple[float, float]:
    """旋转后矩形的最小外接框半宽/半高。"""
    t = math.radians(float(rot_deg or 0.0) % 180.0)
    c, s = abs(math.cos(t)), abs(math.sin(t))
    return (w_mm * c + h_mm * s) / 2.0, (w_mm * s + h_mm * c) / 2.0


def _pad_size_mm(pad: dict) -> tuple[float, float] | None:
    """``pad: ["RECT"|"OVAL"|"ELLIPSE", w, h, r]``，w/h 单位 mil。

    三种形状都按 w×h 外接框处理：椭圆与长圆都不超出这个框，
    对「是否相交」这个问题足够，不必引入形状求交。
    """
    arr = pad.get("pad")
    if not isinstance(arr, (list, tuple)) or len(arr) < 3:
        return None
    w, h = _num(arr[1]), _num(arr[2])
    if w is None or h is None or w <= 0 or h <= 0:
        return None
    return to_mm(w, "mil"), to_mm(h, "mil")


@dataclass
class Box:
    """一个器件的焊盘包络（轴对齐，单位 mm）。"""

    designator: str
    face: str
    x0: float
    y0: float
    x1: float
    y1: float
    pads: int = 0
    tht: bool = False

    @property
    def w(self) -> float:
        return round(self.x1 - self.x0, 4)

    @property
    def h(self) -> float:
        return round(self.y1 - self.y0, 4)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2)

    def overlap_area(self, other: Box) -> float:
        ix = min(self.x1, other.x1) - max(self.x0, other.x0)
        iy = min(self.y1, other.y1) - max(self.y0, other.y0)
        return round(ix * iy, 4) if ix > 0 and iy > 0 else 0.0

    def covers(self, x: float, y: float, margin: float = 0.0) -> bool:
        return (self.x0 - margin <= x <= self.x1 + margin
                and self.y0 - margin <= y <= self.y1 + margin)

    def to_doc(self) -> dict:
        return {
            "designator": self.designator,
            "face": self.face,
            "x0_mm": round(self.x0, 4), "y0_mm": round(self.y0, 4),
            "x1_mm": round(self.x1, 4), "y1_mm": round(self.y1, 4),
            "w_mm": self.w, "h_mm": self.h,
            "pads": self.pads,
            "tht": self.tht,
        }


@dataclass
class Conflict:
    kind: str                 # overlap / hole / outside
    a: str
    b: str = ""
    value_mm: float | None = None
    detail: str = ""
    severity: str = "needs_human"

    def to_doc(self) -> dict:
        return {
            "kind": self.kind,
            "a": self.a,
            "b": self.b,
            "value_mm": None if self.value_mm is None else round(self.value_mm, 4),
            "severity": self.severity,
            "detail": self.detail,
            "_source": "fabloop_assembly",
        }


def _associate(payload: dict) -> tuple[dict[str, list[str]], str]:
    """器件位号 -> 焊盘 id 列表。返回 (映射, 关联方式说明)。"""
    pads = payload.get("pads") or []
    by_comp = payload.get("pinsByComponent") or {}
    known = {str(p.get("id")) for p in pads if isinstance(p, dict) and p.get("id")}

    if isinstance(by_comp, dict) and by_comp:
        mapping: dict[str, list[str]] = {}
        for desig, pins in by_comp.items():
            ids = [str(p.get("id")) for p in (pins or [])
                   if isinstance(p, dict) and str(p.get("id")) in known]
            if ids:
                mapping[str(desig)] = ids
        if mapping:
            return mapping, "pinsByComponent"

    # 兜底：焊盘 id 以器件 id 为前缀（抽取器就是这么拼的），prefix 取最长的那个匹配
    comps = [c for c in (payload.get("components") or []) if isinstance(c, dict)]
    mapping = {}
    for comp in comps:
        cid = str(comp.get("id") or "")
        if not cid:
            continue
        ids = [str(p.get("id")) for p in pads
               if isinstance(p, dict) and str(p.get("id") or "").startswith(cid)]
        if ids:
            desig = str(comp.get("designator") or "?")
            mapping[desig] = ids
    return mapping, "pad-id-prefix"


def outline_from_mech(mech: dict) -> tuple[tuple[float, float, float, float] | None, str]:
    """extract.json 的 ``mech`` 段 -> (板框, 说明)。

    优先用平台给的 ``outline.bbox_mm``。没有 bbox 时退化成「从 (0,0) 起算」——
    这是**假设**，不是事实：坐标若以板中心为原点，所有器件都会被判出界。
    所以第二种情况必须返回一句说明，由调用方打进产物。
    """
    mech = mech or {}
    bbox = (mech.get("outline") or {}).get("bbox_mm") or {}
    keys = ("x_min", "y_min", "x_max", "y_max")
    if all(isinstance(bbox.get(k), (int, float)) for k in keys):
        return (float(bbox["x_min"]), float(bbox["y_min"]),
                float(bbox["x_max"]), float(bbox["y_max"])), ""

    w, h = mech.get("board_w"), mech.get("board_h")
    if isinstance(w, (int, float)) and isinstance(h, (int, float)):
        return ((0.0, 0.0, float(w), float(h)),
                "案例没有板框 bbox，出界按原点 (0,0) 起算（假设）；"
                "若该板坐标以板中心为原点，会误报出界")
    return None, "案例没有板框尺寸，出板框检查已跳过"


def boxes(payload: dict) -> tuple[list[Box], list[str], str]:
    """载荷 -> (包络列表, 警告, 关联方式)。顺序按位号排序，保证可复现。"""
    comps = [c for c in (payload.get("components") or []) if isinstance(c, dict)]
    pads = [p for p in (payload.get("pads") or []) if isinstance(p, dict)]
    warnings: list[str] = []
    if not comps:
        return [], ["载荷里没有器件"], "none"
    if not pads:
        return [], ["载荷里没有焊盘，算不出包络"], "none"

    mapping, how = _associate(payload)
    index = {str(p.get("id")): p for p in pads if p.get("id")}

    out: list[Box] = []
    for comp in comps:
        desig = str(comp.get("designator") or "?").strip() or "?"
        ids = mapping.get(desig) or []
        if not ids:
            warnings.append(f"{desig} 没有可关联的焊盘，未参与干涉检查")
            continue

        pts: list[tuple[float, float, float, float]] = []
        has_hole = False
        for pid in ids:
            pad = index.get(pid)
            if pad is None:
                continue
            x, y = _num(pad.get("x_mil")), _num(pad.get("y_mil"))
            size = _pad_size_mm(pad)
            if x is None or y is None or size is None:
                continue
            hw, hh = _half_extent(size[0], size[1], pad.get("rotation") or 0.0)
            cx, cy = to_mm(x, "mil"), to_mm(y, "mil")
            pts.append((cx - hw, cy - hh, cx + hw, cy + hh))
            has_hole = has_hole or bool(pad.get("hole"))

        if not pts:
            warnings.append(f"{desig} 的焊盘缺坐标或尺寸，未参与干涉检查")
            continue

        out.append(Box(
            designator=desig,
            face=FACE.get(int(comp.get("layer") or 1), "?"),
            x0=min(p[0] for p in pts), y0=min(p[1] for p in pts),
            x1=max(p[2] for p in pts), y1=max(p[3] for p in pts),
            pads=len(pts), tht=has_hole,
        ))

    out.sort(key=lambda b: b.designator)
    if how == "pad-id-prefix":
        warnings.append("载荷缺 pinsByComponent，焊盘按 id 前缀关联到器件（兜底，可能漏件）")
    return out, warnings, how


def find(boxes_: list[Box], holes: list[dict] | None = None,
         outline: tuple[float, float, float, float] | None = None
         ) -> list[Conflict]:
    """找三类二维问题。顺序固定（kind → 位号），便于比对与快照。"""
    conflicts: list[Conflict] = []

    # 1) 同面器件包络相交
    for i, a in enumerate(boxes_):
        for b in boxes_[i + 1:]:
            if a.face != b.face:
                continue                      # 一顶一底不算二维干涉
            area = a.overlap_area(b)
            if area > MIN_OVERLAP_MM2:
                conflicts.append(Conflict(
                    kind="overlap", a=a.designator, b=b.designator, value_mm=area,
                    detail=(f"{a.designator} 与 {b.designator} 的焊盘包络重叠 "
                            f"{area:.3f} mm²（{a.face} 面）")))

    # 2) 器件压安装孔
    for hole in (holes or []):
        if not isinstance(hole, dict):
            continue
        x, y = _num(hole.get("x")), _num(hole.get("y"))
        drill = _num(hole.get("drill"))
        if x is None or y is None or not drill:
            continue
        ref = str(hole.get("ref") or f"({x:.2f},{y:.2f})")
        for box in boxes_:
            if box.covers(x, y, margin=drill / 2):
                conflicts.append(Conflict(
                    kind="hole", a=box.designator, b=ref, value_mm=drill,
                    detail=(f"{box.designator} 的焊盘包络盖住孔 {ref}"
                            f"（Φ{drill:.2f} mm），孔心在包络内")))

    # 3) 器件出板框
    if outline:
        ox0, oy0, ox1, oy1 = outline
        for box in boxes_:
            out = (box.x0 < ox0 or box.y0 < oy0 or box.x1 > ox1 or box.y1 > oy1)
            if out:
                conflicts.append(Conflict(
                    kind="outside", a=box.designator,
                    detail=(f"{box.designator} 的焊盘包络超出板框 "
                            f"[{ox0:.2f},{oy0:.2f}]–[{ox1:.2f},{oy1:.2f}] mm"),
                    severity="serious"))

    order = {"outside": 0, "overlap": 1, "hole": 2}
    conflicts.sort(key=lambda c: (order.get(c.kind, 9), c.a, c.b))
    return conflicts


def analyze(payload: dict | None, holes: list[dict] | None = None,
            outline: tuple[float, float, float, float] | None = None) -> dict:
    """载荷 -> JSON 可写的文档。没有数据时 ``available=false``，不说「无干涉」。"""
    payload = payload if isinstance(payload, dict) else {}
    bs, warnings, how = boxes(payload)

    if not bs:
        reason = warnings[0] if warnings else "载荷为空"
        return {
            "schema": SCHEMA,
            "available": False,
            "reason": reason,
            "method": how,
            "boxes": [],
            "conflicts": [],
            "warnings": warnings,
            "_caveats": list(CAVEATS),
        }

    conflicts = find(bs, holes=holes, outline=outline)
    if outline is None:
        warnings.append("未提供板框，出板框检查已跳过（不是「没出界」）")

    return {
        "schema": SCHEMA,
        "available": True,
        "reason": "",
        "method": how,
        "boxes": [b.to_doc() for b in bs],
        "conflicts": [c.to_doc() for c in conflicts],
        "warnings": warnings,
        "_caveats": list(CAVEATS),
    }
