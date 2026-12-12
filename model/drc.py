"""
DRC 二次复核 —— 采信官方 DRC 引擎，并与本地预检做类别互校
==========================================================

为什么要有这一层：`docs/FEEDBACK_dfm_availability.md` 里记着一件事 ——
标准（在线）构建上官方 DFM 引擎根本不存在（`getDfmAvailability()` 返回
`reason=NOT_PRIVATE`），所以「修完再复核」一直只能靠我自己量的那几条预检。
预检是我写的规则，我改一遍板子它还是那几条规则，**它没有资格宣布板子已经好了**。

但 DRC 是另一回事：`doc api` 里明明白白有 `PCB_Drc`，本轮实测在缺陷板上
`checkDetailed()` 抓到 2 条，与我预检的 2 条一一对应（走线宽度 / 过孔尺寸），
且规则集名是 `JLCPCB Capability(Two Layers Board)` —— 也就是说这套判定
本身就是按板厂工艺能力配的。**这才是"复核"该有的第三方视角。**

三条硬规矩（都来自实测，不是设计偏好）：

1. **`notChecked` 不是 0 违例。**
   `getDrcResult()` 在没跑过 DRC 的板上返回
   `{state:'notChecked', totalCount:0, violations:[]}`。
   直接把 `totalCount` 读成「0 条问题」是本工具最怕的那种错：把没查说成没问题。
   所以门禁只看 `checkDetailed()` 的返回，且 `notChecked` 一律判「未检查」。

2. **`failedItems > 0` 时结果是残缺的，不能当通过。**
   平台文档原话：存在检查失败的规则时以 `INCOMPLETE_RESULT` 抛出。
   实测 `failedItems` 字段就是"检查失败的规则数量"。只要它大于 0，
   哪怕 `state` 写成 `passed`，也只能记「不完整」。

3. **DRC 的违例有不同的成因，混在一起看会误判。**
   555 原板实测 28 条全是 `No Connection`（Common 规则）——
   那是「还没画完」，不是「画错了」。把它和「线宽低于板厂能力」并列成
   28 条红色告警，用户第一次打开就会关掉这个工具。所以这里按成因分三档：
   工艺几何（必须改）/ 连通性（没画完）/ 电气专项（另说）。

一句话：官方判过的就是官方说的，我只负责把它的结论**翻译成能决策的形式**，
外加一条「它没说的我的预检说了什么」的对照表 —— 对照表里谁的数都不许被改。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# 状态词表
# --------------------------------------------------------------------------

# 平台给的五个 state（IPCB_DrcResult.state）。原样收，但报告里要说人话。
STATE_ZH = {
    "notChecked": "未检查",
    "checking": "检查中",
    "passed": "通过",
    "failed": "有违例",
    "incomplete": "结果不完整",
}

# 门禁结果。只有 PASS 可以放行。
GATE_PASS = "pass"
GATE_FAIL = "fail"
GATE_INCOMPLETE = "incomplete"
GATE_UNCHECKED = "unchecked"

GATE_ZH = {
    GATE_PASS: "通过",
    GATE_FAIL: "未通过",
    GATE_INCOMPLETE: "不完整（不得当作通过）",
    GATE_UNCHECKED: "未检查（等于没跑）",
}

# 成因分档。名称不用 severity，因为「没画完」不是严重度问题而是性质问题。
CAT_MANUFACTURE = "manufacture"     # 工艺/几何：做了，但不合板厂能力
CAT_CONNECTIVITY = "connectivity"   # 连通性：还没画完
CAT_ELECTRICAL = "electrical"       # 电气专项：差分/爬电
CAT_UNKNOWN = "unknown"

CATEGORY_ZH = {
    CAT_MANUFACTURE: "工艺几何",
    CAT_CONNECTIVITY: "连通性（未画完）",
    CAT_ELECTRICAL: "电气专项",
    CAT_UNKNOWN: "未归类",
}

# 平台返回的 7 个分组名（实测 groups 字段，即使 0 条也会列出）：
#   Clearance Error / Clearance Error in the same footprint / Physical Error /
#   Differential Pair Error / Connection Error / Netlist Error / Creepage Error
#
# errorType 则是更细的类型名（实测到 Track Error / Via Size / No Connection）。
# 两张表都要认，因为同一份数据里两者混用 —— 只认一张就会把一批违例丢进 unknown。
_BY_GROUP = {
    "Clearance Error": CAT_MANUFACTURE,
    "Clearance Error in the same footprint": CAT_MANUFACTURE,
    "Physical Error": CAT_MANUFACTURE,
    "Differential Pair Error": CAT_ELECTRICAL,
    "Creepage Error": CAT_ELECTRICAL,
    "Connection Error": CAT_CONNECTIVITY,
    "Netlist Error": CAT_CONNECTIVITY,
}

_BY_ERROR_TYPE = {
    "Track Error": CAT_MANUFACTURE,
    "Via Size": CAT_MANUFACTURE,
    "Hole Size": CAT_MANUFACTURE,
    "Annular Ring": CAT_MANUFACTURE,
    "Clearance Error": CAT_MANUFACTURE,
    "Physical Error": CAT_MANUFACTURE,
    "Solder Mask Error": CAT_MANUFACTURE,
    "Silk Screen Error": CAT_MANUFACTURE,
    "No Connection": CAT_CONNECTIVITY,
    "Connection Error": CAT_CONNECTIVITY,
    "Netlist Error": CAT_CONNECTIVITY,
    "Differential Pair": CAT_ELECTRICAL,
    "Creepage Error": CAT_ELECTRICAL,
    # 规则集里的分组叫 Creepage Distance，DRC 结果里叫 Creepage Error —— 两个都要认，
    # 否则同一类违规会因为「名字在哪儿看到」而落进 unknown。
    "Creepage Distance": CAT_ELECTRICAL,
}

# 预检 code -> 官方 errorType。**这不是数值比对，是类别对照**：
# 官方只告诉你「哪条规则、哪个图元」，不给测量值；预检给「量了多少、要求多少」。
# 所以对照表回答的是「同一类问题，两边各报了几条」，不是「两边数字一不一样」。
PRECHECK_TO_DRC = {
    "trace_below_baseline": ("Track Error",),
    "ring_below_baseline": ("Via Size", "Annular Ring"),
}


def categorize(error_type: str = "", rule_name: str = "") -> str:
    """把一条官方违例放进三档之一。认不出就进 unknown，不硬塞。"""
    for key in (error_type, rule_name):
        if not key:
            continue
        if key in _BY_ERROR_TYPE:
            return _BY_ERROR_TYPE[key]
        if key in _BY_GROUP:
            return _BY_GROUP[key]
    return CAT_UNKNOWN


def gate_of(state: str | None, failed_items: int | None) -> str:
    """门禁判定。**这是全部放行判断的唯一入口**，别处不许再自己看 state。"""
    if failed_items and failed_items > 0:
        # 有规则没跑成 —— 不管 state 写的是 passed 还是 failed，都不能算查全了。
        return GATE_INCOMPLETE
    if state == "passed":
        return GATE_PASS
    if state == "failed":
        return GATE_FAIL
    if state == "incomplete":
        return GATE_INCOMPLETE
    # notChecked / checking / None / 平台将来新增的未知值
    return GATE_UNCHECKED


@dataclass
class Violation:
    rule: str
    error_type: str
    category: str
    position: dict | None = None
    obj1: str = ""
    obj2: str = ""
    explanation: str = ""
    layer_ids: list[int] = field(default_factory=list)

    def to_doc(self) -> dict:
        d = {
            "rule": self.rule,
            "errorType": self.error_type,
            "category": self.category,
            "categoryZh": CATEGORY_ZH[self.category],
            "obj1": self.obj1,
            "obj2": self.obj2,
            "explanation": self.explanation,
        }
        if self.position:
            d["position"] = self.position
        if self.layer_ids:
            d["layerIds"] = self.layer_ids
        return d


@dataclass
class DrcReport:
    """一次 DRC 复核的全部结论。渲染层只读这个对象。"""

    source: str                      # 规则集名，如 JLCPCB Capability(Two Layers Board)
    state: str
    gate: str
    total: int
    failed_items: int
    checked_at: int | None
    violations: list[Violation]
    groups: list[dict] = field(default_factory=list)
    probe_note: str = ""             # 本次载荷是否真带了 DRC 数据

    # ---- 按成因分----
    def by_category(self) -> dict[str, list[Violation]]:
        out: dict[str, list[Violation]] = {}
        for v in self.violations:
            out.setdefault(v.category, []).append(v)
        return out

    def count_of(self, error_type: str) -> int:
        return sum(1 for v in self.violations if v.error_type == error_type)

    @property
    def blocking(self) -> list[Violation]:
        """真正"不改就会做坏板子"的那些：工艺几何。连通性不在此列。"""
        return [v for v in self.violations if v.category == CAT_MANUFACTURE]

    @property
    def incomplete_unfinished(self) -> list[Violation]:
        return [v for v in self.violations if v.category == CAT_CONNECTIVITY]

    def summary_zh(self) -> str:
        """给终端/报告用的一句话。刻意把「未检查」和「0 条」分开说。"""
        if self.gate == GATE_UNCHECKED:
            return (f"DRC 未执行（state={self.state}）："
                    f"这里的 0 条不代表没有违例，只代表没查。")
        if self.gate == GATE_INCOMPLETE:
            return (f"DRC 结果不完整：{self.failed_items} 条规则检查失败，"
                    f"已收到 {self.total} 条违例。**不得当作通过**。")
        if self.gate == GATE_PASS:
            return (f"DRC 通过（{self.source} 规则集，{self.total} 条违例）。")
        parts = [f"{CATEGORY_ZH[c]} {len(v)} 条" for c, v in sorted(self.by_category().items())]
        return (f"DRC 未通过（{self.source}）：共 {self.total} 条 —— " + "、".join(parts) + "。")

    def to_doc(self) -> dict:
        return {
            "source": self.source,
            "state": self.state,
            "stateZh": STATE_ZH.get(self.state, self.state),
            "gate": self.gate,
            "gateZh": GATE_ZH[self.gate],
            "totalCount": self.total,
            "failedItems": self.failed_items,
            "checkedAt": self.checked_at,
            "groups": self.groups,
            "countsByCategory": {c: len(v) for c, v in self.by_category().items()},
            "violations": [v.to_doc() for v in self.violations],
            "probeNote": self.probe_note,
            "_invariant": ("gate 只看 checkDetailed 的 state+failedItems；"
                           "notChecked 与 0 违例是两件不同的事，报告里必须分开写。"),
        }


# --------------------------------------------------------------------------
# 归一
# --------------------------------------------------------------------------

def _num(v, default=None):
    try:
        f = float(v)
        return f
    except (TypeError, ValueError):
        return default


def build(raw: dict | None) -> DrcReport:
    """`extract_drc.js` 的载荷 -> DrcReport。

    `raw` 为 None / 空 时**不给通过**：那说明本次抽取没带 DRC 段
    （例如旧载荷），与「跑了、0 违例」是两件事。
    """
    if not raw or not isinstance(raw, dict):
        return DrcReport(source="", state="notChecked", gate=GATE_UNCHECKED,
                         total=0, failed_items=0, checked_at=None, violations=[],
                         probe_note="本次载荷不含 DRC 段（旧载荷），需重跑抽取")

    det = raw.get("detailed") or {}
    state = det.get("state") or raw.get("state") or "notChecked"
    total = _num(det.get("totalCount"), 0) or 0
    failed = _num(det.get("failedItems"), 0) or 0
    total = int(total)
    failed = int(failed)

    viols: list[Violation] = []
    for v in (det.get("violations") or []):
        if not isinstance(v, dict):
            continue
        et = (v.get("errorType") or "").strip()
        rn = (v.get("ruleName") or "").strip()
        viols.append(Violation(
            rule=rn,
            error_type=et,
            category=categorize(et, rn),
            position=v.get("position") if isinstance(v.get("position"), dict) else None,
            obj1=v.get("obj1") or "",
            obj2=v.get("obj2") or "",
            explanation=(v.get("explanation") or "").strip(),
            layer_ids=[int(x) for x in (v.get("layerIds") or []) if isinstance(x, (int, float))],
        ))

    note = ""
    if det.get("probeError"):
        note = f"DRC 调用抛错：{det['probeError']}"
    elif state == "notChecked":
        note = "DRC 返回 notChecked：这条路径上 0 条 ≠ 没问题"

    return DrcReport(
        source=(raw.get("ruleConfigName") or "").strip(),
        state=state,
        gate=gate_of(state, failed),
        total=total,
        failed_items=failed,
        checked_at=_num(det.get("checkedAt")),
        violations=viols,
        groups=det.get("groups") or [],
        probe_note=note,
    )


# --------------------------------------------------------------------------
# 与预检的类别互校
# --------------------------------------------------------------------------

def cross_check(drc: DrcReport, precheck_items: list[dict] | None) -> dict:
    """官方 DRC ↔ 本地预检 的类别对照表。

    两边精度不同，所以**不做数值比较**，只比「同一类问题各报了几条」：

    - 两边都报 -> 这条缺陷有官方背书（最可信）
    - 只有官方报 -> 官方规则覆盖到了我没有的检查（例如间距、短路）
    - 只有预检报 -> 官方规则没覆盖，或该规则在本规则集里未启用
    - 都没报 -> 这一类在这块板上没发现问题（不等于全板没问题）

    这么摆的意义：让读者一眼看到「我的预检不是唯一依据，官方也说了」，
    同时不隐瞒「官方说了我没说的」。
    """
    items = [i for i in (precheck_items or []) if isinstance(i, dict)]
    pre_count: dict[str, int] = {}
    for it in items:
        code = (it.get("code") or "").strip()
        if code:
            pre_count[code] = pre_count.get(code, 0) + 1

    rows = []
    for code, types in PRECHECK_TO_DRC.items():
        drc_n = sum(drc.count_of(t) for t in types)
        pre_n = pre_count.get(code, 0)
        if not drc_n and not pre_n:
            continue
        if drc_n and pre_n:
            verdict = "both"
        elif drc_n:
            verdict = "drc_only"
        else:
            verdict = "precheck_only"
        rows.append({
            "precheckCode": code,
            "drcErrorTypes": list(types),
            "drcCount": drc_n,
            "precheckCount": pre_n,
            "verdict": verdict,
        })

    # 官方报了、但预检根本没有对应规则的类型
    known_types = {t for ts in PRECHECK_TO_DRC.values() for t in ts}
    unpaired: dict[str, int] = {}
    for v in drc.violations:
        if v.error_type and v.error_type not in known_types:
            unpaired[v.error_type] = unpaired.get(v.error_type, 0) + 1

    return {
        "rows": rows,
        "drcOnlyTypes": unpaired,
        "precheckTotal": len(items),
        "drcTotal": drc.total,
        "_note": ("对照的是类别不是数值：官方 DRC 只给规则名与图元 ID，不给测量值；"
                  "预检给测量值但只覆盖线宽与孔环两类。"),
    }
