"""
BOM —— 从器件清单合并出「买什么、买几个」
=========================================

数据全部来自 `pcb_PrimitiveComponent`（实测字段见 tools/extract_comp.js）：
位号、层、坐标、旋转、`AddIntoBom`、制造商/供应商料号、以及 otherProperty 里的
`Value` / `LCSC Part Name` / `JLCPCB Part Class`。

三个坑，都不是猜的：

1. **`getState_Name()` 不是值。** 实测 11 个器件里，返回 `={Value}` 的有 5 个、
   `={Manufacturer Part}` 的有 6 个 —— 全是表达式占位符。拿它当 Comment 列，
   整张 BOM 会写满 "={Value}"，而导出的 CSV 看起来完全正常。
   所以这里只认 `otherProperty['Value']`。

2. **`AddIntoBom = false` 的器件不进 BOM，但不能消失。** 螺丝孔、测试点、
   标记用的器件常常这样设置。直接把它们从列表里过滤掉，读者会以为「板上只有 9 个件」。
   所以它们进 `excluded` 段，报告里单列。

3. **基础库/扩展库决定上料费。** `JLCPCB Part Class` 实测有 `Basic Part` /
   `Extended Part` 两种；扩展库每个型号另收上料费。这一列必须留着，
   否则算出来的成本会漏掉一笔。

合并规则：**同 Value + 同封装 + 同料号** 才算一个 BOM 行。
只按 Value 合并会把 0603 和 0805 的 10k 电阻合成一行，采购照着买会买错封装。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 层号 -> 面。实测：1 = Top，12 = Bottom（与 `TPCB_LayersOfComponent` 一致）
LAYER_NAMES = {1: "Top", 12: "Bottom", 2: "Top", 15: "Bottom"}

BASIC = "Basic Part"
EXTENDED = "Extended Part"


def layer_name(layer: int | None) -> str:
    if layer is None:
        return "?"
    return LAYER_NAMES.get(int(layer), f"L{layer}")


@dataclass
class BomLine:
    comment: str            # 人看的那一列（Value）
    footprint: str
    designators: list[str]
    layer: str
    manufacturer_part: str
    manufacturer: str
    supplier_part: str
    supplier: str
    part_class: str
    datasheet: bool

    @property
    def qty(self) -> int:
        return len(self.designators)

    @property
    def is_extended(self) -> bool:
        return self.part_class == EXTENDED

    def to_row(self, no: int) -> list:
        return [no, self.qty, self.comment, " ".join(self.designators), self.footprint,
                self.comment, self.manufacturer_part, self.manufacturer,
                self.supplier_part, self.supplier]

    def to_doc(self) -> dict:
        return {
            "comment": self.comment,
            "footprint": self.footprint,
            "qty": self.qty,
            "designators": self.designators,
            "layer": self.layer,
            "manufacturerPart": self.manufacturer_part,
            "manufacturer": self.manufacturer,
            "supplierPart": self.supplier_part,
            "supplier": self.supplier,
            "partClass": self.part_class,
            "hasDatasheet": self.datasheet,
        }


@dataclass
class Bom:
    lines: list[BomLine] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)   # AddIntoBom=false
    warnings: list[str] = field(default_factory=list)

    @property
    def total_qty(self) -> int:
        return sum(l.qty for l in self.lines)

    @property
    def extended_count(self) -> int:
        return sum(1 for l in self.lines if l.is_extended)

    @property
    def basic_count(self) -> int:
        return sum(1 for l in self.lines if l.part_class == BASIC)

    def to_csv_rows(self) -> list[list]:
        head = ["No.", "Quantity", "Comment", "Designator", "Footprint", "Value",
                "Manufacturer Part", "Manufacturer", "Supplier Part", "Supplier",
                "Part Class"]
        rows = [head]
        for i, l in enumerate(self.lines, 1):
            rows.append(l.to_row(i) + [l.part_class])
        return rows

    def to_doc(self) -> dict:
        return {
            "lines": [l.to_doc() for l in self.lines],
            "excluded": self.excluded,
            "counts": {
                "lines": len(self.lines),
                "parts": self.total_qty,
                "basic": self.basic_count,
                "extended": self.extended_count,
            },
            "warnings": self.warnings,
            "_invariant": ("Comment 列只取 otherProperty.Value；getState_Name() 返回的是"
                           "`={Value}` 这类表达式，不能当值用。"),
        }


def _clean(v) -> str:
    return (v or "").strip() if isinstance(v, str) else ""


def build(components: list[dict] | None) -> Bom:
    """器件列表 -> BOM。列表为空时返回空 BOM 并说明（而不是抛错）。"""
    bom = Bom()
    comps = components or []
    if not comps:
        bom.warnings.append("载荷里没有器件（本板可能是纯机械件，或抽取未带 components 段）")
        return bom

    buckets: dict[tuple, BomLine] = {}
    for c in comps:
        if not isinstance(c, dict):
            continue
        desig = _clean(c.get("designator")) or "?"
        props = c.get("props") or {}
        value = _clean(props.get("value"))
        lcsc_name = _clean(props.get("lcscPartName"))
        fp = _clean((c.get("footprint") or {}).get("name"))
        mpn = _clean(c.get("manufacturerId"))
        mfr = _clean(c.get("manufacturer"))
        spn = _clean(c.get("supplierId"))
        sup = _clean(c.get("supplier"))
        pclass = _clean(props.get("partClass"))

        if c.get("addIntoBom") is False:
            bom.excluded.append({
                "designator": desig,
                "footprint": fp,
                "reason": "AddIntoBom=false（不进 BOM）",
                "value": value or lcsc_name,
            })
            continue

        # Comment 列：Value 优先，其次 LCSC 名称，都没有就明确写「未标注」。
        # 不许留空 —— 空 Comment 在贴片厂的系统里会被当成「不需要贴」。
        comment = value or lcsc_name
        if not comment:
            comment = "未标注"
            bom.warnings.append(f"{desig} 没有 Value 也没有 LCSC 名称，Comment 写成「未标注」")

        key = (comment, fp, mpn or spn)
        if key not in buckets:
            buckets[key] = BomLine(
                comment=comment, footprint=fp, designators=[],
                layer=layer_name(c.get("layer")),
                manufacturer_part=mpn, manufacturer=mfr,
                supplier_part=spn, supplier=sup,
                part_class=pclass, datasheet=bool(props.get("datasheet")),
            )
        line = buckets[key]
        line.designators.append(desig)
        # 同一行里可能混着 Top/Bottom（同一个件两面都有），这时标 Mixed
        ln = layer_name(c.get("layer"))
        if line.layer != ln and line.layer != "Mixed":
            line.layer = "Mixed"

    for l in buckets.values():
        l.designators.sort()
    bom.lines = sorted(buckets.values(), key=lambda l: (l.comment, l.footprint))

    # 扩展库统计：这是钱，单独提一句
    if bom.extended_count:
        bom.warnings.append(
            f"{bom.extended_count}/{len(bom.lines)} 个 BOM 行是扩展库（Extended Part），"
            f"贴片时按型号另收上料费；基础库只有 {bom.basic_count} 个。")
    return bom


def to_csv(bom: Bom) -> str:
    rows = bom.to_csv_rows()
    return "\n".join("\t".join("" if c is None else str(c) for c in r) for r in rows) + "\n"
