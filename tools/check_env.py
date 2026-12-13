"""FabLoop 环境自检：确认能驱动嘉立创 EDA 专业版、并能定位测试工程。

与 PowerLoop 版本的区别：不需要 ngspice。多一项 lceda-pro doctor 的实际探测。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

OK, WARN, BAD = "[ok]", "[warn]", "[FAIL]"
MIN_CLI = (4, 1, 70)


def find_lceda() -> str | None:
    return shutil.which("lceda-pro")


def parse_version(first_line: str) -> tuple[int, ...] | None:
    for token in first_line.replace("Pro", " ").split():
        parts = token.split(".")
        if len(parts) >= 2 and all(p.split("-")[0].isdigit() for p in parts[:2]):
            try:
                return tuple(int(p.split("-")[0]) for p in parts if p.split("-")[0].isdigit())
            except ValueError:
                continue
    return None


def check_lceda() -> bool:
    exe = find_lceda()
    if exe is None:
        print(f"{BAD}  lceda-pro 不在 PATH")
        print("      本项目完全依赖该 CLI，必须先装嘉立创 EDA 专业版桌面客户端")
        return False
    try:
        out = subprocess.run([exe, "--help"], capture_output=True, text=True, timeout=60)
        lines = [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
        head = lines[0] if lines else ""
        ver = parse_version(head)
        print(f"{OK}  {head or 'lceda-pro'}  ->  {exe}")
        if ver and ver[:3] < MIN_CLI:
            print(f"{BAD}  版本低于 {'.'.join(map(str, MIN_CLI))}，CLI 会话/桥接功能不可用")
            return False
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"{BAD}  lceda-pro --help 失败：{exc}")
        print("      注意：PowerShell 抓不到本程序 stdout 是已知现象，请用 bash / Git Bash 运行本脚本")
        return False


def check_cli_subcommands() -> bool:
    exe = find_lceda()
    if exe is None:
        return False
    try:
        out = subprocess.run([exe, "doctor"], capture_output=True, text=True, timeout=60)
        blob = (out.stdout or "").strip()
        start = blob.find("{")
        data = json.loads(blob[start:]) if start >= 0 else {}
        val = data.get("value", {})
        connected = val.get("connected")
        print(f"{OK}  doctor: endpoint={val.get('endpoint')} connected={connected}")
        if not connected:
            print(f"{WARN}  当前没有运行中的编辑器。打开任意工程后 connected 会变为 true")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"{WARN}  doctor 解析失败：{exc}")
        return True


def check_python() -> bool:
    v = sys.version_info
    if v >= (3, 10):
        print(f"{OK}  Python {v.major}.{v.minor}.{v.micro}")
        return True
    print(f"{BAD}  Python {v.major}.{v.minor} 太旧，需要 >= 3.10")
    return False


def check_cases() -> bool:
    root = Path(__file__).resolve().parents[1]
    cases = root / "cases"
    found = sorted(p.name for p in cases.glob("*")) if cases.is_dir() else []
    if found:
        print(f"{OK}  测试案例目录：{', '.join(found)}")
    else:
        print(f"{WARN}  cases/ 下没有测试案例。见 docs/tasks/T01_feasibility.md 的「准备测试工程」")
    return True


def main() -> int:
    print("FabLoop 环境自检")
    print("-" * 56)
    results = [check_python(), check_lceda(), check_cli_subcommands(), check_cases()]
    print("-" * 56)
    if all(results):
        print("环境就绪。下一步：python -m pytest tests/ -q，再按 docs/ORDER_CHECKLIST.md 核对下单包。")
        return 0
    print("存在缺失项，先按提示处理。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
