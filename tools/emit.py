"""
FabLoop 输出层 / Emitters
========================

一份规范字典，三种渲染：给人看的 text、给机器看的 json、给 CI 平台看的 sarif。

为什么先落成字典再渲染：如果 text 和 json 各自从 Analysis 取数，
迟早会出现「终端说必须改、JSON 说已豁免」这种自相矛盾。
字典是唯一事实，三个渲染器只是三种排版。

SARIF 映射约定（对接 GitHub Code Scanning / GitLab）：
  - 每条规则 -> runs[0].tool.driver.rules[]
  - 每条违例 -> results[]，坐标进 properties（PCB 没有源码行号）
  - 已豁免项 -> results[].suppressions[]（kind=external，SARIF 原生字段）
  - 判定已解决 -> results[].suppressions[]（kind=inSource；不用 baselineState=absent，
    那是「这条已不存在」的意思，present 的结果配 absent 会自相矛盾）
  - 稳定指纹 -> partialFingerprints，让平台能跨次扫描去重
"""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime, timezone
from typing import Iterable, Sequence

from model import factory_ledger as fl
from model import verdict as vd
from model.labels import LABEL_ASSUME, LABEL_PRICE

REPORT_SCHEMA = "fabiloop.report/1"
SARIF_VERSION = "2.1.0"
SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"

SEVERITY_TO_SARIF = {"serious": "error", "general": "warning", "notice": "note"}

ACTION_ORDER = ("covered", "repair", "accept", "manual")

# 金额来源标签（README 第六节）：没有这两个标签的数字不允许进报告。
# 定义住在 model/labels.py —— 四个出口引用同一处，改一处不会再漏三处。


# --------------------------------------------------------------------------
# 排版小工具（中文占两列）
# --------------------------------------------------------------------------

def dwidth(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - dwidth(text))


def rpad(text: str, width: int) -> str:
    return " " * max(0, width - dwidth(text)) + text


def cny(x: float | None) -> str:
    if x is None:
        return "—"
    if x == float("inf"):
        return "不可行"
    return f"¥{x:,.0f}"


# --------------------------------------------------------------------------
# 规范字典
# --------------------------------------------------------------------------

def _item_dict(i: vd.Item) -> dict:
    return {
        "id": i.id,
        "fingerprint": i.fingerprint,
        "rule": i.rule,
        "ruleLabel": i.rule_label,
        "severity": i.severity,
        "severityLabel": i.severity_label,
        "bucket": i.bucket,
        "bucketLabel": vd.BUCKET_LABEL.get(i.bucket, i.bucket),
        "action": i.action,
        "measuredMm": i.measured_mm,
        "requiredMm": i.required_mm,
        "position": list(i.position) if i.position else None,
        "plain": i.entry.plain,
        "ifIgnored": i.entry.if_ignored,
        "exempt": i.entry.exempt,
        "standard": i.entry.standard,
        "fixes": list(i.entry.fixes),
        "known": i.entry.known,
        "stage": i.entry.stage,
        "cost": {"customer": round(i.cost_customer, 2),
                 "factory": round(i.cost_factory, 2)},
        "reason": i.reason,
        "waiver": dict(i.waiver) if i.waiver else None,
    }


def _plan_dict(p: fl.Plan, cost: fl.CostModel) -> dict:
    return {
        "key": p.key,
        "title": p.title,
        "tier": {"id": p.tier.id, "name": p.tier.name,
                 "shortName": p.tier.short_name,
                 "surchargeCny": p.tier.surcharge_cny,
                 # 金额来源标签：档位没补 URL 之前一律 [假设]，见 data/process_tiers.json
                 "costLabel": p.tier.source_label or LABEL_ASSUME},
        "customerCny": round(p.customer_cny, 2),
        "factoryCny": round(p.factory_cny, 2),
        "jointCny": round(p.joint(), 2),
        "factoryOverheadCny": round(p.factory_overhead_cny, 2),
        "hours": round(p.hours(cost), 2),
        "counts": {a: p.count(a) for a in ACTION_ORDER},
        "complete": p.complete,
        "decisions": [
            {"violationId": d.violation_id, "action": d.action,
             "actionLabel": d.action_label, "customerCny": round(d.customer_cny, 2),
             "factoryCny": round(d.factory_cny, 2), "reason": d.reason,
             "waived": d.waived, "waiverSigner": d.waiver_signer}
            for d in p.decisions
        ],
        "notes": list(p.notes),
    }


def _waiver_dicts(ws: Iterable) -> list[dict]:
    return [w.to_dict() for w in ws]


def to_dict(a, *, gate_result=None, board_uri: str = "", diff=None) -> dict:
    v = a.verdict
    counts = {b: v.count(b) for b in
              ("resolved", "waived", "must_fix", "should_fix", "can_ignore", "needs_human")}

    d = {
        "schema": REPORT_SCHEMA,
        "generatedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "tool": {"name": "FabLoop", "version": getattr(a, "version", "0.6.0")},
        "case": a.case,
        "board": dict(a.board),
        "boardUri": board_uri,
        "verdict": {
            "state": v.state,
            "stateKey": v.state_key,
            "score": v.score,
            "grade": v.grade,
            "total": v.total,
            "counts": counts,
            "headline": v.headline(),
            "signers": v.signers(),
        },
        "items": [_item_dict(i) for i in v.items],
        "recommended": _plan_dict(a.plan, a.cost),
        "alternatives": [_plan_dict(p, a.cost) for p in a.alternatives],
        "baselines": {
            "allRepair": _plan_dict(a.baseline_a, a.cost),
            "allUpgrade": _plan_dict(a.baseline_b, a.cost),
        },
        "waivers": {
            "source": str(a.waiver_source) if a.waiver_source else None,
            # applied 只放「真正起了放行作用」的；被档位自然覆盖的进 shadowed，
            # 否则 JSON 里同一处会同时出现在 applied 和 shadowed，读的人会以为有两件事
            "applied": _waiver_dicts(
                w for vid, w in a.match.applied.items()
                if not any(x.fingerprint == w.fingerprint for x in a.shadowed)),
            "stale": _waiver_dicts(a.match.stale),
            "expired": _waiver_dicts(a.match.expired),
            "escalated": [{"waiver": w.to_dict(), "signedAs": s}
                          for w, s in a.match.escalated],
            "scopeSkipped": _waiver_dicts(a.match.scope_skipped),
            "shadowed": _waiver_dicts(a.shadowed),
            "problems": [{"level": p.level, "code": p.code,
                          "message": p.message, "fingerprint": p.fingerprint}
                         for p in a.book.problems],
        },
        "notices": [
            fl.ESTIMATE_NOTICE,
            "检测结论 100% 采信官方 DFM（PCB_Dfm.checkDfm），本工具不新增、不删除任何违规项。",
            "豁免不改善分数：豁免是人工承担风险，不是把问题修好。",
            "本报告不构成可投产担保；最终判定以板厂 CAM 复核为准。",
        ],
    }

    if gate_result is not None:
        d["gate"] = {"level": gate_result.level if hasattr(gate_result, "level") else "",
                     "passed": gate_result.passed,
                     "reason": gate_result.reason,
                     "exitCode": gate_result.exit_code,
                     "blocking": [i.id for i in gate_result.blocking]}
    if diff is not None:
        d["diff"] = diff
    return d


# --------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------

def emit_json(payload: dict, *, indent: int = 2) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=indent)


# --------------------------------------------------------------------------
# SARIF 2.1.0
# --------------------------------------------------------------------------

def emit_sarif(payload: dict, *, uri: str = "") -> str:
    items: Sequence[dict] = payload["items"]
    board_uri = uri or payload.get("boardUri") or f"{payload['case']}.eprj3"

    # 规则表按首次出现顺序去重，保证 ruleIndex 稳定
    rules: list[dict] = []
    index: dict[str, int] = {}
    for it in items:
        rid = it["rule"] or "unknown"
        if rid in index:
            continue
        index[rid] = len(rules)
        rules.append({
            "id": rid,
            "name": rid.replace("-", "_"),
            "shortDescription": {"text": it["ruleLabel"] or rid},
            "fullDescription": {"text": it["plain"] or rid},
            "defaultConfiguration": {"level": SEVERITY_TO_SARIF.get(it["severity"], "warning")},
            "help": {
                "text": "；".join(x for x in (
                    f"不改会怎样：{it['ifIgnored']}" if it["ifIgnored"] else "",
                    f"何时可以接受：{it['exempt']}" if it["exempt"] else "",
                    f"依据：{it['standard']}" if it["standard"] else "",
                    f"可选改法：{' / '.join(it['fixes'])}" if it["fixes"] else "",
                ) if x) or "见 FabLoop 规则字典",
                "markdown": _rule_markdown(it),
            },
            "properties": {
                "tags": [it["stage"], it["severity"]],
                "fabloop/known": it["known"],
            },
        })

    results = []
    for it in items:
        res = {
            "ruleId": it["rule"] or "unknown",
            "ruleIndex": index.get(it["rule"] or "unknown", 0),
            "level": SEVERITY_TO_SARIF.get(it["severity"], "warning"),
            "message": {"text": _message(it)},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": board_uri},
                    # PCB 没有源码行；用 line 1 占位，真实坐标进 properties
                    "region": {"startLine": 1, "startColumn": 1},
                },
                "logicalLocations": [{"name": it["ruleLabel"] or it["rule"],
                                      "kind": "member"}],
            }],
            "partialFingerprints": {"fabiloop/v1": it["fingerprint"]},
            "properties": {
                "severity": it["severity"],
                "bucket": it["bucket"],
                "action": it["action"],
                "position": it["position"],
                "measuredMm": it["measuredMm"],
                "requiredMm": it["requiredMm"],
                "costCustomerCny": it["cost"]["customer"],
                "costFactoryCny": it["cost"]["factory"],
            },
        }
        if it["bucket"] == "waived" and it.get("waiver"):
            w = it["waiver"]
            res["suppressions"] = [{
                "kind": "external",
                "status": "accepted",
                "justification": (f"{w.get('reason', '')}（签署人 {w.get('signer', '')}，"
                                  f"{w.get('date', '')}"
                                  + (f"，有效期至 {w['expires']}" if w.get("expires") else "")
                                  + "）"),
            }]
        elif it["bucket"] == "resolved":
            # SARIF 里没有「已解决」状态。此前这里写 baselineState="absent"，
            # 但 absent 的语义是「这条结果已经不存在」，而它仍躺在 results[] 里，
            # 平台会把它当 open alert 展示。正确表达是：工具自己判定无需处理。
            res["suppressions"] = [{
                "kind": "inSource",
                "status": "accepted",
                "justification": "FabLoop 判定已解决（档位覆盖或已修复），无需处理",
            }]
        results.append(res)

    run = {
        "tool": {
            "driver": {
                "name": "FabLoop",
                "version": payload["tool"]["version"],
                "informationUri": "https://github.com/Benben-111X/FabLoop",
                "rules": rules,
            }
        },
        "results": results,
        "invocations": [{
            "executionSuccessful": True,
            "properties": {
                "gatePassed": payload.get("gate", {}).get("passed"),
                "verdictState": payload["verdict"]["state"],
            },
        }],
        "properties": {
            "verdict": payload["verdict"],
            "recommended": {k: payload["recommended"][k]
                            for k in ("title", "customerCny", "factoryCny", "jointCny")},
        },
    }
    return json.dumps({"$schema": SARIF_SCHEMA, "version": SARIF_VERSION,
                       "runs": [run]}, ensure_ascii=False, indent=2)


def _message(it: dict) -> str:
    bits = [it["ruleLabel"] or it["rule"]]
    if it["measuredMm"] is not None and it["requiredMm"] is not None:
        bits.append(f"实测 {it['measuredMm']:.3f} mm / 要求 {it['requiredMm']:.3f} mm")
    if it["position"]:
        bits.append(f"位置 ({it['position'][0]:.2f}, {it['position'][1]:.2f})")
    if it["ifIgnored"]:
        bits.append(it["ifIgnored"])
    return "；".join(bits)


def _rule_markdown(it: dict) -> str:
    lines = [f"**{it['ruleLabel'] or it['rule']}**", ""]
    if it["plain"]:
        lines += [it["plain"], ""]
    if it["ifIgnored"]:
        lines += [f"- 不改会怎样：{it['ifIgnored']}"]
    if it["exempt"]:
        lines += [f"- 何时可以接受：{it['exempt']}"]
    if it["standard"]:
        lines += [f"- 依据：{it['standard']}"]
    if it["fixes"]:
        lines += [f"- 可选改法：{' / '.join(it['fixes'])}"]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# TEXT（老手视图：一行一条，指纹可直接贴进 waiver add）
# --------------------------------------------------------------------------

_MARK = {
    "must_fix": "!!",
    "should_fix": " !",
    "can_ignore": " .",
    "needs_human": " ?",
    "waived": " W",
    "resolved": " v",
}


def emit_text(payload: dict, *, brief: bool = False, width: int = 78) -> str:
    v = payload["verdict"]
    b = payload["board"]
    items = payload["items"]
    L: list[str] = []

    size = b.get("size_mm") or [0, 0]
    head = (f"{size[0]:.1f}×{size[1]:.1f} mm · {b.get('layers', '?')} 层 · "
            f"{b.get('quantity', '?')} 片")
    if b.get("rev"):
        head += f" · {b['rev']}"
    L.append(f"FabLoop 体检 · {payload['case']}")
    L.append(head)

    # ---- 结论 ----
    counts = v["counts"]
    L.append("")
    L.append(f"结论  {v['state']}   {v['score']}/100 {v['grade']}")
    bits = [f"{vd.BUCKET_LABEL['must_fix']} {counts['must_fix']}",
            f"{vd.BUCKET_LABEL['should_fix']} {counts['should_fix']}",
            f"{vd.BUCKET_LABEL['can_ignore']} {counts['can_ignore']}"]
    if counts["waived"]:
        bits.append(f"{vd.BUCKET_LABEL['waived']} {counts['waived']}"
                    f"（{'、'.join(v['signers'])}）")
    if counts["needs_human"]:
        bits.append(f"{vd.BUCKET_LABEL['needs_human']} {counts['needs_human']}")
    if counts["resolved"]:
        bits.insert(0, f"已解决 {counts['resolved']}")
    L.append("      " + " · ".join(bits))
    if counts["waived"]:
        L.append("      注：豁免不改善分数 —— 板子没变，变的是有人签字承担风险。")

    # ---- 分组列出 ----
    groups = [("must_fix", "必须改"), ("should_fix", "建议改"),
              ("needs_human", "需人工确认")]
    if not brief:
        groups.append(("can_ignore", "可不改"))

    for bucket, title in groups:
        rows = [i for i in items if i["bucket"] == bucket]
        if not rows:
            continue
        L.append("")
        L.append(f"{title}（{len(rows)}）")
        for it in rows:
            L.extend(_item_lines(it))

    if counts["waived"]:
        L.append("")
        L.append(f"已豁免（{counts['waived']}）")
        for it in (i for i in items if i["bucket"] == "waived"):
            L.extend(_waived_lines(it))

    if counts["resolved"] and not brief:
        L.append("")
        names = "、".join(i["ruleLabel"] for i in items if i["bucket"] == "resolved")
        L.append(f"已解决（{counts['resolved']}）：{names}")

    # ---- 豁免簿状态 ----
    w = payload["waivers"]
    problems = w["problems"]
    inactive = (len(w["stale"]) + len(w["expired"]) + len(w["escalated"])
                + len(w["scopeSkipped"]) + len(w["shadowed"]))
    if problems or inactive:
        L.append("")
        L.append("豁免簿")
        for p in problems:
            L.append(f"  [{'错误' if p['level'] == 'error' else '提醒'}] {p['message']}")
        for kind, label in (("expired", "已过期"), ("stale", "匹配不到任何违例"),
                            ("scopeSkipped", "板号不符")):
            for x in w[kind]:
                L.append(f"  [{label}] {x['fingerprint'][:8]}  {x.get('reason', '')[:40]}")
        for e in w["escalated"]:
            L.append(f"  [严重度升高] {e['waiver']['fingerprint'][:8]}  "
                     f"签署时为 {e['signedAs']}，当前已升级，需重新签署")
        if w["shadowed"]:
            for x in w["shadowed"]:
                L.append(f"  [多余] {x['fingerprint'][:8]}  升档后已自然通过，这条豁免可以删了")

    # ---- 决策 ----
    if not brief:
        p = payload["recommended"]
        lab = (p.get("tier") or {}).get("costLabel") or LABEL_ASSUME
        L.append("")
        L.append(f"推荐  {p['title']}")
        L.append(f"      客户 {cny(p['customerCny'])} {lab} + 板厂 {cny(p['factoryCny'])} {lab} "
                 f"= 联合 {cny(p['jointCny'])} {lab}"
                 + (f" · 动手 {p['hours']:.1f} h {LABEL_ASSUME}" if p["hours"] else ""))
        ba, bb = payload["baselines"]["allRepair"], payload["baselines"]["allUpgrade"]
        L.append(f"      对比：全改版图 {cny(ba['jointCny'])} {LABEL_ASSUME} / "
                 f"全升最高档 {cny(bb['jointCny'])} "
                 f"{(bb.get('tier') or {}).get('costLabel') or LABEL_ASSUME}")

    # ---- 门槛 ----
    g = payload.get("gate")
    if g:
        L.append("")
        mark = "PASS" if g["passed"] else "FAIL"
        L.append(f"[{mark}] {g['reason']}")
        if not g["passed"]:
            L.append("      阻断项：" + "、".join(g["blocking"]))

    diff = payload.get("diff")
    if diff:
        L.append("")
        L.append(f"对比基线：新增 {diff['counts']['new']} · "
                 f"已修 {diff['counts']['fixed']} · 仍存 {diff['counts']['persisting']}")
        for it in diff["new"][:10]:
            L.append(f"  [+] {it['id']} {it['ruleLabel']} ({it['fingerprint'][:8]})")
        for it in diff["fixed"][:10]:
            L.append(f"  [-] {it['id']} {it['ruleLabel']} ({it['fingerprint'][:8]})")

    L.append("")
    L.append("—" * min(width, 60))
    L.append("检测采信官方 DFM；金额为量级估算，仅供方案排序。")
    L.append(f"金额标签：{LABEL_PRICE} 已附来源的价目 / "
             f"{LABEL_ASSUME} 工程假设或未附 URL 的估算。")
    return "\n".join(L)


def _item_lines(it: dict) -> list[str]:
    mark = _MARK.get(it["bucket"], "  ")
    spec = ""
    if it["measuredMm"] is not None and it["requiredMm"] is not None:
        spec = f"{it['measuredMm']:.3f}/{it['requiredMm']:.3f}mm"
    loc = f"({it['position'][0]:.1f}, {it['position'][1]:.1f})" if it["position"] else ""
    line = (f"  {mark} {pad(it['id'], 4)}{pad(it['ruleLabel'], 14)}"
            f"{pad(spec, 15)}{pad(loc, 14)}")
    line += (f"fp {it['fingerprint'][:8]}" if it["fingerprint"] else "")
    out = [line.rstrip()]

    if it["action"]:
        label = {"covered": "档位覆盖", "repair": "局部修复",
                 "accept": "接受风险", "manual": "人工介入"}.get(it["action"], it["action"])
        money = it["cost"]["customer"]
        extra = f" {cny(money)} {LABEL_ASSUME}" if money else ""
        out.append(f"      处置 {label}{extra}")

    if it["ifIgnored"]:
        for ln in _wrap(f"不改 → {it['ifIgnored']}", 68):
            out.append(f"      {ln}")
    if not it["known"]:
        out.append("      注意 这条规则不在人话字典里，已按「未收录」显式标注")
    return out


def _waived_lines(it: dict) -> list[str]:
    w = it["waiver"] or {}
    spec = ""
    if it["measuredMm"] is not None and it["requiredMm"] is not None:
        spec = f"{it['measuredMm']:.3f}/{it['requiredMm']:.3f}mm"
    out = [f"  W {pad(it['id'], 4)}{pad(it['ruleLabel'], 14)}{pad(spec, 15)}"
           f"fp {it['fingerprint'][:8]}"]
    meta = f"由 {w.get('signer') or '未署名'} 于 {w.get('date') or '无日期'} 签署"
    if w.get("expires"):
        meta += f"，有效期至 {w['expires']}"
    else:
        meta += "，无到期日"
    out.append(f"      {meta}")
    if w.get("reason"):
        for ln in _wrap(f"理由：{w['reason']}", 66):
            out.append(f"      {ln}")
    return out


# 中文排版禁则：这些字符不能出现在行首
_NO_LINE_START = set("，。；：、）」』】！？%％·…,.;:)]}!?")


def _wrap(text: str, width: int) -> list[str]:
    """
    按显示宽度折行（中文占两列）。

    带中文禁则处理：标点不得出现在行首，否则会出现「，客户可能整批退货」
    这种读起来像断错句的换行。做法是遇到行首是标点时，让上一行多带一个字符。
    """
    lines: list[str] = []
    cur: list[str] = []
    cur_w = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if cur_w + w > width and cur:
            # 若该标点不能起行，则把它连同上一个字符一起留在本行
            if ch in _NO_LINE_START:
                cur.append(ch)
                lines.append("".join(cur))
                cur, cur_w = [], 0
                continue
            lines.append("".join(cur))
            cur, cur_w = [], 0
        cur.append(ch)
        cur_w += w
    if cur:
        lines.append("".join(cur))
    return lines or [""]
