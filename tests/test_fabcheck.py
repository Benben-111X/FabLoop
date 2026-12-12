"""按板厂规则自查：本地能不能自己算出「官方会判它超差」。

这块的价值全在「测量值 + 差多少」——官方 DRC 只给规则名和图元 ID，
不给数值，所以修之前必须自己算一遍。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from model import fabcheck, rules

ROOT = Path(__file__).resolve().parent.parent


def _rules():
    return rules.from_doc(json.loads((ROOT / "cases" / "demo_fab" / "rules.json")
                                     .read_text(encoding="utf-8")))


def test_track_below_fab_floor_is_reported():
    """0.1016 过了基准档 0.100，但板厂要 0.127 —— 这一条是那次的现场。"""
    items = fabcheck.check([{"name": "N12", "min_width_mm": 0.1016}], _rules())
    assert len(items) == 1
    it = items[0]
    assert it.code == "fab_track_below"
    assert it.measured_mm == pytest.approx(0.1016)
    assert it.required_mm == pytest.approx(0.127)
    assert "0.127" in it.detail


def test_drill_below_fab_min_is_serious_and_explains_why():
    """孔径 0.254 低于最小钻孔 0.300：这不是「孔环偏小」，是钻不出来。

    措辞必须点出「加外径没有用」，否则人会去加外径，改完还是红。
    """
    items = fabcheck.check([{"name": "N12", "via_drill_mm": 0.254,
                             "min_ring_mm": 0.127}], _rules())
    codes = {i.code for i in items}
    assert "fab_drill_below" in codes
    drill = [i for i in items if i.code == "fab_drill_below"][0]
    assert drill.severity == fabcheck.SEV_SERIOUS
    assert "钻不出来" in drill.detail
    assert "加外径没有用" in drill.detail


def test_compliant_board_produces_nothing():
    items = fabcheck.check([{"name": "N1", "min_width_mm": 0.2,
                             "via_drill_mm": 0.3, "min_ring_mm": 0.15}], _rules())
    assert items == []


def test_without_rules_nothing_is_invented():
    """没有规则集时不许凭空造下限 —— 空表就是空表。"""
    assert fabcheck.check([{"name": "N1", "min_width_mm": 0.01}], rules.FabRules()) == []


def test_summary_carries_rule_source_and_counts():
    doc = fabcheck.summarize(
        fabcheck.check([{"name": "N12", "min_width_mm": 0.05}], _rules()), _rules())
    assert doc["source"] == "JLCPCB Capability(Two Layers Board)"
    assert doc["counts"]["serious"] + doc["counts"]["notice"] == 1
    assert "不是官方判定" in doc["_note"]
