"""原地修复：把预检条目变成 EDA 上的真实修改，改完立刻复核。

这是 FabLoop 之前缺的那半圈。在它之前，流程止于「告诉你哪条超差、建议改成多少」，
改图仍靠 `build_ab_pair.js` 重新生成一块板 —— 那是重建，不是修复。

设计上的三条硬约束，都来自本轮实测（见 docs/NOTES_platform.md 第 23~25 条）：

1. **只改「加余量」的方向，不碰机械约束**
   孔环不足只加过孔外径，不动孔径；线宽不足只加宽，不挪走线。
   孔径由元件引脚决定，改小了板子做出来插不进去 —— 那是换设计，不是修工艺。

2. **目标值一律向上对齐到平台存储网格**
   平台把尺寸量化到 0.1 mil（2.54 μm）且是四舍五入。0.130 mm = 5.1181 mil
   会被舍成 5.1 mil = 0.12954 mm，**修完仍然不达标**。所以按上限算完再往上取整，
   宁可多 1 格，不可差一点。取整量逐条回报，不藏。

3. **改完必须回读复核，不能假定写进去了**
   实测平台会把请求 0.51562 mm 存成 20.4 mil = 0.51816 mm（多 1 格）。
   「写多少得多少」不成立，所以修复结果只有两个来源：回读值、以及重新抽取后的预检。

用法：
    python tools/repair.py plan  --case cases/demo_3ph_board
    python tools/repair.py apply --case cases/demo_3ph_board --session <uuid>
    python tools/repair.py apply --case cases/demo_3ph_board --project <*.eprj3>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PAYLOAD = ROOT / "tools" / "r_repair.js"
EXTRACT = ROOT / "tools" / "extract.py"

# 平台的尺寸存储网格（0.1 mil）—— 常量住在 model/units.py，这里只引用。
# 换算系数不许在本文件出现（tests/test_units.py 会 grep），这是刻意的：
# 一旦允许就地乘一下，25.4 与 0.0254 混用只是时间问题。
from model import units as _units  # noqa: E402
from model import rules as _rules_mod  # noqa: E402

GRID_MM = _units.STORAGE_GRID_MM


def quant_up(mm_value: float, grid: float = GRID_MM) -> float:
    """向上对齐到存储网格。减 1e-9 让「本身就在网格上」的值不被抬高一格。"""
    if mm_value is None:
        return None
    steps = int((mm_value / grid) - 1e-9)
    if steps * grid < mm_value - 1e-12:
        steps += 1
    return round(steps * grid, 6)


# ==========================================================================
# AC-04 拓扑不变：修复前后网表指纹必须一致
# ==========================================================================
# 「拓扑」在这里指「谁连谁」：每个网络挂了多少引脚、有幾個过孔。
# 线宽（min_width_mm）与孔径（via_drill_mm）**故意不进指纹** ——
# 那正是修复要动的几何量，放进去会让每次正常修复都被判成拓扑变了。
#
# 只取这三个字段是有依据的：extract.json 的 nets 条目只有
#   name / pins / min_width_mm / vias / via_drill_mm / device_limit_a
# 其中 pins 与 vias 描述连接规模，name 描述连接身份，其余都是几何或电气假设。

TOPOLOGY_FIELDS = ("name", "pins", "vias")


def nets_topology(extract_doc: dict) -> dict[str, tuple[int, int]]:
    """把网表压成 {网络名: (引脚数, 过孔数)}。"""
    out: dict[str, tuple[int, int]] = {}
    if not isinstance(extract_doc, dict):
        return out
    for n in (extract_doc.get("nets") or []):
        if not isinstance(n, dict) or n.get("name") is None:
            continue
        out[str(n["name"])] = (int(n.get("pins") or 0), int(n.get("vias") or 0))
    return out


def topology_fingerprint(topology: dict[str, tuple[int, int]]) -> str:
    """按网络名排序后序列化再哈希 —— 字典顺序不该影响结果。

    规范化是必需的：同一个板子两次抽取若网络顺序不同，
    不排序就会得到两个不同指纹，把人吓一跳。
    """
    rows = [[k, v[0], v[1]] for k, v in sorted(topology.items())]
    payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compare_topology(before_doc: dict, after_doc: dict) -> dict:
    """返回可直接落盘的比对明细。identical 才是通过。"""
    b = nets_topology(before_doc)
    a = nets_topology(after_doc)
    fb, fa = topology_fingerprint(b), topology_fingerprint(a)
    changed = sorted(k for k in (set(a) & set(b)) if a[k] != b[k])
    return {
        "check": "AC-04 拓扑不变",
        "before_fingerprint": fb,
        "after_fingerprint": fa,
        "identical": fb == fa,
        "nets_before": len(b),
        "nets_after": len(a),
        "added": sorted(set(a) - set(b)),
        "removed": sorted(set(b) - set(a)),
        "changed": [
            {"net": k, "before": list(b[k]), "after": list(a[k])} for k in changed
        ],
    }


def load_rules(ns, case: Path):
    """规则集：--rules 优先，其次 case/rules.json，都没有就返回 None（只用基准档）。

    「没读到」必须能被上层看见 —— 退回基准档本身不算错，
    错的是退回去了却不说，然后拿着比板厂松的阈值宣布修好。
    """
    p = Path(ns.rules) if getattr(ns, "rules", None) else (case / "rules.json")
    if not p.exists():
        return None
    doc = json.loads(p.read_text(encoding="utf-8"))
    return _rules_mod.from_doc(doc)


def action_change_text(a: dict) -> str:
    if a.get("kind") == "via_resize":
        return (f"过孔：孔 {a['from_hole_mm']} → ≥{a['to_hole_mm']} mm，"
                f"外径 → ≥{a['to_dia_mm']} mm")
    return f"{a.get('kind')}：{a.get('from_mm')} → ≥{a.get('to_mm')} mm"


def quant_targets(a: dict) -> list[tuple[str, float]]:
    """这条动作里有几个数需要向上取整。过孔是两个（孔、外径）。"""
    if a.get("kind") == "via_resize":
        return [("孔", a["to_hole_mm"]), ("外径", a["to_dia_mm"])]
    return [("尺寸", a["to_mm"])]


def lceda_bin() -> str:
    env = __import__("os").environ.get("LCEDA_PRO")
    if env:
        return env
    for cand in (r"C:\Program Files\lceda-pro\lceda-pro.exe",
                 r"C:\Program Files\lceda-pro\lceda-pro",
                 "/Applications/lceda-pro.app/Contents/MacOS/lceda-pro"):
        if Path(cand).exists():
            return cand
    found = shutil.which("lceda-pro")
    if not found:
        raise SystemExit("找不到 lceda-pro，请设环境变量 LCEDA_PRO")
    return found


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if ln.strip() and not ln.lstrip().startswith(("ERROR", "Warning", "[WARN"))]
    text = "\n".join(keep)
    i = text.find("{")
    if i < 0:
        raise SystemExit(f"没有返回 JSON，原始输出：\n{raw[:2000]}")
    return text[i:]


def invoke_repair(session: str, args: dict, timeout_ms: int = 180000) -> dict:
    cmd = [lceda_bin(), "invoke", "--session", str(session),
           "--code-file", str(PAYLOAD),
           "--args", json.dumps(args, ensure_ascii=False),
           "--timeout", str(timeout_ms)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    outer = json.loads(_clean(proc.stdout))
    return outer.get("value") if isinstance(outer.get("value"), dict) else outer


# --------------------------------------------------------------------------
# 预检条目 -> 修复动作
# --------------------------------------------------------------------------

def build_actions(extract_doc: dict, dfm_doc: dict, rules=None) -> tuple[list[dict], list[str]]:
    """把「预检 + 板厂规则自查」的条目翻译成可执行的修改动作。

    返回 (actions, skipped)。skipped 里放「认得但这次不动」的条目，
    宁可显式列出不修的东西，也不假装它们不存在。

    结构是两段，不能合成一段：

    **第一段：收要求。** 把预检和板厂规则自查里所有「下限」按网络汇总，
    同一项取更严的那个。上一轮翻车就是因为只有预检这一路：
    修到线宽 0.1016（过了我的 0.100）就宣布完成，而板厂要 0.127。

    **第二段：算动作。** 只有「实测 < 要求」才生成动作，改完的目标值
    一律先向上对齐 0.1 mil 再拿去算下一个量（孔 → 外径 → 环），
    因为平台会把 0.300 mm 存成 0.29972，取整不往前传就会在下一环再差一点。

    为什么要允许「预检 0 条、但仍有动作」：实测过一块板，预检 0 条，
    官方 DRC 1 条（线宽 0.1016 < 板厂 0.127）。预检为空不代表板子合格，
    它只代表「按我那套阈值看没问题」。
    """
    from model import fabcheck as fc

    pre = (dfm_doc or {}).get("precheck") or {}
    items = pre.get("items") or []
    nets = {n.get("name"): n for n in (extract_doc.get("nets") or [])}

    fab_items = fc.check(list(nets.values()), rules) if rules is not None else []

    # ---- 第一段：收要求（取更严） ----
    actions: list[dict] = []
    skipped: list[str] = []
    width_floor: dict[str, tuple[float, list[str]]] = {}
    ring_floor: dict[str, tuple[float, list[str]]] = {}
    drill_floor: dict[str, tuple[float, list[str]]] = {}
    outer_floor: dict[str, tuple[float, list[str]]] = {}

    def bump(store, name, value, why):
        if value is None:
            return
        cur = store.get(name)
        if cur is None or value > cur[0] + 1e-9:
            store[name] = (value, [why] if cur is None else cur[1] + [why])
        elif abs(value - cur[0]) <= 1e-9 and why not in cur[1]:
            store[name] = (cur[0], cur[1] + [why])

    for it in items:
        code = it.get("code")
        subject = it.get("subject")
        required = it.get("required_mm")
        if not subject or required is None:
            continue
        if code == "trace_below_baseline":
            bump(width_floor, subject, required, f"基准档 {required}")
        elif code == "ring_below_baseline":
            bump(ring_floor, subject, required, f"基准档孔环 {required}")
        else:
            # 认不得的 code 必须出现在 skipped 里。静默忽略会让报告显示
            # 「全部已修复」，而那条其实一次都没动。
            skipped.append(f"{subject}：{code} 还没有对应的原地修复动作")

    for fi in fab_items:
        tag = {"fab_track_below": "板厂最小线宽",
               "fab_drill_below": "板厂最小钻孔",
               "fab_via_outer_below": "板厂最小外径"}.get(fi.code, fi.rule or fi.code)
        why = f"{tag} {fi.required_mm}"
        if fi.code == "fab_track_below":
            bump(width_floor, fi.subject, fi.required_mm, why)
        elif fi.code == "fab_drill_below":
            bump(drill_floor, fi.subject, fi.required_mm, why)
        elif fi.code == "fab_via_outer_below":
            bump(outer_floor, fi.subject, fi.required_mm, why)
        elif fi.code == "fab_ring_below":
            bump(ring_floor, fi.subject, fi.required_mm, why)

    # ---- 第二段：算动作 ----

    for name, (floor, whys) in width_floor.items():
        net = nets.get(name) or {}
        measured = net.get("min_width_mm")
        if measured is None:
            skipped.append(f"{name}：读不到最细走线宽度，无法确定要不要加宽")
            continue
        if measured >= floor - 1e-9:
            continue
        actions.append({
            "key": f"{name}:width",
            "kind": "trace_width",
            "net": name,
            "from_mm": measured,
            "to_mm": quant_up(floor),
            "required_mm": floor,
            "_why": f"最细走线 {measured} mm < 要求 {floor} mm（{'；'.join(whys)}）",
        })

    for name in sorted(set(ring_floor) | set(drill_floor) | set(outer_floor)):
        net = nets.get(name) or {}
        hole = net.get("via_drill_mm")
        ring = net.get("min_ring_mm")
        if hole is None:
            skipped.append(f"{name}：读不到过孔孔径，算不出目标外径")
            continue

        rf = ring_floor.get(name, (None, []))[0]
        df = drill_floor.get(name, (None, []))[0]
        if df is None and rules is not None:
            df = rules.via_min_inner_mm
        of = outer_floor.get(name, (None, []))[0]

        target_hole = quant_up(max([x for x in (hole, df) if x is not None]))
        # 环宽要求**不能挂在「有没有规则集」上**：rf 来自预检，没有规则集时它照样成立。
        # 上一版在这里只调 `via_outer_needed(rules, …)`，没规则集时返回 None，
        # 于是环的要求被静默丢掉，动作算出来等于「什么都不用改」。
        need_dia = None
        if rules is not None:
            need_dia = _rules_mod.via_outer_needed(rules, target_hole, rf)
        cur_dia = round(hole + 2 * ring, 6) if ring is not None else None
        cand = [need_dia, of, target_hole, cur_dia]
        if rf is not None:
            cand.append(round(target_hole + 2 * rf, 6))
        # 外径只增不减：把**当前值**也放进 max 里。
        # 漏掉这一项会出现「孔要放大、算出来的外径下限却比现在小」的情况，
        # 于是动作会把一个合格的外径改小 —— 为了修一个问题制造另一个。
        need_dia = max([x for x in cand if x is not None])

        hole_bad = df is not None and hole < df - 1e-9
        ring_bad = rf is not None and (ring is None or ring < rf - 1e-9)
        dia_bad = cur_dia is not None and cur_dia < need_dia - 1e-9
        if not (hole_bad or ring_bad or dia_bad):
            continue

        reasons = []
        if hole_bad:
            reasons.append(f"孔径 {hole} mm < 要求 {df} mm")
            if rules and rules.via_min_inner_mm and hole < rules.via_min_inner_mm - 1e-9:
                reasons[-1] += "（低于板厂最小机械钻孔，加外径没用）"
        if ring_bad:
            reasons.append(f"孔环 {ring} mm < 要求 {rf} mm")
        if dia_bad:
            reasons.append(f"外径 {cur_dia} mm < 所需 {round(need_dia, 6)} mm")

        actions.append({
            "key": f"{name}:via",
            "kind": "via_resize",
            "net": name,
            "from_hole_mm": hole,
            "to_hole_mm": target_hole,
            "to_dia_mm": quant_up(need_dia),
            "required_ring_mm": rf,
            "required_hole_mm": df,
            "_why": "；".join(reasons),
        })

    actions.sort(key=lambda a: a["key"])
    return actions, skipped


def payload_actions(actions: list[dict]) -> list[dict]:
    """去掉给报告用的 `_why`，只把执行需要的字段交给探针。"""
    keep = {"key", "kind", "net", "from_mm", "to_mm", "required_mm",
            "from_hole_mm", "to_hole_mm", "to_dia_mm",
            "required_ring_mm", "required_hole_mm"}
    return [{k: a[k] for k in a if k in keep} for a in actions]


# --------------------------------------------------------------------------

def load_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def cmd_plan(ns) -> int:
    case = Path(ns.case)
    ex = load_json(case / "extract.json")
    dfm_path = case / "dfm_issues.json"
    if not dfm_path.exists():
        print(f"缺 {dfm_path}：没有预检数据就没有可修的东西。", file=sys.stderr)
        return 2
    dfm = load_json(dfm_path)
    rules = load_rules(ns, case)
    actions, skipped = build_actions(ex, dfm, rules)

    print(f"# 修复计划：{case.name}")
    if rules is not None and rules.source:
        print(f"目标值来源：{rules.source}")
        print(f"板厂要求：{rules.summary_zh()}")
    else:
        print("目标值来源：**只有基准档**（没读到板厂规则集）")
        print("注意：基准档可能比板厂松 —— 上一轮修到 0.1016 就以为完了，"
              "而板厂要 0.127。建议先跑 tools/rules.py 存一份 rules.json。")
    print()
    if not actions:
        print("没有需要原地修复的条目。")
    else:
        print("| 目标 | 改动 | 依据 |")
        print("|---|---|---|")
        for a in actions:
            print(f"| {a['key']} | {action_change_text(a)} | {a['_why']} |")
        print()
        print("## 写入时会被向上取整到 0.1 mil 网格")
        print()
        print("| 目标 | 请求 | 实际写入 | 取整量 |")
        print("|---|---|---|---|")
        for a in actions:
            for label, req in quant_targets(a):
                q = quant_up(req)
                print(f"| {a['key']} | {label} {req} | {q} | +{q - req:.6f} |")
        print()
        print("> 取整不是保险，是必须：平台的 0.1 mil 网格是四舍五入的，")
        print("> 按 0.130 mm 写进去会变成 0.12954 mm，修完仍然不达标。")
        print("> 过孔孔径同理：0.300 mm = 11.811 mil，会被存成 11.8 mil = 0.29972 mm，")
        print("> 仍然低于板厂 0.300 的下限 —— 只能往上取到 11.9 mil。")
    if skipped:
        print()
        print("## 本次不修")
        for s in skipped:
            print(f"- {s}")
    return 0


def _ensure_session(ns) -> str | None:
    """把 `--session` / `--project` 解析成一个真正可用的会话 id。

    `--project` 以前只活在帮助文本和 docstring 里，代码里从没读过它：
    传进去仍然会掉进「需要 --session」那个分支，等于告诉你用一个不存在的功能。
    现在它真的会起一个无头会话，实现复用 extract.py 的同名函数，不另写一份。
    """
    if ns.session:
        return str(ns.session)
    if ns.project:
        from tools.extract import open_session
        try:
            return open_session(lceda_bin(), str(ns.project))
        except SystemExit:
            raise                      # extract 已经把原因说清楚了，别再包一层
        except Exception as e:         # noqa: BLE001
            # 没装 EDA、路径写错、客户端没响应都会落到这里。要的是「为什么」，
            # 不是一段 traceback —— 用户下一步该做什么，比异常类型有用。
            print(f"--project 自动起会话失败：{e}", file=sys.stderr)
            print("可改为先手动打开工程，再用 --session <uuid>。", file=sys.stderr)
            return None
    return None


def cmd_apply(ns) -> int:
    case = Path(ns.case)
    ex = load_json(case / "extract.json")
    dfm = load_json(case / "dfm_issues.json")
    rules = load_rules(ns, case)
    actions, skipped = build_actions(ex, dfm, rules)
    if not actions:
        print("没有需要原地修复的条目，不动作。")
        return 0

    out = {"case": case.name, "dry_run": bool(ns.dry_run),
           "ruleSource": (rules.source if rules else None),
           "actions": payload_actions(actions), "skipped": skipped}

    if ns.plan_only:
        out["result"] = "plan_only"
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    if not ns.session and not ns.project:
        print("需要 --session（已打开的会话 uuid）或 --project（自动起会话）。", file=sys.stderr)
        return 2

    session = _ensure_session(ns)
    if not session:
        # 走到这里说明给了 --project 但没起成。原因 _ensure_session 已经说过了，
        # 不再补一句「需要 --project」—— 那读起来像在建议他重试同一个动作。
        return 2

    res = invoke_repair(session, {"dry_run": bool(ns.dry_run),
                                  "actions": payload_actions(actions)})
    out["result"] = res
    print(json.dumps(out, ensure_ascii=False, indent=1))

    # 只改了不读，等于没验。--no-recheck 才允许跳过，且要显式说。
    if ns.dry_run or ns.no_recheck:
        return 0

    print("\n--- 二次复核（重新抽取 + 重新预检）", file=sys.stderr)
    after_dir = Path(ns.recheck_out) if ns.recheck_out else (ROOT / "out" / "repair" / case.name)
    after_dir.mkdir(parents=True, exist_ok=True)
    after_json = after_dir / "after.json"
    after_dfm = after_dir / "after_dfm.json"
    cmd = [sys.executable, str(EXTRACT), "--session", str(session),
           "--out", str(after_json), "--dfm-out", str(after_dfm)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        print(proc.stdout[-1500:] + proc.stderr[-1500:], file=sys.stderr)
        return 1

    after = load_json(after_json)

    # ---- AC-04：拓扑必须不变，这是第一道，早于任何「修好了」的说法 ----
    # 修复只该动几何。网表指纹一旦变了，说明连「谁连谁」都被改了，
    # 那是换设计不是修工艺，必须立刻停下并留现场，不能继续往下报达标。
    topo = compare_topology(ex, after)
    print()
    print("## 拓扑校验（AC-04）")
    print()
    if not topo["nets_before"] and not topo["nets_after"]:
        # 两侧都空：网表没抽到（未导入网表或抽取失败），这条校验不成立。
        # 不成立就说「不成立」，不许当「通过」。
        print("两侧网表都为空（板子未导入网表或抽取失败），**本次拓扑校验不成立**。")
        print("这不等于拓扑没变，只是这一道没测到。")
    elif topo["identical"]:
        print(f"网表指纹一致：`{topo['before_fingerprint'][:16]}…` "
              f"（{topo['nets_before']} 个网络，引脚数与过孔数未变）")
    else:
        print("**网表指纹不一致，修复已越界：**")
        print()
        print(f"- 修复前 `{topo['before_fingerprint'][:16]}…`，"
              f"修复后 `{topo['after_fingerprint'][:16]}…`")
        for k in topo["added"]:
            print(f"- 新增网络 `{k}`")
        for k in topo["removed"]:
            print(f"- 消失网络 `{k}`")
        for c in topo["changed"]:
            print(f"- 网络 `{c['net']}`：(引脚, 过孔) "
                  f"{tuple(c['before'])} → {tuple(c['after'])}")

        fail_dir = ROOT / "out" / case.name / "failures"
        fail_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%S")
        fail_path = fail_dir / f"topology_{stamp}.json"
        record = {
            "check": "AC-04 拓扑不变",
            "case": case.name,
            "detected_at": stamp,
            "topology": topo,
            "actions": out.get("actions"),
            "before_extract": str(case / "extract.json"),
            "after_extract": str(after_json),
        }
        fail_path.write_text(
            json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        print()
        print(f"现场已写入：`{fail_path}`")
        print("这次修复**不算成功**。不要把这个结果报成「已修复」。")
        return 1

    after_items = ((load_json(after_dfm).get("precheck") or {}).get("items") or [])
    before_items = (dfm.get("precheck") or {}).get("items") or []

    print()
    print("## 复核结果")
    print()
    print(f"预检条数：修复前 {len(before_items)} → 修复后 {len(after_items)}")
    if after_items:
        print()
        print("**仍有超差项，修复未闭环：**")
        for it in after_items:
            print(f"- {it.get('subject')} {it.get('code')}："
                  f"{it.get('measured_mm')} < {it.get('required_mm')}")
        print()
        print("不要把这个结果报成「已修复」。")
        return 1

    # 逐条对照「改前 / 改后」，用抽取产物而不是探针的自报值 —— 两处来源不一致
    # 本身就说明有问题，宁可只信重新读出来的那一份。
    #
    # 表格按**动作**列，不按预检条目列：预检 0 条但仍要修的情况是真实存在的
    # （lineWidth 0.1016 < 板厂 0.127），照预检列会得到一张空表，
    # 而板上明明改了东西 —— 那种表格比没有还误导。
    nets_after = {n.get("name"): n for n in (after.get("nets") or [])}
    res_actions = out.get("actions") or []
    print()
    print("| 目标 | 修复前 | 修复后（重新抽取） | 要求 | 结论 |")
    print("|---|---|---|---|---|")
    for a in res_actions:
        n = nets_after.get(a.get("net")) or {}
        if a.get("kind") == "via_resize":
            rows = []
            hole_now = n.get("via_drill_mm")
            ring_now = n.get("min_ring_mm")
            if a.get("required_hole_mm") is not None:
                rows.append(("孔径", a.get("from_hole_mm"), hole_now,
                             a.get("required_hole_mm")))
            if a.get("required_ring_mm") is not None and ring_now is not None:
                before_ring = None
                rows.append(("孔环", before_ring, ring_now, a.get("required_ring_mm")))
            for label, before_v, now_v, req in rows:
                ok = now_v is not None and req is not None and now_v >= req - 1e-9
                print(f"| {a.get('net')} {label} | {before_v if before_v is not None else '—'} | "
                      f"{now_v} | {req} | {'达标' if ok else '**未达**'} |")
        else:
            now = n.get("min_width_mm")
            req = a.get("required_mm")
            ok = now is not None and req is not None and now >= req - 1e-9
            print(f"| {a.get('net')} 线宽 | {a.get('from_mm')} | {now} | {req} | "
                  f"{'达标' if ok else '**未达**'} |")
    print()
    print(f"产物：{after_json}（抽取）、{after_dfm}（预检）")

    # ---- 第三道：官方 DRC ----
    # 预检是我自己的规则，我改完板子它当然会变好 —— 它不能自己给自己发合格证。
    # 所以修复完成后必须再过一遍官方 DRC（规则集是 JLCPCB 能力表），
    # 哪怕预检已经 0 条。两者都过才叫闭环。
    if ns.no_drc:
        print("\n（--no-drc：本次跳过官方 DRC 复核。预检 0 条不等于板子合格。）")
        return 0

    print()
    print("## 官方 DRC 复核", file=sys.stderr)
    from tools import drc as drc_cli
    from model import drc as drc_mod
    try:
        rep, _raw, _cross = drc_cli.run_drc(str(session))
    except Exception as e:                                  # noqa: BLE001
        print(f"DRC 复核未能执行：{e}", file=sys.stderr)
        print("这不等于通过 —— 只是这一道没测到。", file=sys.stderr)
        return 3

    before_n = None
    if ns.drc_before:
        try:
            before_n = int((json.loads(Path(ns.drc_before).read_text(encoding="utf-8"))
                            or {}).get("totalCount"))
        except Exception:                                   # noqa: BLE001
            before_n = None

    arrow = f"{before_n} 条 → {rep.total} 条" if before_n is not None else f"{rep.total} 条"
    print(f"官方 DRC（{rep.source}）：{arrow}　门禁：{drc_mod.GATE_ZH[rep.gate]}")
    print()
    print(rep.summary_zh())

    blocking = rep.blocking
    if blocking:
        print()
        print("**仍有工艺几何类违例，修复未闭环：**")
        for v in blocking[:10]:
            print(f"- [{v.error_type}] 规则 {v.rule}　图元 {v.obj1}")
        print()
        print("不要把这个结果报成「已修复」。")
        return 1

    unfinished = rep.incomplete_unfinished
    if unfinished:
        print()
        print(f"另有 {len(unfinished)} 条连通性违例（No Connection / Netlist）："
              f"那是板子还没画完，不是这次修复造成的。")
    return 0 if rep.gate in (drc_mod.GATE_PASS, drc_mod.GATE_FAIL) else 3


def main() -> int:
    ap = argparse.ArgumentParser(description="原地修复 + 二次复核")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="只算计划，不动板子")
    p.add_argument("--case", required=True)
    p.add_argument("--rules", default=None, help="板厂规则集 JSON（默认取 case/rules.json）")
    p.set_defaults(func=cmd_plan)

    a = sub.add_parser("apply", help="执行修复")
    a.add_argument("--case", required=True)
    a.add_argument("--session", default=None, help="已打开的 lceda-pro 会话 uuid")
    a.add_argument("--project", default=None,
                   help="本地 .eprj3，自动起无头会话（等价于先 open 再用 --session）")
    a.add_argument("--dry-run", action="store_true", help="只报会改什么，不落盘")
    a.add_argument("--plan-only", action="store_true", help="只打印动作，不调用平台")
    a.add_argument("--no-recheck", action="store_true", help="跳过二次复核（不建议）")
    a.add_argument("--recheck-out", default=None)
    a.add_argument("--rules", default=None, help="板厂规则集 JSON（默认取 case/rules.json）")
    a.add_argument("--drc-before", default=None,
                   help="修复前跑过的 drc.json，用来说明「官方 DRC N 条 → M 条」")
    a.add_argument("--no-drc", action="store_true",
                   help="跳过修复后的官方 DRC 复核（预检仍会重跑）")
    a.set_defaults(func=cmd_apply)

    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/repair.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
