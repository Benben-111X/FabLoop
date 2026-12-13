"""E6 打板实测对照 CLI。

三个子命令，各回答一个问题：

  plan   量什么、用什么量、差多少算一致、这件量具够不够格
  check  设计 / 预测 / 实测 三方对照，逐项判定
  pair   两块板的抽取结果逐字段比对，证明「单一变量」不是嘴上说的

退出码：0 全部通过 / 1 有实测与预测不一致 / 2 用法或输入错误 / 3 结论不完整
（3 的意思是「还有项没测或判不了」，不是「板子不合格」。混在一起会误导。）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model import bench  # noqa: E402

EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_INCOMPLETE = 0, 1, 2, 3


def _case(case_dir: str | Path) -> tuple[Path, dict, dict]:
    d = Path(case_dir)
    ex, dg = d / "extract.json", d / "design.json"
    for f in (ex, dg):
        if not f.exists():
            raise FileNotFoundError(f"找不到 {f}")
    return d, bench.load_json(ex), bench.load_json(dg)


def cmd_plan(args) -> int:
    d, extract_doc, design_doc = _case(args.case)
    items = bench.build_items(extract_doc, design_doc)
    L = [f"# 测量计划：{d.name}", ""]
    L.append(f"设计真值来源：`{design_doc.get('built_by', '?')}`"
             f"　预测值来源：`{d / 'extract.json'}`")
    L.append("")
    L.append("| 项 | 设计 | 预测 | 阈值 | 建议量具 | 不确定度 | TUR | 能否判定 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for it in items:
        tur = it.tur
        if tur >= bench.TUR_OK:
            can = "可以"
        elif tur >= bench.TUR_MARGINAL:
            can = "边际"
        else:
            can = "**判不了**"
        L.append(f"| {it.label} | {bench._fmt(it.design_mm)} | {bench._fmt(it.predicted_mm)} | "
                 f"{it.tolerance_mm:.3f} | {it.instrument.name} | "
                 f"±{it.instrument.accuracy_mm} | {tur:.2f} | {can} |")
    L.append("")

    worst = [it for it in items if it.tur < bench.TUR_MARGINAL]
    if worst:
        L.append("## 这件量具判不了的项目")
        L.append("")
        for it in worst:
            L.append(f"- **{it.label}**：阈值 {it.tolerance_mm:.3f} mm，"
                     f"{it.instrument.name} 不确定度 ±{it.instrument.accuracy_mm} mm，"
                     f"TUR={it.tur:.2f}。{it.instrument.note}")
        L.append("")
        L.append("> 这些项**不要**在报告里写成「合格」。写成合格等于用一个量不出来的数"
                 "给别人背书 —— 本项目在阻焊厚度上栽过同构的跟头（NOTES_units.md 第 2 条）。")
        L.append("")

    tools = {}
    for it in items:
        tools.setdefault(it.instrument.key, it.instrument)
    L.append("## 要买的量具")
    L.append("")
    L.append("| 量具 | 单价（量级） | 用途 |")
    L.append("|---|---|---|")
    total = 0.0
    for k, ins in sorted(tools.items()):
        L.append(f"| {ins.name} | ¥{ins.price_cny if ins.price_cny else '—'} | {ins.note} |")
        total += ins.price_cny or 0
    L.append(f"\n合计约 **¥{total:.0f}**（不含切片，切片本次不做）。")
    L.append("")

    text = "\n".join(L)
    out = Path(args.out_dir) / d.name / "bench_plan.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    if not args.quiet:
        print(text)
        print(f"已写入 {out}")
    return EXIT_OK


def cmd_check(args) -> int:
    d, extract_doc, design_doc = _case(args.case)
    mpath = Path(args.measure) if args.measure else d / "measurements.json"
    if not mpath.exists():
        print(f"错误：找不到测量数据 {mpath}", file=sys.stderr)
        return EXIT_USAGE
    measurements = bench.load_json(mpath)
    items = bench.build_items(extract_doc, design_doc)
    results = bench.compare(items, measurements)
    s = bench.summarize(results)

    text = bench.to_markdown(results, title=f"打板实测对照：{d.name}")

    # 官方（板厂）判定对照 —— 与实测是两件事：一个查「我们的判据方向对不对」，
    # 一个查「我们抽出来的数对不对」。缺哪个就明说缺哪个。
    opath = d / "dfm_official.json"
    official = bench.compare_official(extract_doc,
                                      bench.load_json(opath) if opath.exists() else None)
    text += "\n### 官方判定对照\n\n"
    text += f"- 我们的预检：{'拦' if official.ours_flagged else '没拦'}"
    text += f"（{len(bench._precheck(extract_doc))} 条）\n"
    # 没做过就必须写「未做」。写成「没拦」会被读成「查过了、没问题」，
    # 这两个意思差着一次实测。
    text += ("- 板厂下单页：**未做**（还没上传）\n" if not official.checked
             else f"- 板厂下单页：{'拦' if official.theirs_flagged else '没拦'}\n")
    text += f"- 结论：{bench.OFFICIAL_LABEL.get(official.verdict, official.verdict)}"
    text += f"　{official.reason}\n"

    out = Path(args.out_dir) / d.name / "bench_report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    if not args.quiet:
        print(text)
        print(f"已写入 {out}")

    if s.counts.get("fail"):
        return EXIT_FAIL
    if not s.conclusive:
        return EXIT_INCOMPLETE
    return EXIT_OK


def cmd_pair(args) -> int:
    da, ea, _ = _case(args.a)
    db, eb, _ = _case(args.b)
    diffs = bench.pair_diff(ea, eb)
    identity = [d for d in diffs if d["identity"]]
    real = [d for d in diffs if not d["identity"]]

    # 逐字段差异往往一堆都在说同一件事（比如 precheck 从「有」变「没有」，
    # 一次就贡献 8 个字段）。按位置归并后，读者才能看出「实质只有几处」。
    def group_key(path: str) -> str:
        if "[" in path:
            head, rest = path.split("[", 1)
            idx = rest.split("]", 1)[0]
            return f"{head}[{idx}]"
        # 同一对象的多个字段：取到倒数第二段之前
        parts = path.split(".")
        return ".".join(parts[:-1]) if len(parts) > 2 else path

    groups: dict[str, list[dict]] = {}
    for d in diffs:
        groups.setdefault(group_key(d["path"]), []).append(d)

    L = [f"# 单一变量证明：{da.name} vs {db.name}", ""]
    L.append(f"把两份 `extract.json` 拍平后逐字段比对，共 **{len(bench.flatten(ea))}** 个字段，"
             f"其中 **{len(diffs)}** 个不同。")
    L.append("")
    L.append("下面按位置归并，看的是「有几处在变」，不是「有几个字段在变」。")
    L.append("")
    L.append(f"| 位置 | {da.name} | {db.name} | 字段数 | 归因 |")
    L.append("|---|---|---|---|---|")
    for g, ds in sorted(groups.items()):
        ident = all(d["identity"] for d in ds)
        first = ds[0]
        def show(v):
            s = str(v)
            return s if len(s) <= 44 else s[:41] + "…"
        tag = "身份（板名 / uuid）" if ident else ("同一条设计差异" if len(ds) > 1 else "同一条设计差异")
        L.append(f"| `{g}` | {show(first['a'])} | {show(first['b'])} | {len(ds)} | {tag} |")
    L.append("")
    L.append(f"合计：身份信息 {len(identity)} 个字段，实质差异 {len(real)} 个字段，"
             f"分布在 {len([g for g, ds in groups.items() if not all(d['identity'] for d in ds)])} 处。")
    L.append("")
    if real:
        L.append("## 这些差异是否都来自那一处改动")
        L.append("")
        for d in real:
            L.append(f"- `{d['path']}`：{d['a']} → {d['b']}")
        L.append("")
        L.append("> 判据：每一处都必须能用「N12 过孔盘径 20 mil → 22 mil」解释。"
                 "解释不了的那条，说明两块板之间还有别的变量，这张对照表就不能用来下结论。")
        L.append("")
    text = "\n".join(L)
    out = ROOT / "out" / "ab_pair_diff.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    if not args.quiet:
        print(text)
        print(f"已写入 {out}")
    return EXIT_OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="bench", description="E6 打板实测对照：设计 / 预测 / 实测三方判定")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("plan", help="列出该量什么、用什么量、量具够不够格")
    p1.add_argument("--case", required=True)
    p1.add_argument("--out-dir", default="out/bench", help="产物目录，默认 out/bench")
    p1.add_argument("--quiet", action="store_true")
    p1.set_defaults(func=cmd_plan)

    p2 = sub.add_parser("check", help="三方对照判定（没有实测数据时输出「未测」）")
    p2.add_argument("--case", required=True)
    p2.add_argument("--measure", help="测量数据路径，默认 <case>/measurements.json")
    p2.add_argument("--out-dir", default="out/bench", help="产物目录，默认 out/bench")
    p2.add_argument("--quiet", action="store_true")
    p2.set_defaults(func=cmd_check)

    p3 = sub.add_parser("pair", help="两块板逐字段比对，证明单一变量")
    p3.add_argument("--a", required=True)
    p3.add_argument("--b", required=True)
    p3.add_argument("--quiet", action="store_true")
    p3.set_defaults(func=cmd_pair)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/bench.py
        from console import ensure_utf8
    ensure_utf8()
    sys.exit(main())
