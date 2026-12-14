"""确定性备忘单 / Deterministic memo
=================================

备忘单是 Agent 交给人的那份东西。它由**模板 + 工具算出的对象**渲染，
模型只被允许在前面的「意图」和后面的「说明」两处出现，中间一个数字都不经过它。

金额标签的规矩（对应 README 第六节）：

- ``[价目]``：档位表已附 URL / 检索日期，可追溯到公开价目
- ``[假设]``：工程假设或未附 URL 的量级估算

补 URL 之前，所有金额一律标 ``[假设]`` —— 宁可标得难看，不可标得可疑。
"""
from __future__ import annotations

from typing import Any

from model.factory_ledger import ESTIMATE_NOTICE, Plan
from model.labels import LABEL_ASSUME, LABEL_PRICE
from model.labels import tier_label as _tier_label
from model.verdict import BUCKET_LABEL

ACTION_LABEL = {
    "covered": "档位覆盖",
    "repair": "局部修复",
    "accept": "接受风险",
    "manual": "需人工介入",
}


def tier_label(tier: Any) -> str:
    """档位的来源标签。默认按假设处理，只有显式声明价目才升级。

    实现住在 ``model.labels``：备忘单、CLI、一页纸、报告必须给出同一个答案，
    否则同一个金额在四个出口会有两种来源说法。
    """
    return _tier_label(tier)


def _money(value: float, label: str) -> str:
    return f"{value:,.0f} 元 {label}"


def _plan_line(title: str, plan: Plan, label: str, *, hours: float | None = None) -> str:
    line = (f"{title}  客户 {_money(plan.customer_cny, label)} + "
            f"板厂 {_money(plan.factory_cny, label)} = 联合 {_money(plan.joint(), label)}")
    if hours:
        line += f" · 动手 {hours:.1f} h {LABEL_ASSUME}"
    return line


def render(analysis, gate, *, model_label: str = "", say: str = "",
           say_status: str = "ok", intent_goal: str = "", gate_level: str = "") -> str:
    """渲染备忘单。纯函数：同样的 Analysis 一定得到同样的字符串。"""
    v = analysis.verdict
    board = analysis.board or {}
    label = tier_label(analysis.plan.tier)

    lines: list[str] = []
    lines.append("# FabLoop 决策备忘单")
    if intent_goal:
        lines.append(f"需求：{intent_goal}")
    size = board.get("size_mm") or ""
    bits = [analysis.case]
    if size:
        bits.append(f"{size[0]:.1f}×{size[1]:.1f} mm" if isinstance(size, (list, tuple)) else str(size))
    if board.get("layers"):
        bits.append(f"{board['layers']} 层")
    if analysis.cost.quantity:
        bits.append(f"{analysis.cost.quantity} 片")
    if board.get("rev"):
        rev = str(board["rev"]).strip()
        bits.append(rev if rev.lower().startswith("rev") else f"rev{rev}")
    lines.append(" · ".join(bits))
    lines.append("")

    lines.append("## 结论")
    lines.append(f"{v.state} · {v.score}/100 {v.grade}")
    lines.append(
        f"已解决 {v.count('resolved')} · 必须改 {v.count('must_fix')} · "
        f"建议改 {v.count('should_fix')} · 可不改 {v.count('can_ignore')}"
        + (f" · 已豁免 {v.count('waived')}" if v.count("waived") else "")
        + (f" · 需人工 {v.count('needs_human')}" if v.count("needs_human") else "")
    )
    lines.append("")

    lines.append("## 推荐方案")
    lines.append(_plan_line(analysis.plan.title, analysis.plan, label,
                            hours=analysis.plan.hours(analysis.cost)))
    lines.append(_plan_line("对比：全改版图", analysis.baseline_a, LABEL_ASSUME))
    lines.append(_plan_line("对比：全升最高档", analysis.baseline_b, label))
    saving = analysis.baseline_a.joint() - analysis.plan.joint()
    if saving > 0:
        lines.append(f"比全改版图省 {_money(saving, LABEL_ASSUME)}")
    lines.append("")

    open_items = [i for i in v.items if i.bucket != "resolved"]
    if open_items:
        lines.append("## 逐条处置")
        for it in open_items:
            who = it.rule_label or it.rule
            spec = f"（{it.spec_text}）" if it.spec_text != "无尺寸参数" else ""
            cost = ""
            if it.cost_customer or it.cost_factory:
                cost = f" · 客户 {_money(it.cost_customer, LABEL_ASSUME)}" if it.cost_customer else ""
                cost += f" · 板厂 {_money(it.cost_factory, LABEL_ASSUME)}" if it.cost_factory else ""
            action = ACTION_LABEL.get(it.action, it.action or "")
            tail = f"（{action}）" if action else ""
            lines.append(f"- {it.id} {who}{spec} → {BUCKET_LABEL.get(it.bucket, it.bucket)}{tail}{cost}")
        lines.append("")

    lines.append("## 门槛")
    mark = "PASS" if gate.passed else "FAIL"
    lines.append(f"[{mark}] {gate.reason}（gate={gate_level or 'serious'}，exit {gate.exit_code}）")
    lines.append("")

    if say:
        lines.append("## 模型说明")
        lines.append(say.strip())
        lines.append("")
    if say_status == "rejected":
        lines.append("## 模型说明（已丢弃）")
        lines.append("模型这次写出的说明里含有工具输出之外的数字，整段丢弃，以避免编数。")
        lines.append("")

    lines.append("## 声明")
    lines.append("- 检测结论 100% 采信官方 DFM（PCB_Dfm.checkDfm）；本工具不新增、不删除任何违规项。")
    lines.append(f"- 金额标签：{LABEL_PRICE} = 已附来源的价目；{LABEL_ASSUME} = 工程假设或未附 URL 的量级估算。")
    lines.append(f"- {ESTIMATE_NOTICE}")
    lines.append(f"- 本备忘单由模板渲染，数字全部来自 model/ 的确定性代码"
                 + (f"；模型 {model_label} 只负责理解需求与组织说明。" if model_label else "。"))
    return "\n".join(lines) + "\n"


def memo_sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()
