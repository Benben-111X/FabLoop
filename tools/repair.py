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
import json
import shutil
import subprocess
import sys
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

GRID_MM = _units.STORAGE_GRID_MM


def quant_up(mm_value: float, grid: float = GRID_MM) -> float:
    """向上对齐到存储网格。减 1e-9 让「本身就在网格上」的值不被抬高一格。"""
    if mm_value is None:
        return None
    steps = int((mm_value / grid) - 1e-9)
    if steps * grid < mm_value - 1e-12:
        steps += 1
    return round(steps * grid, 6)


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

def build_actions(extract_doc: dict, dfm_doc: dict) -> tuple[list[dict], list[str]]:
    """把 precheck.items 翻译成可执行的修改动作。

    返回 (actions, skipped)。skipped 里放「认得但这次不动」的条目，
    宁可显式列出不修的东西，也不假装它们不存在。
    """
    pre = (dfm_doc or {}).get("precheck") or {}
    items = pre.get("items") or []
    nets = {n.get("name"): n for n in (extract_doc.get("nets") or [])}

    actions: list[dict] = []
    skipped: list[str] = []

    for it in items:
        code = it.get("code")
        subject = it.get("subject")
        measured = it.get("measured_mm")
        required = it.get("required_mm")
        net = nets.get(subject) or {}

        if code == "ring_below_baseline":
            hole = net.get("via_drill_mm")
            if hole is None:
                skipped.append(f"{subject}：读不到过孔孔径，算不出目标外径")
                continue
            # 环宽 =（外径 − 孔径）/ 2，所以达标需要外径 ≥ 孔径 + 2×下限
            target = hole + 2 * required
            current_dia = hole + 2 * measured
            actions.append({
                "key": f"{subject}:ring",
                "kind": "via_diameter",
                "net": subject,
                "from_mm": round(current_dia, 6),
                "to_mm": round(target, 6),
                "required_mm": required,
                "_why": (f"孔环 {measured} mm < 下限 {required} mm；"
                         f"外径 {current_dia:.4f} → ≥{target:.4f}（孔径 {hole} 不动）"),
            })
        elif code == "trace_below_baseline":
            actions.append({
                "key": f"{subject}:width",
                "kind": "trace_width",
                "net": subject,
                "from_mm": measured,
                "to_mm": required,
                "required_mm": required,
                "_why": f"最细走线 {measured} mm < 下限 {required} mm；加宽到 ≥{required}",
            })
        else:
            skipped.append(f"{subject or '—'}：{code} 还没有对应的原地修复动作")
    return actions, skipped


def payload_actions(actions: list[dict]) -> list[dict]:
    """去掉给报告用的 `_why`，只把执行需要的字段交给探针。"""
    keep = {"key", "kind", "net", "from_mm", "to_mm", "required_mm"}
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
    actions, skipped = build_actions(ex, dfm)

    print(f"# 修复计划：{case.name}")
    print()
    if not actions:
        print("没有需要原地修复的条目。")
    else:
        print("| 目标 | 改动 | 依据 |")
        print("|---|---|---|")
        for a in actions:
            print(f"| {a['key']} | {a['kind']}：{a['from_mm']} → ≥{a['to_mm']} mm | {a['_why']} |")
        print()
        print("## 写入时会被向上取整到 0.1 mil 网格")
        print()
        print("| 目标 | 请求 | 实际写入 | 取整量 |")
        print("|---|---|---|---|")
        for a in actions:
            q = quant_up(a["to_mm"])
            print(f"| {a['key']} | {a['to_mm']} | {q} | +{q - a['to_mm']:.6f} |")
        print()
        print("> 取整不是保险，是必须：平台的 0.1 mil 网格是四舍五入的，")
        print("> 按 0.130 mm 写进去会变成 0.12954 mm，修完仍然不达标。")
    if skipped:
        print()
        print("## 本次不修")
        for s in skipped:
            print(f"- {s}")
    return 0


def cmd_apply(ns) -> int:
    case = Path(ns.case)
    ex = load_json(case / "extract.json")
    dfm = load_json(case / "dfm_issues.json")
    actions, skipped = build_actions(ex, dfm)
    if not actions:
        print("没有需要原地修复的条目，不动作。")
        return 0

    out = {"case": case.name, "dry_run": bool(ns.dry_run),
           "actions": payload_actions(actions), "skipped": skipped}

    if ns.plan_only:
        out["result"] = "plan_only"
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    if not ns.session:
        print("需要 --session（已打开的会话 uuid）或 --project（自动起会话）。", file=sys.stderr)
        return 2

    res = invoke_repair(ns.session, {"dry_run": bool(ns.dry_run),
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
    cmd = [sys.executable, str(EXTRACT), "--session", str(ns.session),
           "--out", str(after_json), "--dfm-out", str(after_dfm)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        print(proc.stdout[-1500:] + proc.stderr[-1500:], file=sys.stderr)
        return 1

    after = load_json(after_json)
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
    nets_after = {n.get("name"): n for n in (after.get("nets") or [])}
    print()
    print("| 目标 | 修复前 | 修复后 | 下限 | 结论 |")
    print("|---|---|---|---|---|")
    for it in before_items:
        name = it.get("subject")
        n = nets_after.get(name) or {}
        if it.get("code") == "ring_below_baseline":
            now = n.get("min_ring_mm")
        else:
            now = n.get("min_width_mm")
        ok = now is not None and now >= it.get("required_mm", 0) - 1e-9
        print(f"| {name} {it.get('code')} | {it.get('measured_mm')} | {now} | "
              f"{it.get('required_mm')} | {'达标' if ok else '**未达**'} |")
    print()
    print(f"产物：{after_json}（抽取）、{after_dfm}（预检）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="原地修复 + 二次复核")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="只算计划，不动板子")
    p.add_argument("--case", required=True)
    p.set_defaults(func=cmd_plan)

    a = sub.add_parser("apply", help="执行修复")
    a.add_argument("--case", required=True)
    a.add_argument("--session", default=None, help="已打开的 lceda-pro 会话 uuid")
    a.add_argument("--project", default=None, help="本地 .eprj3，自动起会话（未实现）")
    a.add_argument("--dry-run", action="store_true", help="只报会改什么，不落盘")
    a.add_argument("--plan-only", action="store_true", help="只打印动作，不调用平台")
    a.add_argument("--no-recheck", action="store_true", help="跳过二次复核（不建议）")
    a.add_argument("--recheck-out", default=None)
    a.set_defaults(func=cmd_apply)

    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    raise SystemExit(main())
