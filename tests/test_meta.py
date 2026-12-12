"""元测试：防止「看着是检查、其实不会跑」的测试混进来。

由 2026-12-12 的一次真实事故催生：`test_bench.py` 里同一个
`test_cost_breakeven_is_4_86_hours` 被粘贴了两遍。Python 里后一个定义直接覆盖前一个，
于是**前一份断言从来没执行过**，而测试报告依旧全绿——死掉的检查不会喊疼。

这类问题 pytest 不会报，覆盖率也看不出来（同名函数算作已覆盖）。
唯一能拦住它的办法就是直接检查语法树。
"""

import ast
import collections
import pathlib

TESTS_DIR = pathlib.Path(__file__).resolve().parent


def _test_function_names(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    # 同时收模块级和类内的 test_*（类内重名同样会互相覆盖）
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                names.append(node.name)
    return names


def test_no_duplicate_test_function_names():
    """同一个文件里不允许出现两个同名 test_*：后者会静默覆盖前者。"""
    duplicates: dict[str, list[str]] = {}
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        counts = collections.Counter(_test_function_names(path))
        dup = sorted(n for n, c in counts.items() if c > 1)
        if dup:
            duplicates[path.name] = dup

    assert not duplicates, (
        "发现重名测试函数（前一份不会被执行，等于没有这条检查）：\n"
        + "\n".join(f"  {f}: {', '.join(n)}" for f, n in duplicates.items())
    )


def test_every_test_file_has_tests():
    """测试文件里至少得有一个 test_*，空文件是最容易漏掉的假绿。"""
    empty = [
        p.name
        for p in sorted(TESTS_DIR.glob("test_*.py"))
        if not _test_function_names(p)
    ]
    assert not empty, f"这些测试文件里没有任何 test_*：{empty}"
