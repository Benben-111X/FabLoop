"""
FabLoop 命令行 / CLI
===================

设计原则：**不打断工作流，不做 GUI。**

硬件老手要的不是漂亮界面，是能塞进现有流程的东西：

    fabiloop check ./boards/rev3              # 人看
    fabiloop check ./boards/rev3 --format json > r.json
    fabiloop check ./boards/rev3 --format sarif --out gl.sarif   # 传 GitLab/GitHub
    fabiloop check ./boards/rev3 --gate serious --quiet           # CI 门禁

退出码（四个，语义不许混）：
    0  通过（含「全部已豁免」）
    1  未通过门槛
    2  用法错误 / 输入损坏（含豁免文件不可读）
    3  官方 DFM 未执行 —— 拒绝出结论，且不产出报告（≠ 出错，≠ 没问题）

为何不把「新违规」单独给一个退出码：CI 只需要知道红不红，
细分原因写进 JSON 和 SARIF，不占用退出码语义。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model import pipeline as pl          # noqa: E402
from model import verdict as vd           # noqa: E402
from model import waiver as wv            # noqa: E402
from tools import emit                    # noqa: E402

VERSION = "0.6.0"

EXIT_OK, EXIT_GATE, EXIT_USAGE = 0, 1, 2
# 3 = 有数据但数据说明「官方没判定过」。与 2（用法/缺文件）分开，
# 这样 CI 里能分别处理：2 去补文件，3 去换环境或接受「不给结论」。
EXIT_DFM_UNAVAILABLE = 3


# --------------------------------------------------------------------------
# 基线对比（棘轮式接入：存量问题冻结，只卡新增）
# --------------------------------------------------------------------------

BASELINE_SCHEMA = "fabiloop.baseline/1"


def make_baseline(a, payload: dict) -> dict:
    return {
        "schema": BASELINE_SCHEMA,
        "case": a.case,
        "generatedAt": payload["generatedAt"],
        "board": a.board,
        # 收录全部违例，含被档位覆盖的 —— 档位只是「怎么处置」，
        # 违例本身仍然存在于扫描结果里，必须作为基线的一部分。
        "items": [
            {"fingerprint": it["fingerprint"], "id": it["id"], "rule": it["rule"],
             "ruleLabel": it["ruleLabel"], "severity": it["severity"]}
            for it in payload["items"]
        ],
    }


def diff_against(payload: dict, baseline: dict) -> dict:
    """
    按指纹对比，不按序号 —— 序号会在任何插入删除后整体移位。

    比较的是「扫描结果里有没有这条」，**不比较它被怎么处置**。
    原因：档位选择在两次运行之间可能变化，若按处置比较，
    同一处违例会一会儿算「新增」一会儿算「已修」，基线彻底失去意义。
    棘轮门禁要回答的是「板子有没有变差」，不是「这次的方案有没有变」。
    """
    base = {x["fingerprint"]: x for x in baseline.get("items", []) if x.get("fingerprint")}
    cur = {it["fingerprint"]: it for it in payload["items"] if it["fingerprint"]}

    new = [it for fp, it in cur.items() if fp not in base]
    fixed = [x for fp, x in base.items() if fp not in cur]
    persisting = [it for fp, it in cur.items() if fp in base]

    return {
        "baselineSchema": baseline.get("schema"),
        "baselineGeneratedAt": baseline.get("generatedAt"),
        "counts": {"new": len(new), "fixed": len(fixed), "persisting": len(persisting)},
        "new": [{"id": i["id"], "rule": i["rule"], "ruleLabel": i["ruleLabel"],
                 "severity": i["severity"], "bucket": i["bucket"],
                 "fingerprint": i["fingerprint"]} for i in new],
        "fixed": [{"id": i["id"], "rule": i["rule"], "ruleLabel": i["ruleLabel"],
                   "severity": i["severity"], "fingerprint": i["fingerprint"]}
                  for i in fixed],
        # 新增且未被人工豁免的严重项，才是 --fail-on-new 要拦的。
        # 注意这里不看 bucket 是否为 resolved：被「建议方案升档覆盖」
        # 不等于这块板没问题，棘轮要拦的正是「新引入的严重项」本身。
        "newBlocking": [i["id"] for i in new if i["bucket"] != "waived"
                        and i["severity"] == "serious"],
    }


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------

def resolve_case(text: str) -> Path:
    """允许只写案例名（在 cases/ 下找），也允许给绝对/相对路径。"""
    p = Path(text)
    if p.exists():
        return p
    alt = ROOT / "cases" / text
    if alt.exists():
        return alt
    matches = sorted(ROOT.glob(f"cases/*{text}*")) if text else []
    if len(matches) == 1:
        return matches[0]
    return p


def cmd_check(args: argparse.Namespace) -> int:
    case_dir = resolve_case(args.case)
    if not case_dir.exists():
        print(f"错误：找不到 case 目录 {case_dir}\n"
              f"      可用的案例：{'、'.join(x.name for x in (ROOT / 'cases').glob('*'))}",
              file=sys.stderr)
        return EXIT_USAGE

    waiver_path = None if args.no_waiver else args.waiver

    try:
        a = pl.analyze(case_dir, lam=args.lam, waiver_path=waiver_path,
                       use_waivers=not args.no_waiver,
                       labor_rate_cny_h=args.labor_rate, quantity=args.quantity)
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_USAGE
    except pl.DfmUnavailable as exc:
        # 与「缺文件」分开：这不是没配置好，是这台机器上根本没有官方判定能力。
        # 退出码也给不同值，脚本调用方能区分「去导数据」和「换个环境」。
        print(f"拒绝出结论：{exc}", file=sys.stderr)
        print("  报告里仍可看：E1~E4 的结构与载流结论不受影响"
              "（tools/report.py）；受影响的是「放行」这一句。", file=sys.stderr)
        return EXIT_DFM_UNAVAILABLE

    g = pl.gate(a, args.gate, strict_waivers=args.strict_waivers)

    board_uri = args.board_uri
    if not board_uri:
        for cand in case_dir.glob("*.eprj3"):
            board_uri = cand.name
            break
        else:
            board_uri = f"{a.case}.eprj3"

    payload = emit.to_dict(a, gate_result=g, board_uri=board_uri)
    payload["gate"]["level"] = args.gate
    payload["tool"]["version"] = VERSION

    # ---- 基线 ----
    if args.write_baseline:
        bp = Path(args.write_baseline)
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(json.dumps(make_baseline(a, payload), ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
        if not args.quiet:
            print(f"[基线] 已写入 {bp}（{len(make_baseline(a, payload)['items'])} 条）")

    if args.baseline:
        bp = Path(args.baseline)
        if not bp.exists():
            print(f"错误：找不到基线文件 {bp}", file=sys.stderr)
            return EXIT_USAGE
        try:
            base = json.loads(bp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"错误：基线文件无法解析：{exc}", file=sys.stderr)
            return EXIT_USAGE
        if base.get("schema") != BASELINE_SCHEMA:
            print(f"提醒：基线 schema 为 {base.get('schema')}，期望 {BASELINE_SCHEMA}",
                  file=sys.stderr)
        payload["diff"] = diff_against(payload, base)

    # ---- 渲染 ----
    if args.format == "json":
        text = emit.emit_json(payload)
    elif args.format == "sarif":
        text = emit.emit_sarif(payload, uri=board_uri)
    else:
        text = emit.emit_text(payload, brief=args.brief)

    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(text + "\n", encoding="utf-8")
        if not args.quiet:
            print(f"[输出] {op}")
    elif not args.quiet or args.format != "text":
        print(text)

    # ---- 一页结论单 ----
    # 用上面这同一个 Analysis 渲染，不重新分析。这样「--sheet 说豁免放行、
    # 正文说必须改」在结构上不可能发生。日志走 stderr，避免污染 --format json。
    if args.sheet:
        from tools import onepager as op   # 延迟导入：只有需要时才载入渲染层
        sp = Path(args.sheet)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(op.render(a), encoding="utf-8")
        if not args.quiet:
            print(f"[一页单] {sp}", file=sys.stderr)

    # ---- 退出码 ----
    code = g.exit_code

    if args.fail_on_new:
        diff = payload.get("diff")
        if diff is None:
            print("错误：--fail-on-new 需要同时给 --baseline", file=sys.stderr)
            return EXIT_USAGE
        if diff["newBlocking"]:
            if not args.quiet:
                print(f"[FAIL] 新增 {len(diff['newBlocking'])} 处未豁免严重项："
                      f"{'、'.join(diff['newBlocking'])}", file=sys.stderr)
            code = EXIT_GATE

    return code


# --------------------------------------------------------------------------
# scan：一条命令跑完「判定 + 电性能报告 + 一页纸 + 二维干涉」
# --------------------------------------------------------------------------

SCAN_SCHEMA = "fabiloop.scan/1"


def cmd_scan(args: argparse.Namespace) -> int:
    """一次分析，四个产物。

    为什么不是把 check / report / onepager 串成三个子进程：
    `check` 与 `onepager` 必须用**同一个** Analysis，否则「一页纸放行、CLI 说必须改」
    这类矛盾会从结构上冒出来。report.py 只算电性能（载流/热/间距），它读的是
    extract.json，与 DFM 判定是两条互不覆盖的通道，可以独立重算。
    """
    case_dir = resolve_case(args.case)
    if not case_dir.exists():
        print(f"错误：找不到 case 目录 {case_dir}", file=sys.stderr)
        return EXIT_USAGE

    out_dir = Path(args.out) if args.out else ROOT / "out" / case_dir.name
    out_dir.mkdir(parents=True, exist_ok=True)
    waiver_path = None if args.no_waiver else args.waiver

    written: list[tuple[str, Path]] = []
    notes: list[str] = []

    # ---- 电性能与结构（E1~E4）：不依赖官方 DFM 判定能力 ----
    try:
        ext = json.loads((case_dir / "extract.json").read_text(encoding="utf-8"))
        ipath = case_dir / "intent.json"
        intent = json.loads(ipath.read_text(encoding="utf-8")) if ipath.exists() else {}
        from tools import report as rp          # 延迟导入：不用 scan 时不付这份开销
        computed = rp.compute(ext, intent)
        md = rp.to_markdown(computed)
        (out_dir / "report.md").write_text(md, encoding="utf-8")
        (out_dir / "report.html").write_text(rp.to_html(computed, md), encoding="utf-8")
        written += [("电性能与结构报告", out_dir / "report.md"),
                    ("电性能与结构报告", out_dir / "report.html")]
    except (OSError, json.JSONDecodeError) as exc:
        notes.append(f"没生成电性能报告：{exc}")

    # ---- 二维器件干涉：不依赖官方 DFM，所以放在判定之前 ----
    # 标准构建（官方引擎不可用）上，用户仍应拿到「电性能 + 干涉」，只是拿不到放行结论。
    # 几何同源：只有载荷就是本案例的 components.json 时，才用本案例的孔位与板框；
    # 手动 --payload 指向别的板时坐标原点不同，套本案例板框会把所有器件判成出界。
    asm_doc = None
    payload_path = Path(args.payload) if args.payload else (case_dir / "components.json")
    same_board = args.payload is None
    if payload_path.exists():
        from model import assembly as asm
        try:
            raw = json.loads(payload_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            notes.append(f"二维干涉跳过：读不了 {payload_path}（{exc}）")
        else:
            holes: list[dict] = []
            outline = None
            geom_note = ""
            if same_board:
                try:
                    ext = json.loads((case_dir / "extract.json").read_text(encoding="utf-8"))
                    mech = ext.get("mech") or {}
                    holes = [h for h in (mech.get("holes") or []) if isinstance(h, dict)]
                    outline, geom_note = asm.outline_from_mech(mech)
                except (OSError, json.JSONDecodeError):
                    notes.append("二维干涉：案例缺 extract.json，压孔与出界检查未做")
            else:
                notes.append("外部 --payload：只查器件互压，未套本案例板框（几何不同源）")
            asm_doc = asm.analyze(raw, holes=holes, outline=outline)
            if geom_note:
                # 起算点是假设，不是事实：必须随产物一起交出去
                asm_doc["warnings"].append(geom_note)
                notes.append(f"二维干涉：{geom_note}")
            (out_dir / "assembly.json").write_text(
                json.dumps(asm_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            written.append(("二维器件干涉", out_dir / "assembly.json"))
    else:
        notes.append("没有 components.json，二维器件干涉未做（不是「没有干涉」）")

    # ---- 判定（DFM + 决策 + 成本）：缺能力时拒答，不给「部分结论」 ----
    try:
        a = pl.analyze(case_dir, lam=args.lam, waiver_path=waiver_path,
                       use_waivers=not args.no_waiver,
                       labor_rate_cny_h=args.labor_rate, quantity=args.quantity)
    except pl.DfmUnavailable as exc:
        summary = [
            "# FabLoop 扫描摘要",
            "",
            f"- 案例：`{case_dir.name}`",
            "- 结论：**拒绝给出**（官方 DFM 未执行，不冒充通过）",
            f"- 原因：{exc}",
            "",
            "## 已产出",
            "",
            "- `report.md` / `report.html`：电性能与结构结论不受影响（第 1~9 节）",
        ]
        if asm_doc is not None:
            summary.append(f"- `assembly.json`：二维器件干涉 "
                           f"{len(asm_doc['boxes'])} 个器件、"
                           f"{len(asm_doc['conflicts'])} 处疑似（**不含三维高度干涉**）")
        if notes:
            summary += ["", "## 未做或跳过", ""] + [f"- {n}" for n in notes]
        summary += ["", "## 口径", "",
                    "没有官方判定时，「放不放行」这句话不给。这就是退出码 3 的含义。"]
        (out_dir / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
        print(f"拒绝出结论：{exc}", file=sys.stderr)
        for label, p in written:
            print(f"[{label}] {p}", file=sys.stderr)
        print(f"[摘要] {out_dir / 'summary.md'}", file=sys.stderr)
        return EXIT_DFM_UNAVAILABLE
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_USAGE

    g = pl.gate(a, args.gate, strict_waivers=args.strict_waivers)

    board_uri = f"{a.case}.eprj3"
    payload = emit.to_dict(a, gate_result=g, board_uri=board_uri)
    payload["gate"]["level"] = args.gate
    payload["tool"]["version"] = VERSION
    (out_dir / "verdict.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    written.append(("判定（与 check --format json 同源）", out_dir / "verdict.json"))

    # ---- 一页纸：用同一个 Analysis 渲染，不重算 ----
    from tools import onepager as op
    (out_dir / "onepager.html").write_text(op.render(a), encoding="utf-8")
    written.append(("一页结论单", out_dir / "onepager.html"))

    v = a.verdict
    size = list(a.board.get("size_mm") or [0, 0]) + [0, 0]
    summary = [
        "# FabLoop 扫描摘要",
        "",
        f"- 案例：`{case_dir.name}`　·　{a.board.get('layers', '?')} 层　·　"
        f"{size[0]:.0f}×{size[1]:.0f} mm",
        f"- 结论：**{v.state}** {v.score}/100（{v.grade}）",
        f"- 计数：必须改 {v.count('must_fix')}　建议改 {v.count('should_fix')}　"
        f"可不改 {v.count('can_ignore')}　已覆盖 {v.count('resolved')}　"
        f"已豁免 {v.count('waived')}",
        f"- 门槛：`{args.gate}` → {'通过' if g.exit_code == 0 else '未过'}（退出码 {g.exit_code}）",
        "",
        "## 产物",
        "",
    ]
    summary += [f"- `{p.name}`：{label}" for label, p in written]
    if asm_doc is not None:
        summary += ["",
                    f"- 二维干涉：{len(asm_doc['boxes'])} 个器件、"
                    f"{len(asm_doc['conflicts'])} 处疑似（**不含三维高度干涉**）"]
    if notes:
        summary += ["", "## 未做或跳过", ""] + [f"- {n}" for n in notes]
    summary += ["", "## 口径", "",
                "判定与成本只用 `model/` 的同一次计算；电性能报告是另一条通道，"
                "两者互不覆盖。没有官方 DFM 时不产出结论。",
                "产物里的金额都带 `[价目]`/`[假设]` 标签，只用于方案排序，不构成报价。"]
    (out_dir / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    written.append(("扫描摘要", out_dir / "summary.md"))

    if args.json:
        print(json.dumps({
            "schema": SCAN_SCHEMA,
            "case": a.case,
            "state": v.state,
            "score": v.score,
            "exitCode": g.exit_code,
            "gate": args.gate,
            "artifacts": {p.name: label for label, p in written},
            "assembly": None if asm_doc is None else {
                "available": asm_doc["available"],
                "boxes": len(asm_doc["boxes"]),
                "conflicts": len(asm_doc["conflicts"]),
            },
            "skipped": notes,
        }, ensure_ascii=False, indent=2))
    else:
        print(f"{v.state}　{v.score}/100（{v.grade}）　案例 {a.case}")
        print(f"  必须改 {v.count('must_fix')}　建议改 {v.count('should_fix')}　"
              f"可不改 {v.count('can_ignore')}　已覆盖 {v.count('resolved')}　"
              f"已豁免 {v.count('waived')}")
        for label, p in written:
            print(f"  [{label}] {p}")
        if asm_doc is not None:
            print(f"  [二维干涉] {len(asm_doc['boxes'])} 个器件 · "
                  f"{len(asm_doc['conflicts'])} 处疑似（不含三维）")
        for n in notes:
            print(f"  [提醒] {n}")
    return g.exit_code


# --------------------------------------------------------------------------
# waiver 子命令
# --------------------------------------------------------------------------

def _load_for_waiver(case_dir: Path, waiver_path: Path | None):
    name, board, violations, tiers = pl.load_case(case_dir)
    book = wv.WaiverBook.load(waiver_path or (case_dir / wv.DEFAULT_FILENAME))
    return name, board, violations, book


class UsageError(Exception):
    """输入不合法。统一映射到退出码 2，与「不通过门槛」区分开。"""


def _resolve_target(violations, args) -> tuple[object, str]:
    """把 --id 或 --fingerprint 解析到唯一一条违例，并给出它的指纹。"""
    if args.fingerprint:
        target = None
        for v in violations:
            fp, _ = wv.fingerprint_of(v.official, v.rule)
            if fp.startswith(args.fingerprint.lower()):
                if target is not None:
                    raise UsageError(f"指纹前缀 {args.fingerprint} 匹配到多条，请给全")
                target = (v, fp)
        if target is None:
            raise UsageError(
                f"本次扫描里没有指纹为 {args.fingerprint} 的违例。\n"
                f"      指纹必须来自当次扫描 —— 手写的指纹会变成一条永不生效的豁免。\n"
                f"      用 `fabiloop check <case> --brief` 查看每条违例的 fp。")
        return target

    vid = args.id
    for v in violations:
        if v.id == vid:
            return v, wv.fingerprint_of(v.official, v.rule)[0]
    raise UsageError(f"没有 id 为 {vid} 的违例（现有：{'、'.join(v.id for v in violations)}）")


def cmd_waiver_add(args: argparse.Namespace) -> int:
    case_dir = resolve_case(args.case)
    waiver_path = Path(args.waiver) if args.waiver else (case_dir / wv.DEFAULT_FILENAME)
    _name, board, violations, book = _load_for_waiver(case_dir, waiver_path)

    try:
        v, fp = _resolve_target(violations, args)
    except UsageError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_USAGE

    reason = (args.reason or "").strip()
    signer = (args.signer or "").strip()

    if len(reason) < wv.MIN_REASON_CHARS:
        print(f"错误：理由至少 {wv.MIN_REASON_CHARS} 字（当前 {len(reason)} 字）。\n"
              f"      写清「为什么这处可以接受」，例如：\n"
              f"      该处为调试测试点，不参与贴片，已量测确认无连锡",
              file=sys.stderr)
        return EXIT_USAGE
    if len(signer) < wv.MIN_SIGNER_CHARS:
        print("错误：必须给 --signer。没人署名的豁免等于没人负责。", file=sys.stderr)
        return EXIT_USAGE

    if not args.expires and v.severity == "serious":
        print("错误：严重项的豁免必须给 --expires（YYYY-MM-DD）。\n"
              "      严重项永久豁免等于永久不修 —— 请给一个复核日期。", file=sys.stderr)
        return EXIT_USAGE

    if args.expires:
        try:
            exp = date.fromisoformat(args.expires)
        except ValueError:
            print(f"错误：--expires '{args.expires}' 不是 YYYY-MM-DD", file=sys.stderr)
            return EXIT_USAGE
        if exp <= date.today():
            print(f"错误：到期日 {args.expires} 已经不晚于今天，签了也不生效", file=sys.stderr)
            return EXIT_USAGE

    note = ""
    if v.severity == "serious":
        note = "严重项豁免：风险由签署人明确承担，需在到期日前复核"

    w = wv.Waiver(
        fingerprint=fp, reason=reason, signer=signer,
        date=date.today().isoformat(), expires=(args.expires or ""),
        rule=v.rule, severity_hint=v.severity,
        scope={"board_rev": args.board_rev or str(board.get("rev", "") or "")}
        if (args.board_rev or board.get("rev")) else {},
        note=note,
    )
    book.add(w)
    saved = book.save(waiver_path)

    print(f"[已签署] {v.id} {v.rule_label or v.rule}  fp {fp[:8]}")
    print(f"         签署人 {signer} · {w.date}"
          + (f" · 有效期至 {w.expires}" if w.expires else " · 无到期日"))
    print(f"         理由：{reason}")
    print(f"[写入] {saved}")
    print()
    print("提醒：豁免会让 CI 放行，但不会让分数变好 —— 板子一毫米没动。")
    return EXIT_OK


def cmd_waiver_list(args: argparse.Namespace) -> int:
    case_dir = resolve_case(args.case)
    waiver_path = Path(args.waiver) if args.waiver else (case_dir / wv.DEFAULT_FILENAME)
    name, board, violations, book = _load_for_waiver(case_dir, waiver_path)

    if not book:
        print(f"{name}：没有豁免记录（{waiver_path}）")
        return EXIT_OK

    match = book.match(violations, board_rev=str(board.get("rev", "") or ""))

    print(f"{name}：{len(book)} 条豁免（{book.source}）")
    print()
    for w in sorted(book.waivers, key=lambda x: x.fingerprint):
        vid = next((k for k, x in match.applied.items()
                    if x.fingerprint == w.fingerprint), "")
        status = "生效" if vid else "未生效"
        print(f"  {w.fingerprint[:8]}  [{status}]  {w.rule or '（未记规则）'}"
              + (f"  -> {vid}" if vid else ""))
        print(f"            {w.audit_line()}")
        print(f"            理由：{w.reason}")

    if book.problems:
        print()
        print("问题：")
        for p in book.problems:
            print(f"  {p}")

    inactive = (len(match.expired) + len(match.stale)
                + len(match.escalated) + len(match.scope_skipped))
    if inactive:
        print()
        print(f"注意：{inactive} 条未生效（过期/失配/多余），用 `fabiloop waiver prune` 查看")
    return EXIT_OK


def cmd_waiver_prune(args: argparse.Namespace) -> int:
    case_dir = resolve_case(args.case)
    waiver_path = Path(args.waiver) if args.waiver else (case_dir / wv.DEFAULT_FILENAME)
    name, board, violations, book = _load_for_waiver(case_dir, waiver_path)

    if not book:
        print(f"{name}：没有豁免记录，无需清理")
        return EXIT_OK

    match = book.match(violations, board_rev=str(board.get("rev", "") or ""))
    stale = match.stale + match.expired

    if not stale:
        print(f"{name}：没有失效豁免（{len(book)} 条全部有对应违例）")
        return EXIT_OK

    print(f"{name}：{len(stale)} 条豁免匹配不到有效违例")
    for w in stale:
        why = "已过期" if w in match.expired else "该处违例已不存在（修好了或板子改过）"
        print(f"  {w.fingerprint[:8]}  {w.reason[:48]}")
        print(f"            {why}")

    if not args.yes:
        print()
        print("这是预演。确认要删除请加 --yes。")
        print("提醒：删除前先想一下 —— 如果违例是被「修好」的，删掉是对的；")
        print("      如果是板子改过导致位置变了，应该重新签署而不是简单删除。")
        return EXIT_OK

    for w in stale:
        book.remove(w.fingerprint)
    saved = book.save(waiver_path)
    print()
    print(f"[已清理] 删除 {len(stale)} 条，剩余 {len(book)} 条 -> {saved}")
    return EXIT_OK


def cmd_waiver_check(args: argparse.Namespace) -> int:
    """只校验豁免文件本身，不跑扫描。适合 pre-commit。"""
    p = Path(args.waiver) if args.waiver else (resolve_case(args.case) / wv.DEFAULT_FILENAME)
    book = wv.WaiverBook.load(p)
    if not book.problems:
        print(f"豁免文件正常：{len(book)} 条（{p}）")
        return EXIT_OK
    for prob in book.problems:
        print(f"  {prob}")
    return EXIT_GATE if not book.error_free else EXIT_OK


# --------------------------------------------------------------------------
# 参数
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="fabiloop",
        description="FabLoop：嘉立创 EDA 工程 DFM 体检 + 双账本成本决策",
        epilog="退出码：0 通过 / 1 未通过门槛 / 2 用法或输入错误 / 3 官方 DFM 未执行（拒绝出结论）",
    )
    ap.add_argument("--version", action="version", version=f"fabiloop {VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="跑一次体检")
    c.add_argument("case", help="case 目录（含 dfm_issues.json）")
    c.add_argument("--format", choices=("text", "json", "sarif"), default="text")
    c.add_argument("--out", help="写入文件；不给则打到标准输出")
    c.add_argument("--sheet", help="同时写出一页结论单 HTML（复用本次分析结果，不重算）")
    c.add_argument("--gate", choices=pl.GATE_LEVELS, default="serious",
                   help="；".join(f"{k}={v}" for k, v in pl.GATE_MEANING.items()))
    c.add_argument("--waiver", help="豁免文件路径（默认 <case>/waiver.json）")
    c.add_argument("--no-waiver", action="store_true", help="忽略所有豁免，按原样判定")
    c.add_argument("--strict-waivers", action="store_true",
                   help="豁免过期/失配/多余也视为阻断（推荐用于主干分支）")
    c.add_argument("--baseline", help="基线文件，用于只报新增")
    c.add_argument("--write-baseline", help="把当前结果写成基线")
    c.add_argument("--fail-on-new", action="store_true",
                   help="配合 --baseline：有新增未豁免严重项则失败")
    c.add_argument("--brief", action="store_true", help="简洁输出（省略可不改与决策明细）")
    c.add_argument("--board-uri", help="SARIF 里的工件路径，默认自动找 *.eprj3")
    c.add_argument("--lam", type=float, default=pl.DEFAULT_LAM,
                   help="客户一元 = λ 倍板厂一元；越大越替板厂省钱")
    c.add_argument("--labor-rate", type=float, default=pl.DEFAULT_LABOR_CNY_H,
                   help="工时费（元/小时）")
    c.add_argument("--quantity", type=int, help="批量片数，默认取板参数")
    c.add_argument("--quiet", action="store_true", help="只给退出码，不打正文")
    c.set_defaults(func=cmd_check)

    s = sub.add_parser("scan", help="一键扫描：判定 + 电性能报告 + 一页纸 + 二维干涉")
    s.add_argument("case", help="case 目录（含 extract.json / dfm_issues.json）")
    s.add_argument("--out", help="输出目录，默认 out/<case>")
    s.add_argument("--payload", help="器件+焊盘载荷（默认找 <case>/components.json）")
    s.add_argument("--gate", choices=pl.GATE_LEVELS, default="serious",
                   help="；".join(f"{k}={v}" for k, v in pl.GATE_MEANING.items()))
    s.add_argument("--waiver", help="豁免文件路径（默认 <case>/waiver.json）")
    s.add_argument("--no-waiver", action="store_true", help="忽略所有豁免")
    s.add_argument("--strict-waivers", action="store_true", help="失效豁免也阻断")
    s.add_argument("--lam", type=float, default=pl.DEFAULT_LAM,
                   help="客户一元 = λ 倍板厂一元；越大越替板厂省钱")
    s.add_argument("--labor-rate", type=float, default=pl.DEFAULT_LABOR_CNY_H,
                   help="工时费（元/小时）")
    s.add_argument("--quantity", type=int, help="批量片数，默认取板参数")
    s.add_argument("--json", action="store_true", help="把摘要打到 stdout（机器可读）")
    s.set_defaults(func=cmd_scan)

    w = sub.add_parser("waiver", help="豁免簿维护")
    ws = w.add_subparsers(dest="wcmd", required=True)

    wa = ws.add_parser("add", help="签署一条豁免（必须给理由与签署人）")
    wa.add_argument("case")
    g = wa.add_mutually_exclusive_group(required=True)
    g.add_argument("--id", help="违例编号，如 V3（便捷方式，落盘仍按指纹）")
    g.add_argument("--fingerprint", help="指纹或前缀，来自当次扫描")
    wa.add_argument("--reason", required=True, help=f"为什么可以接受（≥{wv.MIN_REASON_CHARS} 字）")
    wa.add_argument("--signer", required=True, help="签署人（姓名或工号）")
    wa.add_argument("--expires", help="到期日 YYYY-MM-DD；严重项必填")
    wa.add_argument("--board-rev", help="限定板号，换板后自动失效")
    wa.add_argument("--waiver", help="豁免文件路径")
    wa.set_defaults(func=cmd_waiver_add)

    wl = ws.add_parser("list", help="列出豁免及其生效状态")
    wl.add_argument("case")
    wl.add_argument("--waiver")
    wl.set_defaults(func=cmd_waiver_list)

    wp = ws.add_parser("prune", help="清理失效豁免")
    wp.add_argument("case")
    wp.add_argument("--waiver")
    wp.add_argument("--yes", action="store_true", help="确认删除（默认只预演）")
    wp.set_defaults(func=cmd_waiver_prune)

    wc = ws.add_parser("check", help="只校验豁免文件格式")
    wc.add_argument("case")
    wc.add_argument("--waiver")
    wc.set_defaults(func=cmd_waiver_check)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/cli.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
