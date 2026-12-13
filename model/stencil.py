"""
钢网开口与面积比（IPC-7525）
============================

贴片良率有一半栽在钢网上：开口太小时锡膏下不去（少锡/虚焊），
太大时连锡/立碑。判据是**面积比**和**宽厚比**：

    面积比 AR = 开口面积 / (开口周长 × 钢网厚度)     要求 ≥ 0.66
    宽厚比  = 开口短边 / (2 × 钢网厚度)              要求 ≥ 1.5

这两个数只依赖「开口尺寸 + 钢网厚度」，不需要板厂配合，所以能在下单前算出来。

三件必须说清的事：

1. **钢网厚度是我给的假设，不是板数据。** 平台里没有钢网厚度这一项。
   默认取 0.12 mm（0603/0805 混排最常用的厚度），任何结论都要标明用的是它。
   改厚度重算就能看到「减薄能不能救」，这是最有用的一个动作。

2. **助焊扩展可能是哨兵值。** 实测 555 原板上 U1 的 8 个焊盘读到
   `topPasteMask = -3937`（mil，= -100 mm）。按数值用会把开口算成负数。
   `model/rules.py: sane_expansion` 有同样的阈值；这里再兜一次，
   因为焊盘上的值和规则集里的值不是同一条路径来的。

3. **算不出来就说算不出来。** 多边形焊盘（POLYGON）面积要按顶点积分，
   这里不硬算，标 `shape_unsupported` 并按外接矩形给一个保守估计，
   同时在 warnings 里点名 —— 让读者知道这个数不能当准。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from model.units import to_mm

# 钢网厚度默认值（mm）。工艺参数，不是板数据 —— 报告里必须标注。
DEFAULT_THICKNESS_MM = 0.12

# IPC-7525 的判定下限
MIN_AREA_RATIO = 0.66
MIN_ASPECT_RATIO = 1.5

# 与 model/rules.py 的 EXPANSION_SENTINEL_MM 一致：超过 1 mm 的扩展量按哨兵处理
SENTINEL_MM = 1.0

# 层号 -> 面（实测 1=Top、12=Bottom）
FACE = {1: "T", 2: "T", 12: "B", 15: "B"}


def clean_expansion_mil(v) -> float | None:
    """mil 口径的扩展值清洗。哨兵 / 非数 / 荒谬量级一律 None（= 1:1 开口）。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if abs(to_mm(f, "mil")) > SENTINEL_MM:
        return None
    return f


def shape_metrics(shape: list | None, expand_mil: float = 0.0) -> dict | None:
    """把一个焊盘形状 + 扩展量算成 (开口宽, 开口高, 面积, 周长)，单位 mm。

    `expand_mil` 是**每边**扩展量（与平台字段含义一致），所以宽度加 2 倍。
    """
    if not shape or not isinstance(shape, list):
        return None
    kind = str(shape[0] or "").upper()
    try:
        w = to_mm(float(shape[1]), "mil")
        h = to_mm(float(shape[2]), "mil") if len(shape) > 2 else w
    except (TypeError, ValueError, IndexError):
        return None
    if not w or not h:
        return None

    w += 2 * to_mm(expand_mil, "mil")
    h += 2 * to_mm(expand_mil, "mil")
    if w <= 0 or h <= 0:
        return None

    if kind == "RECT":
        r = 0.0
        if len(shape) > 3:
            try:
                r = max(0.0, to_mm(float(shape[3]), "mil"))
            except (TypeError, ValueError):
                r = 0.0
        r = min(r, min(w, h) / 2)
        area = w * h - (4 - math.pi) * r * r
        perim = 2 * (w + h) - 8 * r + 2 * math.pi * r
        short = min(w, h)
        return {"kind": "RECT", "w": w, "h": h, "area": area, "perimeter": perim,
                "short": short, "supported": True}

    if kind in ("ELLIPSE", "CIRCLE"):
        # 平台目前用 ELLIPSE 表达圆/椭圆；CIRCLE 一并接住，
        # 否则会掉到末尾的「多边形按外接矩形估」分支，面积偏大约 27%。
        if abs(w - h) < 1e-9:                       # 正圆
            area = math.pi * (w / 2) ** 2
            perim = math.pi * w
        else:                                        # 椭圆（Ramanujan 近似）
            a, b = w / 2, h / 2
            area = math.pi * a * b
            perim = math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b)))
        return {"kind": "ELLIPSE" if abs(w - h) > 1e-9 else "CIRCLE",
                "w": w, "h": h, "area": area, "perimeter": perim,
                "short": min(w, h), "supported": True}

    if kind in ("OVAL", "OBLONG"):                   # 胶囊形
        short, long_ = min(w, h), max(w, h)
        area = (long_ - short) * short + math.pi * (short / 2) ** 2
        perim = 2 * (long_ - short) + math.pi * short
        return {"kind": "OVAL", "w": w, "h": h, "area": area, "perimeter": perim,
                "short": short, "supported": True}

    if kind == "NGON":
        # 正则多边形：用外接圆直径近似（保守，标成不支持精确）
        d = max(w, h)
        area = math.pi * (d / 2) ** 2 * 0.8
        perim = math.pi * d * 0.9
        return {"kind": "NGON", "w": w, "h": h, "area": area, "perimeter": perim,
                "short": min(w, h), "supported": False}

    # POLYGON 及其它：按外接矩形给保守值，明确标 unsupported
    return {"kind": kind or "?", "w": w, "h": h, "area": w * h, "perimeter": 2 * (w + h),
            "short": min(w, h), "supported": False}


@dataclass
class StencilRow:
    pad_id: str
    designator: str          # 所属器件（孤立焊盘为 ""）
    pad_number: str
    face: str
    w_mm: float
    h_mm: float
    area_ratio: float
    aspect_ratio: float
    paste_expansion_mil: float | None
    shape: str
    supported: bool

    @property
    def verdict(self) -> str:
        if not self.supported:
            return "shape_unsupported"
        if self.area_ratio < MIN_AREA_RATIO:
            return "area_ratio_low"
        if self.aspect_ratio < MIN_ASPECT_RATIO:
            return "aspect_ratio_low"
        return "ok"

    def to_doc(self) -> dict:
        return {
            "padId": self.pad_id,
            "designator": self.designator,
            "padNumber": self.pad_number,
            "face": self.face,
            "openingMm": [round(self.w_mm, 4), round(self.h_mm, 4)],
            "areaRatio": round(self.area_ratio, 4),
            "aspectRatio": round(self.aspect_ratio, 4),
            "pasteExpansionMil": self.paste_expansion_mil,
            "shape": self.shape,
            "verdict": self.verdict,
        }


@dataclass
class Stencil:
    thickness_mm: float
    rows: list[StencilRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def by_verdict(self) -> dict[str, list[StencilRow]]:
        out: dict[str, list[StencilRow]] = {}
        for r in self.rows:
            out.setdefault(r.verdict, []).append(r)
        return out

    def suggest_thickness(self) -> float | None:
        """为「面积比不达标」的那批开口反推一个够用的钢网厚度。

        给出这个数比说「钢网太厚」有用得多：0.10 和 0.08 是两个不同的采购项。
        """
        bad = [r for r in self.rows if r.verdict == "area_ratio_low" and r.supported]
        if not bad:
            return None
        # AR = A/(P·T) ≥ 0.66  =>  T ≤ A/(P·0.66)
        need = []
        for r in bad:
            if r.area_ratio <= 0:
                continue
            # 用当前 AR 反推：AR_now = A/(P·T_now) => A/P = AR_now·T_now
            ap = r.area_ratio * self.thickness_mm
            need.append(ap / MIN_AREA_RATIO)
        return round(min(need), 4) if need else None

    def to_doc(self) -> dict:
        counts = {k: len(v) for k, v in self.by_verdict().items()}
        return {
            "thicknessMm": self.thickness_mm,
            "thicknessAssumed": True,
            "thresholds": {"areaRatio": MIN_AREA_RATIO, "aspectRatio": MIN_ASPECT_RATIO},
            "counts": counts,
            "suggestedThicknessMm": self.suggest_thickness(),
            "rows": [r.to_doc() for r in self.rows],
            "warnings": self.warnings,
            "_caveats": [
                "钢网厚度是假设值（平台无此数据），改厚度会改变面积比结论。",
                "面积比/宽厚比按 IPC-7525 判据；形状不支持的焊盘只给保守估计。",
            ],
        }


def build(pads: list[dict] | None, pad_owner: dict | None = None,
          thickness_mm: float = DEFAULT_THICKNESS_MM) -> Stencil:
    """焊盘列表 -> 钢网表。

    `pad_owner` 是 {pad_id: 位号}，用来把开口归到器件上（排查时按位号找快得多）。
    只取顶层/底层的贴片焊盘：插件焊盘没有钢网开口，不该出现在这张表里。
    """
    st = Stencil(thickness_mm=thickness_mm)
    if not pads:
        st.warnings.append("载荷里没有焊盘，钢网表为空")
        return st
    pad_owner = pad_owner or {}

    sentinel_hits = 0
    for p in pads:
        if not isinstance(p, dict):
            continue
        face = FACE.get(int(p.get("layer") or 1))
        if face is None:
            continue
        hole = p.get("hole")
        if hole and isinstance(hole, list) and len(hole) > 1 and hole[1]:
            continue                                    # 插件焊盘：无钢网开口
        mask = p.get("mask") or {}
        raw_ext = mask.get(f"topPasteMask" if face == "T" else "bottomPasteMask")
        ext = clean_expansion_mil(raw_ext)
        if ext is None and raw_ext not in (None, 0, 0.0):
            sentinel_hits += 1

        m = shape_metrics(p.get("pad"), ext or 0.0)
        if not m:
            continue
        t = thickness_mm
        ar = m["area"] / (m["perimeter"] * t) if m["perimeter"] > 0 else 0.0
        asp = m["short"] / (2 * t)

        st.rows.append(StencilRow(
            pad_id=str(p.get("id") or ""),
            designator=pad_owner.get(str(p.get("id")), ""),
            pad_number=str(p.get("padNumber") or ""),
            face=face,
            w_mm=m["w"], h_mm=m["h"],
            area_ratio=ar, aspect_ratio=asp,
            paste_expansion_mil=ext,
            shape=m["kind"],
            supported=m["supported"],
        ))

    if sentinel_hits:
        st.warnings.append(
            f"{sentinel_hits} 个焊盘的助焊扩展是哨兵值（量级远超 1 mm），"
            f"已按「开口 = 焊盘尺寸」计算 —— 这个假设会让小焊盘的开口偏大。")

    bad = [r for r in st.rows if r.verdict.startswith("area") or r.verdict.startswith("aspect")]
    if bad:
        sug = st.suggest_thickness()
        tip = f"；把钢网减薄到 {sug} mm 可以救回这些开口" if sug else ""
        st.warnings.append(
            f"{len(bad)} 个焊盘的开口面积比/宽厚比不达标（IPC-7525）{tip}。"
            f"签核前要么缩开口（通常缩到 90%），要么减薄钢网。")
    unsupported = [r for r in st.rows if not r.supported]
    if unsupported:
        st.warnings.append(
            f"{len(unsupported)} 个焊盘是多边形/非常规形状，面积比按外接矩形估的，只能当参考。")
    return st


def to_csv(st: Stencil) -> str:
    head = ["PadId", "Designator", "Pad", "Face", "W(mm)", "H(mm)",
            "AreaRatio", "AspectRatio", "Expansion(mil)", "Shape", "Verdict"]
    rows = [",".join(head)]
    for r in st.rows:
        rows.append(",".join([
            r.pad_id, r.designator, r.pad_number, r.face,
            f"{r.w_mm:.4f}", f"{r.h_mm:.4f}",
            f"{r.area_ratio:.4f}", f"{r.aspect_ratio:.4f}",
            "" if r.paste_expansion_mil is None else f"{r.paste_expansion_mil:g}",
            r.shape, r.verdict,
        ]))
    return "\n".join(rows) + "\n"
