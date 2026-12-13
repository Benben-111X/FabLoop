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
import subprocess
import sys

TESTS_DIR = pathlib.Path(__file__).resolve().parent
REPO = TESTS_DIR.parent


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


# --------------------------------------------------------------------------
# 仓库约定：这些规则写错过一次，就会一直被当成「已经写了」
# --------------------------------------------------------------------------

def _ignored(path: str) -> bool:
    """``git check-ignore -q`` 退出 0 表示被忽略。用 --no-index 以便检查不存在的路径。"""
    proc = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=REPO)
    return proc.returncode == 0


def test_gitignore_really_ignores_eprj3():
    """``*.eprj3/`` 只匹配目录，等于没写。这条测试就是防它复发。"""
    assert _ignored("cases/demo_fab/some_board.eprj3"), "cases/ 下的 .eprj3 必须被忽略"
    assert _ignored("some_board.eprj3"), "仓库任意位置的 .eprj3 必须被忽略"
    assert _ignored("tests/out/bench/report.md"), "tests/out 是测试产物，必须被忽略"
    assert not _ignored("cases/demo_fab/design.json"), "案例载荷必须能入库"


def test_gitignore_keeps_deliverables_tracked():
    """下单包与占位文件是刻意入库的，别被 out/* 一起吞掉。"""
    assert not _ignored("out/.gitkeep")
    assert not _ignored("out/order/FabLoop_AB_ASIS_gerber.zip")
    # 运行记录是「可复现」的全部依据：文档让用户把 --record 写进 out/agent/，
    # 若这里被忽略，用户跑完就 commit 不上去，评审也就无从复算。
    assert not _ignored("out/agent/deepseek-chat.json")
    assert _ignored("out/scratch/tmp.json"), "out/ 其余内容仍应被忽略"


def test_readme_keeps_competition_hashtag():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "#嘉立创EDA AI生态热身赛" in readme


def test_readme_has_acceptance_table():
    """赛事要求 README 里必须有目标验收表，10 条一条都不能少。"""
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    missing = [f"AC-{n:02d}" for n in range(1, 11) if f"AC-{n:02d}" not in readme]
    assert not missing, f"README 的验收表缺这些条目：{missing}"


def test_cli_help_documents_exit_code_3():
    """退出码 3 是产品语义的一部分，--help 里不能漏。"""
    from tools import cli

    text = cli.build_parser().format_help()
    assert "3 官方 DFM 未执行" in text


def test_agent_skill_manifest_is_wellformed():
    text = (REPO / "agent" / "skill" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---"), "Skill 文件需要 YAML frontmatter"
    head = text.split("---")[1]
    assert "name:" in head and "description:" in head


def test_reported_money_carries_source_labels(tmp_path):
    """报告第 10 节的金额必须带来源标签。

    这条守的是一条对外承诺：README 说「没有裸数字」。承诺一旦落空，
    评审翻开 report.md 就能看见 —— 那比不做这个承诺更难看。
    """
    out = tmp_path / "report"
    proc = subprocess.run(
        [sys.executable, str(REPO / "tools" / "report.py"),
         "--case", "demo_3ph_motor", "--out-dir", str(out)],
        capture_output=True, text=True, encoding="utf-8", cwd=str(REPO))
    assert proc.returncode == 0, proc.stderr

    text = (out / "demo_3ph_motor" / "report.md").read_text(encoding="utf-8")
    money_lines = [ln for ln in text.splitlines() if "¥" in ln]
    assert money_lines, "报告里应该有成本表，否则这条测试形同虚设"
    bare = [ln.strip() for ln in money_lines
            if "[假设]" not in ln and "[价目]" not in ln]
    assert not bare, "这些金额行没有来源标签：\n" + "\n".join(bare)
