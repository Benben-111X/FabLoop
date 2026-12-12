"""
E6 打板实测对照的测试。

这一层最容易出的错不是算错数，而是**用不够格的量具给出一个看起来很确定的结论**。
所以钉住下面四件事：

1. **量具不够格就不给 pass**：环宽 0.02 mm 的阈值配 ±0.015 mm 的显微镜，
   必须输出 `cannot_resolve`，不能输出「通过」。换切片（±0.005）才可判。
2. **没测 ≠ 合格**：`measurements.json` 留空时全部输出 `unresolved`，
   且 `summarize().conclusive` 为 False、CLI 退出码 3。
3. **单一变量可证**：A/B 两份 `extract.json` 的实质差异必须能收敛到一处改动。
   这条如果松了，「对照表」就退化成「两块不一样的板」。
4. **到最近板边**不能退化成 `min(x, y)` —— 那会把右上角的孔算成离谱的值。

测试里出现的实测数字一律是**合成值**（标注 synthetic），只用于验证判定逻辑，
不代表任何真实板子的测量结果。真实测量在 `cases/*/measurements.json`，到货后人工填。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import bench                       # noqa: E402
from tools import bench as bench_cli          # noqa: E402

ASIS = ROOT / "cases" / "ab_asis"
FIXED = ROOT / "cases" / "ab_fixed"


def load(case: Path) -> tuple[dict, dict]:
    return (bench.load_json(case / "extract.json"),
            bench.load_json(case / "design.json"))


def items_of(case: Path):
    e, d = load(case)
    return bench.build_items(e, d)


# ==========================================================================
# 1. 测量项：14 项，设计/预测两侧都要有值
# ==========================================================================

def test_items_cover_design_and_prediction():
    items = items_of(ASIS)
    assert len(items) == 14
    keys = {i.key for i in items}
    assert {"board_width", "board_height", "board_thickness",
            "mount_hole_drill", "mount_hole_inset",
            "trace_width_PH_U", "via_drill_N12", "ring_N12"} <= keys
    # 预测值全部来自抽取结果；缺任何一项都说明 E1~E5 有退化
    assert all(i.predicted_mm is not None for i in items), \
        [i.key for i in items if i.predicted_mm is None]
    assert all(i.design_mm is not None for i in items), \
        [i.key for i in items if i.design_mm is None]


def test_prediction_matches_design_on_all_but_known_quantisation():
    """工具抽出来的值和造板时的设计值应当几乎相等。

    唯一允许的系统性差异是焊盘尺寸被量化到 0.1 mil（6.0 mm -> 5.9995 mm），
    那是平台行为，不是抽取错。这里只查「预测 vs 设计」，不需要打板。
    """
    for case in (ASIS, FIXED):
        for it in items_of(case):
            if it.kind == "mount_hole_inset":
                continue          # 设计给的是 inset，与抽取的最近边距口径不同，见下条
            assert abs(it.predicted_mm - it.design_mm) < 1e-3, \
                f"{case.name}/{it.key}: 预测 {it.predicted_mm} vs 设计 {it.design_mm}"


def test_mount_hole_inset_is_distance_to_nearest_edge():
    """回归：曾经用 min(x, y) 算「到板边」，右上角的孔得到 44.99 mm，均值 15 mm。

    正确口径是 min(x, W-x, y, H-y)。设计 inset 是 5 mm，四个孔应当都在 5 mm 附近。
    """
    inset = next(i for i in items_of(ASIS) if i.key == "mount_hole_inset")
    assert inset.predicted_mm == pytest.approx(5.0, abs=0.01)


# ==========================================================================
# 2. 量具不够格：必须 cannot_resolve，不许 pass
# ==========================================================================

def test_ring_is_not_resolvable_with_microscope():
    """环宽 0.127 mm，阈值 0.020 mm，显微镜 ±0.015 mm -> TUR 1.33。

    这时哪怕实测值「刚好等于预测值」，也只能说「差得看不出来」，不能说「一致」。
    """
    ring = next(i for i in items_of(ASIS) if i.key == "ring_N12")
    assert ring.tur < bench.TUR_MARGINAL
    r = bench.judge(ring, ring.predicted_mm, n=3, instrument_key="micro")
    assert r.verdict == "cannot_resolve"
    assert "TUR" in r.reason
    assert "切片" in r.reason          # 要说清补法，不能只说判不了


def test_ring_becomes_judgeable_with_cross_section():
    """换成切片（±0.005 mm）后 TUR = 4，同一项就判得了 —— 说明卡住的是量具，不是逻辑。"""
    ring = next(i for i in items_of(ASIS) if i.key == "ring_N12")
    r = bench.judge(ring, ring.predicted_mm + 0.001, n=1, instrument_key="cross_section")
    assert r.item.instrument.key == "cross_section"
    assert r.verdict == "pass"
    r2 = bench.judge(ring, ring.predicted_mm + 0.05, n=1, instrument_key="cross_section")
    assert r2.verdict == "fail"


def test_board_dims_are_resolvable_with_caliper():
    for key in ("board_width", "board_height", "board_thickness"):
        it = next(i for i in items_of(ASIS) if i.key == key)
        assert it.tur >= bench.TUR_OK, f"{key} TUR={it.tur}"


# ==========================================================================
# 3. 判定：pass / fail / unresolved
# ==========================================================================

def test_within_tolerance_passes_and_beyond_fails():
    it = next(i for i in items_of(ASIS) if i.key == "board_width")
    assert bench.judge(it, it.predicted_mm + 0.05).verdict == "pass"
    r = bench.judge(it, it.predicted_mm + 0.50)
    assert r.verdict == "fail"
    assert "超阈值" in r.reason


def test_empty_measurements_are_unresolved_not_pass():
    items = items_of(ASIS)
    measured = bench.load_json(ASIS / "measurements.json")
    results = bench.compare(items, measured)
    assert all(r.verdict == "unresolved" for r in results)
    s = bench.summarize(results)
    assert s.counts.get("pass", 0) == 0
    assert not s.conclusive
    assert s.ok            # 「没测」不是「失败」，但它也不是「通过」—— 见下一条


def test_unresolved_is_not_counted_as_failure_but_blocks_conclusion():
    """语义要精确：未测 => ok=True（没发现不一致） 且 conclusive=False（还没结论）。

    如果把它们混成一个布尔，报告就只能二选一：要么假装通过，要么假装失败。
    """
    items = items_of(ASIS)
    results = bench.compare(items, {"values": {}})
    s = bench.summarize(results)
    assert s.ok is True
    assert s.conclusive is False


# ==========================================================================
# 4. 单一变量证明
# ==========================================================================

def test_pair_diff_is_attributable_to_one_change():
    ea, _ = load(ASIS)
    eb, _ = load(FIXED)
    diffs = bench.pair_diff(ea, eb)
    assert len(diffs) == 15, [(d["path"], d["a"], d["b"]) for d in diffs]

    identity = [d for d in diffs if d["identity"]]
    real = [d for d in diffs if not d["identity"]]
    assert len(identity) == 3

    # 实质差异只准出现在这四个位置：环宽本身、预检结果、预检说明、DFM 警告文案。
    allowed = ("nets[", "dfm.precheck", "dfm.precheck_notes", "units.warnings")
    for d in real:
        assert d["path"].startswith(allowed), d["path"]

    # 环宽差异必须正好是 20 mil -> 22 mil 带来的 0.0254 mm
    ring = [d for d in diffs if d["path"] == "nets[2].min_ring_mm"]
    assert len(ring) == 1
    assert ring[0]["b"] - ring[0]["a"] == pytest.approx(0.0254, abs=1e-6)


def test_two_design_files_differ_only_in_n12_ring():
    _, da = load(ASIS)
    _, db = load(FIXED)
    fa, fb = bench.flatten(da), bench.flatten(db)
    diff = {k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k)}
    assert diff == {"case", "variant", "vias.N12.ring_mm"}, diff


# ==========================================================================
# 5. CLI 退出码
# ==========================================================================

def test_cli_exit_codes(tmp_path):
    assert bench_cli.main(["plan", "--case", str(ASIS), "--quiet"]) == bench_cli.EXIT_OK
    # 模板全空 -> 结论不完整
    assert bench_cli.main(["check", "--case", str(ASIS), "--quiet"]) == bench_cli.EXIT_INCOMPLETE

    # 合成数据：全对 -> 0
    items = items_of(ASIS)
    good = {"case": "ab_asis", "values": {
        i.key: {"value_mm": i.predicted_mm, "instrument": i.instrument.key, "n": 3}
        for i in items}}
    p = tmp_path / "m_ok.json"
    p.write_text(json.dumps(good), encoding="utf-8")
    assert bench_cli.main(["check", "--case", str(ASIS), "--measure", str(p),
                           "--quiet"]) == bench_cli.EXIT_INCOMPLETE   # 环宽仍判不了

    # 合成数据：故意让板框差 1 mm -> 有 fail -> 1
    bad = json.loads(json.dumps(good))
    bad["values"]["board_width"]["value_mm"] = items[0].predicted_mm + 1.0
    p2 = tmp_path / "m_bad.json"
    p2.write_text(json.dumps(bad), encoding="utf-8")
    assert bench_cli.main(["check", "--case", str(ASIS), "--measure", str(p2),
                           "--quiet"]) == bench_cli.EXIT_FAIL


def test_cli_missing_case_is_usage_error(tmp_path):
    assert bench_cli.main(["check", "--case", str(tmp_path / "nope"), "--quiet"]) \
        == bench_cli.EXIT_USAGE


# ==========================================================================
# 6. 渲染
# ==========================================================================

def test_markdown_states_incompleteness_at_the_bottom():
    items = items_of(ASIS)
    md = bench.to_markdown(bench.compare(items, {"values": {}}))
    assert "不是放行结论" in md
    assert "未测" in md


def test_tolerance_is_monotonic_in_nominal():
    for kind in ("board_width", "trace_width", "via_drill", "ring"):
        lo, _ = bench.tolerance_for(kind, 0.2)
        hi, _ = bench.tolerance_for(kind, 2.0)
        assert hi >= lo, kind


# ==========================================================================
# 7. 官方判定对照：四种结果，最要紧的是漏报
# ==========================================================================

def test_official_comparison_four_outcomes():
    ea, _ = load(ASIS)
    eb, _ = load(FIXED)

    none = bench.compare_official(ea, None)
    assert none.verdict == "unknown" and not none.checked

    # 我们拦了（A 版预检 1 条），板厂也拦 -> 一致
    agree = bench.compare_official(ea, {"checked_at": "2026-12-20", "flagged": True})
    assert agree.verdict == "agree_flag"

    # 我们拦了、板厂没拦 -> 误报（保守，不致命）
    fp = bench.compare_official(ea, {"checked_at": "2026-12-20", "flagged": False})
    assert fp.verdict == "false_positive"

    # B 版我们不拦，板厂也不拦 -> 一致
    ok = bench.compare_official(eb, {"checked_at": "2026-12-20", "flagged": False})
    assert ok.verdict == "agree_clear"

    # B 版我们不拦、板厂拦了 -> 漏报，这是最严重的一种
    fn = bench.compare_official(eb, {"checked_at": "2026-12-20", "flagged": True})
    assert fn.verdict == "false_negative"
    assert "漏报" in bench.OFFICIAL_LABEL["false_negative"]


def test_unchecked_official_is_not_rendered_as_cleared(tmp_path):
    """没上传时不能写成「没拦」——那会被读成「查过了、没问题」。

    这条走 CLI 全文，因为问题出在**渲染**而不是判定：状态本身是 unknown，
    是渲染层把它写成了「没拦」。
    """
    extract_doc, _ = load(ASIS)
    items = bench.build_items(extract_doc, bench.load_json(ASIS / "design.json"))
    empty = tmp_path / "m.json"
    empty.write_text(json.dumps({"values": {}}), encoding="utf-8")

    report = tmp_path / "bench_report.md"
    # cmd_check 写的是 <case>/bench_report.md，这里直接看渲染结果
    text = bench.to_markdown(bench.compare(items, {"values": {}}))
    assert "未测" in text                                  # 测量侧
    oc = bench.compare_official(extract_doc, None)
    assert oc.verdict == "unknown" and not oc.checked

    out_dir = tmp_path / "bench"
    assert bench_cli.main(["check", "--case", str(ASIS), "--out-dir", str(out_dir),
                           "--quiet"]) == bench_cli.EXIT_INCOMPLETE
    rendered = (out_dir / "ab_asis" / "bench_report.md").read_text(encoding="utf-8")
    assert "板厂下单页：**未做**" in rendered
    assert not report.exists()


# ==========================================================================
# 8. 成本对照的翻转点必须真实存在
# ==========================================================================

def test_cost_breakeven_is_4_86_hours():
    """「改版图更省」这句话有翻转点，不是无条件成立。

    改版图侧成本 = 工时 × ¥150/h，升档侧 ¥729 固定，所以 729/150 = 4.86 h 追平。
    文档里引用了这个数，测试就把它钉住 —— 档位表一改，这里会先红。
    """
    from tools import ab_cost
    cost = ab_cost.fl.CostModel()
    tiers = ab_cost.fl.load_tiers(ab_cost.TIERS)

    def delta(hours: float) -> float:
        v = ab_cost.ring_violation(0.127, 0.13, hours)
        up = ab_cost.fl.baseline_all_upgrade([v], tiers, cost)
        rp = ab_cost.fl.baseline_all_repair([v], tiers, cost)
        return up.joint() - rp.joint()

    assert delta(0.2) == pytest.approx(699, abs=1)
    assert delta(4.86) == pytest.approx(0, abs=2)
    assert delta(6) < 0, "工时够长时改版图反而更贵，结论会翻"


# ==========================================================================
# 8. 成本对照的翻转点必须真实存在
# ==========================================================================

def test_cost_breakeven_is_4_86_hours():
    """「改版图更省」这句话有翻转点，不是无条件成立。

    改版图侧成本 = 工时 × ¥150/h，升档侧 ¥729 固定，所以 729/150 = 4.86 h 追平。
    文档里引用了这个数，测试就把它钉住 —— 档位表一改，这里会先红。
    """
    from tools import ab_cost
    cost = ab_cost.fl.CostModel()
    tiers = ab_cost.fl.load_tiers(ab_cost.TIERS)

    def delta(hours: float) -> float:
        v = ab_cost.ring_violation(0.127, 0.13, hours)
        up = ab_cost.fl.baseline_all_upgrade([v], tiers, cost)
        rp = ab_cost.fl.baseline_all_repair([v], tiers, cost)
        return up.joint() - rp.joint()

    assert delta(0.2) == pytest.approx(699, abs=1)
    assert delta(4.86) == pytest.approx(0, abs=2)
    assert delta(6) < 0, "工时够长时改版图反而更贵，结论会翻"
