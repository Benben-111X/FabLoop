"""
豁免簿的测试重点不是「能存能读」，而是**它失效的方式**。

豁免的每一种失效都是静默的：错位、过期、被悄悄覆盖、匹配不到 ——
全都不会报错，只会让一处真实风险从报告里消失。所以下面每一组测试，
对应的是「一种会让人误以为板子干净」的具体情形。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from model import waiver as wv


def official(rule="SolderMaskBridgeWidth", pos=(18.42, 26.71),
             layers=("TopSolderMask",), **extra) -> dict:
    d = {"ruleName": rule, "layerIds": list(layers), "position": list(pos) if pos else None,
         "obj1": "pad_1024", "obj2": "pad_1025"}
    d.update(extra)
    return d


def make(fp=None, **kw) -> wv.Waiver:
    base = dict(fingerprint=fp or "a" * 16,
                reason="试产批次客户书面指定接受，量产前必改",
                signer="王瑾瑞", date="2026-12-12", expires="2027-06-30")
    base.update(kw)
    return wv.Waiver(**base)


# --------------------------------------------------------------------------
# 指纹：为什么不能绑序号
# --------------------------------------------------------------------------

def test_same_geometry_same_fingerprint():
    assert wv.fingerprint_of(official())[0] == wv.fingerprint_of(official())[0]


def test_fingerprint_independent_of_violation_index():
    """
    最关键的失效模式：板上加一个过孔，V1 变 V2。
    指纹只读官方几何字段，与序号/文件顺序无关。
    """
    a = official(extra_field="whatever")
    b = {k: v for k, v in official().items() if k != "extra_field"}
    assert wv.fingerprint_of(a)[0] == wv.fingerprint_of(b)[0]


def test_fingerprint_independent_of_layer_order():
    a = wv.fingerprint_of(official(layers=("TopLayer", "BottomLayer")))[0]
    b = wv.fingerprint_of(official(layers=("BottomLayer", "TopLayer")))[0]
    assert a == b


def test_fingerprint_ignores_small_shift_within_quantum():
    """位移小于量化格（0.1mm）视为同一位置 —— 避免微小改动让豁免全部失效。"""
    a = wv.fingerprint_of(official(pos=(18.42, 26.71)))[0]
    b = wv.fingerprint_of(official(pos=(18.44, 26.72)))[0]
    assert a == b


def test_fingerprint_changes_when_position_moves():
    """位移超过量化格视为换了位置，需重新确认 —— 宁可多问一次。"""
    a = wv.fingerprint_of(official(pos=(18.42, 26.71)))[0]
    b = wv.fingerprint_of(official(pos=(19.42, 26.71)))[0]
    assert a != b


def test_fingerprint_changes_across_rules_and_layers():
    assert (wv.fingerprint_of(official(rule="A"))[0]
            != wv.fingerprint_of(official(rule="B"))[0])
    assert (wv.fingerprint_of(official(layers=("TopLayer",)))[0]
            != wv.fingerprint_of(official(layers=("BottomLayer",)))[0])


def test_fingerprint_ignores_measured_value():
    """
    实测值不参与指纹：从 0.08 改到 0.075 仍不合格时，
    应该是同一条豁免继续有效，而不是「一条失效 + 一条新增」。
    """
    a = wv.fingerprint_of(official(measured=0.08))[0]
    b = wv.fingerprint_of(official(measured=0.075))[0]
    assert a == b


def test_fingerprint_degrades_to_object_then_rule():
    fp_obj, basis_obj = wv.fingerprint_of(official(pos=None))
    assert basis_obj == "object"
    fp_rule, basis_rule = wv.fingerprint_of({"ruleName": "X", "obj1": None, "obj2": None})
    assert basis_rule == "rule"
    assert fp_obj and fp_rule


def test_unreliable_basis_refuses_to_sign():
    """依据不可靠时必须拒绝签署，而不是造一条会覆盖整条规则的豁免。"""
    with pytest.raises(ValueError, match="定位依据不可靠"):
        wv.make_waiver({"ruleName": "X", "obj1": None, "obj2": None}, "X",
                       reason="理由理由理由理由", signer="王瑾瑞")


# --------------------------------------------------------------------------
# 校验：没署名 / 没理由 / 没过期日，全部拒绝
# --------------------------------------------------------------------------

def _book(tmp_path: Path, waivers: list[dict]) -> wv.WaiverBook:
    p = tmp_path / "waiver.json"
    p.write_text(json.dumps({"schema": wv.SCHEMA_ID, "waivers": waivers},
                            ensure_ascii=False), encoding="utf-8")
    return wv.WaiverBook.load(p)


def test_valid_waiver_has_no_problems(tmp_path):
    b = _book(tmp_path, [make().to_dict()])
    assert b.problems == []
    assert b.error_free


def test_missing_signer_is_an_error(tmp_path):
    b = _book(tmp_path, [make(signer="").to_dict()])
    assert any(p.code == "missing_signer" for p in b.problems)
    assert not b.error_free


def test_placeholder_reason_is_an_error(tmp_path):
    for reason in ("ok", "n/a", "test", "免"):
        b = _book(tmp_path, [make(reason=reason).to_dict()])
        assert any(p.code == "reason_too_short" for p in b.problems), reason


def test_missing_date_is_an_error(tmp_path):
    b = _book(tmp_path, [make(date="").to_dict()])
    assert any(p.code == "missing_date" for p in b.problems)


def test_serious_waiver_must_have_expiry(tmp_path):
    """严重项永久豁免 = 永久不修。这条必须在数据层就挡住。"""
    b = _book(tmp_path, [make(expires="", severity_hint="serious").to_dict()])
    assert any(p.code == "serious_without_expiry" for p in b.problems)


def test_general_waiver_may_omit_expiry(tmp_path):
    b = _book(tmp_path, [make(expires="", severity_hint="general").to_dict()])
    assert b.problems == []


def test_expiry_before_signing_is_an_error(tmp_path):
    b = _book(tmp_path, [make(date="2026-12-12", expires="2026-01-01").to_dict()])
    assert any(p.code == "expiry_before_date" for p in b.problems)


def test_expired_waiver_reports_expired(tmp_path):
    past = (date.today() - timedelta(days=30)).isoformat()
    signed = (date.today() - timedelta(days=365)).isoformat()
    b = _book(tmp_path, [make(date=signed, expires=past).to_dict()])
    assert any(p.code == "expired" for p in b.problems)
    assert not b.error_free


def test_duplicate_fingerprint_reported_once(tmp_path):
    w = make().to_dict()
    b = _book(tmp_path, [w, dict(w, signer="李四")])
    dups = [p for p in b.problems if p.code == "duplicate_fingerprint"]
    assert len(dups) == 1


def test_unreadable_file_does_not_crash_and_is_not_trusted(tmp_path):
    """文件坏了必须报错且一条都不采信 —— 采信一半比不采信更危险。"""
    p = tmp_path / "waiver.json"
    p.write_text("{ 这不是 json", encoding="utf-8")
    b = wv.WaiverBook.load(p)
    assert not b.error_free
    assert len(b) == 0


def test_missing_file_is_simply_empty(tmp_path):
    b = wv.WaiverBook.load(tmp_path / "nope.json")
    assert len(b) == 0
    assert b.problems == []


# --------------------------------------------------------------------------
# 匹配：四类「匹配上了但不生效」
# --------------------------------------------------------------------------

class FakeViolation:
    def __init__(self, vid, off, rule, severity="serious"):
        self.id, self.official, self.rule, self.severity = vid, off, rule, severity


def _book_with(ws: list[wv.Waiver]) -> wv.WaiverBook:
    return wv.WaiverBook(ws)


def test_match_applies_to_right_violation():
    off = official()
    fp = wv.fingerprint_of(off)[0]
    v = FakeViolation("V1", off, "SolderMaskBridgeWidth")
    res = _book_with([make(fp=fp, severity_hint="serious")]).match([v])
    assert res.applied == {"V1": res.applied["V1"]}
    assert not res.stale


def test_stale_waiver_is_detected():
    """匹配不到任何违例 = 豁免可能已经修好，也可能板子改过。必须报出来。"""
    v = FakeViolation("V1", official(), "SolderMaskBridgeWidth")
    res = _book_with([make(fp="deadbeef" * 2, severity_hint="serious")]).match([v])
    assert len(res.stale) == 1
    assert res.applied == {}


def test_expired_waiver_does_not_apply():
    past = (date.today() - timedelta(days=1)).isoformat()
    off = official()
    fp = wv.fingerprint_of(off)[0]
    v = FakeViolation("V1", off, "SolderMaskBridgeWidth")
    res = _book_with([make(fp=fp, expires=past, severity_hint="serious")]).match([v])
    assert res.applied == {}
    assert len(res.expired) == 1


def test_escalated_severity_does_not_apply():
    """
    签署时是一般项，现在成了严重项 —— 前提变了，必须重新签。
    放过的代价：一条严重短路风险被一份「外观问题」的理由放行。
    """
    off = official()
    fp = wv.fingerprint_of(off)[0]
    v = FakeViolation("V1", off, "SolderMaskBridgeWidth", severity="serious")
    res = _book_with([make(fp=fp, severity_hint="general")]).match([v])
    assert res.applied == {}
    assert len(res.escalated) == 1


def test_scope_mismatch_does_not_apply():
    off = official()
    fp = wv.fingerprint_of(off)[0]
    v = FakeViolation("V1", off, "SolderMaskBridgeWidth")
    w = make(fp=fp, severity_hint="serious", scope={"board_rev": "rev9"})
    res = _book_with([w]).match([v], board_rev="rev1")
    assert res.applied == {}
    assert len(res.scope_skipped) == 1


def test_scope_unknown_board_does_not_apply():
    """「不知道是哪块板」不等于「就是这块板」。"""
    off = official()
    fp = wv.fingerprint_of(off)[0]
    v = FakeViolation("V1", off, "SolderMaskBridgeWidth")
    w = make(fp=fp, severity_hint="serious", scope={"board_rev": "rev1"})
    res = _book_with([w]).match([v], board_rev="")
    assert res.applied == {}
    assert len(res.scope_skipped) == 1


def test_scope_match_applies():
    off = official()
    fp = wv.fingerprint_of(off)[0]
    v = FakeViolation("V1", off, "SolderMaskBridgeWidth")
    w = make(fp=fp, severity_hint="serious", scope={"board_rev": "rev1"})
    res = _book_with([w]).match([v], board_rev="rev1")
    assert "V1" in res.applied


# --------------------------------------------------------------------------
# 维护
# --------------------------------------------------------------------------

def test_add_overrides_same_fingerprint():
    off = official()
    fp = wv.fingerprint_of(off)[0]
    b = _book_with([make(fp=fp, signer="旧人")])
    b.add(make(fp=fp, signer="新人"))
    assert len(b) == 1
    assert b.get(fp).signer == "新人"


def test_remove_and_save_roundtrip(tmp_path):
    off = official()
    fp = wv.fingerprint_of(off)[0]
    b = _book_with([make(fp=fp, severity_hint="serious")])
    p = b.save(tmp_path / "w.json")
    again = wv.WaiverBook.load(p)
    assert len(again) == 1
    assert again.get(fp).reason == b.get(fp).reason
    assert again.error_free
    assert again.remove(fp) is True
    assert len(again) == 0


def test_days_left_and_audit_line():
    w = make(expires=(date.today() + timedelta(days=10)).isoformat(),
             severity_hint="serious")
    assert w.days_left() == 10
    assert "剩 10 天" in w.audit_line()
