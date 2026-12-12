"""
E5 制板 / 贴装风险 —— 采信官方 DFM，加上一层**明确标注**的本地预检
=====================================================================

这个模块只做两件事，中间没有第三件：

**一、采信通道（官方）**

`PCB_Dfm.checkDfm()` 是唯一判定权。本模块不新增、不删除、不改写任何一条
官方 issue —— 全部字段原样保留（`normalize_issues` 只做类型清洗）。

**二、预检（FabLoop 自有，非官方判定）**

标准构建上官方引擎不可用（实测 `reason=NOT_PRIVATE`），如果到此为止，
报告对每块真实板都只能说「不可用」，工具就等于没做。所以这里补一层
**只依赖已抽取几何量**的预检：线宽、孔环。它们的特点是可复算、
不需要规则引擎，因此**不会因为构建类型而失效**。

代价是必须把话说死：

- 预检结果永远进 `precheck`，**从不混入 `issues`**。`issues` 只装官方条目，
  这样「官方 0 条」与「预检 0 条」是两个独立事实，不会被读成一个。
- 措辞一律「低于**基准档**常用下限 X」，不写「违反 DFM 规则」。
- `available=false` 时，报告与 CLI 都必须拒绝给放行结论 —— 这一点由
  `model/pipeline.py` 的 `DfmUnavailable` 强约束，不是靠文案自觉。

一句话：官方能跑就一切听官方；官方跑不了就只报「我量到了什么」，
不冒充「我判过了」。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 可用性原因 -> 人话。平台给的是枚举，报告里得让非平台用户看懂。
REASON_ZH = {
    # 不加 Markdown 粗体：这段文字会同时进终端、JSON 和报告，
    # 只有报告能吃 **，另外两处会原样打印出来。
    "NOT_PRIVATE": "当前是标准（在线）构建，官方 DFM 引擎仅在私有化构建提供",
    "DFM_NOT_CONFIGURED": "DFM 引擎可用但未配置检查规则，结果不完整",
    "PROBE_THREW": "可用性探测本身抛错，无法判断引擎状态",
    # 与上面几条不是一类：这条是「我们没去问」，上面是「问了，回答是不行」。
    # 混在一起会让人以为这块板被判过 —— 旧的载荷里根本没有 dfm 段。
    "NO_PROBE_DATA": "本次载荷不含 DFM 探针数据（E5 之前抽取的载荷，需重跑抽取）",
    "": "平台未说明原因",
}

# 预检项的严重度。只到 serious / notice 两档：
# 中间再插一档会让读者以为存在官方式的「一般/提示」分级，而预检没有那个分辨率。
SEV_SERIOUS = "serious"
SEV_NOTICE = "notice"


@dataclass
class PrecheckItem:
    """一条本地预检结果。**不是**官方违例。"""

    code: str                      # trace_below_baseline / ring_below_baseline / …
    severity: str                  # serious / notice
    subject: str                   # 网络名或孔位标识
    measured_mm: float | None      # 我们量到的
    required_mm: float | None      # 基准档下限
    capability_key: str = ""       # 对齐档位表，方便后续接成本决策
    detail: str = ""

    def to_doc(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "subject": self.subject,
            "measured_mm": self.measured_mm,
            "required_mm": self.required_mm,
            "capability_key": self.capability_key,
            "detail": self.detail,
            "_source": "fabloop_precheck",
        }


@dataclass
class DfmDoc:
    """extract.json 的 `dfm` 段。"""

    available: bool = False
    reason: str = ""
    reason_zh: str = ""
    build_type: str = ""
    engine: str = "PCB_Dfm.checkDfm"
    issues: list[dict] = field(default_factory=list)
    failed_items: int | None = None
    warnings: list[str] = field(default_factory=list)
    rules_count: int | None = None
    attempts: list[dict] = field(default_factory=list)
    precheck: list[dict] = field(default_factory=list)
    precheck_baseline: str = ""
    precheck_notes: list[str] = field(default_factory=list)
    availability_raw: dict | None = None       # 平台原样返回，供复核

    def to_doc(self) -> dict:
        return {
            "available": self.available,
            "reason": self.reason,
            "reason_zh": self.reason_zh,
            "build_type": self.build_type,
            "engine": self.engine,
            "issues": self.issues,
            "failed_items": self.failed_items,
            "warnings": self.warnings,
            "rules_count": self.rules_count,
            "attempts": self.attempts,
            "availability_raw": self.availability_raw,
            "precheck": self.precheck,
            "precheck_baseline": self.precheck_baseline,
            "precheck_notes": self.precheck_notes,
            "_invariant": ("issues 只装官方 checkDfm 条目，数量与官方返回一致；"
                           "FabLoop 的本地判断只进 precheck。available=false 时"
                           "issues 恒为空**且不等于通过** —— 见 reason。"),
        }


# --------------------------------------------------------------------------
# 一、采信通道
# --------------------------------------------------------------------------

def normalize_availability(raw: dict | None) -> tuple[bool, str, str, str]:
    """(available, reason, reason_zh, build_type)。

    平台约定：不可用时不抛错，返回 `available=false` + `reason`。
    这里**不把任何「没有结果」翻译成「通过」**。
    """
    raw = raw or {}
    available = raw.get("available") is True
    reason = str(raw.get("reason") or "")
    build_type = str(raw.get("buildType") or "")
    if available:
        return True, reason, "", build_type
    return False, reason, REASON_ZH.get(reason, f"平台返回未知原因：{reason}"), build_type


def _num(v, default=None):
    """官方 position 实测是 {x, y} 对象，DEMO 数据里是 [x, y] 数组 —— 两种都收。"""
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        x, y = v.get("x"), v.get("y")
    elif isinstance(v, (list, tuple)) and len(v) >= 2:
        x, y = v[0], v[1]
    else:
        return default
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return [round(float(x), 4), round(float(y), 4)]
    return default


def normalize_issues(check: dict | None) -> tuple[list[dict], int | None, list[str]]:
    """官方结果 -> (issues, failedItems, warnings)。

    字段名与 `IPCB_DfmIssue` 一一对应，**不做业务解释**。
    解释（人话、工时、能否改版图）是下游 factory_ledger 的活。
    """
    check = check or {}
    issues: list[dict] = []
    for i, it in enumerate(check.get("issues") or []):
        if not isinstance(it, dict):
            continue
        issues.append({
            "globalIndex": it.get("globalIndex", str(i)),
            "ruleName": it.get("ruleName") or "",
            "errorType": it.get("errorType") or "",
            "subtype": it.get("subtype") or "",
            "layerIds": list(it.get("layerIds") or []),
            "position": _num(it.get("position")),
            "obj1": it.get("obj1") or "",
            "obj1Type": it.get("obj1Type") or "",
            "obj2": it.get("obj2") or "",
            "obj2Type": it.get("obj2Type") or "",
        })
    failed = check.get("failedItems")
    failed_items = int(failed) if isinstance(failed, (int, float)) else None
    warns = [str(w) for w in (check.get("warnings") or [])]
    return issues, failed_items, warns


# --------------------------------------------------------------------------
# 二、预检（FabLoop 自有，非官方）
# --------------------------------------------------------------------------

def _fmt(v: float | None, nd: int = 3) -> str:
    return "—" if v is None else f"{v:.{nd}f}"


def precheck_trace_width(nets: list[dict], baseline: dict, limit: int = 5
                         ) -> tuple[list[PrecheckItem], list[str]]:
    """最小线宽 vs 基准档下限。

    只报**最细的一批**（默认 5 条），不是把每个网络都列一遍 ——
    评审要看的是「哪几根线卡在工艺边界上」，不是一张网络清单。
    """
    floor = baseline.get("trace_width_mm")
    notes: list[str] = []
    if floor is None:
        notes.append("基准档未给出 trace_width_mm，线宽预检跳过")
        return [], notes

    hits: list[PrecheckItem] = []
    no_width = 0
    for n in nets:
        w = n.get("min_width_mm")
        if w is None:
            # 纯焊盘 / 纯覆铜网络本来就没有线宽，不是缺失
            if (n.get("_lines") or 0) > 0:
                no_width += 1
            continue
        if w + 1e-9 < floor:
            hits.append(PrecheckItem(
                code="trace_below_baseline",
                severity=SEV_SERIOUS if w < floor * 0.8 else SEV_NOTICE,
                subject=n.get("name") or "—",
                measured_mm=round(float(w), 5),
                required_mm=float(floor),
                capability_key="trace_width_mm",
                detail=(f"网络 {n.get('name')} 最细走线 {_fmt(w)} mm，"
                        f"低于基准档下限 {_fmt(floor)} mm"
                        f"（该网络共 {n.get('_lines') or 0} 条走线）"),
            ))
    if no_width:
        notes.append(f"{no_width} 个网络有走线但读不到线宽，未参与线宽预检")
    hits.sort(key=lambda h: (h.measured_mm or 0))
    if len(hits) > limit:
        notes.append(f"线宽低于下限的共 {len(hits)} 个网络，此处只列最细的 {limit} 个")
        hits = hits[:limit]
    return hits, notes


def precheck_annular_ring(nets: list[dict], baseline: dict, limit: int = 5
                          ) -> tuple[list[PrecheckItem], list[str]]:
    """最小孔环（(外径-孔径)/2）vs 基准档下限。

    孔环是过孔最容易被做坏的地方：钻偏一点就破环，成品表现为「偶发开路」，
    而且万用表量不出来。所以它值得单独一条，而不是混进「间距」里。
    """
    floor = baseline.get("annular_ring_mm")
    notes: list[str] = []
    if floor is None:
        notes.append("基准档未给出 annular_ring_mm，孔环预检跳过")
        return [], notes

    hits: list[PrecheckItem] = []
    for n in nets:
        rings = [r for r in (n.get("_rings") or []) if isinstance(r, (int, float))]
        if not rings:
            continue
        worst = min(rings)
        if worst + 1e-9 < floor:
            hits.append(PrecheckItem(
                code="ring_below_baseline",
                severity=SEV_SERIOUS if worst < floor * 0.6 else SEV_NOTICE,
                subject=n.get("name") or "—",
                measured_mm=round(float(worst), 5),
                required_mm=float(floor),
                capability_key="annular_ring_mm",
                detail=(f"网络 {n.get('name')} 最小孔环 {_fmt(worst)} mm，"
                        f"低于基准档下限 {_fmt(floor)} mm（该网络 {n.get('vias') or 0} 个过孔）"),
            ))
    hits.sort(key=lambda h: (h.measured_mm or 0))
    if len(hits) > limit:
        notes.append(f"孔环低于下限的共 {len(hits)} 个网络，此处只列最窄的 {limit} 个")
        hits = hits[:limit]
    return hits, notes


def run_precheck(nets: list[dict], baseline: dict | None) -> tuple[list[dict], str, list[str]]:
    """跑全部预检。返回 (items, 基准档名, notes)。

    `baseline` 为空时**明确说「没跑」**，不返回空列表冒充「没问题」——
    这两种情况在报告里必须长得不一样。
    """
    if not baseline:
        return [], "", ["没有可用的基准工艺档，预检未执行（不是「未发现问题」）"]

    items: list[PrecheckItem] = []
    notes: list[str] = []
    for fn in (precheck_trace_width, precheck_annular_ring):
        got, n = fn(nets, baseline)
        items += got
        notes += n

    label = baseline.get("_label") or baseline.get("id") or ""
    if not items:
        notes.append("线宽与孔环均未触及基准档下限")
    return [i.to_doc() for i in items], label, notes


# --------------------------------------------------------------------------
# 组装
# --------------------------------------------------------------------------

def build(raw: dict | None, nets: list[dict], baseline: dict | None) -> tuple[dict, list[dict]]:
    """JS 的 `dfm_raw` -> (dfm 段, 追加的 _missing 条目)。"""
    # 载荷里没有 dfm 段 = 没问过，不是「问了说不行」。这两种在报告里必须分开。
    probed = isinstance(raw, dict) and ("availability" in raw)
    raw = raw or {}
    available, reason, reason_zh, build_type = normalize_availability(raw.get("availability"))
    if not probed:
        available, reason, reason_zh = False, "NO_PROBE_DATA", REASON_ZH["NO_PROBE_DATA"]

    doc = DfmDoc(
        available=available,
        reason=reason,
        reason_zh=reason_zh,
        build_type=build_type,
        attempts=list(raw.get("attempts") or []),
        availability_raw=raw.get("availability"),
    )
    missing: list[dict] = []

    if available:
        issues, failed, warns = normalize_issues(raw.get("check"))
        doc.issues = issues
        doc.failed_items = failed
        doc.warnings = warns
        rules = raw.get("rules") or []
        doc.rules_count = len(rules) if isinstance(rules, list) else None
        if raw.get("check") is None:
            # 引擎说可用，却拿不到结果 —— 这不是「0 条」，是「没拿到」。
            missing.append({"path": "dfm.issues",
                            "reason": "引擎报 available=true 但 checkDfm 未返回结果"})
        if failed:
            missing.append({"path": "dfm.failedItems",
                            "reason": f"{failed} 项检查失败，结果不完整（不得视为通过）"})
    else:
        # 关键：不写 issues=[...] 的替代品，只写为什么没有。
        missing.append({"path": "dfm.issues",
                        "reason": f"官方 DFM 未执行：{reason_zh}（reason={reason or '未说明'}）"})

    items, label, notes = run_precheck(nets, baseline)
    doc.precheck = items
    doc.precheck_baseline = label
    doc.precheck_notes = notes
    return doc.to_doc(), missing
