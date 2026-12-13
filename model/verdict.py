"""
FabLoop 结论层：评分 / 分级 / 人话映射 / 一句话结论
==================================================

这一层解决一个问题：**同一份检测结果，要给两种读者看。**

  新手：只想知道「能不能投产、要我改几处、花多少钱」。给他 12 节表格会劝退。
  老手：只想知道「哪几条必须改、代价多少、能不能豁免、出处是什么」。

所以本模块只做「判断」，不做「排版」：
  - 分数与分级         -> Verdict
  - 每条违例归到哪个桶 -> Bucket
  - 规则的人话/后果/豁免 -> 由 data/rule_glossary.json 提供

**一个必须说清的边界：分数不能用来判断「能不能投产」。**
分数是同块板不同版本之间比较的量化工具（改完之后涨了多少分）；
而「能不能投产」只看有没有未处理的严重项。两者刻意解耦 ——
因为「95 分但有一条严重短路风险」和「70 分但只有一堆外观提示」
在工程上是完全不同的两件事，不能被一个数字抹平。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal, Sequence

# --------------------------------------------------------------------------
# 评分权重（公开，专家一定会问）
# --------------------------------------------------------------------------

# 扣分权重：严重 15 / 一般 5 / 提示 1
# 依据：单块板出现 3 条严重项时，实际上已不适合投产；
# 15 分/条意味着 7 条严重项归零，与「严重项不可堆叠」的工程直觉一致。
# 一般项 20 条归零、提示项 100 条归零，用于区分「小毛病很多」的板。
WEIGHT: dict[str, int] = {"serious": 15, "general": 5, "notice": 1}

GRADE_BANDS: tuple[tuple[int, str], ...] = ((90, "A"), (75, "B"), (60, "C"), (0, "D"))

SEVERITY_LABEL = {"serious": "严重", "general": "一般", "notice": "提示"}

# 状态：由「是否有未处理的严重项」决定，与分数无关
STATE_OK = "可投产"
STATE_COND = "有条件可投产"
STATE_BLOCKED = "不可投产"
# 严重项全部由人工签署豁免放行。刻意不叫「可投产」——
# 板子没变，变的是「有人签字愿意承担」，这两件事不能共用同一个绿标。
STATE_WAIVED = "已签署豁免放行"

Bucket = Literal["resolved", "waived", "must_fix", "should_fix", "can_ignore", "needs_human"]

BUCKET_LABEL: dict[str, str] = {
    "resolved": "已解决",
    "waived": "已豁免",
    "must_fix": "必须改",
    "should_fix": "建议改",
    "can_ignore": "可不改",
    "needs_human": "需人工确认",
}


# --------------------------------------------------------------------------
# 人话字典
# --------------------------------------------------------------------------

def normalize_key(text: str) -> str:
    """官方 ruleName 形态各异（SolderMaskBridgeWidth / solder_mask_bridge），统一后再匹配。"""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


@dataclass
class RuleEntry:
    id: str
    name_zh: str
    name_en: str = ""
    stage: str = "fab"
    plain: str = ""
    why: str = ""
    if_ignored: str = ""
    who_bears: str = ""
    fixes: list[str] = field(default_factory=list)
    standard: str = ""
    exempt: str = ""
    difficulty: str = "medium"
    known: bool = True          # False = 未收录规则，报告中显式标注

    @property
    def stage_label(self) -> str:
        return {"fab": "制板", "stencil": "钢网",
                "assembly": "贴装", "panel": "拼板"}.get(self.stage, "其他")


_UNKNOWN = RuleEntry(
    id="unknown", name_zh="（未收录规则）", stage="fab",
    plain="这条规则还没有人话解释",
    if_ignored="请查阅官方 DFM 规则说明",
    standard="官方 PCB_Dfm 规则定义",
    exempt="",
    known=False,
)


class Glossary:
    """
    规则字典。关键是 lookup() **永不返回 None** ——
    匹配不上时返回 known=False 的占位条目，并让报告显式打印「未收录」。

    理由：静默丢弃一条未知规则，等于把风险藏起来；宁可显示「我不认识这条」，
    也不能让用户以为板上干净。
    """

    def __init__(self, rules: Sequence[RuleEntry]):
        self._index: dict[str, RuleEntry] = {}
        for r in rules:
            for k in r.keys:                     # type: ignore[attr-defined]
                self._index[normalize_key(k)] = r
            self._index[normalize_key(r.id)] = r

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Glossary":
        p = Path(path) if path else Path(__file__).resolve().parents[1] / "data" / "rule_glossary.json"
        raw = json.loads(p.read_text(encoding="utf-8"))
        out = []
        for it in raw["rules"]:
            e = RuleEntry(
                id=it["id"], name_zh=it.get("name_zh", ""), name_en=it.get("name_en", ""),
                stage=it.get("stage", "fab"), plain=it.get("plain", ""),
                why=it.get("why", ""), if_ignored=it.get("if_ignored", ""),
                who_bears=it.get("who_bears", ""), fixes=list(it.get("fixes", [])),
                standard=it.get("standard", ""), exempt=it.get("exempt", ""),
                difficulty=it.get("difficulty", "medium"),
            )
            setattr(e, "keys", it.get("keys", []))
            out.append(e)
        return cls(out)

    def lookup(self, rule_name: str) -> RuleEntry:
        hit = self._index.get(normalize_key(rule_name))
        if hit is not None:
            return hit
        # 退化匹配：官方名可能带前后缀（如 "DFM_SolderMaskBridgeWidth_v2"）
        key = normalize_key(rule_name)
        for k, v in self._index.items():
            if k and (k in key or key in k) and len(key) >= 4:
                return v
        return _UNKNOWN

    @property
    def size(self) -> int:
        return len({id(v) for v in self._index.values()})


# --------------------------------------------------------------------------
# 结论对象
# --------------------------------------------------------------------------

@dataclass
class Item:
    """一条违例在结论层的呈现单元。"""
    id: str
    rule: str
    rule_label: str
    severity: str
    bucket: Bucket
    entry: RuleEntry
    measured_mm: float | None = None
    required_mm: float | None = None
    action: str = ""            # 来自成本方案：covered/repair/accept/manual
    cost_customer: float = 0.0
    cost_factory: float = 0.0
    reason: str = ""
    position: tuple[float, float] | None = None
    fingerprint: str = ""
    waiver: dict = field(default_factory=dict)     # 已签署豁免的签署信息

    @property
    def waiver_signer(self) -> str:
        return str(self.waiver.get("signer", "") or "")

    @property
    def is_waived(self) -> bool:
        return self.bucket == "waived"

    @property
    def severity_label(self) -> str:
        return SEVERITY_LABEL.get(self.severity, self.severity)

    @property
    def spec_text(self) -> str:
        if self.measured_mm is None or self.required_mm is None:
            return "无尺寸参数"
        return f"{self.measured_mm:.3f} / {self.required_mm:.3f} mm"

    def one_line(self) -> str:
        """一行说清：什么规则、差多少、会怎样。"""
        if self.measured_mm is not None and self.required_mm is not None:
            gap = self.required_mm - self.measured_mm
            return f"{self.entry.plain}（差 {gap:.3f} mm）"
        return self.entry.plain


@dataclass
class Verdict:
    score: int
    grade: str
    state: str
    state_key: str                      # ok / conditional / blocked
    items: list[Item] = field(default_factory=list)
    total: int = 0

    def bucket(self, name: Bucket) -> list[Item]:
        return [i for i in self.items if i.bucket == name]

    def count(self, name: Bucket) -> int:
        return len(self.bucket(name))

    def stage_counts(self) -> dict[str, int]:
        """按制板/钢网/贴装/拼板分组 —— 直接对应官方『三类风险』的表述。"""
        out: dict[str, int] = {}
        for i in self.items:
            if i.bucket in ("must_fix", "should_fix", "needs_human"):
                out[i.entry.stage_label] = out.get(i.entry.stage_label, 0) + 1
        return out

    def headline(self) -> str:
        parts = [f"{BUCKET_LABEL['must_fix']} {self.count('must_fix')} 处",
                 f"{BUCKET_LABEL['should_fix']} {self.count('should_fix')} 处",
                 f"{BUCKET_LABEL['can_ignore']} {self.count('can_ignore')} 处"]
        if self.count("needs_human"):
            parts.append(f"{BUCKET_LABEL['needs_human']} {self.count('needs_human')} 处")
        tail = "，".join(parts)
        if self.count("resolved"):
            tail = f"已解决 {self.count('resolved')} 处；" + tail
        if self.count("waived"):
            who = "、".join(sorted({i.waiver_signer or "未署名" for i in self.bucket("waived")}))
            tail = f"已豁免 {self.count('waived')} 处（{who} 签署）；" + tail
        return f"{self.state}：{tail}"

    def signers(self) -> list[str]:
        return sorted({i.waiver_signer or "未署名" for i in self.bucket("waived")})


# --------------------------------------------------------------------------
# 评分与分级
# --------------------------------------------------------------------------

def score_of(severities: Iterable[str]) -> tuple[int, str]:
    """返回 (分数, 等级)。未处理项才扣分；已解决项不扣。"""
    penalty = sum(WEIGHT.get(s, 0) for s in severities)
    score = max(0, 100 - penalty)
    grade = "D"
    for th, g in GRADE_BANDS:
        if score >= th:
            grade = g
            break
    return score, grade


def classify(violations: Sequence, plan=None, glossary: Glossary | None = None,
             waived: dict[str, dict] | None = None,
             fingerprints: dict[str, str] | None = None) -> Verdict:
    """
    把违例归到各个桶。

    无成本方案时按严重度粗分（快速体检）；
    有成本方案时按实际处置分（covered 视为已解决，accept 进可不改）。

    ``waived`` 是 {violation_id: 签署信息}。刻意用注入而不是在本模块里 import
    豁免模块 —— 指纹计算属于豁免层，结论层不该知道指纹怎么算。
    """
    gl = glossary or Glossary.load()
    waived = waived or {}
    fingerprints = fingerprints or {}
    decisions = {}
    if plan is not None:
        decisions = {d.violation_id: d for d in plan.decisions}

    items: list[Item] = []
    open_severities: list[str] = []

    for v in violations:
        entry = gl.lookup(v.rule)
        d = decisions.get(v.id)
        w = waived.get(v.id)

        if d is not None and d.action == "covered":
            # 档位已经自然覆盖它了，豁免变成多余 —— 仍记为已解决，
            # 由 pipeline 单独提示「这份豁免可以删了」。
            bucket: Bucket = "resolved"
        elif w is not None:
            bucket = "waived"
            # 豁免**不改善分数**：板子一毫米没动，不能因为有人签了字就变干净。
            # 分数衡量板子，状态衡量放行，两件事分开记。
            open_severities.append(v.severity)
        elif d is not None and d.action == "manual":
            bucket = "needs_human"
            open_severities.append(v.severity)
        elif d is not None and d.action == "accept":
            bucket = "can_ignore"
            # 接受风险的项目仍然计扣分：它是被「评估后接受」，不是「已消除」。
            # 但按提示项权重计（一般项 5 → 1，约为 1/5）——
            # 因为期望损失已被量化并认可，不该再按「没管它」的权重罚。
            open_severities.append(v.severity if v.severity == "serious" else "notice")
        else:
            # 无方案，或方案里判定为 repair
            if v.severity == "serious":
                bucket = "must_fix"
                open_severities.append("serious")
            elif v.severity == "general":
                bucket = "should_fix"
                open_severities.append("general")
            else:
                bucket = "can_ignore"
                open_severities.append("notice")

        items.append(Item(
            id=v.id, rule=v.rule,
            # 未收录的规则优先用违例自带的标签 —— 至少让人看见「走线距板边」，
            # 而不是被统一替换成「（未收录规则）」，把唯一的线索也抹掉。
            # 未收录这件事由 entry.known=False 单独标注，不靠标签承担。
            rule_label=((entry.name_zh or v.rule_label or v.rule) if entry.known
                        else (v.rule_label or v.rule or entry.name_zh)),
            severity=v.severity, bucket=bucket, entry=entry,
            measured_mm=v.measured_mm, required_mm=v.required_mm,
            action=(d.action if d else ""),
            cost_customer=(d.customer_cny if d else 0.0),
            cost_factory=(d.factory_cny if d else 0.0),
            reason=(d.reason if d else ""),
            position=(tuple(v.official["position"])
                      if isinstance(v.official.get("position"), (list, tuple))
                      and len(v.official["position"]) == 2 else None),
            fingerprint=fingerprints.get(v.id, ""),
            waiver=dict(w or {}),
        ))

    score, grade = score_of(open_severities)

    has_open_serious = any(
        i.severity == "serious" and i.bucket in ("must_fix", "needs_human")
        for i in items
    )
    has_waived_serious = any(
        i.severity == "serious" and i.bucket == "waived" for i in items
    )
    has_any_serious = any(i.severity == "serious" for i in items)

    if has_open_serious:
        state, key = STATE_BLOCKED, "blocked"
    elif has_waived_serious:
        state, key = STATE_WAIVED, "waived"
    elif has_any_serious:
        # 严重项都已被覆盖或修复，但修复是否真的落实需人工确认
        state, key = STATE_COND, "conditional"
    else:
        state, key = STATE_OK, "ok"

    v = Verdict(score=score, grade=grade, state=state, state_key=key,
                items=items, total=len(items))
    return v


# --------------------------------------------------------------------------
# 一句话结论（给新手看的最终那句）
# --------------------------------------------------------------------------

def brief_sentence(v: Verdict, plan=None, cost=None, label: str = "") -> str:
    """
    生成一页结论单顶部的那句话。要求：不用术语，读完就知道该干什么。

    ``label`` 是金额来源标签（``[价目]``/``[假设]``），由渲染层传入。
    模型层不定义标签常量 —— 标签属于「怎么呈现」，不属于「怎么判断」。
    """
    n = v.total
    if n == 0:
        return "这块板没查出问题，可以直接下单。"

    must, should, ignore = v.count("must_fix"), v.count("should_fix"), v.count("can_ignore")
    human = v.count("needs_human")
    waived = v.count("waived")

    if v.state_key == "blocked":
        head = f"这块板现在不能直接下单：有 {must} 处必须改。"
    elif v.state_key == "waived":
        who = "、".join(v.signers())
        head = (f"这块板可以下单，但有 {waived} 处是人工签署豁免放行的（{who}）——"
                f"不是修好了，是有人签字承担了风险。")
    elif v.state_key == "conditional":
        res = v.count("resolved")
        head = f"这块板可以下单，但有 {res} 处要靠改版图或升工艺档才能真正解决。"
    elif should:
        head = f"这块板可以直接下单：没有必须改的项，另有 {should} 处建议优化。"
    else:
        head = f"这块板可以直接下单：{n} 处都只是小提示，不影响生产。"

    if human:
        head += f"另有 {human} 处我判断不了，需要你自己确认。"

    if plan is not None:
        head += (f" 按下方推荐方案处理，客户支出约 {plan.customer_cny:,.0f} 元"
                 f"{f'（{label}）' if label else ''}，"
                 f"其中需要你动手 {plan.hours(cost) if cost else 0:.1f} 小时。")
    return head
