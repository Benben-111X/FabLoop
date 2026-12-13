"""器件侧产物：BOM / 贴装坐标 / 钢网开口

用法：
    python tools/components.py export --project <*.eprj3> --out out/x
    python tools/components.py export --session <uuid> --out out/x --extract cases/x/extract.json

产物（都在 --out 目录下）：
    components.json   器件 + 焊盘的原始归一数据（可复查）
    bom.csv           BOM（Value 来自 otherProperty，不是 getState_Name）
    centroid.csv      SMT 贴装坐标（插件件不进）
    stencil.csv       钢网开口与面积比（IPC-7525）

退出码：
    0  正常
    2  用法/前提不满足（缺参数；或工程已被别的存活会话占用 —— 并发打开读不到图元）
    3  没拿到可信数据（抽取失败，或读到 0 个器件且未 --allow-empty）。
       此时**不写任何产物**：只有表头的 CSV 看着像「这块板没器件」，其实只是没读到。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model import bom as bom_mod          # noqa: E402
from model import centroid as cen_mod     # noqa: E402
from model import stencil as st_mod       # noqa: E402
from tools import drc as drc_cli          # noqa: E402

PAYLOAD = ROOT / "tools" / "extract_comp.js"


def _outline_bbox(extract_path: str | None) -> dict | None:
    if not extract_path:
        return None
    try:
        doc = json.loads(Path(extract_path).read_text(encoding="utf-8"))
        return ((doc.get("mech") or {}).get("outline") or {}).get("bbox_mm")
    except Exception:                                       # noqa: BLE001
        return None


def cmd_export(ns) -> int:
    session = ns.session
    own = False
    if not session:
        if not ns.project:
            print("需要 --project <*.eprj3> 或 --session <uuid>", file=sys.stderr)
            return 2
        # 开之前先查占用：被占着的话，开了也读不到图元，重试是白等（见 holding_sessions）
        holders = drc_cli.holding_sessions(ns.project, drc_cli.list_sessions(drc_cli.lceda_bin()))
        if holders:
            print("没有打开工程。", file=sys.stderr)
            print(drc_cli.format_holders(holders), file=sys.stderr)
            return 2
        session = drc_cli.open_session(drc_cli.lceda_bin(), ns.project)
        own = True
        time.sleep(12)          # open --path 返回 ≠ 已加载（NOTES 第 3 条）

    try:
        raw = drc_cli.invoke(session, timeout_ms=180000, payload=PAYLOAD)
    except SystemExit:
        raise
    except Exception as e:                                  # noqa: BLE001
        raw = {"error": f"invoke 失败：{e}"}

    comps = raw.get("components") or []
    pads = raw.get("pads") or []
    pins = raw.get("pinsByComponent") or {}
    out_dir = Path(ns.out or (ROOT / "out" / "components"))

    # ---- 没拿到可信数据 = 没有结论，一份产物都不写 ----
    # 这里曾经是「照样写出只有表头的 CSV，然后返回 3」。表头文件看着像一份
    # 「这块板没有器件」的结论，实际上只是没读到 —— 两者天差地别。
    failed = list(raw.get("failed") or [])
    if raw.get("error"):
        failed.insert(0, f"打开文档失败：{raw['error']}")
    if failed or (not comps and not ns.allow_empty):
        reason = "抽取失败" if failed else "读到 0 个器件，且未确认这是纯机械板"
        print(f"{reason}，未写出任何产物。", file=sys.stderr)
        for w in failed:
            print(f"  {w}", file=sys.stderr)
        if not failed:
            print("  若这块板确实没有器件，加 --allow-empty 显式确认。", file=sys.stderr)
        if own:
            holders = drc_cli.holding_sessions(
                ns.project, drc_cli.list_sessions(drc_cli.lceda_bin()), exclude=session)
            if holders:
                print("  可能原因：", file=sys.stderr)
                print("  " + drc_cli.format_holders(holders).replace("\n", "\n  "), file=sys.stderr)
            _close(session)
        return 3

    out_dir.mkdir(parents=True, exist_ok=True)

    # 孤立焊盘（不属于任何器件）：钢网表要它们，BOM 不要
    owner = {}
    for desig, plist in pins.items():
        for p in plist:
            if isinstance(p, dict) and p.get("id"):
                owner[str(p["id"])] = desig

    bbox = _outline_bbox(ns.extract)
    bom = bom_mod.build(comps)
    cen = cen_mod.build(comps, pins, bbox)
    st = st_mod.build(pads, owner, thickness_mm=ns.thickness)

    (out_dir / "bom.csv").write_text(bom_mod.to_csv(bom), encoding="utf-8")
    (out_dir / "centroid.csv").write_text(cen_mod.to_csv(cen), encoding="utf-8")
    (out_dir / "stencil.csv").write_text(st_mod.to_csv(st), encoding="utf-8")
    (out_dir / "components.json").write_text(json.dumps({
        "project": raw.get("project"),
        "pcb": raw.get("pcb"),
        "counts": {"components": len(comps), "pads": len(pads)},
        "bom": bom.to_doc(),
        "centroid": cen.to_doc(),
        "stencil": st.to_doc(),
        "rawWarnings": raw.get("warnings") or [],
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"器件 {len(comps)} 个，焊盘 {len(pads)} 个")
    print()
    print(f"## BOM：{len(bom.lines)} 行 / {bom.total_qty} 个件"
          f"（基础库 {bom.basic_count}，扩展库 {bom.extended_count}）")
    if bom.lines:
        print()
        print("| 数量 | 值 | 封装 | 位号 | 料号 | 库 |")
        print("|---|---|---|---|---|---|")
        for l in bom.lines:
            lib = "扩展" if l.is_extended else ("基础" if l.part_class else "—")
            print(f"| {l.qty} | {l.comment} | {l.footprint} | {' '.join(l.designators)} | "
                  f"{l.supplier_part or l.manufacturer_part or '—'} | {lib} |")
    if bom.excluded:
        print()
        print(f"不进 BOM 的 {len(bom.excluded)} 个："
              + "、".join(e["designator"] for e in bom.excluded))

    print()
    print(f"## 贴装坐标：{len(cen.smt)} 个贴片件（{len(cen.tht)} 个插件件未列入）")
    if cen.smt:
        print()
        print("| 位号 | X (mm) | Y (mm) | 面 | 旋转 |")
        print("|---|---|---|---|---|")
        for p in sorted(cen.smt, key=lambda p: p.designator)[:15]:
            print(f"| {p.designator} | {p.x_mm:.4f} | {p.y_mm:.4f} | {p.face} | {p.rotation:.1f} |")
        if len(cen.smt) > 15:
            print(f"| … | 其余 {len(cen.smt) - 15} 个见 centroid.csv | | | |")

    print()
    v = st.by_verdict()
    print(f"## 钢网（假设厚度 {st.thickness_mm} mm）：{len(st.rows)} 个开口")
    for k, label in (("ok", "合格"), ("area_ratio_low", "面积比不足"),
                     ("aspect_ratio_low", "宽厚比不足"),
                     ("shape_unsupported", "形状不支持精确计算")):
        if v.get(k):
            print(f"  - {label}：{len(v[k])}")
    sug = st.suggest_thickness()
    if sug:
        print(f"  → 把钢网减薄到 {sug} mm 可让面积比不足的那批开口达标")

    warns = []
    for w in bom.warnings + cen.warnings + st.warnings:
        warns.append(w)
    if warns:
        print()
        print("## 要注意")
        for w in warns:
            print(f"- {w}")

    print()
    print(f"产物目录：{out_dir}")
    if own and not ns.keep_session:
        _close(session)
        print(f"会话已关闭：{session}")
    return 0


def _close(session: str) -> None:
    """关掉自己开的会话。关不掉也不该把已经拿到的结果变成失败，所以只提示。"""
    import subprocess
    r = subprocess.run([drc_cli.lceda_bin(), "session", "close", "--session", session],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(f"[!] 会话 {session} 关闭命令返回 {r.returncode}，请手动关闭", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description="BOM / 贴装坐标 / 钢网开口")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("export", help="导出四份产物")
    p.add_argument("--project")
    p.add_argument("--session")
    p.add_argument("--out")
    p.add_argument("--extract", help="extract.json（用来核对坐标是否落在板框内）")
    p.add_argument("--thickness", type=float, default=st_mod.DEFAULT_THICKNESS_MM,
                   help=f"钢网厚度 mm（默认 {st_mod.DEFAULT_THICKNESS_MM}，属假设值）")
    p.add_argument("--keep-session", action="store_true")
    p.add_argument("--allow-empty", action="store_true",
                   help="确认这块板确实没有器件（纯机械板），允许导出空表")
    p.set_defaults(func=cmd_export)
    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/components.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
