"""
金额来源标签的唯一出处 / Single source for money labels
=======================================================

`[价目]` 与 `[假设]` 这两个标签出现在四个出口：CLI/JSON（`tools/emit.py`）、
Agent 备忘单（`agent/memo.py`）、一页结论单（`tools/onepager.py`）、
报告（`tools/report.py`）。原来每个文件各写一遍常量，改一处、漏三处的风险
靠一条「两处相等」的测试兜着 —— 那只能证明被发现的两处一致。

放到这里之后，四处都是**引用同一个定义**，`tests/test_labels.py` 断言它们
指向同一个对象。标签本身属于「怎么呈现」，但它决定了「这个数字能不能被引用」，
所以它比一串装饰性文案重要：`[价目]` 意味着有可追溯的公开来源，
`[假设]` 意味着这是工程估算。写错标签 = 把一个假设当成了报价。
"""

from __future__ import annotations

from typing import Any

LABEL_PRICE = "[价目]"
LABEL_ASSUME = "[假设]"


def tier_label(tier: Any) -> str:
    """档位的来源标签。没补 URL 的档位一律按假设处理，不猜。"""
    return str(getattr(tier, "source_label", "") or LABEL_ASSUME)
