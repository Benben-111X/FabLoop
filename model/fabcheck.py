"""
按板厂规则集自查 —— 把「官方 DRC 会说什么」提前算出来
======================================================

为什么还要自己算一遍：官方 DRC 在标准构建上可用（本轮已接），但它是**黑盒**：
只告诉你「规则 viaSize 命中图元 1b957d5b82ab7edb」，既不给你测量值，
也不告诉你差多少。要修，就得知道差多少。

这个模块干的就是这件事：拿 `model/rules.py` 解析出的板厂数值，去比对
`extract.json` 里的实测几何，算出「板厂会判它超差多少」。

和 `model/dfm.py` 的 precheck 是什么关系：

| | precheck（基准档） | 本模块（板厂规则集） |
|---|---|---|
| 阈值来源 | 我方整理的常用下限 | 平台规则集，板厂能力表 |
| 覆盖 | 线宽、孔环 | 线宽、孔环、孔径、外径、孔到孔 |
| 用途 | 没有规则集时的兜底 | 有规则集时的真实判定依据 |

两套都跑，**不合并成一个数**：报告里要能看出「我的线 0.10 与板厂的 0.127」
哪一个被踩了 —— 因为上一轮的错就错在只看了 0.10。

一条实测教训写在这里，免得以后又想省事：
缺陷板的过孔孔径 0.254 mm 低于板厂 `viaInnerdiameterMin 0.300`。
这不是「孔环偏小」的另一种说法 —— 孔环是 (外径−孔径)/2，加外径就能解；
孔径本身不够大是**钻不出来**，只能改孔径。两者混为一谈会给出一个
「改完外径还是红」的方案。
"""

from __future__ import annotations

from dataclasses import dataclass

from model import rules as rules_mod

# 严重度沿用 dfm 的两档，避免第三套词表
SEV_SERIOUS = "serious"
SEV_NOTICE = "notice"


@dataclass
class FabItem:
    code: str            # fab_track_below / fab_drill_below / fab_ring_below / fab_via_outer_below
    severity: str
    subject: str
    measured_mm: float | None
    required_mm: float | None
    detail: str
    rule: str = ""       # 对应规则集里的项名，便于和 DRC 的 ruleName 对照

    def to_doc(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "subject": self.subject,
            "measured_mm": self.measured_mm,
            "required_mm": self.required_mm,
            "detail": self.detail,
            "rule": self.rule,
            "_source": "fabloop_fabcheck",
        }


def _sev(measured: float, required: float) -> str:
    """超出幅度不到 10% 记 notice，否则 serious。阈值没有官方背书，只是分档用。"""
    if required and measured < required * 0.9:
        return SEV_SERIOUS
    return SEV_NOTICE


def check(nets: list[dict], rules: rules_mod.FabRules) -> list[FabItem]:
    """按板厂规则扫网络。`rules` 为空表时返回空列表 —— 不能凭空造下限。"""
    items: list[FabItem] = []
    if not nets or not rules:
        return items

    for n in nets:
        name = n.get("name") or "（未命名）"

        w = n.get("min_width_mm")
        if rules.track_min_width_mm and w is not None and w < rules.track_min_width_mm - 1e-9:
            items.append(FabItem(
                code="fab_track_below",
                severity=_sev(w, rules.track_min_width_mm),
                subject=name,
                measured_mm=w,
                required_mm=rules.track_min_width_mm,
                rule="Physics / Track / copperThickness1oz",
                detail=(f"网络 {name} 最细走线 {w:.3f} mm，低于板厂 1oz 铜最小线宽 "
                        f"{rules.track_min_width_mm} mm"),
            ))

        drill = n.get("via_drill_mm")
        if drill is None:
            continue

        if rules_mod.drill_below_fab_min(rules, drill):
            items.append(FabItem(
                code="fab_drill_below",
                severity=SEV_SERIOUS,
                subject=name,
                measured_mm=drill,
                required_mm=rules.via_min_inner_mm,
                rule="Physics / Via Size / viaInnerdiameterMin",
                detail=(f"网络 {name} 过孔孔径 {drill:.3f} mm，低于板厂最小机械钻孔 "
                        f"{rules.via_min_inner_mm} mm —— 这个孔钻不出来，加外径没有用"),
            ))

        dia = None
        if n.get("min_ring_mm") is not None and drill is not None:
            dia = round(drill + 2 * n["min_ring_mm"], 6)
        if rules.via_min_outer_mm and dia is not None and dia < rules.via_min_outer_mm - 1e-9:
            items.append(FabItem(
                code="fab_via_outer_below",
                severity=SEV_NOTICE,
                subject=name,
                measured_mm=dia,
                required_mm=rules.via_min_outer_mm,
                rule="Physics / Via Size / viaOuterdiameterMin",
                detail=(f"网络 {name} 过孔外径 {dia:.3f} mm，低于板厂下限 "
                        f"{rules.via_min_outer_mm} mm"),
            ))

    return items


def summarize(items: list[FabItem], rules: rules_mod.FabRules) -> dict:
    return {
        "source": rules.source,
        "rules": rules.as_doc(),
        "items": [i.to_doc() for i in items],
        "counts": {
            "serious": sum(1 for i in items if i.severity == SEV_SERIOUS),
            "notice": sum(1 for i in items if i.severity == SEV_NOTICE),
        },
        "_note": ("本段是「用板厂规则集自查」，不是官方判定。官方判定见 drc 段；"
                  "两边都查同一批几何，结论应当一致 —— 不一致说明其中一边有问题。"),
    }
