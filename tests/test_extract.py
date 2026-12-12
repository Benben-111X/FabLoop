"""
E1 叠层抽取测试
===============

分两类断言：
  1. **换算与自洽** —— 用 R0 实测的真实原始值（mil 域）构造载荷，验算出的 mm 必须对
  2. **只读与诚实** —— extract.js 里不能有写操作；没做的阶段必须进 _missing 而不是填假值

第 2 类看着像形式主义，但它是这份文档对「只读你的工程」这句承诺的唯一硬保障。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model import units  # noqa: E402
from tools import extract  # noqa: E402

# R0 实测原始值（mil）：板厚 62.993112 -> 1.6000mm，1oz 铜 1.3789524 -> 0.0350mm
MIL_TOTAL_1P6 = 62.993112
MIL_CU_1OZ = 1.3789524
MIL_PP_200UM = 7.8740157
MIL_CORE_990UM = 38.9763780


def make_payload(layers=None, total=None, unit="mil", ok=True) -> dict:
    if layers is None:
        layers = [
            {"zIndex": 1, "layerName": "Top", "kind": "copper",
             "material": "Cu", "thickness": MIL_CU_1OZ},
            {"zIndex": 2, "layerName": "PP1", "kind": "dielectric",
             "material": "FR-4", "thickness": MIL_PP_200UM,
             "permittivity": 4.3, "lossTangent": 0.02},
            {"zIndex": 3, "layerName": "Bottom", "kind": "copper",
             "material": "Cu", "thickness": MIL_CU_1OZ},
        ]
    if total is None:
        total = sum(l["thickness"] for l in layers)
    return {
        "ok": ok,
        "project": {"uuid": "x", "name": "TEST_BOARD", "itemType": "Project"},
        "board": {"boardName": "Board1", "pcbUuid": "pcb-x", "pcbName": "PCB1"},
        "stackup": {"unit": unit, "totalThickness": total, "layers": layers},
        "warnings": [],
    }


# ---------------------------------------------------------------- 换算正确

def test_thickness_converted_from_mil_to_mm():
    """1oz 铜 1.3789524 mil 必须落回 0.0350 mm —— 这是 R0 的实测锚点。"""
    doc = extract.assemble(make_payload())
    cu = doc["stackup"]["layers"][0]
    assert cu["thickness"] == pytest.approx(0.0350, abs=1e-4)
    assert doc["stackup"]["unit"] == "mm"


def test_self_consistent_stackup_passes():
    doc = extract.assemble(make_payload())
    chk = doc["stackup"]["_check"]
    assert chk["self_consistent"] is True
    assert chk["delta_pct"] == pytest.approx(0.0, abs=1e-9)
    # 这条只关心叠层：DFM 不可用之类的告警是另一件事，不该混进来断这条的真假
    assert not any("叠层" in w or "板厚" in w for w in doc["units"]["warnings"])


def test_inconsistent_stackup_warns_and_flags():
    """板厚报 1.6mm 但各层只加到 1.53mm —— 必须报警，且明说后果。"""
    doc = extract.assemble(make_payload(total=MIL_TOTAL_1P6))
    chk = doc["stackup"]["_check"]
    assert chk["self_consistent"] is False
    assert chk["delta_pct"] > extract.THICKNESS_TOL
    joined = " ".join(doc["units"]["warnings"])
    assert "叠层不自洽" in joined
    assert "阻抗" in joined, "报警要讲清后果，不能只说数字不对"


def test_missing_unit_falls_back_with_warning():
    doc = extract.assemble(make_payload(unit=None))
    assert doc["units"]["stackup"] == "mil"
    assert any("未报 unit" in w for w in doc["units"]["warnings"])
    # 仍然按 mil 换算，不是按 mm
    assert doc["stackup"]["layers"][0]["thickness"] == pytest.approx(0.0350, abs=1e-4)


def test_declared_mm_is_respected():
    """叠层若真报 mm，就不能再乘 0.0254（那是 25.4 倍错误）。"""
    layers = [{"zIndex": 1, "layerName": "Top", "kind": "copper",
               "material": "Cu", "thickness": 0.035}]
    doc = extract.assemble(make_payload(layers=layers, total=0.035, unit="mm"))
    assert doc["stackup"]["layers"][0]["thickness"] == pytest.approx(0.035)


def test_unknown_unit_warns_but_keeps_default():
    doc = extract.assemble(make_payload(unit="furlong"))
    assert doc["units"]["stackup"] == "mil"
    assert any("无法识别" in w for w in doc["units"]["warnings"])


# ---------------------------------------------------------------- 结构一致

def test_layers_sorted_by_zindex():
    layers = [
        {"zIndex": 3, "layerName": "C", "kind": "copper", "thickness": 1.0},
        {"zIndex": 1, "layerName": "A", "kind": "copper", "thickness": 1.0},
        {"zIndex": 2, "layerName": "B", "kind": "dielectric", "thickness": 1.0},
    ]
    doc = extract.assemble(make_payload(layers=layers, total=3.0))
    assert [l["layerName"] for l in doc["stackup"]["layers"]] == ["A", "B", "C"]


def test_only_dielectric_carries_permittivity():
    """铜层不该出现介电常数 —— 那会让读者以为铜有 Dk。"""
    doc = extract.assemble(make_payload())
    top, pp, _ = doc["stackup"]["layers"]
    assert "permittivity" not in top and "lossTangent" not in top
    assert pp["permittivity"] == 4.3 and pp["lossTangent"] == 0.02


def test_missing_field_is_null_not_guessed():
    layers = [{"zIndex": 1, "layerName": None, "kind": "copper",
               "material": None, "thickness": MIL_CU_1OZ}]
    doc = extract.assemble(make_payload(layers=layers))
    layer = doc["stackup"]["layers"][0]
    assert layer["layerName"] is None, "缺失就是 null，不许编一个名字"
    assert layer["material"] is None
    paths = [m["path"] for m in doc["_missing"]]
    assert "stackup.layers[0].layerName" in paths


def test_empty_stackup_recorded_not_skipped():
    payload = make_payload()
    payload["stackup"] = None
    doc = extract.assemble(payload)
    assert doc["stackup"] is None
    assert any(m["path"] == "stackup" for m in doc["_missing"])


# ---------------------------------------------------------------- 诚实记账

def test_unimplemented_stages_are_listed():
    """阶段账目要说真话。E1~E5 都已实现，剩下的缺失只该来自「这份载荷没带这段」，
    不该再出现「未实现」字样 —— 否则报告层会把「没抽」当成「没有」。"""
    doc = extract.assemble(make_payload())
    paths = {m["path"] for m in doc["_missing"]}
    assert "components" in paths          # 这份载荷不含器件段
    assert "dfm.issues" in paths          # 载荷里没有 dfm_raw = 没问过官方 DFM
    assert doc["phases"] == []            # 没器件就不该凭空出相
    assert "stackup" not in paths
    assert not any("未实现" in m["reason"] for m in doc["_missing"])


def test_failed_probe_is_reported():
    payload = make_payload(ok=False)
    payload["error"] = "工程内没有 PCB 文档"
    doc = extract.assemble(payload)
    assert any("探针未成功" in w for w in doc["units"]["warnings"])
    assert any("没有 PCB 文档" in w for w in doc["units"]["warnings"])


# ---------------------------------------------------------------- 只读约束

def test_payload_has_no_write_calls():
    """
    AC-T05-5：extract.js 里不能出现写操作。
    这是「只读」承诺的可执行版本 —— 靠人记住不如靠 grep。
    """
    src = (ROOT / "tools" / "extract.js").read_text(encoding="utf-8")
    for bad in (".create(", ".modify(", ".delete("):
        assert bad not in src, f"extract.js 出现写操作 {bad}"


def test_payload_does_not_convert_units():
    """换算只能有一个地方（model/units.py）。JS 里出现 0.0254 就是第二个地方。"""
    src = (ROOT / "tools" / "extract.js").read_text(encoding="utf-8")
    assert "0.0254" not in src and "25.4" not in src


# ---------------------------------------------------------------- 真实载荷回归

REAL_FIXTURE = ROOT / "tests" / "data" / "stackup_2l_mil.json"


def test_real_2l_board_fixture():
    """
    真实平台载荷回归（2026-12-12 抓自一块临时 2 层空板）。

    这块板的实测结构比合成数据复杂得多：9 个层项里只有 2 个铜层、1 个介质层，
    其余 6 个是丝印/钢网/阻焊，其中阻焊带真实厚度 0.01mm。
    如果按「只有 copper 和 dielectric 才算叠层」来求和，板厚会少 0.02mm 且看起来也算得通。
    """
    payload = json.loads(REAL_FIXTURE.read_text(encoding="utf-8"))
    doc = extract.assemble(payload)
    st = doc["stackup"]

    assert len(st["layers"]) == 9
    assert st["totalThickness"] == pytest.approx(1.6, abs=1e-3)
    assert st["_check"]["self_consistent"] is True
    assert st["_check"]["delta_pct"] == pytest.approx(0.0, abs=1e-9)
    assert st["_summary"] == {
        "copper_layers": 2, "dielectric_layers": 1,
        "other_layers": 6, "zero_thickness_layers": 4,
    }
    # 阻焊层的厚度必须参与，否则总厚对不上
    mask = [l for l in st["layers"] if l["layerName"] == "Top Solder Mask Layer"][0]
    assert mask["thickness"] == pytest.approx(0.01, abs=1e-4)
    # 层顺序按 zIndex：丝印在最上，铜层 1000/9000，底丝印 10002
    assert st["layers"][0]["layerName"] == "Top Silkscreen Layer"
    assert st["layers"][-1]["layerName"] == "Bottom Silkscreen Layer"


def test_blank_material_becomes_null_without_noise():
    """
    实测阻焊层 material 返回 ""、铜层返回 null。
    空串要变成 null；但丝印/钢网本来没有「材料」，不该往 _missing 里塞记录 ——
    否则 14 条缺失里 8 条是废话，真正该看的两条（铜、介质）被淹没。
    """
    doc = extract.assemble(json.loads(REAL_FIXTURE.read_text(encoding="utf-8")))
    mats = {l["layerName"]: l["material"] for l in doc["stackup"]["layers"]}
    assert mats["Top Solder Mask Layer"] is None
    assert mats["Top Copper" if "Top Copper" in mats else "Top Layer"] is None

    mat_missing = [m["path"] for m in doc["_missing"] if m["path"].endswith(".material")]
    assert len(mat_missing) == 2, f"只该记铜层和介质层，实际 {mat_missing}"
    assert "stackup.layers[2].material" not in mat_missing   # 阻焊层（index 2）不记


def test_loss_tangent_zero_on_dielectric_warns():
    """FR-4 的 Df 报 0 是「没配」，不是「无损耗」。要留话，不能沉默。"""
    doc = extract.assemble(json.loads(REAL_FIXTURE.read_text(encoding="utf-8")))
    joined = " ".join(doc["units"]["warnings"])
    assert "lossTangent 报 0" in joined
    assert "0.02" in joined


# ---------------------------------------------------------------- E2 网络与几何

NET_FIXTURE = ROOT / "tests" / "data" / "net_known_2net.json"

# 夹具是我自己画的板，真值写在下面：VCC 两条线 10/6 mil，两个孔 12/20 mil
TRUTH = {
    "VCC": {"pins": 2, "lines": 2, "vias": 2, "min_width_mm": 0.1524, "via_drill_mm": 0.3048},
    "GND": {"pins": 1, "lines": 1, "vias": 0, "min_width_mm": 0.5080, "via_drill_mm": None},
}


def test_net_geometry_matches_known_truth():
    """
    真值板：走线画 10mil 与 6mil，过孔画 12mil 与 20mil。
    抽取出来的必须是**最不利值**（6mil / 12mil），不是第一条、也不是平均值。
    """
    doc = extract.assemble(json.loads(NET_FIXTURE.read_text(encoding="utf-8")))
    got = {n["name"]: n for n in doc["nets"]}
    assert set(got) == {"VCC", "GND"}
    for name, want in TRUTH.items():
        n = got[name]
        assert n["pins"] == want["pins"], name
        assert n["_lines"] == want["lines"], name
        assert n["vias"] == want["vias"], name
        if want["min_width_mm"] is None:
            assert n["min_width_mm"] is None, name
        else:
            assert n["min_width_mm"] == pytest.approx(want["min_width_mm"], abs=1e-4), name
        if want["via_drill_mm"] is None:
            assert n["via_drill_mm"] is None, name
        else:
            assert n["via_drill_mm"] == pytest.approx(want["via_drill_mm"], abs=1e-4), name


def test_nets_sorted_by_pins_desc():
    """报告先给电源和地看，不是先给一堆信号网。"""
    doc = extract.assemble(json.loads(NET_FIXTURE.read_text(encoding="utf-8")))
    assert [n["name"] for n in doc["nets"]] == ["VCC", "GND"]


def test_net_without_traces_is_null_not_zero():
    """
    只有焊盘的网络（真实板上很常见：未布线、纯平面层）宽度必须是 null。
    写 0 会让载流校验算出「需要 0mm 线宽」，写标称值则是编数据。
    """
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    raw["nets"].append({"name": "NC", "pins": 2, "lines": 0, "vias": 0, "pours": 0,
                        "min_width": None, "drills": []})
    doc = extract.assemble(raw)
    nc = [n for n in doc["nets"] if n["name"] == "NC"][0]
    assert nc["min_width_mm"] is None and nc["via_drill_mm"] is None
    # 没有走线不算「缺失」—— 它本来就没有线宽，记进 _missing 只会制造噪音
    assert not [m for m in doc["_missing"] if m["path"].startswith("nets[NC]")]


def test_plane_detected_by_pour():
    """is_plane 只看有没有覆铜，不看覆铜多少 —— 一块覆铜也是覆铜。"""
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    for n in raw["nets"]:
        if n["name"] == "GND":
            n["pours"] = 3
    doc = extract.assemble(raw)
    got = {n["name"]: n for n in doc["nets"]}
    assert got["GND"]["is_plane"] is True
    assert got["VCC"]["is_plane"] is False


def test_unnamed_primitives_not_counted_as_net():
    """板框线、丝印文字没有网络名。它们不是网络，不能变成一条叫 "" 的条目。"""
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    raw["nets"].append({"name": "", "pins": 0, "lines": 7, "vias": 0, "pours": 0,
                        "min_width": 3, "drills": []})
    doc = extract.assemble(raw)
    assert all(n["name"] for n in doc["nets"])
    assert doc["_net_counts"]["unnamed_primitives"] == 7


def test_unnamed_pads_are_counted():
    """
    没挂网络的焊盘也要计入 unnamed_primitives。
    真实 555 板上就有 2 个这样的焊盘；早期这里读错了字段名（pads vs pins），
    结果恒为 0 —— 30 个焊盘里有 2 个凭空消失，而汇总数字看起来完全正常。
    """
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    raw["nets"].append({"name": "", "pins": 2, "lines": 0, "vias": 0, "pours": 0,
                        "min_width": None, "drills": []})
    doc = extract.assemble(raw)
    assert doc["_net_counts"]["unnamed_primitives"] == 2
    total_pads = sum(n["pins"] for n in doc["nets"]) + 2
    assert total_pads == doc["_net_counts"]["pins"] + doc["_net_counts"]["unnamed_primitives"]


def test_traces_without_width_is_a_real_gap():
    """有走线却读不到线宽 = 抽取失败，必须记账，不能静默当作没有走线。"""
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    for n in raw["nets"]:
        if n["name"] == "VCC":
            n["min_width"] = None
    doc = extract.assemble(raw)
    assert any(m["path"] == "nets[VCC].min_width_mm" for m in doc["_missing"])


def test_empty_netlist_is_recorded():
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    raw["nets"] = []
    doc = extract.assemble(raw)
    assert doc["nets"] == []
    assert any(m["path"] == "nets" for m in doc["_missing"])


def test_invoke_wrapper_is_unwrapped(tmp_path):
    """
    `lceda-pro invoke` 的整段输出（含日志行与 ok/value 外壳）要能直接喂给 --raw。
    实际调试时保存的就是这个形态，不认它等于每次都要手工剥壳。
    """
    raw = json.loads(NET_FIXTURE.read_text(encoding="utf-8"))
    wrapped = tmp_path / "invoke.txt"
    wrapped.write_text(
        "[1212/160403.115:ERROR:electron] noise line\n"
        + json.dumps({"ok": True, "value": raw, "logs": [], "durationMs": 12},
                     ensure_ascii=False),
        encoding="utf-8")
    got = extract.read_payload(wrapped)
    assert got["project"]["name"] == "TMP_2NET_KNOWN"
    assert len(got["nets"]) == 2


# ---------------------------------------------------------------- 真实布线板

ROUTED_FIXTURE = ROOT / "tests" / "data" / "net_routed_555.json"


def test_real_routed_board_555():
    """
    真实板：555_Breathing_LiPo 的副本，用平台官方 autoRouting() 布线（8/8 布通，
    67 条走线、3 个过孔），全程未改动原工程。

    这块板的分量在于：线宽与孔径不是我画的，是平台自动布的；
    抽取结果 0.254mm / 0.3048mm 与平台设计规则（10mil / 12mil）吻合。
    """
    doc = extract.assemble(json.loads(ROUTED_FIXTURE.read_text(encoding="utf-8")))

    assert len(doc["nets"]) == 8
    assert doc["_net_counts"]["pins"] == 28
    assert doc["_net_counts"]["vias"] == 3
    # 30 个焊盘 = 28 个挂了网络 + 2 个没挂网络的（必须都算进来，不能凭空消失）
    assert doc["_net_counts"]["pins"] + doc["_net_counts"]["unnamed_primitives"] == 30

    for n in doc["nets"]:
        assert n["_lines"] > 0, f"{n['name']} 应该已布线"
        assert n["min_width_mm"] == pytest.approx(0.254, abs=1e-4), n["name"]
    # 只有 VCC / DISCH 有换层过孔
    with_via = {n["name"] for n in doc["nets"] if n["vias"]}
    assert with_via == {"VCC", "DISCH"}
    for n in doc["nets"]:
        if n["vias"]:
            assert n["via_drill_mm"] == pytest.approx(0.3048, abs=1e-4)


def test_real_routed_board_crosscheck_passes():
    """
    双路径互校：getAll 分组 vs 逐网络 getAllPrimitivesByNet，两条路必须一致。
    真实板上的实测差异是 2.5e-5 mil（平台按 mm 存、按 mil 报的浮点噪声），
    容差设 1e-6 会把 8 个网络全判成错 —— 那次误报是这套互校最有价值的一次运行。
    """
    doc = extract.assemble(json.loads(ROUTED_FIXTURE.read_text(encoding="utf-8")))
    assert doc["_verify"]["ok"] is True
    assert doc["_verify"]["nets"] == 8
    assert not any("两条抽取路径" in w for w in doc["units"]["warnings"])


def test_crosscheck_mismatch_is_loud():
    """互校一旦真的不一致，必须进 warnings —— 数字不可信要比数字好看重要。"""
    raw = json.loads(ROUTED_FIXTURE.read_text(encoding="utf-8"))
    raw["verify"] = {"method": "getAllPrimitivesByNet", "nets": 8, "ok": False,
                     "mismatch": [{"net": "VCC", "field": "min_width", "all": 10, "byNet": 6}]}
    doc = extract.assemble(raw)
    joined = " ".join(doc["units"]["warnings"])
    assert "两条抽取路径结果不一致" in joined
    assert "VCC.min_width" in joined
    assert "不可信" in joined


def test_crosscheck_skipped_on_big_board():
    """网络太多时跳过互校，但要说清是跳过而不是通过 —— 二者含义完全不同。"""
    raw = json.loads(ROUTED_FIXTURE.read_text(encoding="utf-8"))
    raw["verify"] = {"skipped": True, "reason": "网络数 212 超出互校上限 50"}
    doc = extract.assemble(raw)
    assert doc["_verify"]["skipped"] is True
    assert not any("两条抽取路径" in w for w in doc["units"]["warnings"])


# ---------------------------------------------------------------- 命令行

def test_cli_raw_to_file(tmp_path):
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(make_payload(), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "sub" / "extract.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "extract.py"),
         "--raw", str(raw), "--out", str(out)],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["_stage"].startswith("E1")
    assert doc["stackup"]["layers"]
    assert "叠层" in proc.stderr, "进度与警告走 stderr，不污染 --raw 的产物"
