"""Agent 命令行 / Agent CLI
=========================

五个子命令，覆盖评审要看的五件事：

    python -m agent.cli probe                          # 端点与 Key 通不通
    python -m agent.cli run "帮我看看这块板能不能投产"   # 真跑一次模型
    python -m agent.cli run "..." --record out/run.json  # 真跑并留下可回放记录
    python -m agent.cli replay out/run.json            # 无 Key 复算，比对 memo 指纹
    python -m agent.cli row out/run.json               # 记录 → 厂商表格行（不手抄）
    python -m agent.cli demo                           # 跑仓库自带的离线记录（CI 用）

退出码与主 CLI 对齐：0 通过 / 1 门槛未过、复现不符或记录不能计入厂商数 / 2 用法或模型不可用。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import AGENT_VERSION  # noqa: E402
from agent import provider as prov_mod  # noqa: E402
from agent import runtime  # noqa: E402

EXIT_OK, EXIT_GATE, EXIT_USAGE = 0, 1, 2
DEMO_RECORD = ROOT / "agent" / "recordings" / "demo_3ph_motor.json"


def _provider(ns) -> prov_mod.Provider:
    return prov_mod.OpenAICompatibleProvider(
        model=ns.model, base_url=ns.base_url, vendor=ns.vendor, timeout=ns.timeout)


def _write_record(run, path: Path, notes: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = runtime.record_of(run, notes=notes)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def cmd_run(ns) -> int:
    provider = _provider(ns)
    run = runtime.run_agent(ns.request, provider, labor_rate=ns.labor_rate)
    record = runtime.record_of(run, notes=ns.note)

    if ns.record:
        path = _write_record(run, Path(ns.record), ns.note)
        print(f"[记录] {path}  memo sha256={run.memo_sha256[:16]}", file=sys.stderr)

    if ns.json:
        payload = {"record": record, "memo": run.memo}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(run.memo)
        print(f"模型：{run.model.label} · 说明审计：{run.say_status}"
              + (f" · 丢弃数字 {run.offending_numbers}" if run.offending_numbers else ""),
              file=sys.stderr)
    return run.exit_code


def cmd_replay(ns) -> int:
    try:
        record = runtime.load_record(ns.record)
    except runtime.AgentRunError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        run, same = runtime.replay_record(record)
    except (runtime.AgentRunError, prov_mod.ProviderError) as exc:
        print(f"复现失败：{exc}", file=sys.stderr)
        return EXIT_GATE

    if ns.json:
        print(json.dumps({
            "case": run.analysis.case,
            "state": run.analysis.verdict.state,
            "score": run.analysis.verdict.score,
            "exitCode": run.exit_code,
            "memoSha256": run.memo_sha256,
            "expectedSha256": record.get("memoSha256"),
            "match": same,
            "live": bool(record.get("live")),
            "model": run.model.label,
        }, ensure_ascii=False, indent=2))
    else:
        print(run.memo)

    if not same:
        print(f"[FAIL] memo 指纹不一致：复算 {run.memo_sha256[:16]} "
              f"≠ 记录 {str(record.get('memoSha256'))[:16]}", file=sys.stderr)
        print("       说明案例数据或代码在录制之后变过；请重新录制。", file=sys.stderr)
        return EXIT_GATE
    print(f"[PASS] memo 指纹一致 {run.memo_sha256[:16]}；"
          f"记录 live={record.get('live')} model={run.model.label}", file=sys.stderr)
    return EXIT_OK


def cmd_probe(ns) -> int:
    try:
        info = _provider(ns).probe()
    except prov_mod.ProviderError as exc:
        print(f"不可用：{exc}", file=sys.stderr)
        return EXIT_USAGE
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return EXIT_OK


def cmd_demo(ns) -> int:
    if not DEMO_RECORD.exists():
        print(f"错误：找不到离线记录 {DEMO_RECORD}", file=sys.stderr)
        return EXIT_USAGE
    ns.record = str(DEMO_RECORD)
    return cmd_replay(ns)


def cmd_row(ns) -> int:
    """把一份运行记录转成 docs/MODEL_INTEGRATION.md §五 的表格行。

    这一步原本是「跑完把 modelReturned 抄进表格」。手抄是这份材料里最容易
    出错的地方——抄成请求名就等于自证，抄漏日期就无法回溯。行由记录生成，
    复制粘贴即可；`live=false` 的离线夹具会明确告警且**不给通过退出码**。
    """
    try:
        record = runtime.load_record(ns.record)
    except runtime.AgentRunError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_USAGE

    info = record.get("provider") or {}
    result = record.get("result") or {}
    live = bool(record.get("live"))

    vendor = str(info.get("vendor") or "").strip() or "待填"
    requested = str(info.get("modelRequested") or "").strip()
    returned = str(info.get("modelReturned") or "").strip()
    model = returned or (f"待填（请求 {requested}）" if requested else "待填")

    state = str(result.get("state") or "")
    score = result.get("score")
    grade = str(result.get("grade") or "")
    conclusion = (f"{state} · {score}/100 {grade}".strip()
                  if state and score is not None else "待填")
    recorded = str(record.get("recordedAt") or "")[:10] or "待填"
    shown = str(ns.record).replace("\\", "/")

    print(f"| {vendor} | {model} | `{info.get('baseUrl') or ''}` | "
          f"`{shown}` | {conclusion} | {recorded} |")
    if not live:
        print("[!] 这份记录 live=false，是离线夹具（或本地假端点）。"
              "它不能计入「验证厂商数」；要让这行有效，必须用真实厂商跑一次 "
              "`run --record`。", file=sys.stderr)
        return EXIT_GATE
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m agent.cli",
        description="FabLoop Agent：中文需求 → 调工具 → 确定性备忘单",
        epilog="退出码：0 通过 / 1 门槛未过、复现不符或记录不计入厂商数 / 2 用法或模型不可用")
    ap.add_argument("--version", action="version", version=f"fabiloop-agent {AGENT_VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_provider_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--model", default=None,
                       help="模型名，默认 deepseek-chat（也可用 FABILOOP_MODEL）")
        p.add_argument("--base-url", default=None,
                       help="OpenAI 兼容端点，默认 https://api.deepseek.com/v1")
        p.add_argument("--vendor", default="", help="厂商标识，写进运行记录（如 deepseek）")
        p.add_argument("--timeout", type=float, default=90.0, help="单次请求超时秒数")

    r = sub.add_parser("run", help="真跑一次模型（需要 API Key）")
    r.add_argument("request", help="一句中文需求")
    add_provider_args(r)
    r.add_argument("--labor-rate", type=float, default=150.0, help="工时费（元/小时）")
    r.add_argument("--record", help="把这次运行写成可回放记录（JSON）")
    r.add_argument("--note", action="append", default=[],
                   help="写进记录的备注，可重复；例如「DeepSeek 官方 API」")
    r.add_argument("--json", action="store_true", help="输出机器可读 JSON（含 memo）")
    r.set_defaults(func=cmd_run)

    p = sub.add_parser("replay", help="用运行记录离线复算")
    p.add_argument("record", help="运行记录 JSON")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_replay)

    pr = sub.add_parser("probe", help="检查端点与 Key")
    add_provider_args(pr)
    pr.set_defaults(func=cmd_probe)

    d = sub.add_parser("demo", help="跑仓库自带的离线记录（不需要 Key）")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_demo)

    w = sub.add_parser("row", help="把运行记录转成 MODEL_INTEGRATION.md §五 的表格行")
    w.add_argument("record", help="运行记录 JSON")
    w.set_defaults(func=cmd_row)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except prov_mod.ProviderError as exc:
        print(f"模型不可用：{exc}", file=sys.stderr)
        return EXIT_USAGE
    except runtime.AgentRunError as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        return EXIT_GATE


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python -m agent.cli 之外的调用方式
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
