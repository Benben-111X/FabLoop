"""
FabLoop 分析流水线 / Analysis pipeline
=====================================

「一份扫描结果 -> 一次决策 -> 一个结论」的唯一入口。

为什么要有这一层：CLI、一页结论单、完整报告，三者如果各自拼一遍流程，
迟早在某处出现「报告说已豁免、CLI 说必须改」这种自相矛盾 ——
而这种矛盾一旦出现在答辩现场，再好的模型也没人信了。

所以：**判断只在一处发生，渲染只负责取用。**
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Sequence

from model import factory_ledger as fl
from model import verdict as vd
from model import waiver as wv

DEFAULT_LAM = 1.0
DEFAULT_LABOR_CNY_H = 150.0


@dataclass
class Analysis:
    """一次完整分析的全部产物。渲染层只读，不再自行计算。"""
    case: str
    case_dir: Path
    board: dict
    violations: list[fl.Violation]
    tiers: list[fl.ProcessTier]
    cost: fl.CostModel
    lam: float

    plan: fl.Plan
    alternatives: list[fl.Plan]
    pareto: list[fl.Plan]
    baseline_a: fl.Plan                 # 不升档，全部改版图
    baseline_b: fl.Plan                 # 无脑升到最高档

    book: wv.WaiverBook
    match: wv.MatchResult
    verdict: vd.Verdict
    fingerprints: dict[str, str] = field(default_factory=dict)
    shadowed: list[wv.Waiver] = field(default_factory=list)   # 被档位覆盖，豁免多余

    @property
    def waiver_source(self) -> Path | None:
        return self.book.source

    def decision_of(self, vid: str) -> fl.Decision | None:
        for d in self.plan.decisions:
            if d.violation_id == vid:
                return d
        return None


# --------------------------------------------------------------------------
# 载入
# --------------------------------------------------------------------------

def parse_sig(text: str) -> str:
    return (text or "").strip().lower()


def load_case(case_dir: str | Path) -> tuple[str, dict, list[fl.Violation], list[fl.ProcessTier]]:
    """读 case 目录。返回 (案例名, 板参数, 违例, 档位表)。"""
    d = Path(case_dir)
    issues_file = d / "dfm_issues.json"
    if not issues_file.exists():
        # 这不是「文件放错地方」，而是**有意的拒绝**：
        # 没有官方 DFM 数据就没有违例可判，任何「放行」结论都是编的。
        # 说清楚缺什么、怎么补、以及还有什么别的输出可以拿。
        hint = ""
        if (d / "extract.json").exists():
            hint = ("（本 case 已有 extract.json：结构与载流报告可以用 "
                    "tools/report.py 生成，但**不给放行结论**。）")
        raise FileNotFoundError(
            f"找不到 {issues_file}：没有 DFM 数据就不给放行结论{hint} "
            f"补法：在嘉立创 EDA 里跑官方 PCB_Dfm.checkDfm() 并导出 dfm_issues.json。")

    raw = json.loads(issues_file.read_text(encoding="utf-8"))
    name = raw.get("case") or d.name
    board = dict(raw.get("board", {}) or {})

    tiers_file = d / "process_tiers.json"
    if not tiers_file.exists():
        tiers_file = Path(__file__).resolve().parents[1] / "data" / "process_tiers.json"

    return name, board, fl.load_violations(issues_file), fl.load_tiers(tiers_file)


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def analyze(case_dir: str | Path, *, lam: float = DEFAULT_LAM,
            waiver_path: str | Path | None = None,
            use_waivers: bool = True,
            labor_rate_cny_h: float = DEFAULT_LABOR_CNY_H,
            quantity: int | None = None,
            at: date | None = None,
            glossary: vd.Glossary | None = None) -> Analysis:
    """
    跑完整条链。顺序有讲究：

      1. 载入违例与档位
      2. 算指纹（只读官方字段）
      3. 匹配豁免 -> 标记到违例上（**在求解之前**）
      4. 求解方案（豁免项已被强制 accept，不会被计划去修）
      5. 出结论（豁免不改分数，只改放行状态）

    第 3 步必须在第 4 步之前。反过来的话，计划会先花钱修掉一条
    用户已经签字接受的问题，然后报告里同时出现「修它 ¥450」和「已豁免」——
    自相矛盾，且会让成本数字虚高。
    """
    case, board, violations, tiers = load_case(case_dir)
    d = Path(case_dir)

    cost = fl.CostModel(
        labor_rate_cny_h=labor_rate_cny_h,
        quantity=quantity if quantity is not None else int(board.get("quantity", 5) or 5),
    )

    # ---- 指纹：只读官方字段，与序号无关 ----
    fingerprints: dict[str, str] = {}
    for v in violations:
        fp, _basis = wv.fingerprint_of(v.official, v.rule)
        fingerprints[v.id] = fp

    # ---- 豁免匹配与标记 ----
    book = wv.WaiverBook.empty()
    match = wv.MatchResult()
    if use_waivers:
        path = Path(waiver_path) if waiver_path else (d / wv.DEFAULT_FILENAME)
        book = wv.WaiverBook.load(path, at=at)
        # 文件本身有错时不采信任何豁免 —— 采信一半比不采信更危险。
        if book.error_free:
            match = book.match(violations, board_rev=str(board.get("rev", "") or ""), at=at)
            for v in violations:
                w = match.applied.get(v.id)
                if w is not None:
                    v.waived = True
                    v.waiver = w.to_dict()

    # ---- 求解 ----
    plans = fl.enumerate_plans(violations, tiers, cost, lam)
    plan = fl.recommend(plans, lam)
    front = fl.pareto_front(plans)
    a = fl.baseline_all_repair(violations, tiers, cost)
    b = fl.baseline_all_upgrade(violations, tiers, cost, lam)

    # ---- 结论 ----
    waived_map = {vid: w.to_dict() for vid, w in match.applied.items()}
    verdict = vd.classify(violations, plan=plan, glossary=glossary,
                          waived=waived_map, fingerprints=fingerprints)

    # ---- 被档位覆盖、豁免变成多余的 ----
    shadowed = [match.applied[v.id] for v in violations
                if v.id in match.applied
                and plan.decisions
                and any(x.violation_id == v.id and x.action == "covered"
                        for x in plan.decisions)]

    return Analysis(
        case=case, case_dir=d, board=board, violations=violations, tiers=tiers,
        cost=cost, lam=lam, plan=plan, alternatives=plans, pareto=front,
        baseline_a=a, baseline_b=b, book=book, match=match, verdict=verdict,
        fingerprints=fingerprints, shadowed=shadowed,
    )


# --------------------------------------------------------------------------
# 门槛判定：CI 到底该不该红
# --------------------------------------------------------------------------

GATE_LEVELS = ("none", "serious", "general", "anything")

GATE_MEANING = {
    "none": "永不失败（只出报告，适合首次接入）",
    "serious": "有未豁免的严重项即失败（推荐默认）",
    "general": "有未豁免的严重项或一般项即失败",
    "anything": "有任何未豁免项即失败（含提示）",
}


@dataclass
class GateResult:
    passed: bool
    reason: str
    blocking: list[vd.Item] = field(default_factory=list)
    exit_code: int = 0


def gate(a: Analysis, level: str = "serious", *,
         strict_waivers: bool = False) -> GateResult:
    """
    判定是否放行。豁免项不参与阻断 —— 这正是豁免的用途。

    但有两个例外会重新阻断，且**只增不减**：
      - 豁免文件本身有错（格式/署名/过期）-> 默认阻断？
        不。默认按「该条豁免未生效」处理，即该条回到阻断状态。
        文件级错误只在 strict 时阻断，否则已经被逐条降级处理了。
      - strict_waivers 且存在失效豁免（过期/失配/多余）-> 阻断。
        理由：失效豁免是「以为被覆盖、实际没有」的唯一来源，必须显式处理。
    """
    if level not in GATE_LEVELS:
        raise ValueError(f"未知的 gate 级别 {level!r}，可选 {GATE_LEVELS}")

    if strict_waivers and a.match.any_inactive:
        n = (len(a.match.expired) + len(a.match.stale)
             + len(a.match.escalated) + len(a.match.scope_skipped))
        return GateResult(False, f"{n} 条豁免失效或失配（--strict-waivers 视为阻断）",
                          exit_code=1)

    levels = {
        "none": [],
        "serious": ["serious"],
        "general": ["serious", "general"],
        "anything": ["serious", "general", "notice"],
    }[level]

    # 「仍未处理」= 没有被档位覆盖，也没有被人工豁免。
    # 只按桶名判会漏掉 should_fix —— 那一桶里既有「计划里要修的」，
    # 也有「压根没人管的一般项」，门槛降到 general 时必须一并拦住。
    open_buckets = {"must_fix", "should_fix", "can_ignore", "needs_human"}
    blocking = [i for i in a.verdict.items
                if i.bucket in open_buckets and i.severity in levels]

    if not blocking:
        wa = a.verdict.count("waived")
        tail = f"（另有 {wa} 处已豁免，不计入阻断）" if wa else ""
        return GateResult(True, f"未发现达到 {level} 门槛的未处理项{tail}", exit_code=0)

    head = f"有 {len(blocking)} 处未处理的"
    kinds = "+".join(vd.SEVERITY_LABEL.get(s, s) for s in levels)
    return GateResult(False, f"{head}{kinds}项，未通过 --gate {level}",
                      blocking=blocking, exit_code=1)
