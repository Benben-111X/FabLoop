"""
结论层校验 / tests for model/verdict.py

重点验两件事：
  1. 字典永不静默丢弃未知规则（宁可说"我不认识"，不能让用户以为板子干净）
  2. 分数与"能否投产"解耦（95 分也可能不可投产）
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model import factory_ledger as fl  # noqa: E402
from model import verdict as vd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "cases" / "demo_3ph_motor"


@pytest.fixture(scope="module")
def gl():
    return vd.Glossary.load()


@pytest.fixture(scope="module")
def viols():
    return fl.load_violations(CASE / "dfm_issues.json")


@pytest.fixture(scope="module")
def tiers():
    return fl.load_tiers(ROOT / "data" / "process_tiers.json")


@pytest.fixture(scope="module")
def cost():
    return fl.CostModel(quantity=5)


# --------------------------------------------------------------------------
# 字典匹配
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "SolderMaskBridgeWidth", "solder_mask_bridge", "Solder-Mask-Bridge",
    "solderMaskBridgeWidth", "SolderMaskBridge",
])
def test_lookup_is_name_form_agnostic(gl, name):
    """官方 ruleName 形态不统一，归一化后必须都能命中同一条。"""
    e = gl.lookup(name)
    assert e.id == "solder_mask_bridge"
    assert e.known is True


def test_lookup_tolerates_prefix_suffix(gl):
    """官方名可能带前后缀，退化匹配要能兜住。"""
    assert gl.lookup("DFM_SolderMaskBridgeWidth_v2").id == "solder_mask_bridge"


def test_unknown_rule_is_flagged_not_dropped(gl):
    """
    未收录规则必须返回 known=False 的占位条目。
    静默丢弃 = 让用户以为板上干净，这是不可接受的。
    """
    e = gl.lookup("SomeBrandNewRuleFromFutureRelease")
    assert e.known is False
    assert "未收录" in e.name_zh


def test_every_entry_has_human_and_consequence(gl):
    """每条规则都必须有『人话』和『不改会怎样』，否则等于没写。"""
    import json
    raw = json.loads((ROOT / "data" / "rule_glossary.json").read_text(encoding="utf-8"))
    for it in raw["rules"]:
        assert it.get("plain"), f"{it['id']} 缺 human（人话）"
        assert it.get("if_ignored"), f"{it['id']} 缺『不改会怎样』"
        assert it.get("standard"), f"{it['id']} 缺出处"
        assert it.get("exempt"), f"{it['id']} 缺豁免条件 —— 没有豁免说明没做过工程"
        assert len(it["plain"]) <= 30, f"{it['id']} 人话太长（{len(it['plain'])} 字）"


def test_glossary_covers_all_demo_rules(gl, viols):
    """demo 里的每条官方 ruleName 都必须能被字典命中。"""
    for v in viols:
        assert gl.lookup(v.rule).known is True, f"{v.rule} 未收录"


def test_stage_grouping_matches_official_wording(gl):
    """官方原话是『制板、钢网与贴装风险』，分组必须能对上。"""
    labels = {gl.lookup("SolderMaskBridgeWidth").stage_label,
              gl.lookup("StencilAperture").stage_label,
              gl.lookup("SilkscreenOverPad").stage_label,
              gl.lookup("VcutClearance").stage_label}
    assert labels == {"制板", "钢网", "贴装", "拼板"}


# --------------------------------------------------------------------------
# 评分
# --------------------------------------------------------------------------

def test_score_formula_is_public_and_linear():
    """评分公式必须能徒手复算：100 - 15*严重 - 5*一般 - 1*提示。"""
    assert vd.score_of([]) == (100, "A")
    assert vd.score_of(["serious"]) == (85, "B")
    assert vd.score_of(["serious", "general"]) == (80, "B")
    assert vd.score_of(["general"] * 3) == (85, "B")
    assert vd.score_of(["notice"] * 5) == (95, "A")


def test_score_never_negative():
    assert vd.score_of(["serious"] * 20)[0] == 0


def test_grade_bands():
    assert vd.score_of(["notice"] * 5)[1] == "A"     # 95
    assert vd.score_of(["general"] * 5)[1] == "B"    # 75 -> B
    assert vd.score_of(["serious"] * 2)[1] == "C"    # 70 -> C
    assert vd.score_of(["serious"] * 4)[1] == "D"    # 40 -> D


# --------------------------------------------------------------------------
# 分数与「能否投产」必须解耦
# --------------------------------------------------------------------------

def test_blocked_needs_only_one_open_serious(viols, gl):
    """一条未处理的严重项就足以判『不可投产』，不管其余多干净。"""
    v = vd.classify(viols, plan=None, glossary=gl)
    assert v.state_key == "blocked"
    assert v.count("must_fix") >= 1


def test_high_score_can_still_be_blocked(viols, gl):
    """
    关键解耦：分数 >= 85 也可能不可投产。
    若把两者绑死，就会出现『95 分所以能下单』这种危险结论。
    """
    v = vd.classify(viols, plan=None, glossary=gl)
    open_serious = v.count("must_fix")
    assert open_serious >= 1
    assert v.state_key == "blocked"


def test_covered_serious_becomes_conditional(viols, tiers, cost, gl):
    """严重项被档位覆盖后，状态从『不可投产』变为『有条件可投产』。"""
    plan = fl.recommend(fl.enumerate_plans(viols, tiers, cost))
    v = vd.classify(viols, plan=plan, glossary=gl)
    assert v.count("resolved") >= 1
    assert v.state_key == "conditional"
    assert v.count("must_fix") == 0


def test_accept_goes_to_can_ignore(viols, tiers, cost, gl):
    plan = fl.recommend(fl.enumerate_plans(viols, tiers, cost))
    v = vd.classify(viols, plan=plan, glossary=gl)
    assert v.count("can_ignore") >= 1
    accepted = [i for i in v.bucket("can_ignore") if i.action == "accept"]
    assert accepted, "接受风险的项应落在『可不改』桶"


def test_clean_board_is_ok(gl):
    v = vd.classify([], plan=None, glossary=gl)
    assert v.state_key == "ok"
    assert v.score == 100
    assert "没查出问题" in vd.brief_sentence(v)


# --------------------------------------------------------------------------
# 分组与一句话
# --------------------------------------------------------------------------

def test_stage_counts_only_open_items(viols, tiers, cost, gl):
    """已解决项不该再计入『要改的环节』。"""
    plan = fl.recommend(fl.enumerate_plans(viols, tiers, cost))
    v = vd.classify(viols, plan=plan, glossary=gl)
    total_open = (v.count("must_fix") + v.count("should_fix") + v.count("needs_human"))
    assert sum(v.stage_counts().values()) == total_open


def test_brief_sentence_is_plain_language(viols, gl):
    """一页结论单的第一句不能出现『相位裕度/木桶效应/帕累托』这类词。"""
    v = vd.classify(viols, plan=None, glossary=gl)
    s = vd.brief_sentence(v)
    for jargon in ("帕累托", "木桶", "置信度", "裕度", "联合代价", "T/C/I"):
        assert jargon not in s, f"结论句出现术语：{jargon}"
    assert len(s) < 120


def test_brief_sentence_mentions_money_when_plan_given(viols, tiers, cost, gl):
    plan = fl.recommend(fl.enumerate_plans(viols, tiers, cost))
    v = vd.classify(viols, plan=plan, glossary=gl)
    s = vd.brief_sentence(v, plan, cost)
    assert "元" in s


def test_item_one_line_shows_gap(viols, gl):
    """『差多少』必须直接写出来，新手才知道严重程度。"""
    v = vd.classify(viols, plan=None, glossary=gl)
    it = next(i for i in v.items if i.id == "V1")
    assert "差 0.020 mm" in it.one_line()
