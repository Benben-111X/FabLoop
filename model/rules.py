"""
板厂规则集 —— 把「该修到多少」从我自己定的数换成板厂定的数
==========================================================

这一层是被一次打脸逼出来的。

上一轮我把走线从 0.080 mm 修到 4 mil（0.1016），自己的预检 0 条了，
报告写「已修复」。然后接上官方 DRC，它照样报 `copperThickness1oz`。
查规则集才发现：1oz 铜厚的**最小线宽是 0.127 mm（5 mil）**，
而我的「基准档下限 0.100」比板厂松了 0.027 —— 也就是说，
我修到的是「刚好过我自己这条线」，不是「过板厂这条线」。

结论很硬：**修复的目标值不能由我定。** 我的 baseline 只能当"没拿到规则集时的兜底"，
一旦读到规则集，目标就必须取板厂值（更严的那一个）。

规则集里读出来的东西（`getCurrentRuleConfiguration()`，实测）：

- `Physics.Track.copperThickness1oz.form.data.1.minValue` = 0.127  ← 最小线宽
- `Physics.Via Size.viaSize.form.viaOuterdiameterMin` = 0.5000    ← 过孔外径下限
- `Physics.Via Size.viaSize.form.viaInnerdiameterMin` = 0.3000    ← 过孔孔径下限
- `Spacing.Safe Spacing.copperThickness1oz.tables.1.content` = 下三角间距矩阵
- `Spacing.Other Spacing.otherClearance.hole2Hole` = 0.3000        ← 孔到孔
- `Expansion.Paste Mask Expansion.padToplayerExpansion` = 0       ← 钢网开口扩展
- `Expansion.Solder Mask Expansion.padToplayerExpansion` = 0.0508 ← 阻焊开窗扩展
- `...viaToplayerExpansion` = **负一英寸（-1000 mil）** ← 这是「不开窗」的哨兵，不是负扩展

最后一条是个陷阱：那个值正好是 -1 英寸，物理上不可能。读到这种量级的值
必须当成「没有开窗」，而不是「缩了一英寸」。同理，555 原板上 U1 的 8 个焊盘
读到 `topPasteMask = -3937`（mil，= -100 mm），也是哨兵。

还有一层要写在报告里：这套 JLCPCB 能力表里 `Copper Analysis`（含 Pad Hole Ring
最小孔环）、`Drill Hole Analysis`、`Silkscreen Analysis` 全是空数组 ——
**没配**。所以「官方 DRC 通过」并不覆盖孔环，那部分只有我的预检在看。
两边都不覆盖的（比如阻焊桥），报告里必须留空，不许写成"已检查"。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 扩展量在物理上不可能超过这个数（mm）。超过就按哨兵处理：
# 实测规则集里「不开窗」写成 -25.4（= -1 inch），焊盘上写成 -3937 mil（= -100 mm）。
EXPANSION_SENTINEL_MM = 1.0

# 这套能力表里，这些规则实测是空数组（未配置）。列出来是为了让报告能说
# 「这条没人看」，而不是让读者以为「没报等于没问题」。
UNCONFIGURED_GROUPS = {
    "Copper Analysis": ["Acute Angle", "Hole Falls on Pad", "Bare Track Ends",
                        "Pad Hole Ring", "Track Neckdown", "Short Circuit Prompt",
                        "Minimum Copper Width"],
    "Drill Hole Analysis": ["No Connected Vias", "Hole Size", "NPTH to Copper"],
    "Silkscreen Analysis": ["Silkscreen to Pad", "Silkscreen to Hole",
                            "Silkscreen Line Width"],
}


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _round(v, nd=4):
    return None if v is None else round(v, nd)


def sane_expansion(v_mm: float | None) -> float | None:
    """扩展量清洗：哨兵值与荒谬量级一律返回 None（= 视为无扩展）。"""
    if v_mm is None:
        return None
    if abs(v_mm) > EXPANSION_SENTINEL_MM:
        return None
    return v_mm


@dataclass
class FabRules:
    """一块板当前生效的板厂规则（来自 `getCurrentRuleConfiguration()`）。"""

    source: str = ""                       # 规则集名，如 JLCPCB Capability(Two Layers Board)
    track_min_width_mm: float | None = None        # 1oz 铜最小线宽
    track_default_width_mm: float | None = None
    via_min_outer_mm: float | None = None
    via_min_inner_mm: float | None = None
    hole_to_hole_mm: float | None = None
    track_to_track_mm: float | None = None         # 间距矩阵 [Track][Track]
    paste_expansion_mm: float | None = None        # 焊盘钢网扩展（每边）
    mask_expansion_mm: float | None = None         # 焊盘阻焊扩展（每边）
    unconfigured: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # ---- 与「我自己的基准档」合并 ----
    def floor_track_width(self, baseline_mm: float | None) -> tuple[float | None, str]:
        """返回 (要修到的下限, 来源说明)。取更严的那个，并说清是谁定的。"""
        fab = self.track_min_width_mm
        base = baseline_mm
        if fab is None and base is None:
            return None, "无可用下限"
        if fab is None:
            return base, f"基准档 {base} mm（规则集未给线宽下限）"
        if base is None:
            return fab, f"板厂规则集 {fab} mm"
        if fab >= base:
            return fab, f"板厂规则集 {fab} mm（比基准档 {base} 更严，按板厂）"
        return base, f"基准档 {base} mm（比板厂 {fab} 更严，按基准档）"

    def as_doc(self) -> dict:
        return {
            "source": self.source,
            "trackMinWidthMm": self.track_min_width_mm,
            "trackDefaultWidthMm": self.track_default_width_mm,
            "viaMinOuterMm": self.via_min_outer_mm,
            "viaMinInnerMm": self.via_min_inner_mm,
            "holeToHoleMm": self.hole_to_hole_mm,
            "trackToTrackMm": self.track_to_track_mm,
            "pasteExpansionMm": self.paste_expansion_mm,
            "maskExpansionMm": self.mask_expansion_mm,
            "unconfiguredRules": self.unconfigured,
            "warnings": self.warnings,
            "_invariant": ("本表数值全部来自平台规则集，未做任何美化取整以外的加工；"
                           "unconfiguredRules 里的规则在本规则集里是空数组，"
                           "「没报」不等于「检查过」。"),
        }

    def summary_zh(self) -> str:
        bits = []
        if self.track_min_width_mm:
            bits.append(f"最小线宽 {self.track_min_width_mm} mm")
        if self.via_min_outer_mm:
            bits.append(f"过孔外径 ≥ {self.via_min_outer_mm} mm")
        if self.via_min_inner_mm:
            bits.append(f"过孔孔径 ≥ {self.via_min_inner_mm} mm")
        if self.hole_to_hole_mm:
            bits.append(f"孔到孔 ≥ {self.hole_to_hole_mm} mm")
        return (f"{self.source or '（未知规则集）'}：" + "，".join(bits)) if bits else \
            (self.source or "（规则集为空）")


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------

def _dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _spacing_track_track(cfg: dict) -> float | None:
    """Spacing 矩阵里 [Track][Track] 那格。

    矩阵是下三角：`content[i][j]`，i/j 对应 `row` / `column` 列表里的类型。
    索引从 0 开始，但实测 `content[0]` 只有 1 个元素（Track-Track），
    `content[1]` 有 2 个（Track / SMD Pad）—— 所以 [0][0] 就是它。
    """
    rule = _dig(cfg, "Spacing", "Safe Spacing", "copperThickness1oz")
    if not rule:
        return None
    tables = rule.get("tables") or {}
    for _, t in sorted(tables.items()):
        content = (t or {}).get("content")
        if content and content[0]:
            return _round(_f(content[0][0]))
    return None


def from_doc(doc: dict | None) -> FabRules:
    """从 `as_doc()` 存下来的 JSON 还原。

    为什么要能还原：规则集不随板子变，存一份进 case 目录就能让修复计划
    在**没有平台会话**的情况下复现（`repair.py plan` 就是这样用的）。
    两份格式（平台原始载荷 / 本模块的输出）都要能读，否则「先跑 rules.py
    再跑 repair.py」这条最自然的用法会直接失效。
    """
    if not doc or not isinstance(doc, dict):
        r = FabRules()
        r.warnings.append("规则集文件为空，目标值只能退回基准档")
        return r
    r = FabRules(
        source=doc.get("source") or "",
        track_min_width_mm=doc.get("trackMinWidthMm"),
        track_default_width_mm=doc.get("trackDefaultWidthMm"),
        via_min_outer_mm=doc.get("viaMinOuterMm"),
        via_min_inner_mm=doc.get("viaMinInnerMm"),
        hole_to_hole_mm=doc.get("holeToHoleMm"),
        track_to_track_mm=doc.get("trackToTrackMm"),
        paste_expansion_mm=doc.get("pasteExpansionMm"),
        mask_expansion_mm=doc.get("maskExpansionMm"),
        unconfigured=list(doc.get("unconfiguredRules") or []),
        warnings=list(doc.get("warnings") or []),
    )
    return r


def build(raw: dict | None) -> FabRules:
    """`extract_rules.js` 的载荷 -> FabRules。空载荷给一个「什么都没有」的对象，
    而不是抛错 —— 拿不到规则集时下游要能退回基准档，且必须知道自己在退回。"""
    if not raw or not isinstance(raw, dict):
        r = FabRules()
        r.warnings.append("本次载荷不含规则集（旧载荷或未执行），只能退回基准档")
        return r

    cfg = ((raw.get("raw") or {}).get("config")) or {}
    r = FabRules(source=(raw.get("ruleConfigName") or "").strip())

    track = _dig(cfg, "Physics", "Track", "copperThickness1oz", "form", "data", "1")
    if track:
        r.track_min_width_mm = _round(_f(track.get("minValue")))
        r.track_default_width_mm = _round(_f(track.get("defaultValue")))

    via = _dig(cfg, "Physics", "Via Size", "viaSize", "form")
    if via:
        r.via_min_outer_mm = _round(_f(via.get("viaOuterdiameterMin")))
        r.via_min_inner_mm = _round(_f(via.get("viaInnerdiameterMin")))

    r.hole_to_hole_mm = _round(_f(_dig(cfg, "Spacing", "Other Spacing",
                                       "otherClearance", "form", "hole2Hole")))
    r.track_to_track_mm = _spacing_track_track(cfg)

    paste = _dig(cfg, "Expansion", "Paste Mask Expansion", "pasteMaskExpansion", "form")
    if paste:
        raw_paste = _f(paste.get("padToplayerExpansion"))
        r.paste_expansion_mm = sane_expansion(raw_paste)
        if raw_paste is not None and r.paste_expansion_mm is None:
            r.warnings.append(
                f"焊盘钢网扩展读到 {raw_paste} mm（量级不合理，按「不开窗」哨兵处理）；"
                f"钢网开口按焊盘尺寸 1:1 计算。")

    mask = _dig(cfg, "Expansion", "Solder Mask Expansion", "solderMaskExpansion", "form")
    if mask:
        r.mask_expansion_mm = sane_expansion(_f(mask.get("padToplayerExpansion")))

    # 未配置的规则：空数组即「这套能力表没配这条」，报告里必须显式说出来
    for group, names in UNCONFIGURED_GROUPS.items():
        g = cfg.get(group)
        if not isinstance(g, dict):
            continue
        for n in names:
            v = g.get(n)
            if isinstance(v, list) and not v:
                r.unconfigured.append(f"{group} / {n}")

    if not r.track_min_width_mm:
        r.warnings.append("规则集里没有 1oz 铜的最小线宽，线宽目标只能退回基准档")
    if r.unconfigured:
        r.warnings.append(
            f"本规则集有 {len(r.unconfigured)} 条规则未配置（含最小孔环），"
            f"「官方 DRC 通过」不覆盖这些项。")

    return r


def via_outer_needed(rules: FabRules, drill_mm: float | None,
                     ring_floor_mm: float | None) -> float | None:
    """让这个过孔同时满足「外径下限」和「孔环下限」所需的外径。

    孔环 = (外径 − 孔径) / 2，所以外径至少得是 `drill + 2 × ring`。
    但**孔径本身**如果小于板厂最小钻孔（实测 JLCPCB 双面板 0.300 mm），
    光加外径永远过不了 DRC —— 那种情况要修的是孔，而孔不一定改得动
    （实测 `setState_Hole` 在 Pad 上无效）。所以这里只算「外径够不够」，
    「孔改不改得动」由 repair 层单独判，不许混成一个数糊过去。
    """
    need = []
    if rules.via_min_outer_mm:
        need.append(rules.via_min_outer_mm)
    if drill_mm is not None and ring_floor_mm is not None:
        need.append(round(drill_mm + 2 * ring_floor_mm, 6))
    return max(need) if need else None


def drill_below_fab_min(rules: FabRules, drill_mm: float | None) -> bool:
    """孔径是否低于板厂最小机械钻孔。低于就是「做不出来」，不是「做得糙」。"""
    return bool(rules.via_min_inner_mm and drill_mm is not None
                and drill_mm < rules.via_min_inner_mm - 1e-9)
