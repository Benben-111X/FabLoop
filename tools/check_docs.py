"""文档一致性检查 / Documentation drift check
============================================

文档里的数字和承诺，最容易在改代码之后变成假话。这个脚本把它们变成**可执行断言**：

1. 测试数量：README / VERIFY / 投稿稿里写的「NNN 项」必须等于 pytest 实际收集数
2. 参赛话题：README 必须完整保留 ``#嘉立创EDA AI生态热身赛``
3. 退出码：``--help`` 必须列出 3（官方 DFM 未执行）
4. 忽略规则：``.eprj3`` 与 ``tests/out`` 真被忽略，``out/order`` 与 ``out/agent`` 真没被忽略
5. 相对链接：README 里指向 docs/、agent/ 的链接必须存在

用法::

    python tools/check_docs.py          # 全部通过退出 0
    python tools/check_docs.py --quiet  # 只打印失败项
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HASHTAG = "#嘉立创EDA AI生态热身赛"

# 只看这三份：都是「对外承诺」，历史发布说明（RELEASE_NOTES）不回改
CLAIM_FILES = ("README.md", "docs/VERIFY.md", "docs/oshwhub_article.md")
CLAIM_RE = re.compile(r"(\d{3})\s*(?:项|passed)")

OK, BAD = "[PASS]", "[FAIL]"


class Checker:
    def __init__(self, quiet: bool = False):
        self.quiet = quiet
        self.failures: list[str] = []

    def report(self, ok: bool, name: str, detail: str = "") -> None:
        if ok and self.quiet:
            return
        print(f"  {OK if ok else BAD}  {name}" + (f"：{detail}" if detail else ""))
        if not ok:
            self.failures.append(name)


def collected_test_count() -> int | None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    match = re.search(r"(\d+)\s+tests?\s+collected", proc.stdout or "")
    return int(match.group(1)) if match else None


def claimed_test_counts() -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for rel in CLAIM_FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        for match in CLAIM_RE.finditer(path.read_text(encoding="utf-8")):
            out.append((rel, int(match.group(1))))
    return out


def git_ignored(path: str) -> bool:
    proc = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT)
    return proc.returncode == 0


def broken_doc_links() -> list[str]:
    """docs/ 与 README 里所有相对链接都要能落地。

    原来只查 README：于是 `docs/RELEASE_NOTES_v0.1.0.md` 里按仓库根目录写的
    ``docs/VERIFY.md`` 一直 404 —— 它相对 docs/ 解析成 ``docs/docs/VERIFY.md``。
    链接不会报错，只会让人在评审时多点一次空。
    """
    bad: list[str] = []
    files = sorted((ROOT / "docs").glob("*.md")) + [ROOT / "README.md"]
    for md in files:
        text = md.read_text(encoding="utf-8")
        for match in re.finditer(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
            target = match.group(1)
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            if not (md.parent / target).exists():
                bad.append(f"{md.relative_to(ROOT).as_posix()} -> {target}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description="FabLoop 文档一致性检查")
    ap.add_argument("--quiet", action="store_true", help="只打印失败项")
    ns = ap.parse_args()
    c = Checker(ns.quiet)

    print("FabLoop 文档一致性检查")
    print("-" * 56)

    # 1) 测试数量
    actual = collected_test_count()
    claims = claimed_test_counts()
    if actual is None:
        c.report(False, "测试数量", "无法从 pytest --collect-only 解析出数量")
    else:
        stale = [(f, n) for f, n in claims if n != actual]
        c.report(not stale, "测试数量",
                 f"实际 {actual}" if not stale else
                 f"实际 {actual}，但这些地方写的是旧值："
                 + "、".join(f"{f}:{n}" for f, n in stale))

    # 2) 参赛话题
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    c.report(HASHTAG in readme, "README 参赛话题", HASHTAG)

    # 3) 退出码 3 进 --help
    sys.path.insert(0, str(ROOT))
    from tools import cli  # noqa: E402 - 放在这里避免干扰 --collect-only

    help_text = cli.build_parser().format_help()
    c.report("3 官方 DFM 未执行" in help_text, "退出码 3 已进 --help")

    # 4) 忽略规则
    c.report(git_ignored("cases/demo_fab/probe.eprj3"), ".gitignore 忽略 .eprj3")
    c.report(git_ignored("tests/out/bench/report.md"), ".gitignore 忽略 tests/out")
    c.report(not git_ignored("out/order/x.zip"), ".gitignore 不误伤 out/order")
    # 运行记录是「可复现」的唯一依据：被 out/* 吞掉的话，文档里那条命令写完就找不到了
    c.report(not git_ignored("out/agent/run.json"), ".gitignore 放行 out/agent（运行记录可入库）")

    # 5) 相对链接
    missing: list[str] = []
    for target in re.findall(r"\]\(((?:docs|agent|tools|model)/[^)#]+)\)", readme):
        if not (ROOT / target).exists():
            missing.append(target)
    c.report(not missing, "README 相对链接存在",
             "全部存在" if not missing else "缺失：" + "、".join(missing))

    broken = broken_doc_links()
    c.report(not broken, "文档间链接存在",
             f"共 {len(broken)} 处失效" if broken else "全部存在")
    for item in broken[:10]:
        print(f"        {item}")

    print("-" * 56)
    if c.failures:
        print(f"有 {len(c.failures)} 项不一致：{'、'.join(c.failures)}")
        return 1
    print("文档与仓库状态一致。")
    return 0


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/check_docs.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
