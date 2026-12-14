"""一键自检：不需要命令行知识，双击 verify.cmd 就会调用本脚本。

它做三件事，每件事都给出「通过 / 不通过」和理由：
  第 1 关  能不能跑起来（环境、测试、复现校验、判定）
  第 2 关  结论是不是算出来的（故意改坏三处输入，看它是否报警）
  第 3 关  文件本身对不对（直接解压 Gerber 反算，不读它的报告）

第 2 关会临时修改三个文件，无论成功失败都会在 finally 里还原，
所以跑完之后工作区应当和跑之前完全一样。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 把输出统一成 UTF-8，避免中文在 cmd 窗口里变成乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                   # noqa: BLE001
    pass

RESULTS: list[tuple[str, bool, str]] = []


def run(args: list[str], timeout: int = 300) -> tuple[int, str]:
    """跑一条命令，返回 (退出码, 合并后的输出)。编码异常时替换而不是崩。"""
    p = subprocess.run(
        [sys.executable, *args], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'[PASS]' if ok else '[FAIL]'}  {name}")
    if detail:
        for line in detail.strip().splitlines()[-6:]:
            print(f"          {line}")
    print()


def mangle(rel: str, mutate) -> bytes | None:
    """改一个文件，返回原始字节；调用方必须在 finally 里用原字节写回。

    按字节备份，不用 read_text/write_text：后者在 Windows 上会把 LF 翻成 CRLF，
    自检跑一次就在仓库里留下三处行尾漂移（git 归一化后看不出 diff，但
    工作区跟 HEAD 不再逐字节一致）。字节进出才能原样还原。
    """
    p = ROOT / rel
    original = p.read_bytes()
    data = json.loads(original.decode("utf-8"))
    mutate(data)
    p.write_bytes(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))
    return original


def main() -> int:
    print("=" * 66)
    print("FabLoop 自检 —— 全程只读你的文件（第 2 关会临时改动，随后还原）")
    print("=" * 66)
    print()

    # ---------------- 第 1 关 ----------------
    print("第 1 关  能不能跑起来")
    print("-" * 66)

    code, out = run(["tools/check_env.py"])
    record("环境自检退出码为 0", code == 0,
           "" if code == 0 else out)

    code, out = run(["-m", "pytest", "tests/", "-q"])
    line = next((ln for ln in out.splitlines() if "passed" in ln or "failed" in ln), "")
    m = re.search(r"(\d+) passed", out)
    f = re.search(r"(\d+) failed", out)
    passed = int(m.group(1)) if m else 0
    failed = int(f.group(1)) if f else 0
    record(f"单元测试全部通过（实际 {passed} passed / {failed} failed）",
           code == 0 and failed == 0 and passed >= 400,
           line)

    code, out = run(["tools/replay.py"])
    total = re.search(r"(\d+)/(\d+) 个案例与基准一致", out)
    record("复现校验：每个案例都与基准一致",
           code == 0 and bool(total) and total.group(1) == total.group(2),
           (total.group(0) if total else out[-300:]))

    code, out = run(["tools/cli.py", "check", "cases/demo_3ph_motor",
                     "--gate", "serious", "--brief"])
    ok = code == 0 and "89/100" in out and "有条件可投产" in out
    detail = next((ln.strip() for ln in out.splitlines() if "89/100" in ln), out[-300:])
    record("判定结果与预期一致（有条件可投产 89/100 B）", ok, detail)

    scan_out = ROOT / "tests" / "out" / "verify_scan"
    code, out = run(["tools/cli.py", "scan", "cases/demo_3ph_motor",
                     "--out", str(scan_out)])
    need = ("verdict.json", "report.md", "report.html", "onepager.html", "summary.md")
    missing = [n for n in need if not (scan_out / n).exists()]
    record("一键扫描产出全套文件（判定/报告/一页纸/摘要）",
           code == 0 and not missing,
           ("缺：" + "、".join(missing)) if missing else "5 个产物齐全")

    code, out = run(["tools/assembly.py", "--payload",
                     "tests/data/components_555_raw.json",
                     "--out", str(ROOT / "tests" / "out" / "verify_asm")])
    record("二维器件干涉能算（并按实际写明不含三维）",
           code == 0 and "11 个器件" in out and "三维" in out,
           next((ln.strip() for ln in out.splitlines() if "个器件" in ln), out[-200:]))

    # ---------------- 第 2 关 ----------------
    print("第 2 关  结论是算出来的吗（故意改坏输入，看它报不报警）")
    print("-" * 66)

    # 2a：清空违规清单，分数应当变满分
    rel_issues = "cases/demo_3ph_motor/dfm_issues.json"
    saved = None
    try:
        saved = mangle(rel_issues, lambda d: d.__setitem__("issues", []))
        code, out = run(["tools/cli.py", "check", "cases/demo_3ph_motor",
                         "--gate", "serious", "--brief"])
        hit = [ln.strip() for ln in out.splitlines() if "100/100" in ln]
        record("清空违规后结论变为满分（证明分数由数据算出）",
               bool(hit), hit[0] if hit else "没有出现 100/100：分数可能是写死的")
    finally:
        if saved is not None:
            (ROOT / rel_issues).write_bytes(saved)

    # 2b：改坏基准分数，复现校验必须报错
    rel_exp = "cases/demo_3ph_motor/expected.json"
    saved = None
    try:
        saved = mangle(rel_exp, lambda d: d["report"]["verdict"].__setitem__("score", 99))
        code, out = run(["tools/replay.py"])
        record("基准被改动后复现校验报错（证明它在真比较）",
               code != 0, f"退出码={code}" + ("，符合预期（非 0）" if code else "，但它没报错"))
    finally:
        if saved is not None:
            (ROOT / rel_exp).write_bytes(saved)

    # 2c：改坏下单包校验值，包校验必须失败
    rel_man = "out/order/manifest.json"
    saved = None
    try:
        saved = mangle(rel_man, lambda d: d["boards"][0].__setitem__("sha256", "0" * 64))
        code, out = run(["-m", "pytest", "tests/test_order_package.py", "-q"])
        record("下单包被改动后校验失败（证明 sha256 真在校验）",
               code != 0, f"退出码={code}" + ("，符合预期（非 0）" if code else "，但它通过了"))
    finally:
        if saved is not None:
            (ROOT / rel_man).write_bytes(saved)

    # ---------------- 第 3 关 ----------------
    print("第 3 关  文件本身对不对（直接解压 Gerber 反算）")
    print("-" * 66)

    code, out = run(["tools/verify_gerber.py",
                     "--a", "out/order/FabLoop_AB_ASIS_gerber.zip",
                     "--b", "out/order/FabLoop_AB_FIXED_gerber.zip",
                     "--case", "cases/ab_asis"])
    checks = {
        "板框 60.000 × 50.000 mm": "60.000 × 50.000" in out,
        "铜 60 点全部在板框内": "铜 [文件]：60 个点，0 个落在板框外" in out,
        "钻孔 10 个全部在板框内": "钻孔 [文件]：10 个孔，0 个落在板框外" in out,
        "A/B 恰好 1 处变更": "恰好 1 处变更" in out,
    }
    for label, ok in checks.items():
        record(label, ok, "" if ok else out[-400:])

    # ---------------- 汇总 ----------------
    print("=" * 66)
    bad = [n for n, ok, _ in RESULTS if not ok]
    if bad:
        print(f"结论：{len(RESULTS) - len(bad)}/{len(RESULTS)} 项通过，{len(bad)} 项不通过")
        print("不通过的项：")
        for n in bad:
            print(f"  - {n}")
        print()
        print("把上面 [FAIL] 那几行连同后面的说明发给作者，按实际输出定位。")
        return 1
    print(f"结论：全部 {len(RESULTS)} 项通过。")
    print()
    print("这意味着：能跑起来；结论确实由数据算出（改坏输入会报警）；")
    print("Gerber 文件本身与它声称的一致。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.TimeoutExpired:
        print("\n某项检查超时。先用 verify.cmd 里第 1 关单独跑一次看看是哪里慢。")
        sys.exit(1)
