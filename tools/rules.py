"""板厂规则集 / CLI

用法：
    python tools/rules.py show --project <*.eprj3>
    python tools/rules.py show --session <uuid> --out out/demo/rules.json

为什么单独一个命令：这条数据回答的是「该修到多少」，
它比任何一次检查结果都稳定（规则集不随板子变），
所以应该能被缓存、被 diff、被写进报告附录，而不是每次算一遍。

退出码：0 读到；3 没读到（此时下游只能退回基准档，必须显式知道这一点）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model import rules as rules_mod    # noqa: E402
from tools import drc as drc_cli        # noqa: E402

PAYLOAD = ROOT / "tools" / "extract_rules.js"


def cmd_show(ns) -> int:
    session = ns.session
    own = False
    if not session:
        if not ns.project:
            print("需要 --project <*.eprj3> 或 --session <uuid>", file=sys.stderr)
            return 2
        session = drc_cli.open_session(drc_cli.lceda_bin(), ns.project)
        own = True
        import time
        time.sleep(12)          # open --path 返回 ≠ 已加载（NOTES 第 3 条）

    try:
        raw = drc_cli.invoke(session, timeout_ms=120000, payload=PAYLOAD)
    except SystemExit:
        raise
    except Exception as e:                                  # noqa: BLE001
        raw = {"rawError": f"invoke 失败：{e}"}
        print(f"读规则集失败：{e}", file=sys.stderr)

    rules = rules_mod.build(raw)

    print(f"规则集：{rules.source or '（未取到）'}")
    print(f"板厂要求：{rules.summary_zh()}")
    print()
    if rules.track_to_track_mm:
        print(f"走线间距（Track–Track）：{rules.track_to_track_mm} mm")
    if rules.paste_expansion_mm is not None:
        print(f"钢网扩展（焊盘，每边）：{rules.paste_expansion_mm} mm")
    elif rules.source:
        print("钢网扩展（焊盘，每边）：未配 / 0（开口与焊盘等大）")
    if rules.mask_expansion_mm is not None:
        print(f"阻焊扩展（焊盘，每边）：{rules.mask_expansion_mm} mm")

    if raw.get("allRuleConfigNames"):
        print()
        print("工程里可选的规则集：" + "、".join(raw["allRuleConfigNames"]))

    if rules.unconfigured:
        print()
        print(f"## 本规则集**未配置**的规则（{len(rules.unconfigured)} 条）")
        for u in rules.unconfigured:
            print(f"  - {u}")
        print("这些项「没报错」不等于「检查过」—— 官方 DRC 覆盖不到，报告里不要写成已检。")

    if rules.warnings:
        print()
        for w in rules.warnings:
            print(f"! {w}")

    doc = rules.as_doc()
    doc["emptyRulesFromPlatform"] = raw.get("emptyRules")
    doc["allRuleConfigNames"] = raw.get("allRuleConfigNames")
    if ns.out:
        p = Path(ns.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n产物：{p}")

    if own and not ns.keep_session:
        import subprocess
        subprocess.run([drc_cli.lceda_bin(), "session", "close", "--session", session],
                       capture_output=True, text=True)
        print(f"会话已关闭：{session}")

    return 0 if rules.track_min_width_mm or rules.via_min_inner_mm else 3


def main() -> int:
    ap = argparse.ArgumentParser(description="读取板厂规则集（DRC 判定依据）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show", help="打印当前规则集")
    p.add_argument("--project")
    p.add_argument("--session")
    p.add_argument("--out")
    p.add_argument("--keep-session", action="store_true")
    p.set_defaults(func=cmd_show)
    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/rules.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
