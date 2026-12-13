"""DRC 二次复核 / CLI

用法：
    python tools/drc.py check --project <*.eprj3>
    python tools/drc.py check --session <uuid> --precheck cases/demo_repair/dfm_issues.json
    python tools/drc.py check --project <*.eprj3> --out out/demo/drc.json

退出码（与 tools/cli.py 的语义对齐，别发明第四种）：
    0  通过（DRC 真的跑了，且 0 条违例）
    1  未通过（有条目）
    3  未检查 / 不完整 —— **不是通过**，是「没有可信结论」

为什么 3 要单独一个码：CI 里「红」和「没判」的处理方式完全不同。
把没判算成绿，等于让一个从没跑过 DRC 的板子过门禁 —— 这比漏掉一个违例更危险。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model import drc as drc_mod        # noqa: E402

PAYLOAD = ROOT / "tools" / "extract_drc.js"

EXIT_OK, EXIT_FAIL, EXIT_UNCHECKED = 0, 1, 3


# --------------------------------------------------------------------------
# 平台调用（与 tools/extract.py 同一套外壳，不另造）
# --------------------------------------------------------------------------

def lceda_bin() -> str:
    import os
    env = os.environ.get("LCEDA_PRO")
    if env:
        return env
    for cand in (r"C:\Program Files\lceda-pro\lceda-pro.exe",
                 r"C:\Program Files\lceda-pro\lceda-pro",
                 "/Applications/lceda-pro.app/Contents/MacOS/lceda-pro"):
        if Path(cand).exists():
            return cand
    found = shutil.which("lceda-pro")
    if not found:
        raise SystemExit("找不到 lceda-pro，请设环境变量 LCEDA_PRO 指向可执行文件")
    return found


def _clean(raw: str) -> str:
    keep = [ln for ln in raw.splitlines()
            if ln.strip() and not ln.lstrip().startswith(("ERROR", "Warning", "[WARN"))]
    text = "\n".join(keep)
    i = text.find("{")
    if i < 0:
        raise SystemExit(f"没有返回 JSON，原始输出：\n{raw[:2000]}")
    return text[i:]


def open_session(binary: str, project: str) -> str:
    subprocess.run([binary, "open", "--path", project, "--headless", "true"],
                   capture_output=True, text=True, timeout=180)
    out = subprocess.run([binary, "session", "list"],
                         capture_output=True, text=True, encoding="utf-8")
    sessions = json.loads(_clean(out.stdout)).get("value") or []
    live = [s for s in sessions if (s.get("status") or "open") != "closed"]
    if not live:
        raise SystemExit("open 之后没有活跃会话，请手动执行：\n"
                         f'  {binary} open --path "{project}" --headless true')
    return live[-1].get("sessionId") or live[-1].get("id")


def list_sessions(binary: str) -> list[dict]:
    """`session list` 的原始结果（含已关闭的）。"""
    out = subprocess.run([binary, "session", "list"],
                         capture_output=True, text=True, encoding="utf-8")
    return json.loads(_clean(out.stdout)).get("value") or []


def holding_sessions(project: str, sessions: list[dict], exclude: str | None = None) -> list[dict]:
    """还活着、且打开的是同一个工程的其他会话。

    为什么要查这个（实测，不是防御性编程）：同一个工程被两个会话同时打开时，
    **后开的那个读不到图元** —— `pcb_PrimitiveComponent.getAll()` 抛
    `Cannot read properties of null (reading 'map')`，重试多久都一样；
    把先开的会话关掉，同一个脚本、同一块板立刻正常。

    所以这不是「等一等就好」的就绪问题，重试是白等。开工程之前先查，
    查到就拒绝，比开出去空转 40 秒再交一份空表强。

    路径比较不区分大小写和斜杠方向（Windows 下同一工程有多种写法）。
    """
    import os

    def norm(p) -> str:
        return os.path.normcase(os.path.normpath(str(p))) if p else ""

    want = norm(project)
    out = []
    for s in sessions or []:
        if (s.get("status") or "open") == "closed":
            continue
        sid = s.get("sessionId") or s.get("id")
        if exclude and sid == exclude:
            continue
        if norm(s.get("path")) == want:
            out.append(s)
    return out


def format_holders(holders: list[dict]) -> str:
    ids = "、".join((h.get("sessionId") or h.get("id") or "?") for h in holders)
    return (f"工程已被 {len(holders)} 个存活会话占用：{ids}\n"
            "  同一工程并发打开时，后开的会话读不到图元（重试无效）。\n"
            "  二选一：复用它  --session <上面的 id>\n"
            "          或先关闭  lceda-pro session close --session <上面的 id>")


def invoke(session: str, timeout_ms: int = 240000, payload: Path | None = None) -> dict:
    cmd = [lceda_bin(), "invoke", "--session", str(session),
           "--code-file", str(payload or PAYLOAD), "--timeout", str(timeout_ms)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    outer = json.loads(_clean(proc.stdout))
    return outer.get("value") if isinstance(outer.get("value"), dict) else outer


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def pcb_fingerprint(project: str | Path) -> dict[str, str]:
    """工程里 pcb/*.epcb2 的 md5。用来证明 DRC 检查没有改文件。"""
    d = Path(project)
    if d.is_file():
        d = d.parent
    out: dict[str, str] = {}
    for p in sorted((d / "pcb").glob("*.epcb2")):
        out[p.name] = md5_of(p)
    return out


# --------------------------------------------------------------------------
# 核心：跑一次 DRC 并归一
# --------------------------------------------------------------------------

def run_drc(session: str, precheck_items: list[dict] | None = None) -> tuple[drc_mod.DrcReport, dict, dict]:
    """返回 (报告, 原始载荷, 交叉对照)。异常不外抛 —— DRC 抛错本身就是结论的一部分。"""
    try:
        raw = invoke(session)
    except SystemExit:
        raise
    except Exception as e:                                  # noqa: BLE001
        raw = {"drcError": f"invoke 失败：{e}", "detailed": {"state": "notChecked",
                                                             "probeError": str(e),
                                                             "violations": []}}
    report = drc_mod.build(raw)
    cross = drc_mod.cross_check(report, precheck_items)
    return report, raw, cross


def exit_code_of(report: drc_mod.DrcReport) -> int:
    if report.gate == drc_mod.GATE_PASS:
        return EXIT_OK
    if report.gate == drc_mod.GATE_FAIL:
        return EXIT_FAIL
    return EXIT_UNCHECKED


# --------------------------------------------------------------------------
# 渲染（终端）
# --------------------------------------------------------------------------

def print_report(report: drc_mod.DrcReport, raw: dict, cross: dict, limit: int = 20) -> None:
    print(f"规则集：{report.source or '（平台未返回）'}")
    print(f"状态：{report.state}（{drc_mod.STATE_ZH.get(report.state, '?')}）"
          f"　门禁：{drc_mod.GATE_ZH[report.gate]}")

    # 这个陷阱值得每次都打出来，因为它决定了「0 条」怎么读。
    before = raw.get("resultBefore") or {}
    after = raw.get("resultAfter") or {}
    if before or after:
        print(f"getDrcResult：跑前 {before.get('state')}/{before.get('totalCount')} 条"
              f" → 跑后 {after.get('state')}/{after.get('totalCount')} 条")

    print()
    print(report.summary_zh())

    by_cat = report.by_category()
    if by_cat:
        print()
        for cat, items in sorted(by_cat.items(), key=lambda kv: -len(kv[1])):
            print(f"## {drc_mod.CATEGORY_ZH[cat]}（{len(items)} 条）")
            shown = 0
            for v in items:
                if shown >= limit:
                    print(f"  …… 另有 {len(items) - limit} 条，见 JSON")
                    break
                pos = v.position or {}
                where = ""
                if pos.get("x") is not None:
                    where = f" @({pos.get('x')}, {pos.get('y')}) mil"
                print(f"  - [{v.error_type or '?'}] 规则 {v.rule or '?'}"
                      f"　图元 {v.obj1 or '?'}{where}")
                shown += 1
            print()

    if cross.get("rows"):
        print("## 与本地预检的类别对照")
        print()
        print("| 预检项 | 预检条数 | 官方同类 | 官方条数 | 说明 |")
        print("|---|---|---|---|---|")
        for r in cross["rows"]:
            word = {"both": "两边都报", "drc_only": "只有官方报",
                    "precheck_only": "只有预检报"}[r["verdict"]]
            print(f"| {r['precheckCode']} | {r['precheckCount']} | "
                  f"{'/'.join(r['drcErrorTypes'])} | {r['drcCount']} | {word} |")
        print()
    if cross.get("drcOnlyTypes"):
        pairs = "、".join(f"{k} {v} 条" for k, v in sorted(cross["drcOnlyTypes"].items(),
                                                          key=lambda kv: -kv[1]))
        print(f"官方报了、预检没有对应规则的类型：{pairs}")
        print("（这些是预检覆盖不到的地方 —— 不是「预检错了」，是它只看线宽和孔环。）")
        print()

    if report.gate != drc_mod.GATE_PASS:
        print("结论：**不给「已通过」**。上面每一条都要么修掉，要么在豁免文件里写明理由。")


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------

def cmd_check(ns) -> int:
    precheck_items = None
    precheck_src = None
    if ns.precheck:
        doc = json.loads(Path(ns.precheck).read_text(encoding="utf-8"))
        pre = doc.get("precheck") or {}
        precheck_items = pre.get("items") if isinstance(pre, dict) else pre
        precheck_src = str(ns.precheck)

    session = ns.session
    own_session = False
    before_fp = {}
    if not session:
        if not ns.project:
            print("需要 --project <*.eprj3> 或 --session <uuid>", file=sys.stderr)
            return 2
        before_fp = pcb_fingerprint(ns.project)
        session = open_session(lceda_bin(), ns.project)
        own_session = True
        # `open --path` 返回 ≠ 工程已加载（NOTES 第 3 条，实测 8~11 s）。
        # 这里不另写探活脚本，而是「跑 DRC + 看有没有拿到 pcb」——
        # 拿不到就是没加载好，等一会再来，最多三次。DRC 本身幂等，重跑没有副作用。
        import time
        time.sleep(12)

    report, raw, cross = None, {}, {}
    for attempt in range(3 if own_session else 1):
        report, raw, cross = run_drc(session, precheck_items)
        if (raw.get("pcb") or {}).get("uuid"):
            break
        if attempt < 2:
            print(f"（工程尚未加载完，等一下重试：{attempt + 1}/2）", file=sys.stderr)
            __import__("time").sleep(6)
    print_report(report, raw, cross)

    after_fp = pcb_fingerprint(ns.project) if ns.project else {}
    if before_fp and after_fp:
        changed = {k for k in before_fp if before_fp[k] != after_fp.get(k)}
        print()
        print(f"工程文件指纹：{len(after_fp)} 个 .epcb2，"
              f"{'未被改动' if not changed else '被改动：' + ', '.join(sorted(changed))}")

    doc = report.to_doc()
    doc["crossCheck"] = cross
    doc["precheckSource"] = precheck_src
    doc["pcb"] = raw.get("pcb")
    doc["durationMs"] = raw.get("durationMs")
    if before_fp and after_fp:
        doc["fileFingerprint"] = {"before": before_fp, "after": after_fp,
                                  "changed": sorted({k for k in before_fp
                                                     if before_fp[k] != after_fp.get(k)})}
    if ns.out:
        p = Path(ns.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n产物：{p}")

    if own_session and not ns.keep_session:
        subprocess.run([lceda_bin(), "session", "close", "--session", session],
                       capture_output=True, text=True)
        print(f"会话已关闭：{session}")

    return exit_code_of(report)


def main() -> int:
    ap = argparse.ArgumentParser(description="DRC 二次复核（官方 DRC 引擎）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="跑一次 DRC 并给结论")
    p.add_argument("--project", help="*.eprj3 路径（会自动起会话）")
    p.add_argument("--session", help="复用已打开的会话 uuid")
    p.add_argument("--precheck", help="dfm_issues.json，用来做类别对照")
    p.add_argument("--out", help="把结果写成 JSON")
    p.add_argument("--keep-session", action="store_true", help="跑完不关会话")
    p.set_defaults(func=cmd_check)

    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/drc.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
