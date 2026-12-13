"""模型输出的解析与校验 / Parsing the model's JSON, and refusing to trust it
==========================================================================

大模型会做三件让人头疼的事：套代码围栏、多写解释、把不存在的案例名编出来。
本模块的立场是**解析要宽容，校验要苛刻**：

- 宽容：允许 ```json 围栏、允许前后多写几句话（只取第一个完整 JSON 对象）。
- 苛刻：案例名必须在 ``cases/`` 里真实存在；gate 必须是四个枚举之一；
  λ 与片数必须落在物理上说得通的区间。任一条不满足就抛 ``IntentError``，
  由上层带着「可选项清单」让模型重来一次。

这里不做的事：不猜用户想要什么。模型给不出合法意图，就报错，不替它编。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

# 与 model.pipeline.GATE_LEVELS 保持一致；这里刻意复制一份字符串常量，
# 是为了让本模块不依赖 model 包，测试可以单独跑。
GATE_LEVELS: tuple[str, ...] = ("none", "serious", "general", "anything")

LAM_MIN, LAM_MAX = 0.05, 20.0
QTY_MIN, QTY_MAX = 1, 10_000
GOAL_MAX_CHARS = 200

TOOLS: tuple[str, ...] = ("list_cases", "analyze")


class IntentError(ValueError):
    """模型输出不合法。消息里必须带上「合法值是什么」，好让模型自我修正。"""


@dataclass(frozen=True)
class Intent:
    """模型对「用户到底要什么」的结构化理解。"""

    case: str
    gate: str = "serious"
    lam: float = 1.0
    quantity: int | None = None
    goal: str = ""
    focus: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "case": self.case,
            "gate": self.gate,
            "lam": self.lam,
            "quantity": self.quantity,
            "goal": self.goal,
            "focus": list(self.focus),
        }


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Final:
    say: str


def _extract_json_object(text: str) -> dict[str, Any]:
    """从一段可能带围栏/前后文的输出里取出第一个 JSON 对象。"""
    if not isinstance(text, str) or not text.strip():
        raise IntentError("模型返回为空")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise IntentError(f"模型输出里没有 JSON 对象：{text[:200]}")
    try:
        obj = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError as exc:
        raise IntentError(f"模型输出的 JSON 无法解析：{exc}；原文前 200 字：{text[:200]}") from exc
    if not isinstance(obj, dict):
        raise IntentError("模型输出的顶层必须是 JSON 对象")
    return obj


def parse_tool_or_final(text: str) -> ToolCall | Final:
    """把一步模型输出解析成「调工具」或「给结论」。"""
    obj = _extract_json_object(text)
    if "tool" in obj:
        tool = str(obj.get("tool") or "")
        if tool not in TOOLS:
            raise IntentError(f"未知工具 {tool!r}，可选：{', '.join(TOOLS)}")
        args = obj.get("args") or {}
        if not isinstance(args, dict):
            raise IntentError("tool 的 args 必须是 JSON 对象")
        return ToolCall(tool=tool, args=args)
    for key in ("say", "final", "answer"):
        if key in obj:
            say = obj.get(key)
            if isinstance(say, dict):  # 有些模型会把 say 写成对象，容错取值
                say = say.get("text") or json.dumps(say, ensure_ascii=False)
            return Final(say=str(say or "").strip())
    raise IntentError(
        '每步必须二选一：{"tool":"analyze","args":{...}} 或 {"say":"..."}')


def _as_float(value: Any, *, name: str, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise IntentError(f"{name} 必须是数字，收到 {value!r}") from exc
    if not (LAM_MIN <= num <= LAM_MAX):
        raise IntentError(f"{name} 必须在 {LAM_MIN}~{LAM_MAX} 之间，收到 {num}")
    return num


def _as_quantity(value: Any) -> int | None:
    if value in (None, "", 0):
        return None
    try:
        qty = int(value)
    except (TypeError, ValueError) as exc:
        raise IntentError(f"quantity 必须是整数，收到 {value!r}") from exc
    if not (QTY_MIN <= qty <= QTY_MAX):
        raise IntentError(f"quantity 必须在 {QTY_MIN}~{QTY_MAX} 之间，收到 {qty}")
    return qty


def parse_intent(payload: dict[str, Any], allowed_cases: Sequence[str]) -> Intent:
    """校验模型给出的意图。``allowed_cases`` 只接受真实存在的案例目录名。"""
    if not isinstance(payload, dict):
        raise IntentError("intent 必须是 JSON 对象")
    case = str(payload.get("case") or "").strip()
    if not case:
        raise IntentError(f"缺少 case。可选：{', '.join(allowed_cases)}")
    if case not in allowed_cases:
        raise IntentError(
            f"案例 {case!r} 不存在。只能从这些里选：{', '.join(allowed_cases)}")

    gate = str(payload.get("gate") or "serious").strip()
    if gate not in GATE_LEVELS:
        raise IntentError(f"gate 必须是 {', '.join(GATE_LEVELS)} 之一，收到 {gate!r}")

    lam = _as_float(payload.get("lam"), name="lam", default=1.0)
    quantity = _as_quantity(payload.get("quantity"))

    goal = str(payload.get("goal") or "").strip()
    if len(goal) > GOAL_MAX_CHARS:
        goal = goal[:GOAL_MAX_CHARS]

    focus_raw = payload.get("focus") or ()
    if isinstance(focus_raw, str):
        focus_raw = (focus_raw,)
    focus: tuple[str, ...] = tuple(str(x) for x in focus_raw if str(x).strip())[:6]

    return Intent(case=case, gate=gate, lam=lam, quantity=quantity, goal=goal, focus=focus)


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def numbers_in(text: str) -> list[str]:
    """抽取文本里的数字（含小数）。用于「模型有没有自己编数」的审计。"""
    return _NUM_RE.findall(text or "")


def audit_numbers(say: str, *, grounded_text: Iterable[str]) -> tuple[bool, list[str]]:
    """检查模型写的每个数字是否都出现在工具输出里。

    返回 ``(是否通过, 越界数字列表)``。

    为什么值得这一步：模型很擅长写「这样可省 37%」，而 37% 根本没被算过。
    与其在文档里承诺「我们不编数」，不如让代码把它拦下来——被拦下的说明
    会整段丢弃，并在备忘单里写明原因。
    """
    haystack = "\n".join(grounded_text)
    allowed = set(numbers_in(haystack))
    offending: list[str] = []
    for token in numbers_in(say):
        # 允许整数与小数互相匹配：工具输出 561，模型写 561.0 也算有据。
        if token in allowed:
            continue
        try:
            value = float(token)
        except ValueError:  # pragma: no cover - 正则保证可转
            offending.append(token)
            continue
        if any(abs(float(a) - value) < 1e-9 for a in allowed):
            continue
        offending.append(token)
    return (not offending, offending)
