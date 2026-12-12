"""把画镜像了的板框翻回正确位置（关于 X 轴取反板框的 Y）。

用法：
    python tools/fix_outline.py --project <*.eprj3>            # 只出计划，不动板
    python tools/fix_outline.py --project <*.eprj3> --apply    # 删旧板框、按计划重建、保存
    python tools/fix_outline.py --session <uuid> [--apply]

来由：造板脚本曾按 NOTES 第 11 条（已作废）给板框的 Y 取反，板框因此被画在
孔和焊盘的镜像一侧。本工具是那个错误的逆操作 —— 它**只**适用于这种板：
板框整体关于 X 轴画反了，其余图元都对。它不是通用的「挪板框」工具。

脚本本体是 tools/r_fix_outline.js（模板，含 __APPLY__ / __SAVE__ 占位），
这里渲染后交给平台执行；几何规则和各写法的镜像方式写在那边。

退出码：0 完成；2 用法或前提不满足；3 平台报错或计划不完整（此时一条都没改）。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import drc as drc_cli      # noqa: E402

TEMPLATE = ROOT / "tools" / "r_fix_outline.js"


def render(apply: bool, save: bool) -> Path:
    """把模板里的占位符换成字面量，写到一个临时 js 文件，返回路径。"""
    text = TEMPLATE.read_text(encoding="utf-8")
    if text.count("__APPLY__") != 1 or text.count("__SAVE__") != 1:
        raise SystemExit("r_fix_outline.js 里的占位符数目不对，模板被改坏了")
    text = text.replace("__APPLY__", "true" if apply else "false")
    text = text.replace("__SAVE__", "true" if save else "false")
    tmp = Path(tempfile.gettempdir()) / f"fabloop_fix_outline_{int(time.time() * 1000)}.js"
    tmp.write_text(text, encoding="utf-8")
    return tmp


def run(session: str, apply: bool, save: bool | None = None, quiet: bool = False) -> dict:
    if save is None:
        save = apply
    payload = render(apply, save)
    res = drc_cli.invoke(session, timeout_ms=240000, payload=payload)
    try:
        payload.unlink()
    except OSError:
        pass
    if not quiet:
        print(f"工程：{(res.get('project') or {}).get('name')}　板框层折线 {res.get('outlineCount')} 条")
        for p in res.get("plan") or []:
            if p.get("error"):
                print(f"  ✗ {p['id']}：{p['error']}")
                continue
            print(f"  {p['id']}")
            print(f"    现状：{p['from']}")
            print(f"    计划：{p['to']}")
            for n in p.get("notes") or []:
                print(f"    ! {n}")
        for s in res.get("steps") or []:
            print(f"  [{s['k']}] {s['v']}")
        if res.get("readback"):
            print(f"  回读：{res['readback']}")
        if res.get("error"):
            print(f"  错误：{res['error']}", file=sys.stderr)
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="镜像板框还原（默认只出计划）")
    ap.add_argument("--project")
    ap.add_argument("--session")
    ap.add_argument("--apply", action="store_true", help="真正删除并重建板框，然后保存")
    ns = ap.parse_args()

    own = False
    session = ns.session
    if not session:
        if not ns.project:
            print("需要 --project <*.eprj3> 或 --session <uuid>", file=sys.stderr)
            return 2
        holders = drc_cli.holding_sessions(ns.project, drc_cli.list_sessions(drc_cli.lceda_bin()))
        if holders:
            print("工程已被别的会话占用：", file=sys.stderr)
            print(drc_cli.format_holders(holders), file=sys.stderr)
            return 2
        session = drc_cli.open_session(drc_cli.lceda_bin(), ns.project)
        own = True
        time.sleep(12)          # open --path 返回 ≠ 已加载（NOTES 第 3 条）

    try:
        res = run(session, ns.apply)
    finally:
        if own:
            subprocess_close(session)
    return 0 if res.get("ok") and not res.get("error") else 3


def subprocess_close(session: str) -> None:
    import subprocess
    subprocess.run([drc_cli.lceda_bin(), "session", "close", "--session", session],
                   capture_output=True, text=True)


if __name__ == "__main__":
    raise SystemExit(main())
