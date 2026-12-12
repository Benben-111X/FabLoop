"""
双账本成本内核校验 / tests for model/factory_ledger.py

这里每一条测试都对应报告里会被专家追问的一句话。
不是覆盖率凑数，是「答辩预案的代码化」。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model import factory_ledger as fl  # noqa: E402

CASE = Path(__file__).resolve().parents[1] / "cases" / "demo_3ph_motor"


# --------------------------------------------------------------------------
# 夹具
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def tiers():
    return fl.load_tiers(Path(__file__).resolve().parents[1] / "data" / "process_tiers.json")


@pytest.fixture(scope="module")
def violations():
    return fl.load_violations(CASE / "dfm_issues.json")


@pytest.fixture(scope="module")
def cost():
    return fl.CostModel(labor_rate_cny_h=150.0, quantity=5)


# --------------------------------------------------------------------------
# 铁律：不增删违规
# --------------------------------------------------------------------------

def test_violation_count_matches_official_issues():
    """
    采信层铁律：我方不得新增或删除任何一条官方违规。
    这条测试是「只加标签不增删违规」的机器化验证。
    """
    import json
    raw = json.loads((CASE / "dfm_issues.json").read_text(encoding="utf-8"))
    loaded = fl.load_violations(CASE / "dfm_issues.json")
    assert len(loaded) == len(raw["issues"])
    assert [v.official.get("globalIndex") for v in loaded] == \
           [it["globalIndex"] for it in raw["issues"]]


def test_official_fields_preserved_verbatim(violations):
    """官方字段必须原样保留，不得被我方逻辑改写。"""
    v = violations[0]
    assert v.official["ruleName"] == "SolderMaskBridgeWidth"
    assert v.official["globalIndex"] == 0
    assert v.official["position"] == [18.42, 26.71]
    assert "fabloop" not in v.official


# --------------------------------------------------------------------------
# 档位覆盖逻辑
# --------------------------------------------------------------------------

def test_tier_covers_when_measured_equals_capability(violations, tiers):
    """边界：实测值恰好等于档位能力时，应判为可通过（含等号）。"""
    t1 = next(t for t in tiers if t.id == "T1_fine")
    v = next(v for v in violations if v.id == "V1")   # 实测 0.080，T1 能力 0.075
    assert v.measured_mm == pytest.approx(0.08)
    assert t1.capability["mask_bridge_mm"] == pytest.approx(0.075)
    assert t1.covers(v) is True

    t0 = next(t for t in tiers if t.id == "T0_standard")
    assert t0.covers(v) is False    # 0.080 < 0.100，标准档盖不住


def test_tier_never_covers_sizeless_rule(violations, tiers):
    """丝印压焊盘没有尺寸参数，任何档位都覆盖不了 —— 只能手修。"""
    v = next(v for v in violations if v.id == "V3")
    assert v.capability_key == ""
    assert not any(t.covers(v) for t in tiers)


def test_capability_boundary_strictness():
    """
    覆盖判断必须是「实测 >= 能力」，不能写成「>」。
    0.075 的实测值落在 0.075 能力档上应当通过。
    """
    v = fl.Violation(id="X", rule="R", severity="general",
                     capability_key="pad_spacing_mm", measured_mm=0.075)
    t = fl.ProcessTier(id="T", name="T", surcharge_cny=0,
                       capability={"pad_spacing_mm": 0.075})
    assert t.covers(v) is True


# --------------------------------------------------------------------------
# 硬约束：严重违例不可接受
# --------------------------------------------------------------------------

def test_serious_violation_never_accepted(violations, tiers, cost):
    """严重违例在所有档位下都不得出现 accept 决策。"""
    for t in tiers:
        plan = fl.plan_for_tier(violations, t, cost)
        for d in plan.decisions:
            if d.violation_id == "V1":
                assert d.action in ("repair", "covered", "manual"), \
                    f"{t.id} 下 V1 被判定为 {d.action}，违反硬约束"


def test_serious_without_repair_path_goes_manual(cost):
    """严重且不可修复 -> manual，方案标记为未闭合。"""
    v = fl.Violation(id="VX", rule="R", severity="serious", repair_hours=None)
    t = fl.ProcessTier(id="T", name="T", surcharge_cny=0)
    plan = fl.plan_for_tier([v], t, cost)
    assert plan.decisions[0].action == "manual"
    assert plan.complete is False


# --------------------------------------------------------------------------
# 混合解：三态并存
# --------------------------------------------------------------------------

def test_recommended_plan_is_mixed(violations, tiers, cost):
    """
    推荐解必须是混合解（覆盖 + 修复 + 接受同时存在）。
    若退化成「全修」或「全升档」，说明双账本没有真正起作用。
    """
    plan = fl.recommend(fl.enumerate_plans(violations, tiers, cost))
    assert plan.tier.id == "T1_fine"
    assert plan.count("covered") == 2      # V1 阻焊桥、V2 焊盘间距
    assert plan.count("repair") >= 1       # V3 丝印（必须手修）
    assert plan.count("accept") >= 1       # 至少一条判为可接受风险


def test_accept_only_when_cheaper_than_repair(violations, tiers, cost):
    """被接受的那条，其接受期望成本必须真的低于修复成本。"""
    plan = fl.recommend(fl.enumerate_plans(violations, tiers, cost))
    for d in plan.decisions:
        if d.action != "accept":
            continue
        v = next(x for x in violations if x.id == d.violation_id)
        acc_c, acc_f = v.accept_cost(cost)
        assert acc_c + acc_f < v.repair_cost(cost), \
            f"{d.violation_id} 接受代价 {acc_c + acc_f:.0f} 竟不低于修复 {v.repair_cost(cost):.0f}"


# --------------------------------------------------------------------------
# AC-07：优于两条基线（皇冠指标）
# --------------------------------------------------------------------------

def test_ac07_beats_both_baselines(violations, tiers, cost):
    """
    AC-07：推荐方案的联合代价必须同时小于
      基线A（不升档全改版图）
      基线B（直接升到最高档）
    这是整份验收表的皇冠，也是金奖与银奖的分界。
    """
    rec = fl.recommend(fl.enumerate_plans(violations, tiers, cost))
    a = fl.baseline_all_repair(violations, tiers, cost)
    b = fl.baseline_all_upgrade(violations, tiers, cost)

    assert rec.joint() < a.joint(), f"推荐 {rec.joint():.0f} 未优于全改版图 {a.joint():.0f}"
    assert rec.joint() < b.joint(), f"推荐 {rec.joint():.0f} 未优于全升档 {b.joint():.0f}"

    # 而且必须是「显著」优，不是小数点上赢
    assert rec.joint() < a.joint() * 0.8
    assert rec.joint() < b.joint() * 0.9


def test_baseline_all_repair_has_no_tier_surcharge(violations, tiers, cost):
    a = fl.baseline_all_repair(violations, tiers, cost)
    assert a.tier.surcharge_cny == 0
    assert a.factory_cny == 0.0            # 全改版图，板厂侧无额外成本
    assert a.count("repair") == len(violations)


# --------------------------------------------------------------------------
# 帕累托前沿
# --------------------------------------------------------------------------

def test_pareto_front_excludes_dominated(violations, tiers, cost):
    plans = fl.enumerate_plans(violations, tiers, cost)
    front = fl.pareto_front(plans)
    for p in front:
        for q in front:
            if p is q:
                continue
            # front 内不允许存在支配关系
            dominated = (q.customer_cny <= p.customer_cny and q.factory_cny <= p.factory_cny
                         and (q.customer_cny < p.customer_cny or q.factory_cny < p.factory_cny))
            assert not dominated, f"{p.key} 被 {q.key} 支配，不该出现在前沿"


def test_pareto_front_is_sorted_by_customer(violations, tiers, cost):
    front = fl.pareto_front(fl.enumerate_plans(violations, tiers, cost))
    costs = [p.customer_cny for p in front]
    assert costs == sorted(costs)


# --------------------------------------------------------------------------
# 双账本必须「真的分开」
# --------------------------------------------------------------------------

def test_lambda_shifts_recommendation(violations, tiers, cost):
    """
    若 lambda 从「只看板厂」扫到「只看客户」，推荐档位必须发生迁移。
    始终不变 = 其中一本账没起作用，双账本名不副实。
    """
    seen = fl.sensitivity_lambda(violations, tiers, cost, [0.0, 1.0, 1e4])
    keys = [p.tier.id for _, p in seen]
    assert len(set(keys)) >= 2, f"lambda 扫过三个量级，推荐始终是 {keys[0]}，账本未分离"

    # 只看板厂 -> 选板厂最省的档位
    _, factory_first = seen[0]
    # 只看客户 -> 选客户最省的档位
    _, customer_first = seen[-1]
    assert factory_first.customer_cny >= customer_first.customer_cny
    assert factory_first.factory_cny <= customer_first.factory_cny


def test_factory_cost_breakdown_is_explainable(tiers):
    """板厂侧成本必须能拆成换线 / 单位 / 良率三项，不能是个魔数。"""
    t = next(x for x in tiers if x.id == "T2_advanced")
    qty = 5
    expected = (t.changeover_cny + t.unit_penalty_cny * qty
                + (-t.yield_delta_pp) / 100 * qty * t.scrap_value_cny)
    assert t.factory_cost(qty) == pytest.approx(expected)


def test_baseline_tier_has_zero_factory_cost(tiers):
    t0 = next(t for t in tiers if t.is_baseline)
    assert t0.factory_cost(5) == 0.0


# --------------------------------------------------------------------------
# 金额可加性
# --------------------------------------------------------------------------

def test_plan_totals_are_additive(violations, tiers, cost):
    """
    方案总额必须等于「档位加价 + 整板固定板厂成本 + 各条决策之和」，
    不允许出现隐藏项 —— 也不允许漏掉档位自身的板厂侧成本。
    """
    for t in tiers:
        p = fl.plan_for_tier(violations, t, cost)
        assert p.factory_overhead_cny == pytest.approx(t.factory_cost(cost.quantity))
        assert p.customer_cny == pytest.approx(
            t.surcharge_cny + sum(d.customer_cny for d in p.decisions))
        assert p.factory_cny == pytest.approx(
            p.factory_overhead_cny + sum(d.factory_cny for d in p.decisions))


def test_hours_convert_back_to_money(violations, tiers, cost):
    """报告里「若干小时」和金额必须能互相还原，否则口径不一致。"""
    p = fl.recommend(fl.enumerate_plans(violations, tiers, cost))
    hours = p.hours(cost)
    money = sum(d.customer_cny for d in p.decisions if d.action == "repair")
    assert money == pytest.approx(hours * cost.labor_rate_cny_h)


def test_estimate_notice_present():
    """诚实声明必须在代码里，不能只写在文档里。"""
    assert "量级估算" in fl.ESTIMATE_NOTICE
    assert "相对排序" in fl.ESTIMATE_NOTICE
