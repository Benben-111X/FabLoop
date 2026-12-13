"""
FabLoop 双账本成本决策内核 / Dual-ledger cost decision core
===========================================================

为什么是「双账本」
------------------
单账本（只看客户支出）会得出系统性错误的结论：升工艺档往往比改版图便宜，
于是工具会把用户一律推向「加钱升档」。但站在板厂侧，升档意味着换线、调机、
小批量特殊工艺、良率风险 —— 这部分成本不出现在报价单上，却真实发生。

于是一个只优化「客户支出」的工具，可能系统性地增加板厂成本。
本模块把两侧都算出来：

  客户账 customer_cny = 工时 x 费率 + 升档加价（+ 返单自负）
  板厂账 factory_cny  = 换线 + 每片额外制造 + 良率损失（+ 返单返工）

推荐规则（写在代码里，不写在 PPT 里）
-------------------------------------
  0. 检测结论一律采信官方 PCB_Dfm.checkDfm()。本模块**只加成本标签，
     绝不增删违规项**。数据结构上体现为：官方字段原样保留，
     我方判断全部塞进 fabloop 命名空间。
  1. 严重违例不可「接受」，必须修复或被档位覆盖 —— 硬约束，不参与权衡。
  2. 在双边联合代价 lam*customer + factory 下取最小，默认 lam = 1.0。
  3. 平局时优先 factory 更低者：改版图对客户与板厂都是净收益，
     升档只是账面便宜。

为什么这不是「逐条选便宜的」
----------------------------
升档是**整板一次性成本**，修复是**逐条成本**，接受是**概率性成本**。
三者量纲不同、作用域不同，所以最优解通常是
「升一档覆盖掉最贵的几条 + 手修便宜的几条 + 接受期望损失小于修复成本的那条」
这种三态并存的混合解 —— 它无法靠逐条比较得出，必须枚举档位后联合求解。

诚实声明（必须随报告一起输出）
------------------------------
所有金额都是**量级估算**，用途是方案之间的相对排序，不是预测真实花费。
返单概率来自工程经验，不是统计结果。凡引用本模块结论，必须带
ESTIMATE_NOTICE 这句话。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal, Sequence

# --------------------------------------------------------------------------
# 全局声明与经验常量
# --------------------------------------------------------------------------

ESTIMATE_NOTICE = (
    "下列金额与概率均为量级估算，仅用于方案之间的相对排序，"
    "不用于预测真实支出；实际费用以厂商报价为准。"
)

Severity = Literal["serious", "general", "notice"]
Action = Literal["covered", "repair", "accept", "manual"]

SEVERITY_LABEL: dict[str, str] = {
    "serious": "严重",
    "general": "一般",
    "notice": "提示",
}

# 未处理时触发返单/返修的概率（工程经验值，量级估算）
#   serious：制板阶段 CAM 复核大概率拦下或必然功能失效
#   general：能做出但良率明显下降 / 需人工干预
#   notice ：通常放行，仅影响外观或后续装配体验
REORDER_PROB: dict[str, float] = {
    "serious": 0.85,
    "general": 0.35,
    "notice": 0.08,
}

REORDER_PROB_SOURCE = (
    "工程经验量级估算（非统计结果）：严重项按 CAM 拦截率、"
    "一般项按小批量良率下降经验、提示项按外观类放行率取值"
)


# --------------------------------------------------------------------------
# 违例：官方字段原样保留 + fabloop 命名空间承载我方判断
# --------------------------------------------------------------------------

@dataclass
class Violation:
    """
    一条 DFM 违规。

    设计要点：`official` 保存官方 checkDfm 返回的原始字段，不做任何改写；
    我方补充的量全部在显式字段里。这样「只加标签不增删违规」这条铁律
    在数据结构层面就成立了，而不是靠纪律维持。
    """
    id: str
    rule: str                              # 官方 ruleName 原值
    severity: Severity
    rule_label: str = ""                   # 人话名
    capability_key: str = ""               # 对应档位能力参数名；空 = 任何档位都覆盖不了
    measured_mm: float | None = None       # 实测值；None = 该规则无尺寸参数
    required_mm: float | None = None       # 基础档要求值
    repair_hours: float | None = None      # 局部修复工时；None = 不可自动修复
    human: str = ""                        # 一句话人话解释
    if_ignored: str = ""                   # 不改会怎样
    official: dict = field(default_factory=dict)   # 官方原始字段，原样保存

    # 已被人工签署豁免。注意语义：豁免 ≠ 已修复，也 ≠ 风险消失 ——
    # 它是「有人明确决定承担这个风险」。所以它强制走 accept 分支：
    # 不再计入修复计划，但返单期望成本仍留在板厂账上。
    waived: bool = False
    waiver: dict = field(default_factory=dict)     # 签署信息（signer/reason/expires）

    # ---- 派生量 ----

    def repair_cost(self, cost: "CostModel") -> float:
        """局部修复的客户成本（工时折钱）。不可修复返回 inf。"""
        if self.repair_hours is None:
            return float("inf")
        return self.repair_hours * cost.labor_rate_cny_h

    def accept_cost(self, cost: "CostModel") -> tuple[float, float]:
        """接受的期望成本 (客户, 板厂)。概率性成本，期望值。"""
        p = cost.reorder_prob.get(self.severity, 0.35)
        return (p * cost.customer_rerun_cny, p * cost.factory_rerun_cny)

    @property
    def must_fix(self) -> bool:
        """严重违例不参与「接受」的权衡。"""
        return self.severity == "serious"


# --------------------------------------------------------------------------
# 工艺档位
# --------------------------------------------------------------------------

@dataclass
class ProcessTier:
    """
    一个可选的工艺档位。

    板厂侧成本拆成三项，每一项都能单独解释 —— 这是评审问
    「你这个数怎么来的」时唯一站得住的答法：

      changeover_cny    换线/调机：低能力档需要单独排产
      unit_penalty_cny  每片额外制造：精细工艺的单位成本上升
      yield_delta_pp    良率变化（百分点，负为下降）-> 折成报废损失
    """
    id: str
    name: str
    surcharge_cny: float                        # 客户加价（整板一次性）
    capability: dict[str, float] = field(default_factory=dict)
    changeover_cny: float = 0.0
    unit_penalty_cny: float = 0.0
    yield_delta_pp: float = 0.0
    scrap_value_cny: float = 0.0
    lead_time_days: float = 0.0
    is_baseline: bool = False
    source: str = ""
    # 来源标签：[价目] 需要 URL+检索日期+版本；补齐前一律 [假设]。
    # 空字符串按 [假设] 处理，避免「忘了标」变成「看起来有出处」。
    source_label: str = ""

    def factory_cost(self, quantity: int) -> float:
        """板厂侧为这一档位付出的额外成本。"""
        yield_loss = (max(0.0, -self.yield_delta_pp) / 100.0) * quantity * self.scrap_value_cny
        return self.changeover_cny + self.unit_penalty_cny * quantity + yield_loss

    @property
    def short_name(self) -> str:
        """去掉括号里的能力说明，用于表格与标题。"""
        return self.name.split("（")[0]

    def covers(self, v: Violation) -> bool:
        """档位能否覆盖该违例：实测值 >= 该档位的最小能力即通过。"""
        if not v.capability_key or v.measured_mm is None:
            return False
        cap = self.capability.get(v.capability_key)
        if cap is None:
            return False
        return v.measured_mm >= cap - 1e-9


# --------------------------------------------------------------------------
# 成本参数
# --------------------------------------------------------------------------

@dataclass
class CostModel:
    labor_rate_cny_h: float = 150.0        # 硬件工程师工时费
    board_fee_cny: float = 50.0            # 5 片小批量板费量级
    customer_rerun_cny: float = 130.0      # 客户返单自负：板费 + 加急
    factory_rerun_cny: float = 180.0       # 板厂返工：工程复核 + 换线 + 报废
    reorder_prob: dict[str, float] = field(default_factory=lambda: dict(REORDER_PROB))
    quantity: int = 5


# --------------------------------------------------------------------------
# 单条决策与整板方案
# --------------------------------------------------------------------------

@dataclass
class Decision:
    violation_id: str
    action: Action
    customer_cny: float
    factory_cny: float
    reason: str = ""
    # 该条是被人工签署豁免的 accept，还是算法自己选的 accept。
    # 两者代价相同，但责任归属完全不同，报告里必须能分开。
    waived: bool = False
    waiver_signer: str = ""

    @property
    def action_label(self) -> str:
        if self.waived:
            return "已豁免"
        return {"covered": "档位覆盖", "repair": "局部修复",
                "accept": "接受风险", "manual": "需人工介入"}[self.action]


@dataclass
class Plan:
    """一个整板方案：选定档位 + 每条违例的处置。"""
    key: str
    title: str
    tier: ProcessTier
    decisions: list[Decision] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # 档位本身带来的板厂侧一次性成本（换线 + 单位 + 良率损失）。
    # 必须显式存在：漏掉它就会把「升档」算得比实际便宜，
    # 从而系统性地把用户推向加钱路线 —— 正是本模块要纠正的偏差。
    factory_overhead_cny: float = 0.0

    @property
    def customer_cny(self) -> float:
        return self.tier.surcharge_cny + sum(d.customer_cny for d in self.decisions)

    @property
    def factory_cny(self) -> float:
        return self.factory_overhead_cny + sum(d.factory_cny for d in self.decisions)

    def joint(self, lam: float = 1.0) -> float:
        return lam * self.customer_cny + self.factory_cny

    def count(self, action: Action) -> int:
        return sum(1 for d in self.decisions if d.action == action)

    def hours(self, cost: CostModel) -> float:
        """需要人工投入的小时数（仅 repair 项）。"""
        return sum(d.customer_cny / cost.labor_rate_cny_h
                   for d in self.decisions if d.action == "repair")

    @property
    def complete(self) -> bool:
        """是否还有需要人工介入、无法自动定价的项。"""
        return self.count("manual") == 0

    def summary_line(self) -> str:
        return (f"{self.key:<14} 升档 {self.tier.surcharge_cny:>5.0f} | "
                f"覆盖 {self.count('covered')} 修 {self.count('repair')} "
                f"接受 {self.count('accept')} 人工 {self.count('manual')} | "
                f"客户 {self.customer_cny:>7.0f} 板厂 {self.factory_cny:>7.0f} "
                f"联合 {self.joint():>7.0f}")


# --------------------------------------------------------------------------
# 求解：对每个档位，剩余违例逐条决策
# --------------------------------------------------------------------------

def plan_for_tier(violations: Sequence[Violation], tier: ProcessTier,
                  cost: CostModel, lam: float = 1.0,
                  key: str | None = None, title: str = "") -> Plan:
    """
    给定档位，对其覆盖不到的违例逐条选择「修复 / 接受 / 人工」。

    为什么逐条可以独立决定：档位加价是整板一次性的，已经提到 plan 层；
    剩余每条违例的修复成本与接受期望成本互不耦合，所以局部最优即全局最优。
    真正的组合复杂性在「选哪个档位」这一层，由 enumerate_plans 枚举掉。
    """
    plan = Plan(key=key or tier.id, title=title or tier.name, tier=tier,
                factory_overhead_cny=tier.factory_cost(cost.quantity))

    for v in violations:
        if tier.covers(v):
            plan.decisions.append(Decision(
                v.id, "covered", 0.0, 0.0,
                f"{tier.short_name}最小能力 {tier.capability.get(v.capability_key, 0):.3f} mm "
                f"≤ 实测 {v.measured_mm:.3f} mm，档位覆盖，无需改动"))
            continue

        repair = v.repair_cost(cost)
        acc_c, acc_f = v.accept_cost(cost)

        # 已签署豁免：强制走 accept，绕过「严重项不接受」的硬约束 ——
        # 因为这条硬约束约束的是「算法不得擅自接受」，而豁免正是人做的决定。
        # 期望成本照旧计入：豁免让风险换了责任人，没让它消失。
        if v.waived:
            who = v.waiver.get("signer", "") or "未署名"
            plan.decisions.append(Decision(
                v.id, "accept", acc_c, acc_f,
                f"已由 {who} 签署豁免，不进入修复计划；"
                f"返单期望成本仍计入板厂账（概率 "
                f"{cost.reorder_prob.get(v.severity, 0.35):.0%}）",
                waived=True, waiver_signer=who))
            continue

        # 硬约束：严重违例不接受
        if v.must_fix:
            if repair == float("inf"):
                plan.decisions.append(Decision(
                    v.id, "manual", 0.0, 0.0,
                    "严重违例且无自动修复路径，必须人工处理"))
                plan.notes.append(f"{v.id} 严重且不可自动修复，方案未闭合")
            else:
                plan.decisions.append(Decision(
                    v.id, "repair", repair, 0.0,
                    f"严重违例，不接受；{v.repair_hours:.1f} h x "
                    f"{cost.labor_rate_cny_h:.0f} = {repair:.0f}"))
            continue

        if repair == float("inf"):
            plan.decisions.append(Decision(
                v.id, "accept", acc_c, acc_f,
                "无自动修复路径，按接受风险计入期望成本"))
            continue

        # 一般/提示：按双边联合代价比较
        if lam * repair <= lam * acc_c + acc_f:
            plan.decisions.append(Decision(
                v.id, "repair", repair, 0.0,
                f"修复 {repair:.0f} ≤ 接受期望 "
                f"{lam * acc_c + acc_f:.0f}（客户 {acc_c:.0f} + 板厂 {acc_f:.0f}），故修"))
        else:
            plan.decisions.append(Decision(
                v.id, "accept", acc_c, acc_f,
                f"接受期望 {lam * acc_c + acc_f:.0f}（概率 "
                f"{cost.reorder_prob.get(v.severity, 0.35):.0%}）< 修复 {repair:.0f}，故接受"))

    return plan


def enumerate_plans(violations: Sequence[Violation], tiers: Sequence[ProcessTier],
                    cost: CostModel, lam: float = 1.0) -> list[Plan]:
    """对每个档位出一个方案。档位数量是个位数，枚举成本可忽略。"""
    return [plan_for_tier(violations, t, cost, lam) for t in tiers]


# --------------------------------------------------------------------------
# 帕累托前沿：客户账 vs 板厂账
# --------------------------------------------------------------------------

def pareto_front(plans: Iterable[Plan]) -> list[Plan]:
    """
    两目标（客户支出、板厂成本）均最小化的非支配集。

    用途：证明「推荐方案不是被支配的次优解」。凡被支配的方案，
    报告里直接不出现 —— 避免拿一个本来就更差的选项当推荐。
    """
    items = sorted(plans, key=lambda p: (p.customer_cny, p.factory_cny))
    front: list[Plan] = []
    best_factory = float("inf")
    for p in items:
        if p.factory_cny < best_factory - 1e-9:
            front.append(p)
            best_factory = p.factory_cny
    return front


def recommend(plans: Sequence[Plan], lam: float = 1.0) -> Plan:
    """
    联合代价最小者。平局时优先板厂成本更低者（改版图是净收益）。
    """
    if not plans:
        raise ValueError("无候选方案")
    return min(plans, key=lambda p: (p.joint(lam), p.factory_cny))


# --------------------------------------------------------------------------
# 两条对照基线（AC-07 的比较对象）
# --------------------------------------------------------------------------

def baseline_all_repair(violations: Sequence[Violation], tiers: Sequence[ProcessTier],
                        cost: CostModel) -> Plan:
    """
    基线 A：完全不升档，所有违例靠改版图解决。
    这是「客户自己动手」的默认做法，也是我们必须在代价上打败的对象。
    """
    base = next((t for t in tiers if t.is_baseline), tiers[0])
    plan = Plan(key="baseline_repair_all", title="基线A：不升档，全部改版图", tier=base)
    for v in violations:
        if v.repair_hours is None:
            plan.decisions.append(Decision(v.id, "manual", 0.0, 0.0, "不可自动修复"))
            continue
        c = v.repair_cost(cost)
        plan.decisions.append(Decision(
            v.id, "repair", c, 0.0, f"{v.repair_hours:.1f} h 全量修改"))
    return plan


def baseline_all_upgrade(violations: Sequence[Violation], tiers: Sequence[ProcessTier],
                         cost: CostModel, lam: float = 1.0) -> Plan:
    """
    基线 B：直接升到能力最强的档位，能覆盖的全覆盖，剩下的照修。
    这是「有钱就加钱」的做法，代表只优化客户操作成本的一种极端。
    """
    top = max(tiers, key=lambda t: (len(t.capability),
                                    -min(t.capability.values() or [0])))
    return plan_for_tier(violations, top, cost, lam,
                         key="baseline_upgrade_max",
                         title=f"基线B：直接升到{top.short_name}")


# --------------------------------------------------------------------------
# 数据装载
# --------------------------------------------------------------------------

def load_tiers(path: str | Path) -> list[ProcessTier]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    tiers = []
    for t in raw["tiers"]:
        tiers.append(ProcessTier(
            id=t["id"], name=t["name"],
            surcharge_cny=float(t["surcharge_cny"]),
            capability={k: float(v) for k, v in t.get("capability", {}).items()},
            changeover_cny=float(t.get("changeover_cny", 0)),
            unit_penalty_cny=float(t.get("unit_penalty_cny", 0)),
            yield_delta_pp=float(t.get("yield_delta_pp", 0)),
            scrap_value_cny=float(t.get("scrap_value_cny", 0)),
            lead_time_days=float(t.get("lead_time_days", 0)),
            is_baseline=bool(t.get("is_baseline", False)),
            source=t.get("source", ""),
            source_label=t.get("source_label", ""),
        ))
    return tiers


def load_violations(path: str | Path) -> list[Violation]:
    """
    读官方式 DFM 输出。官方字段进 official，fabloop 块承载我方补充。

    这个结构不是随手定的：它让「我们没有增删违规」这件事可以被机器验证 ——
    len(violations) 必须等于官方 issues 的长度，不对就是 bug。
    """
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: list[Violation] = []
    for i, it in enumerate(raw.get("issues", [])):
        fb = it.get("fabloop", {})
        official = {k: v for k, v in it.items() if k != "fabloop"}
        out.append(Violation(
            id=fb.get("id") or f"V{i + 1}",
            rule=it.get("ruleName", ""),
            severity=fb.get("severity", "general"),
            rule_label=fb.get("rule_label", ""),
            capability_key=fb.get("capability_key", ""),
            measured_mm=fb.get("measured_mm"),
            required_mm=fb.get("required_mm"),
            repair_hours=fb.get("repair_hours"),
            human=fb.get("human", ""),
            if_ignored=fb.get("if_ignored", ""),
            official=official,
        ))
    return out


# --------------------------------------------------------------------------
# 报告片段（供 tools 层渲染，避免逻辑散落到模板里）
# --------------------------------------------------------------------------

def sensitivity_lambda(violations: Sequence[Violation], tiers: Sequence[ProcessTier],
                       cost: CostModel, lams: Sequence[float]) -> list[tuple[float, Plan]]:
    """
    对一系列 lambda 重新求解，展示「客户优先」到「板厂优先」的推荐迁移。

    这是双账本最直接的证据：如果 lambda 一改推荐就变，说明两本账真的分开了；
    如果始终不变，说明其中一本账没起作用。
    """
    return [(lam, recommend(enumerate_plans(violations, tiers, cost, lam), lam))
            for lam in lams]
