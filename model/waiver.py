"""
FabLoop 豁免簿 / Waiver book
============================

豁免是这类工具最常见、也最容易腐化的功能。做不好有三种死法：

1. **绑在「第几条」上。**
   板上加一个过孔，V1 变 V2，豁免全部错位 —— 从此有一处真实风险，
   被一份本来写给别处的理由悄悄盖住，而且没人会发现。

2. **只要一个勾。**
   没有理由、没有署名、没有日期，等于给「静默忽略」开了一道正门。
   半年后问「这条为什么不改」，答案永远是「不知道，反正当时勾了」。

3. **永不到期。**
   特殊工艺、试产验证、客户指定 —— 这些理由都有保质期。
   永不到期的豁免是技术债的记账方式。

所以本模块只有三条硬规则：**绑几何指纹、必须署名、到期即失效。**

指纹 = 规则名 + 层 + 量化坐标。刻意**不包含**序号，也**不包含**实测值：

- 含序号：任何插入/删除都会让豁免错位（上面第 1 条死法）
- 含实测值：把 0.08 mm 改到 0.075 mm 仍不合格时，应是同一条豁免继续有效，
  而不是变成「一条失效 + 一条新增」

坐标量化到 ``POS_QUANTUM_MM``（默认 0.1 mm）。这是有意的取舍：
位移超过一个量化格视为「换了位置」，需要重新确认。
宁可多问一次，也不要复用一份前提已经不对的豁免。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, Literal, Sequence

from model.verdict import normalize_key

SCHEMA_ID = "fabiloop.waiver/1"
DEFAULT_FILENAME = "waiver.json"

# 坐标量化格（mm）。0.1 mm 约为常见工艺精度量级，也是人能指认的位置粒度。
POS_QUANTUM_MM = 0.1

# 理由与署名的最小长度。不是为了凑字数，是为了挡掉 "ok" "test" "n/a" 这类占位。
MIN_REASON_CHARS = 8
MIN_SIGNER_CHARS = 2

SEVERITY_RANK = {"notice": 0, "general": 1, "serious": 2}

Basis = Literal["position", "object", "rule"]

# 指纹依据的可靠度。rule 级最弱：同一规则下任何一条都会被这份豁免覆盖。
BASIS_WARNING = {
    "position": "",
    "object": "该违例没有坐标字段，指纹退化到对象 id —— 对象 id 可能随工程重导入变化",
    "rule": "该违例既无坐标也无对象 id，指纹退化到规则级 —— 这份豁免会覆盖该规则的全部违例",
}


# --------------------------------------------------------------------------
# 指纹
# --------------------------------------------------------------------------

def _quantize(value: float, quantum: float) -> int:
    return int(round(float(value) / quantum))


def fingerprint_of(official: dict, rule: str = "",
                   quantum: float = POS_QUANTUM_MM) -> tuple[str, Basis]:
    """
    由官方字段算出稳定指纹。返回 (指纹, 依据等级)。

    只读官方原值，不读 fabloop 块 —— 因为 fabloop 块是我们自己的推断，
    可能在版本之间变化；豁免必须绑在平台的原始事实上。
    """
    rule_key = normalize_key(rule or official.get("ruleName", ""))

    layers = official.get("layers") or official.get("layerIds") or []
    layer_key = "+".join(sorted(normalize_key(str(x)) for x in layers)) or "-"

    pos = official.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        try:
            pos_key, basis = f"p{_quantize(pos[0], quantum)}:{_quantize(pos[1], quantum)}", "position"
        except (TypeError, ValueError):
            pos_key, basis = _object_key(official), "object"
    else:
        pos_key = _object_key(official)
        basis = "object" if pos_key != "obj:-|-" else "rule"

    raw = f"{rule_key}|{layer_key}|{pos_key}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16], basis


def _object_key(official: dict) -> str:
    # 键存在但值为 None 也要当成「没有」，否则 fingerprint 会把 "None" 当成对象 id，
    # 让所有无 id 的违例共用同一份豁免 —— 这正是最危险的那类静默覆盖。
    o1 = official.get("obj1") or "-"
    o2 = official.get("obj2") or "-"
    return f"obj:{o1}|{o2}"


def short(fp: str) -> str:
    """终端里显示用的短指纹。仍然可读，且能贴回 waiver add。"""
    return fp[:8]


# --------------------------------------------------------------------------
# 问题清单（校验不抛异常，一次性全部报出）
# --------------------------------------------------------------------------

Level = Literal["error", "warn"]


@dataclass
class Problem:
    level: Level
    code: str
    message: str
    fingerprint: str = ""

    def __str__(self) -> str:
        mark = "错误" if self.level == "error" else "提醒"
        tail = f"（{short(self.fingerprint)}）" if self.fingerprint else ""
        return f"[{mark}] {self.message}{tail}"

    @property
    def is_error(self) -> bool:
        return self.level == "error"


# --------------------------------------------------------------------------
# 单条豁免
# --------------------------------------------------------------------------

@dataclass
class Waiver:
    fingerprint: str
    reason: str = ""
    signer: str = ""
    date: str = ""
    expires: str = ""
    rule: str = ""                       # 仅作可读性，不参与匹配
    severity_hint: str = ""              # 签署时该条的严重度，用于「前提是否变了」校验
    scope: dict = field(default_factory=dict)
    note: str = ""

    @property
    def short_id(self) -> str:
        return short(self.fingerprint)

    def expired(self, at: date | None = None) -> bool:
        if not self.expires:
            return False
        try:
            return date.fromisoformat(self.expires) < (at or date.today())
        except ValueError:
            return False

    def days_left(self, at: date | None = None) -> int | None:
        if not self.expires:
            return None
        try:
            return (date.fromisoformat(self.expires) - (at or date.today())).days
        except ValueError:
            return None

    def to_dict(self) -> dict:
        d: dict = {
            "fingerprint": self.fingerprint,
            "reason": self.reason,
            "signer": self.signer,
            "date": self.date,
        }
        for k in ("expires", "rule", "severity_hint", "note"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.scope:
            d["scope"] = dict(self.scope)
        return d

    def audit_line(self) -> str:
        """一行审计文案：谁、何时、凭什么、到何时。"""
        bits = [f"由 {self.signer or '（未署名）'} 于 {self.date or '（无日期）'} 签署"]
        if self.expires:
            left = self.days_left()
            if left is not None and left < 0:
                bits.append(f"有效期至 {self.expires}（已过期）")
            elif left is not None and left <= 30:
                bits.append(f"有效期至 {self.expires}（剩 {left} 天）")
            else:
                bits.append(f"有效期至 {self.expires}")
        else:
            bits.append("无到期日")
        return "，".join(bits)


# --------------------------------------------------------------------------
# 豁免簿
# --------------------------------------------------------------------------

@dataclass
class MatchResult:
    """一次匹配的完整结果。所有分支都要能被报告出来，不能有静默路径。"""
    applied: dict[str, Waiver] = field(default_factory=dict)      # violation_id -> waiver
    stale: list[Waiver] = field(default_factory=list)             # 匹配不到任何违例
    expired: list[Waiver] = field(default_factory=list)           # 已过期，未生效
    escalated: list[tuple[Waiver, str]] = field(default_factory=list)  # 严重度升高，未生效
    scope_skipped: list[Waiver] = field(default_factory=list)     # 板号不符

    @property
    def any_inactive(self) -> bool:
        return bool(self.stale or self.expired or self.escalated or self.scope_skipped)


class WaiverBook:
    """
    豁免簿。加载不抛异常 —— 一切问题收进 ``problems``，由上层决定如何处理。

    理由：一个格式错误的 waiver.json 不应该让工具直接崩掉，
    而应该让报告明确显示「豁免文件有问题，本次未采信」。
    崩掉的话，用户会以为是被豁免了。
    """

    def __init__(self, waivers: Sequence[Waiver] = (), source: Path | None = None):
        self.waivers: list[Waiver] = list(waivers)
        self.source = source
        self.problems: list[Problem] = []
        self._index: dict[str, Waiver] = {}
        for w in self.waivers:
            self._index.setdefault(w.fingerprint, w)

    # ---- 载入 ----

    @classmethod
    def empty(cls) -> "WaiverBook":
        return cls()

    @classmethod
    def load(cls, path: str | Path, at: date | None = None) -> "WaiverBook":
        p = Path(path)
        if not p.exists():
            return cls([], source=p)

        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            b = cls([], source=p)
            b.problems.append(Problem("error", "waiver_unreadable",
                                      f"豁免文件无法解析，本次未采信任何豁免：{exc}"))
            return b

        items = raw.get("waivers", raw if isinstance(raw, list) else [])
        book = cls([], source=p)

        if isinstance(raw, dict) and raw.get("schema") and raw["schema"] != SCHEMA_ID:
            book.problems.append(Problem(
                "warn", "schema_mismatch",
                f"豁免文件 schema 为 {raw['schema']}，当前工具期望 {SCHEMA_ID}，"
                f"将按兼容模式读取"))

        seen: dict[str, int] = {}
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                book.problems.append(Problem("error", "entry_not_object",
                                             f"第 {i + 1} 条豁免不是对象，已跳过"))
                continue
            w = Waiver(
                fingerprint=str(it.get("fingerprint", "")).strip(),
                reason=str(it.get("reason", "")).strip(),
                signer=str(it.get("signer", "")).strip(),
                date=str(it.get("date", "")).strip(),
                expires=str(it.get("expires", "")).strip(),
                rule=str(it.get("rule", "")).strip(),
                severity_hint=str(it.get("severity_hint", "")).strip(),
                scope=dict(it.get("scope", {}) or {}),
                note=str(it.get("note", "")).strip(),
            )
            book.waivers.append(w)
            seen[w.fingerprint] = seen.get(w.fingerprint, 0) + 1

        book.problems.extend(book._validate_entries(seen, at))
        book._reindex()
        return book

    def _reindex(self) -> None:
        self._index = {}
        for w in self.waivers:
            self._index.setdefault(w.fingerprint, w)

    def _validate_entries(self, seen: dict[str, int], at: date | None) -> list[Problem]:
        out: list[Problem] = []
        reported_dup: set[str] = set()
        for w in self.waivers:
            fp = w.fingerprint

            if not fp:
                out.append(Problem("error", "missing_fingerprint",
                                   "有一条豁免没有 fingerprint，已忽略"))
                continue

            if seen.get(fp, 0) > 1 and fp not in reported_dup:
                reported_dup.add(fp)
                out.append(Problem("error", "duplicate_fingerprint",
                                   f"同一处出现 {seen[fp]} 条豁免，签署理由互相矛盾，请合并为一条",
                                   fp))

            if len(w.reason) < MIN_REASON_CHARS:
                out.append(Problem("error", "reason_too_short",
                                   f"理由不足 {MIN_REASON_CHARS} 字（当前 {len(w.reason)} 字）。"
                                   f"豁免必须写清「为什么这处可以接受」，不接受占位符", fp))

            if len(w.signer) < MIN_SIGNER_CHARS:
                out.append(Problem("error", "missing_signer",
                                   "缺少签署人。没人署名的豁免等于没人负责", fp))

            if not w.date:
                out.append(Problem("error", "missing_date", "缺少签署日期", fp))
            else:
                try:
                    date.fromisoformat(w.date)
                except ValueError:
                    out.append(Problem("error", "bad_date",
                                       f"签署日期 '{w.date}' 不是 YYYY-MM-DD", fp))

            if w.expires:
                try:
                    exp = date.fromisoformat(w.expires)
                except ValueError:
                    out.append(Problem("error", "bad_expiry",
                                       f"到期日 '{w.expires}' 不是 YYYY-MM-DD", fp))
                else:
                    try:
                        if exp < date.fromisoformat(w.date):
                            out.append(Problem("error", "expiry_before_date",
                                               f"到期日 {w.expires} 早于签署日 {w.date}", fp))
                    except ValueError:
                        pass
                    if exp < (at or date.today()):
                        out.append(Problem("error", "expired",
                                           f"豁免已于 {w.expires} 过期，本次不生效。"
                                           f"若前提仍成立请重新签署并延期", fp))
            elif w.severity_hint == "serious":
                out.append(Problem("error", "serious_without_expiry",
                                   "严重项的豁免必须有到期日 —— 严重项永久豁免等于永久不修", fp))

        return out

    # ---- 查询 ----

    def __len__(self) -> int:
        return len(self.waivers)

    def __bool__(self) -> bool:
        return bool(self.waivers)

    def get(self, fp: str) -> Waiver | None:
        return self._index.get(fp)

    @property
    def error_free(self) -> bool:
        return not any(p.is_error for p in self.problems)

    def blocking_problems(self) -> list[Problem]:
        return [p for p in self.problems if p.is_error]

    # ---- 匹配 ----

    def match(self, violations: Iterable, board_rev: str = "",
              at: date | None = None) -> MatchResult:
        """
        把豁免簿对到当次扫描结果上。

        四类「匹配上了但不生效」的情形全部单列，一个都不许静默：
          expired / escalated（严重度升高）/ scope_skipped（板号不符）/ stale（匹配不到）
        """
        res = MatchResult()
        today = at or date.today()
        used: set[str] = set()

        for v in violations:
            fp, _basis = fingerprint_of(v.official, v.rule)
            w = self._index.get(fp)
            if w is None:
                continue
            used.add(fp)

            if w.expired(today):
                res.expired.append(w)
                continue

            # 有范围限定的豁免，在无法确认板号时一律不生效。
            # 「不知道是哪块板」不等于「就是这块板」——
            # 放过的代价是一处风险被一份写给别的板的理由盖住。
            if w.scope.get("board_rev"):
                if not board_rev or w.scope["board_rev"] != board_rev:
                    res.scope_skipped.append(w)
                    continue

            signed = w.severity_hint or ""
            if signed and SEVERITY_RANK.get(v.severity, 1) > SEVERITY_RANK.get(signed, 1):
                res.escalated.append((w, signed))
                continue

            res.applied[v.id] = w

        for w in self.waivers:
            if w.fingerprint not in used:
                res.stale.append(w)

        return res

    # ---- 维护 ----

    def add(self, waiver: Waiver) -> None:
        """新增或覆盖同指纹的旧条目（重新签署的语义）。"""
        self.waivers = [w for w in self.waivers if w.fingerprint != waiver.fingerprint]
        self.waivers.append(waiver)
        self._reindex()

    def remove(self, fingerprint: str) -> bool:
        before = len(self.waivers)
        self.waivers = [w for w in self.waivers if w.fingerprint != fingerprint]
        self._reindex()
        return len(self.waivers) != before

    def save(self, path: str | Path | None = None) -> Path:
        p = Path(path) if path else (self.source or Path(DEFAULT_FILENAME))
        payload = {
            "schema": SCHEMA_ID,
            "_comment": ("豁免 = 人工签署的风险接受。每条必须有 fingerprint / reason / "
                         "signer / date；严重项还必须有 expires。"
                         "fingerprint 由规则名+层+量化坐标算出，与序号无关。"),
            "waivers": [w.to_dict() for w in
                        sorted(self.waivers, key=lambda x: x.fingerprint)],
        }
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.source = p
        return p


# --------------------------------------------------------------------------
# 便捷：从一条官方违例直接造一条豁免（供 waiver add 使用）
# --------------------------------------------------------------------------

def make_waiver(official: dict, rule: str, reason: str, signer: str,
                expires: str = "", severity: str = "",
                board_rev: str = "", note: str = "",
                at: date | None = None) -> Waiver:
    fp, basis = fingerprint_of(official, rule)
    if basis != "position":
        raise ValueError(
            f"该违例的定位依据不可靠（{basis}）：{BASIS_WARNING[basis]}。"
            f"请先确认该规则是否带坐标字段，再决定是否豁免。")
    return Waiver(
        fingerprint=fp, reason=reason.strip(), signer=signer.strip(),
        date=(at or date.today()).isoformat(), expires=expires.strip(),
        rule=rule, severity_hint=severity,
        scope={"board_rev": board_rev} if board_rev else {}, note=note.strip(),
    )
