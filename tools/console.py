"""控制台编码 / Console encoding
==============================

中文输出在非中文 Windows 上会按系统代码页（cp1252）编码，遇到「：」「，」这类
字符直接抛 ``UnicodeEncodeError``，子进程整条崩掉 —— GitHub 的 windows-latest
就是这种环境，而本项目的主场景恰恰是 Windows。

统一修法：入口处把 stdout/stderr 重设为 UTF-8。

- 对终端：现代终端（Windows Terminal / VS Code / ConEmu）都按 UTF-8 显示；
  老 conhost 可能显示乱码，但不会崩，且 ``chcp 65001`` 可解。
- 对父进程：调用方用 ``encoding="utf-8"`` 解析时能拿到确定结果，
  不会因为机器语言不同而时好时坏。
"""
from __future__ import annotations

import sys


def ensure_utf8() -> None:
    """把标准输出与标准错误切到 UTF-8。重复调用安全。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:  # pragma: no cover - 被替换过的流
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):  # pragma: no cover - 流已关闭
            pass
