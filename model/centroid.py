"""
贴装坐标表（Centroid / Pick & Place）
=====================================

贴片厂要的东西只有五列：位号、X、Y、面、旋转。难的不是导出，是三件容易错的事：

1. **旋转对不上。** 平台给的角度可能是 -90.00000000000001，也可能是 270。
   直接写进 CSV 会出现负数角度，贴片机把件转错方向，而肉眼看板子是好的。
   这里统一规范化到 [0, 360) 并保留一位小数。
   **注意**：JLC 的旋转口径与 EDA 不完全一致（它有自己的元件校正表），
   本表输出的是**EDA 原值规范化后的结果**，没有做 JLC 口径换算 ——
   这一点必须写在产物里，否则等于给出一个看起来能用、实际会转错 90° 的表。

2. **插件件不能进 SMT 坐标文件。** 插件件由波峰焊/手工焊，进 SMT 表会让贴片厂
   去「贴」一个没有贴装面的元件。判据用焊盘有没有孔（`hole` 非空），
   而不是封装名 —— 封装名是给人看的，孔是物理事实。

3. **原点。** 平台坐标是相对设计原点的。JLC 接受设计原点，但要求能对上板框。
   所以这里同时输出板框 bbox，供下单时核对「坐标落在板内」。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from model.units import to_mm   # 换算只许走 units.py（test_units 会 grep 裸系数）

# 层号 -> 面（实测 1=Top、12=Bottom）
FACE = {1: "T", 2: "T", 12: "B", 15: "B"}


def normalize_rotation(deg: float | None) -> float:
    """规范化到 [0, 360)。1e-9 用来吃掉 -90.00000000000001 这种浮点残渣。"""
    if deg is None:
        return 0.0
    r = float(deg) % 360.0
    if abs(r - 360.0) < 1e-6:
        r = 0.0
    return round(r, 1)


@dataclass
class Placement:
    designator: str
    x_mm: float
    y_mm: float
    face: str
    rotation: float
    footprint: str
    is_tht: bool
    add_into_bom: bool

    def to_doc(self) -> dict:
        return {
            "designator": self.designator,
            "x_mm": self.x_mm,
            "y_mm": self.y_mm,
            "face": self.face,
            "rotation": self.rotation,
            "footprint": self.footprint,
            "isTHT": self.is_tht,
            "addIntoBom": self.add_into_bom,
        }


@dataclass
class Centroid:
    smt: list[Placement] = field(default_factory=list)
    tht: list[Placement] = field(default_factory=list)
    bbox_mm: dict | None = None
    warnings: list[str] = field(default_factory=list)

    def to_csv_rows(self) -> list[list]:
        rows = [["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]]
        for p in sorted(self.smt, key=lambda p: p.designator):
            rows.append([p.designator, f"{p.x_mm:.4f}", f"{p.y_mm:.4f}", p.face,
                         f"{p.rotation:.1f}"])
        return rows

    def to_doc(self) -> dict:
        return {
            "smt": [p.to_doc() for p in sorted(self.smt, key=lambda p: p.designator)],
            "tht": [p.to_doc() for p in sorted(self.tht, key=lambda p: p.designator)],
            "bboxMm": self.bbox_mm,
            "warnings": self.warnings,
            "_caveats": [
                "旋转是 EDA 原值规范化到 [0,360) 的结果，**未做 JLC 旋转口径换算**；"
                "下单前应用 JLC 的元件校正表核对方向标注（二极管/钽电容极性尤其）。",
                "坐标单位 mm，相对设计原点；请与 bboxMm 对照确认落在板内。",
            ],
        }


def _is_tht(desig: str, pins: list[dict] | None, footprint: str) -> tuple[bool, str]:
    """插件判定：焊盘有孔就是插件（物理事实优先于命名习惯）。"""
    for p in (pins or []):
        if isinstance(p, dict) and p.get("hole"):
            return True, "焊盘带孔"
    fp = (footprint or "").upper()
    if "-TH" in fp or "_TH" in fp or "THT" in fp:
        # 名字里带 TH 只作旁证，不作为唯一依据
        return True, "封装名含 TH（无焊盘数据可核）"
    return False, "焊盘无孔"


def build(components: list[dict] | None, pins_by_comp: dict | None = None,
          outline_bbox: dict | None = None) -> Centroid:
    c = Centroid()
    comps = components or []
    if not comps:
        c.warnings.append("载荷里没有器件，贴装表为空")
        return c
    pins_by_comp = pins_by_comp or {}

    for comp in comps:
        if not isinstance(comp, dict):
            continue
        desig = (comp.get("designator") or "").strip() or "?"
        fp = ((comp.get("footprint") or {}).get("name") or "").strip()
        x_mil, y_mil = comp.get("x_mil"), comp.get("y_mil")
        if x_mil is None or y_mil is None:
            c.warnings.append(f"{desig} 读不到坐标，未写入贴装表")
            continue

        tht, why = _is_tht(desig, pins_by_comp.get(desig), fp)
        p = Placement(
            designator=desig,
            x_mm=round(to_mm(float(x_mil), "mil"), 4),
            y_mm=round(to_mm(float(y_mil), "mil"), 4),
            face=FACE.get(int(comp.get("layer") or 1), "?"),
            rotation=normalize_rotation(comp.get("rotation")),
            footprint=fp,
            is_tht=tht,
            add_into_bom=comp.get("addIntoBom") is not False,
        )
        (c.tht if tht else c.smt).append(p)

    if c.tht:
        c.warnings.append(
            f"{len(c.tht)} 个插件件（{', '.join(p.designator for p in c.tht)}）"
            f"未写入 SMT 坐标表 —— 它们靠波峰焊/手工焊，贴片厂不该去「贴」。")

    if outline_bbox:
        # 传进来的 bbox 已经是 mm（extract.json 的 mech.outline.bbox_mm 就是 mm），
        # 这里不再换算 —— 换算两次是把板框缩小 39 倍的经典方式。
        c.bbox_mm = {k: round(float(v), 4) for k, v in outline_bbox.items()
                     if isinstance(v, (int, float))}
        xs = [p.x_mm for p in (c.smt + c.tht)]
        if xs and c.bbox_mm:
            x0, x1 = c.bbox_mm.get("x_min"), c.bbox_mm.get("x_max")
            y0, y1 = c.bbox_mm.get("y_min"), c.bbox_mm.get("y_max")
            if None not in (x0, x1, y0, y1):
                outside = [p.designator for p in (c.smt + c.tht)
                           if not (x0 - 0.01 <= p.x_mm <= x1 + 0.01
                                   and y0 - 0.01 <= p.y_mm <= y1 + 0.01)]
                if outside:
                    c.warnings.append(
                        f"{len(outside)} 个器件的坐标落在板框外（{', '.join(outside)}）："
                        f"要么是原点/镜像搞错，要么是真的放出去了。下单前必须查。")
    return c


def to_csv(c: Centroid) -> str:
    rows = c.to_csv_rows()
    return "\n".join(",".join(str(x) for x in r) for r in rows) + "\n"
