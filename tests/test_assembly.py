"""
二维器件干涉的测试重点：**别把「没算」说成「没问题」。**

这类检查最容易犯的错不是算错，而是报告一张空表，读者以为「检查过了、没有干涉」。
所以这里断言四件事：

1. 三类问题（互压 / 压孔 / 出界）真的能被找出来，且分级不同
2. 数据不足时 ``available=false`` 并写明原因 —— 不是返回空列表
3. 单位与旋转：载荷是 mil、可能带 -90.00000000000001 这种残渣，包络必须照样算对
4. 结果可复现：同一份载荷两次分析逐字节一致（快照与比对都依赖这个）

守卫的是「结构干涉」这条对外承诺的下限：能算的那部分算准，算不了的明说。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model import assembly as asm  # noqa: E402
from model.units import from_mm  # noqa: E402

PAYLOAD_555 = ROOT / "tests" / "data" / "components_555_raw.json"


def _payload(comps: list[dict], pads: list[dict]) -> dict:
    return {"components": comps, "pads": pads}


def _comp(cid: str, desig: str, x_mil: float, y_mil: float, rot: float = 0,
          layer: int = 1) -> dict:
    return {"id": cid, "designator": desig, "x_mil": x_mil, "y_mil": y_mil,
            "rotation": rot, "layer": layer}


def _pad(pid: str, x_mil: float, y_mil: float, w_mil: float, h_mil: float,
         rot: float = 0, hole: dict | None = None) -> dict:
    return {"id": pid, "x_mil": x_mil, "y_mil": y_mil, "rotation": rot,
            "pad": ["RECT", w_mil, h_mil, 0], "hole": hole}


# --------------------------------------------------------------------------
# 三类问题
# --------------------------------------------------------------------------

def test_overlapping_footprints_are_reported():
    """两个件的焊盘包络相交 -> 一条 overlap，且只报一次（不重复计）。"""
    # 40 mil ≈ 1.016 mm 的焊盘，中心相距 20 mil → 必然相交
    p = _payload(
        [_comp("a", "R1", 0, 0), _comp("b", "R2", 20, 0)],
        [_pad("a1", 0, 0, 40, 40), _pad("b1", 20, 0, 40, 40)],
    )
    doc = asm.analyze(p)
    assert doc["available"] is True
    assert [c["kind"] for c in doc["conflicts"]] == ["overlap"]
    assert doc["conflicts"][0]["a"] == "R1" and doc["conflicts"][0]["b"] == "R2"
    assert doc["conflicts"][0]["severity"] == "needs_human"


def test_opposite_faces_do_not_collide():
    """一顶一底在二维上互相穿过是常态，不该报干涉。"""
    p = _payload(
        [_comp("a", "R1", 0, 0, layer=1), _comp("b", "R2", 20, 0, layer=12)],
        [_pad("a1", 0, 0, 40, 40), _pad("b1", 20, 0, 40, 40)],
    )
    assert asm.analyze(p)["conflicts"] == []


def test_part_on_mounting_hole_is_reported():
    """孔心落在焊盘包络里 -> hole；孔位来自 extract.json 的 mech.holes（mm）。"""
    p = _payload([_comp("a", "U1", 0, 0)], [_pad("a1", 0, 0, 80, 80)])
    doc = asm.analyze(p, holes=[{"ref": "M1", "x": 0.2, "y": 0.0, "drill": 3.2}])
    assert [c["kind"] for c in doc["conflicts"]] == ["hole"]
    assert doc["conflicts"][0]["b"] == "M1"


def test_part_outside_outline_is_serious():
    """出板框是几何事实，比「疑似互压」高一级。"""
    p = _payload([_comp("a", "J1", 0, 0)], [_pad("a1", 0, 0, 80, 80)])
    doc = asm.analyze(p, outline=(0.0, 0.0, 1.0, 1.0))
    assert [c["kind"] for c in doc["conflicts"]] == ["outside"]
    assert doc["conflicts"][0]["severity"] == "serious"


def test_conflicts_are_sorted_deterministically():
    """顺序固定（outside → overlap → hole → 位号），快照比对才有意义。"""
    p = _payload(
        [_comp("a", "R2", 0, 0), _comp("b", "R1", 20, 0), _comp("c", "J1", 900, 0)],
        [_pad("a1", 0, 0, 40, 40), _pad("b1", 20, 0, 40, 40), _pad("c1", 900, 0, 40, 40)],
    )
    doc = asm.analyze(p, outline=(-5.0, -5.0, 20.0, 20.0))
    assert [c["kind"] for c in doc["conflicts"]] == ["outside", "overlap"]


# --------------------------------------------------------------------------
# 缺数据时必须说缺
# --------------------------------------------------------------------------

def test_empty_payload_is_not_available():
    doc = asm.analyze({})
    assert doc["available"] is False
    assert doc["reason"] and doc["conflicts"] == []
    assert "三维" in " ".join(doc["_caveats"])


def test_components_without_pads_is_not_available():
    doc = asm.analyze(_payload([_comp("a", "R1", 0, 0)], []))
    assert doc["available"] is False
    assert "焊盘" in doc["reason"]


def test_missing_outline_is_declared_not_guessed():
    """没给板框时跳过出界检查，必须写明「跳过」而不是当成「没出界」。"""
    p = _payload([_comp("a", "R1", 0, 0)], [_pad("a1", 0, 0, 40, 40)])
    doc = asm.analyze(p)
    assert any("板框" in w for w in doc["warnings"])


def test_pad_id_prefix_fallback_is_declared():
    """没有 pinsByComponent 时按 id 前缀兜底，并把这个事实写进 warnings。"""
    p = _payload([_comp("cid1", "R1", 0, 0)], [_pad("cid1a", 0, 0, 40, 40)])
    doc = asm.analyze(p)
    assert doc["available"] is True
    assert doc["method"] == "pad-id-prefix"
    assert any("兜底" in w for w in doc["warnings"])


# --------------------------------------------------------------------------
# 真实载荷：单位、旋转、可复现
# --------------------------------------------------------------------------

def test_real_payload_boxes_match_component_count():
    payload = json.loads(PAYLOAD_555.read_text(encoding="utf-8"))
    doc = asm.analyze(payload)
    assert doc["available"] is True
    assert len(doc["boxes"]) == len(payload["components"])
    assert doc["method"] == "pinsByComponent"


def test_rotated_pad_uses_rotated_bounding_box():
    """90° 旋转的 2:1 焊盘，包络要横过来 —— 按未旋转算会把长边判错。"""
    p = _payload([_comp("a", "R1", 0, 0)], [_pad("a1", 0, 0, 40, 20, rot=90)])
    box = asm.analyze(p)["boxes"][0]
    assert box["w_mm"] < box["h_mm"], "旋转 90° 后长边应变成竖向"


def test_analysis_is_reproducible():
    payload = json.loads(PAYLOAD_555.read_text(encoding="utf-8"))
    a = json.dumps(asm.analyze(payload), ensure_ascii=False, sort_keys=True)
    b = json.dumps(asm.analyze(payload), ensure_ascii=False, sort_keys=True)
    assert a == b


@pytest.mark.parametrize("rot", [0, 90, 180, 270, -90.00000000000001])
def test_rotation_residue_does_not_break_geometry(rot: float):
    """平台会给 -90.00000000000001；包络不能因此变成 NaN 或负尺寸。"""
    p = _payload([_comp("a", "R1", 0, 0, rot=rot)], [_pad("a1", 0, 0, 40, 20, rot=rot)])
    box = asm.analyze(p)["boxes"][0]
    assert box["w_mm"] > 0 and box["h_mm"] > 0


# --------------------------------------------------------------------------
# CLI：退出码是契约（0 完成 / 1 有疑似且 --gate / 2 用法错 / 3 数据不足）
# --------------------------------------------------------------------------

CLI = ROOT / "tools" / "assembly.py"


def _cli(*args: str):
    return subprocess.run([sys.executable, str(CLI), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          cwd=str(ROOT))


def test_cli_case_without_payload_is_usage_error():
    """案例里没有 components.json 时不能假装查过：给用法错，并指出去哪生成。"""
    r = _cli("--case", "demo_3ph_motor")
    assert r.returncode == 2
    assert "components.py export" in r.stderr


def test_cli_refuses_mixed_geometry():
    """--case 与 --payload 同时给 = 两块板的坐标混用，必须拒绝。"""
    r = _cli("--case", "demo_3ph_motor", "--payload", str(PAYLOAD_555))
    assert r.returncode == 2
    assert "出界" in r.stderr


def test_cli_bad_outline_is_usage_error():
    r = _cli("--payload", str(PAYLOAD_555), "--outline", "1,2,3")
    assert r.returncode == 2


def test_cli_empty_payload_writes_nothing(tmp_path):
    """数据不足时退出码 3 且**不写产物**：空表会被读成「没有干涉」。"""
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"components": [], "pads": []}), encoding="utf-8")
    r = _cli("--payload", str(empty), "--out", str(tmp_path))
    assert r.returncode == 3
    assert not (tmp_path / "assembly.json").exists()


def test_cli_gate_only_fails_when_asked(tmp_path):
    """「疑似」不该默认阻断，只有显式 --gate 才给退出码 1。"""
    conflict = tmp_path / "conflict.json"
    conflict.write_text(json.dumps(_payload(
        [_comp("a", "R1", 0, 0), _comp("b", "R2", 20, 0)],
        [_pad("a1", 0, 0, 40, 40), _pad("b1", 20, 0, 40, 40)],
    )), encoding="utf-8")

    assert _cli("--payload", str(conflict), "--out", str(tmp_path)).returncode == 0
    r = _cli("--payload", str(conflict), "--out", str(tmp_path), "--gate")
    assert r.returncode == 1


def test_cli_case_uses_its_own_geometry(tmp_path):
    """--case 时读该案例自己的孔位：器件压孔应当被找出来。"""
    case = tmp_path / "board"
    case.mkdir()
    (case / "extract.json").write_text(json.dumps({
        "mech": {"board_w": 20, "board_h": 20,
                 "holes": [{"ref": "M1", "x": 5, "y": 5, "drill": 3.2}]}
    }), encoding="utf-8")
    (case / "components.json").write_text(json.dumps(_payload(
        [_comp("a", "U1", from_mm(5, "mil"), from_mm(5, "mil"))],
        [_pad("a1", from_mm(5, "mil"), from_mm(5, "mil"), 40, 40)],
    )), encoding="utf-8")

    r = _cli("--case", str(case))
    assert r.returncode == 0, r.stderr
    doc = json.loads((case / "assembly.json").read_text(encoding="utf-8"))
    assert [c["kind"] for c in doc["conflicts"]] == ["hole"]


# --------------------------------------------------------------------------
# 板框从哪来：优先用平台 bbox，退化时必须承认「我假设了原点」
# --------------------------------------------------------------------------

def test_outline_prefers_platform_bbox():
    """有 bbox 就用 bbox：这才是事实，不用猜原点。"""
    outline, note = asm.outline_from_mech(
        {"outline": {"bbox_mm": {"x_min": -30, "y_min": -20, "x_max": 30, "y_max": 20}}})
    assert outline == (-30.0, -20.0, 30.0, 20.0)
    assert note == ""


def test_outline_fallback_declares_the_assumption():
    """没有 bbox 时按 (0,0) 起算，必须回一句「这是假设」。"""
    outline, note = asm.outline_from_mech({"board_w": 60, "board_h": 40})
    assert outline == (0.0, 0.0, 60.0, 40.0)
    assert "假设" in note and "(0,0)" in note


def test_outline_absent_says_skipped():
    outline, note = asm.outline_from_mech({})
    assert outline is None
    assert "跳过" in note


def test_cli_case_records_origin_assumption(tmp_path):
    """退化路径必须落进产物（warnings），不能只在终端闪一下。"""
    case = tmp_path / "board"
    case.mkdir()
    (case / "extract.json").write_text(json.dumps(
        {"mech": {"board_w": 20, "board_h": 20, "holes": []}}), encoding="utf-8")
    (case / "components.json").write_text(json.dumps(_payload(
        [_comp("a", "R1", from_mm(5, "mil"), from_mm(5, "mil"))],
        [_pad("a1", from_mm(5, "mil"), from_mm(5, "mil"), 40, 40)],
    )), encoding="utf-8")

    r = _cli("--case", str(case))
    assert r.returncode == 0, r.stderr
    doc = json.loads((case / "assembly.json").read_text(encoding="utf-8"))
    assert any("假设" in w and "(0,0)" in w for w in doc["warnings"])
