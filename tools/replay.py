"""AC-08 一键复现：每个案例的判定结果必须可重复，且与基准一致。

「跑通」在这里有机器可判的定义，不靠肉眼，也不靠「看起来没报错」：

- **退出码 0**：必须产出报告，且报告的稳定投影与 `cases/<name>/expected.json`
  逐字段相同。
- **退出码 3**：必须**没有**产出报告，且拒绝原因与基准一致。

第二种形态容易被误解，所以写清楚为什么这样定：
把 `exit 3` 当失败，会让 7 个案例永远红，基准形同废纸；
把 `exit 3` 当通过，又等于把「官方判定没跑成」伪装成「板子没问题」。
所以要求的是「拒绝本身也必须可复现」——不出报告、原因码一致、退出码一致。

稳定投影只留判定相关字段：时间戳、机器路径、金额明细这些随环境变化的东西
不进基准，否则换台机器就红，门禁又会变成摆设。

用法：
    python tools/replay.py --write          # 生成/刷新全部基准
    python tools/replay.py                  # 校验，任何案例不符即退出 1
    python tools/replay.py --case demo_fab  # 只校验一个
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "tools" / "cli.py"
CASES = ROOT / "cases"
GATE = "serious"
SCHEMA = "fabiloop.expect/1"

# 拒绝放行时 stderr 里的原因码，形如 `（reason=NOT_PRIVATE）`
REASON_RE = re.compile(r"reason=([A-Za-z0-9_]+)")


def stable_projection(report: dict) -> dict:
    """把报告压成「换台机器也该一样」的判定快照。

    刻意**不**收：generatedAt（时间）、waivers.source（机器路径）、
    各类金额明细（估算值随参数变动，且已有专门测试钉住翻转点）。
    """
    verdict = report.get("verdict") or {}
    gate = report.get("gate") or {}
    rec = report.get("recommended") or {}
    return {
        "schema": report.get("schema"),
        "case": report.get("case"),
        "board": {
            "size_mm": (report.get("board") or {}).get("size_mm"),
            "layers": (report.get("board") or {}).get("layers"),
        },
        "verdict": {
            "stateKey": verdict.get("stateKey"),
            "score": verdict.get("score"),
            "grade": verdict.get("grade"),
            "total": verdict.get("total"),
            "counts": verdict.get("counts"),
        },
        "items": [
            {
                "id": it.get("id"),
                "fingerprint": it.get("fingerprint"),
                "rule": it.get("rule"),
                "severity": it.get("severity"),
                "bucket": it.get("bucket"),
            }
            for it in (report.get("items") or [])
        ],
        "recommended": rec.get("key"),
        "alternatives": sorted(a.get("key") for a in (report.get("alternatives") or [])),
        "baselines": sorted((report.get("baselines") or {}).keys()),
        "gate": {
            "level": gate.get("level"),
            "passed": gate.get("passed"),
            "exitCode": gate.get("exitCode"),
        },
    }


def run_case(case_dir: Path) -> tuple[int, dict | None, str | None]:
    """跑一次 CLI，返回 (退出码, 报告或 None, 拒绝原因或 None)。

    报告写进临时文件而不是标准输出：stdout 里可能混入提示文字，
    解析它会比解析文件脆弱得多。
    """
    out = ROOT / "out" / "_replay" / f"{case_dir.name}.{os.getpid()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    cmd = [sys.executable, str(CLI), "check", str(case_dir),
           "--gate", GATE, "--format", "json", "--out", str(out), "--quiet"]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    report = None
    if out.exists():
        try:
            report = json.loads(out.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            report = None
        finally:
            out.unlink(missing_ok=True)

    reason = None
    if proc.returncode == 3:
        m = REASON_RE.search(proc.stderr or "")
        reason = m.group(1) if m else None
    return proc.returncode, report, reason


def build_expected(case_dir: Path) -> dict:
    code, report, reason = run_case(case_dir)
    exp = {"schema": SCHEMA, "case": case_dir.name, "gate": GATE, "expect_exit": code}
    if code == 0:
        if report is None:
            raise SystemExit(f"{case_dir.name}：退出码 0 但没有产出报告，无法建基准")
        exp["expect_report"] = True
        exp["report"] = stable_projection(report)
    else:
        # 非 0 一律要求「不出报告」：拒绝放行时给一份半成品报告最危险。
        exp["expect_report"] = False
        exp["expect_refusal_reason"] = reason
    return exp


def compare(exp: dict, code: int, report: dict | None, reason: str | None) -> list[str]:
    """返回差异清单，空表示一致。"""
    diffs: list[str] = []
    if code != exp.get("expect_exit"):
        diffs.append(f"退出码 {code} ≠ 基准 {exp.get('expect_exit')}")

    if exp.get("expect_report"):
        if report is None:
            diffs.append("基准要求有报告，实际没有产出")
            return diffs
        got, want = stable_projection(report), exp.get("report") or {}
        for key in want:
            if got.get(key) != want.get(key):
                diffs.append(f"{key}：{json.dumps(got.get(key), ensure_ascii=False)} "
                             f"≠ 基准 {json.dumps(want.get(key), ensure_ascii=False)}")
    else:
        if report is not None:
            diffs.append("基准要求拒绝放行（不出报告），实际产出了报告")
        if reason != exp.get("expect_refusal_reason"):
            diffs.append(f"拒绝原因 {reason} ≠ 基准 {exp.get('expect_refusal_reason')}")
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser(description="AC-08 复现校验")
    ap.add_argument("--case", default=None, help="只处理一个案例目录名")
    ap.add_argument("--write", action="store_true", help="生成/刷新 expected.json")
    ap.add_argument("--quiet", action="store_true")
    ns = ap.parse_args()

    if ns.case:
        dirs = [CASES / ns.case]
        if not dirs[0].is_dir():
            print(f"没有这个案例：{ns.case}", file=sys.stderr)
            return 2
    else:
        dirs = sorted(d for d in CASES.iterdir() if d.is_dir())

    bad = 0
    for d in dirs:
        exp_path = d / "expected.json"
        if ns.write:
            exp = build_expected(d)
            exp_path.write_text(json.dumps(exp, ensure_ascii=False, indent=1) + "\n",
                                encoding="utf-8")
            tail = "" if exp["expect_exit"] == 0 else \
                f"（拒绝放行，reason={exp.get('expect_refusal_reason')}）"
            print(f"[write] {d.name}: exit={exp['expect_exit']}{tail}")
            continue

        if not exp_path.exists():
            print(f"[miss ] {d.name}: 没有 expected.json，先跑 --write", file=sys.stderr)
            bad += 1
            continue

        exp = json.loads(exp_path.read_text(encoding="utf-8"))
        code, report, reason = run_case(d)
        diffs = compare(exp, code, report, reason)
        if diffs:
            bad += 1
            print(f"[FAIL ] {d.name}")
            for line in diffs:
                print(f"        {line}")
        elif not ns.quiet:
            print(f"[ok   ] {d.name}: exit={code}")

    if ns.write:
        return 0
    print()
    print(f"{len(dirs) - bad}/{len(dirs)} 个案例与基准一致")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/replay.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
