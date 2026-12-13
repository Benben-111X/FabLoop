"""FabLoop 环境自检：分成「离线路径」与「在线路径」两套要求。

这个区分是必要的，不是措辞问题：
- **离线路径**（判定、报告、复现校验、全部单元测试）只吃 `cases/` 里的载荷，
  不需要 EDA 客户端。评审、CI、只想看结论的人走这条。
- **在线路径**（真实抽取、原地修复、官方 DRC）必须驱动嘉立创 EDA 专业版。
- **模型路径**（Agent 层的意图解析与说明生成）额外需要一个 OpenAI 兼容端点与 API Key；
  没有 Key 时仍可用离线回放 ``python -m agent.cli demo`` 复算全链路。

早先这里把 EDA 当硬性前置，结果没装客户端的机器第一条命令就红，
而它其实完全能跑完全部测试 —— 那是把人挡在门外的假门槛。
"""
from __future__ import annotations

import json
import os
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


def check_lceda() -> str:
    """返回 "ok" / "warn"。**不返回 fail** —— EDA 只影响在线路径。

    装了但版本过低也算 warn：离线判定仍成立，只是不能真改板。
    """
    exe = find_lceda()
    if exe is None:
        print(f"{WARN}  lceda-pro 不在 PATH —— 离线路径不受影响")
        print("      离线可用：check / replay / report / pytest（全部测试）")
        print("      需要它才能：真实抽取工程、原地修复、官方 DRC")
        return "warn"
    try:
        out = subprocess.run([exe, "--help"], capture_output=True, text=True, timeout=60)
        lines = [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
        head = lines[0] if lines else ""
        ver = parse_version(head)
        if ver and ver[:3] < MIN_CLI:
            print(f"{WARN}  {head or 'lceda-pro'} 版本低于 {'.'.join(map(str, MIN_CLI))}，"
                  f"在线路径不可用（离线判定仍可跑）")
            return "warn"
        print(f"{OK}  {head or 'lceda-pro'}  ->  {exe}")
        return "ok"
    except Exception as exc:  # noqa: BLE001
        print(f"{WARN}  lceda-pro --help 失败：{exc}")
        print("      注意：PowerShell 抓不到本程序 stdout 是已知现象，请用 bash / Git Bash 运行本脚本")
        return "warn"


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
    """案例载荷是离线路径的唯一输入，缺了就是真的跑不了。"""
    root = Path(__file__).resolve().parents[1]
    cases = root / "cases"
    found = sorted(p.name for p in cases.glob("*")) if cases.is_dir() else []
    if found:
        print(f"{OK}  测试案例目录：{', '.join(found)}")
        return True
    print(f"{BAD}  cases/ 下没有测试案例 —— 离线判定跑不起来，仓库可能不完整")
    return False


def check_model() -> str:
    """模型路径的 Key 是否存在。**只报 warn**：没有 Key 也能跑离线回放。

    刻意不在这里发一次真实请求：自检要能在评审的机器上 3 秒跑完，
    不能因为某个厂商此刻不可用就判红。连通性用 ``python -m agent.cli probe``。
    """
    try:
        from agent.provider import API_KEY_ENVS  # 延迟导入：离线路径不依赖 agent 包
    except Exception:  # pragma: no cover - 仓库不完整时
        return "warn"
    for name in API_KEY_ENVS:
        if (os.environ.get(name) or "").strip():
            print(f"{OK}  模型 Key：{name} 已设置（值不打印）")
            return "ok"
    print(f"{WARN}  未设置模型 Key（{' / '.join(API_KEY_ENVS)}）—— Agent 真跑不可用")
    print("      无 Key 仍可复算整条 Agent 链路：python -m agent.cli demo")
    return "warn"


def main() -> int:
    print("FabLoop 环境自检")
    print("-" * 56)
    essential = [check_python(), check_cases()]
    lceda = check_lceda()
    if lceda == "ok":
        check_cli_subcommands()
    check_model()
    print("-" * 56)

    if not all(essential):
        print("离线路径的前置缺失（Python 版本或 cases/），先按提示处理。")
        return 1
    if lceda != "ok":
        print("离线路径就绪：判定 / 报告 / 复现校验 / 全部测试都可用。")
        print("要真改板再装嘉立创 EDA 专业版；在那之前在线路径不可用，工具会以退出码 3 明确拒绝。")
        return 0
    print("环境就绪（离线 + 在线都可用）。下一步：python -m pytest tests/ -q")
    return 0


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/check_env.py
        from console import ensure_utf8
    ensure_utf8()
    sys.exit(main())
