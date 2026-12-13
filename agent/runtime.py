"""Agent 运行时 / The agent loop
=============================

一个刻意做得很小的循环，因为评审真正会问的不是「循环有多少层」，而是
**「模型到底能改什么」**。这里的答案是：

    模型只能选案例、选门槛、给 λ 与片数、写三句说明。
    它不能改判定、不能改金额、不能调外部命令。

流程：

    用户中文需求
      → 模型（第 1..N 步）挑工具
        → list_cases：看有哪些案例
        → analyze   ：跑确定性的管线，拿回结构化观察
      → 模型（最后一步）写 ≤3 句说明
      → 数字审计：说明里的数字必须在工具输出里出现，否则整段丢弃
      → 模板渲染备忘单（数字全部来自 model/）
      → 落一份可回放的运行记录（transcript + memo sha256）

``run_agent`` 是唯一的入口；``replay`` 用同一份记录在无 Key 的机器上复算。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 允许从任意 cwd 调用
    sys.path.insert(0, str(ROOT))

from model import pipeline as pl  # noqa: E402
from model.factory_ledger import ESTIMATE_NOTICE  # noqa: E402

from agent import intent as it  # noqa: E402
from agent import memo as memo_mod  # noqa: E402
from agent.provider import Completion, ModelRef, Provider, RecordedProvider  # noqa: E402

RUN_SCHEMA = "fabiloop.agentrun/1"
MAX_TOOL_STEPS = 3
MAX_CORRECTIONS = 2


class AgentRunError(RuntimeError):
    """模型没能在步数内给出可用的结论。绝不返回半成品。"""


SYSTEM_PROMPT = """你是 FabLoop 的调度器。FabLoop 是一个 PCB 制造闭环工具：
它采信嘉立创 EDA 官方 DFM 判定，把每条违规同时交给「改版图（花工时）」与
「升工艺档（加钱）」两条出路，用双账本求总代价最低的组合。

你只负责两件事：把用户的中文需求翻译成对工具的调用；把工具结果讲成人话。
你不负责判定、不负责算钱、不许自己编数字。

可用工具（每步只输出一个 JSON 对象）：

1) 列出可分析案例
{"tool":"list_cases","args":{}}

2) 运行分析
{"tool":"analyze","args":{"case":"<案例名>","gate":"serious|general|anything|none",
                          "lam":1.0,"quantity":5,"goal":"一句话复述用户目标"}}
   - case 必须来自 list_cases 的结果，不许发明
   - gate：serious=只拦未豁免严重项；general=严重+一般；anything=全部；none=只出报告
   - lam：客户一元相当于多少元板厂成本，0.05~20，默认 1.0
   - quantity：片数，1~10000，可省略（默认取板参数）

3) 给出最终说明
{"say":"不超过 3 句中文"}

规则：
- 先 list_cases，再 analyze，最后 say。不要跳过 list_cases。
- say 里出现的每一个数字，都必须能在 analyze 返回的 JSON 里找到原值。
  想表达比例就写「约一半」，不要写 37% 这类没算过的数。
- 不要输出 JSON 之外的任何文字、不要用 Markdown 代码围栏。
- 用户要求做你做不到的事（自动重布线、重写规则、打板），直接说做不到并指出替代动作。
"""


@dataclass
class AgentRun:
    request: str
    intent: it.Intent
    analysis: Any
    gate: Any
    memo: str
    model: ModelRef
    transcript: list[str] = field(default_factory=list)
    say: str = ""
    say_status: str = "ok"
    offending_numbers: list[str] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    observation: dict[str, Any] = field(default_factory=dict)
    live: bool = True

    @property
    def exit_code(self) -> int:
        return int(getattr(self.gate, "exit_code", 0))

    @property
    def memo_sha256(self) -> str:
        return memo_mod.memo_sha256(self.memo)


# --------------------------------------------------------------------------
# 案例与工具
# --------------------------------------------------------------------------

def list_cases(cases_root: Path | None = None) -> list[dict[str, Any]]:
    root = Path(cases_root) if cases_root else ROOT / "cases"
    out: list[dict[str, Any]] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        issues = d / "dfm_issues.json"
        has_dfm = issues.exists()
        available = True
        if has_dfm:
            try:
                available = json.loads(issues.read_text(encoding="utf-8")).get("available") is not False
            except (OSError, json.JSONDecodeError):  # pragma: no cover - 坏文件按不可用处理
                available = False
        out.append({
            "name": d.name,
            "hasDfmIssues": has_dfm,
            "officialDfmAvailable": available,
            "note": "" if (has_dfm and available) else "官方判定不可用：会以退出码 3 拒绝放行",
        })
    return out


def _observation(a, gate, gate_level: str) -> dict[str, Any]:
    """模型能看到的全部事实。审计用的「允许数字」也来自这里。"""
    v = a.verdict
    counts = {b: v.count(b) for b in
              ("resolved", "waived", "must_fix", "should_fix", "can_ignore", "needs_human")}
    rec = a.plan
    return {
        "case": a.case,
        "board": {
            "sizeMm": (a.board or {}).get("size_mm"),
            "layers": (a.board or {}).get("layers"),
            "quantity": a.cost.quantity,
            "rev": (a.board or {}).get("rev"),
        },
        "verdict": {
            "state": v.state, "stateKey": v.state_key,
            "score": v.score, "grade": v.grade, "total": v.total, "counts": counts,
        },
        "gate": {"level": gate_level, "passed": gate.passed,
                 "reason": gate.reason, "exitCode": gate.exit_code},
        "recommended": {
            "title": rec.title,
            "customerCny": round(rec.customer_cny, 2),
            "factoryCny": round(rec.factory_cny, 2),
            "jointCny": round(rec.joint(), 2),
            "hours": round(rec.hours(a.cost), 2),
            "tier": rec.tier.id,
        },
        "baselines": {
            "allRepair": {"title": a.baseline_a.title,
                          "jointCny": round(a.baseline_a.joint(), 2)},
            "allUpgrade": {"title": a.baseline_b.title,
                           "jointCny": round(a.baseline_b.joint(), 2)},
        },
        "items": [
            {"id": i.id, "rule": i.rule, "ruleLabel": i.rule_label,
             "severity": i.severity, "bucket": i.bucket, "action": i.action,
             "costCustomerCny": round(i.cost_customer, 2),
             "costFactoryCny": round(i.cost_factory, 2)}
            for i in v.items
        ],
        "sourceLabels": {
            "money": memo_mod.tier_label(rec.tier),
            "notice": ESTIMATE_NOTICE,
        },
    }


def _run_tool(tool: it.ToolCall, *, state: dict[str, Any], cases_root: Path,
              labor_rate: float) -> dict[str, Any]:
    if tool.tool == "list_cases":
        return {"cases": list_cases(cases_root)}
    if tool.tool == "analyze":
        if state.get("analysis") is not None:
            raise AgentRunError("已经分析过案例了，请不要重复 analyze，直接给出 say")
        cases = [c["name"] for c in list_cases(cases_root)]
        parsed = it.parse_intent(tool.args, cases)
        a = pl.analyze(cases_root / parsed.case, lam=parsed.lam,
                       labor_rate_cny_h=labor_rate, quantity=parsed.quantity)
        g = pl.gate(a, parsed.gate)
        state.update(intent=parsed, analysis=a, gate=g)
        return _observation(a, g, parsed.gate)
    raise AgentRunError(f"未知工具：{tool.tool}")


# --------------------------------------------------------------------------
# 主循环
# --------------------------------------------------------------------------

def run_agent(request: str, provider: Provider, *,
              cases_root: Path | None = None,
              labor_rate: float = pl.DEFAULT_LABOR_CNY_H,
              max_tool_steps: int = MAX_TOOL_STEPS) -> AgentRun:
    if not (request or "").strip():
        raise AgentRunError("需求为空。给一句中文，例如：帮我看看 demo_3ph_motor 能不能投产、贵不贵")

    root = Path(cases_root) if cases_root else ROOT / "cases"
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"用户需求：{request}\n\n"
            f"可用案例：{', '.join(c['name'] for c in list_cases(root))}\n"
            "请先调用 list_cases，再调用 analyze，最后用 say 回答。只输出 JSON。")},
    ]
    transcript: list[str] = []
    steps: list[dict[str, Any]] = []
    state: dict[str, Any] = {"analysis": None, "intent": None, "gate": None}
    say = ""
    corrections = 0

    for _ in range(max_tool_steps + MAX_CORRECTIONS + 2):
        comp: Completion = provider.complete(messages)
        transcript.append(comp.content)
        try:
            action = it.parse_tool_or_final(comp.content)
        except it.IntentError as exc:
            if corrections >= MAX_CORRECTIONS:
                raise AgentRunError(f"模型连续给出不合法的输出：{exc}") from exc
            corrections += 1
            messages.append({"role": "assistant", "content": comp.content})
            messages.append({"role": "user", "content":
                             f"上一步不合法：{exc}。只输出一个 JSON 对象，格式见系统提示。"})
            continue

        if isinstance(action, it.Final):
            say = action.say
            break

        # 工具调用
        messages.append({"role": "assistant", "content": comp.content})
        try:
            obs = _run_tool(action, state=state, cases_root=root, labor_rate=labor_rate)
        except (it.IntentError, AgentRunError) as exc:
            if corrections >= MAX_CORRECTIONS:
                raise AgentRunError(f"工具调用失败：{exc}") from exc
            corrections += 1
            messages.append({"role": "user", "content": f"工具调用被拒绝：{exc}。请修正后重试。"})
            continue
        steps.append({"tool": action.tool, "args": action.args})
        messages.append({"role": "user", "content":
                         "工具结果（JSON）：\n" + json.dumps(obs, ensure_ascii=False, indent=1)
                         + "\n\n下一步：若还没写说明，输出 {\"say\":\"...\"}；否则可继续调工具。"})

    if state["analysis"] is None:
        raise AgentRunError("模型始终没有调用 analyze，无法给出结论。")
    if not say:
        raise AgentRunError("模型没有给出最终说明。")

    analysis, gate, parsed = state["analysis"], state["gate"], state["intent"]
    observation = _observation(analysis, gate, parsed.gate)
    ok, offending = it.audit_numbers(say, grounded_text=[json.dumps(observation, ensure_ascii=False),
                                                          request])
    status = "ok" if ok else "rejected"
    memo_text = memo_mod.render(
        analysis, gate, model_label=provider.model.label,
        say=say if ok else "", say_status=status,
        intent_goal=parsed.goal or request, gate_level=parsed.gate)

    return AgentRun(
        request=request, intent=parsed, analysis=analysis, gate=gate, memo=memo_text,
        model=provider.model, transcript=transcript, say=say if ok else "",
        say_status=status, offending_numbers=offending, steps=steps,
        observation=observation, live=not getattr(provider, "is_recorded", False),
    )


# --------------------------------------------------------------------------
# 运行记录：给评审复算用
# --------------------------------------------------------------------------

def record_of(run: AgentRun, *, notes: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "schema": RUN_SCHEMA,
        "recordedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "live": run.live,
        "provider": run.model.as_dict(),
        "request": run.request,
        "transcript": list(run.transcript),
        "intent": run.intent.as_dict(),
        "steps": list(run.steps),
        "result": {
            "case": run.analysis.case,
            "state": run.analysis.verdict.state,
            "score": run.analysis.verdict.score,
            "grade": run.analysis.verdict.grade,
            "exitCode": run.exit_code,
            "gatePassed": bool(run.gate.passed),
            "sayStatus": run.say_status,
        },
        "memoSha256": run.memo_sha256,
        "notes": list(notes),
    }


def replay_record(record: dict[str, Any], *,
                  cases_root: Path | None = None) -> tuple[AgentRun, bool]:
    """用记录里的 transcript 复算一次，返回 (运行结果, memo 是否与记录一致)。"""
    if record.get("schema") != RUN_SCHEMA:
        raise AgentRunError(f"记录 schema 是 {record.get('schema')!r}，期望 {RUN_SCHEMA}")
    provider_info = record.get("provider") or {}
    model = ModelRef(
        vendor=str(provider_info.get("vendor") or "recorded"),
        requested=str(provider_info.get("modelRequested") or ""),
        returned=str(provider_info.get("modelReturned") or ""),
        base_url=str(provider_info.get("baseUrl") or ""),
    )
    provider = RecordedProvider(record.get("transcript") or [], model=model)
    run = run_agent(str(record.get("request") or ""), provider, cases_root=cases_root)
    return run, run.memo_sha256 == record.get("memoSha256")


def load_record(path: str | Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AgentRunError(f"读不了运行记录 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise AgentRunError(f"运行记录 {path} 顶层必须是 JSON 对象")
    return data


__all__ = [
    "AgentRun", "AgentRunError", "RUN_SCHEMA", "SYSTEM_PROMPT",
    "list_cases", "run_agent", "record_of", "replay_record", "load_record",
]
