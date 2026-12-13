"""
T05 抽取层 · .eprj3 -> extract.json（**只读**）
==============================================

分两半：
  - `tools/extract.js`  在编辑器进程里跑，只负责把平台对象拍平成纯 JSON
  - 本文件             在编辑器外面跑，负责单位换算、自洽校验、缺数据记账

为什么这么切：换算和校验必须能单测，而单测跑不起编辑器。
所以 JS 那一半刻意不含任何判定 —— 它连 `st.unit` 都不解释，原样带回来。

当前完成 **E1 叠层 / E2 网络与几何 / E3 器件与相 / E4 结构与固定接口 /
E5 DFM 采信**。E5 在本机实测是「官方引擎不可用」（标准构建），
所以 `dfm.available=false` + 原因 + 本地预检，而不是编一份 issues 出来。

用法：
    # 离线：喂一份已保存的原始载荷（测试与复核用，不需要编辑器）
    python tools/extract.py --raw raw.json --out out/x/extract.json

    # 在线：打开工程 -> 跑探针 -> 取证
    python tools/extract.py --project "C:/.../Board.eprj3" --out out/x/extract.json

    # 已经开着会话（更稳，不重启编辑器）
    python tools/extract.py --session <uuid> --out out/x/extract.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model import classify, dfm as dfm_model, mech as mech_model, units  # noqa: E402

PAYLOAD = ROOT / "tools" / "extract.js"

# 板厚自洽容差（AC-T05-4）：叠层各层厚度之和与 totalThickness 的偏差上限
THICKNESS_TOL = 0.01

# 预检用的基准工艺档：取档位表里 is_baseline 那一档。
# 不用「最宽松档」是因为预检要回答的是「按常规工艺能不能做」，
# 而不是「加钱能不能做」—— 后者是成本决策（T04）的活。
TIERS_FILE = ROOT / "data" / "process_tiers.json"

# 尚未实现的抽取阶段。列在这里而不是假装有值 —— AC-T05-6 要求缺数据不编。
PENDING_STAGES: dict[str, str] = {}


def baseline_tier() -> dict | None:
    """读基准档能力值，给预检当地划线。读不到就返回 None（预检会明说「没跑」）。"""
    try:
        raw = json.loads(TIERS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    for t in raw.get("tiers") or []:
        if t.get("is_baseline"):
            cap = dict(t.get("capability") or {})
            cap["_label"] = str(t.get("name") or t.get("id") or "")
            cap["id"] = t.get("id")
            return cap
    return None


def _r(value: float | None, nd: int = 5) -> float | None:
    """统一保留位数：避免 1.5240000000000002 这类浮点尾巴进 JSON。"""
    return None if value is None else round(value, nd)


def _text(value) -> str | None:
    """
    字符串清洗：空串与纯空白一律当缺失。

    实测：阻焊层的 `material` 返回 ""，铜层返回 null。空串比 null 更有害 ——
    它会让下游渲染出一个「材料叫空字符串」的字段，看起来有值，实际什么都没有。
    """
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_stackup(raw: dict | None,
                      ctx: units.UnitContext) -> tuple[dict | None, list[str], list[dict]]:
    """
    把 `getStackup()` 的原始返回整理成 extract.json 的 `stackup` 段。

    返回 (整理结果, 警告, 缺失项)。缺失项一律写 null 并记账，绝不估填。
    """
    warnings: list[str] = []
    missing: list[dict] = []

    if not raw:
        missing.append({"path": "stackup", "reason": "getStackup 返回空"})
        return None, warnings, missing

    declared = raw.get("unit")
    if not declared:
        warnings.append(
            f"叠层未报 unit，按 {ctx.stackup_unit} 解读（默认值，非本板实测）")
    else:
        try:
            ctx.stackup_unit = units.normalize(declared)
        except units.UnitError as exc:
            warnings.append(
                f"叠层 unit={declared!r} 无法识别，按 {ctx.stackup_unit} 解读：{exc}")

    raw_layers = list(raw.get("layers") or [])
    if not raw_layers:
        missing.append({"path": "stackup.layers", "reason": "叠层列表为空"})

    layers: list[dict] = []
    exact: list[float] = []          # 未取整的 mm，只给自洽校验用
    for idx, src in enumerate(sorted(raw_layers, key=lambda x: x.get("zIndex") or 0)):
        name = _text(src.get("layerName"))
        kind = src.get("kind")
        if name is None:
            missing.append({"path": f"stackup.layers[{idx}].layerName",
                            "reason": "平台未返回图层名"})
        if kind is None:
            missing.append({"path": f"stackup.layers[{idx}].kind",
                            "reason": "平台未返回层类别"})

        thickness_mm = ctx.thickness_mm(src.get("thickness"))
        if thickness_mm is None:
            missing.append({"path": f"stackup.layers[{idx}].thickness",
                            "reason": "平台未返回厚度"})
        else:
            exact.append(thickness_mm)

        layer = {
            "zIndex": src.get("zIndex"),
            "layerName": name,
            "kind": kind,
            "thickness": _r(thickness_mm),
            "material": _text(src.get("material")),
        }
        if layer["material"] is None and kind in ("copper", "dielectric"):
            # 只对铜层与介质层记这一条。丝印/钢网/阻焊本来就没有「材料」这一说，
            # 给它们记缺失只会把 _missing 冲成噪音，真正该看的那几条被淹没。
            missing.append({"path": f"stackup.layers[{idx}].material",
                            "reason": "平台未返回材料名"})

        # 平台给了就留着：阻焊层（kind=other）也带 Dk/Df，按 kind 一刀切会丢数据
        for key in ("permittivity", "lossTangent"):
            if src.get(key) is not None:
                layer[key] = src.get(key)

        if kind == "dielectric" and layer.get("permittivity") is None:
            missing.append({"path": f"stackup.layers[{idx}].permittivity",
                            "reason": "介质层未返回介电常数"})
        if kind == "dielectric" and layer.get("lossTangent") == 0:
            # FR-4 的 Df 在 0.02 量级，0 只可能是「没配」。
            # 现在不影响载流，但一旦做阻抗/损耗就会用到，先留话。
            warnings.append(
                f"介质层 {name or idx} 的 lossTangent 报 0，实际 FR-4 约 0.02 —— "
                f"多半是工艺单未配。本报告的载流与热阻计算不依赖它，"
                f"但要做阻抗或损耗分析前必须先补。")

        layers.append(layer)

    total_mm = ctx.thickness_mm(raw.get("totalThickness"))
    if total_mm is None:
        missing.append({"path": "stackup.totalThickness",
                        "reason": "平台未返回板厚合计"})

    # ---- 自洽校验（AC-T05-4）：各层之和 vs 板厚合计 ----
    # 用未取整的换算值求和再比：若拿取整后的值求和，会把 1e-5 的显示误差
    # 算进偏差里，看起来像叠层问题，其实是四舍五入。
    parts = [l["thickness"] for l in layers if l["thickness"] is not None]
    summed = round(sum(parts), 5) if parts else None
    delta_pct = None
    ok = None
    if exact and total_mm:
        delta_pct = abs(sum(exact) - total_mm) / total_mm
        ok = delta_pct <= THICKNESS_TOL
        if not ok:
            warnings.append(
                f"叠层不自洽：各层厚度之和 {summed:.4f} mm 与板厚合计 "
                f"{total_mm:.4f} mm 偏差 {delta_pct:.2%}（阈值 {THICKNESS_TOL:.0%}）。"
                f"可能是漏层或带铜箔的成品厚度 —— 这种情况下板厚不能用于阻抗/热阻计算。")

    result = {
        "unit": "mm",
        "totalThickness": _r(total_mm),
        "layers": layers,
        "_summary": {
            # 实测一块 2 层板返回 9 个层项，其中 6 个是零厚度的丝印/钢网/阻焊。
            # 层数是成本档位的关键输入（2 层 vs 4 层差价很大），所以单独数清。
            "copper_layers": sum(1 for l in layers if l["kind"] == "copper"),
            "dielectric_layers": sum(1 for l in layers if l["kind"] == "dielectric"),
            "other_layers": sum(1 for l in layers if l["kind"] not in ("copper", "dielectric")),
            "zero_thickness_layers": sum(1 for l in layers if not l["thickness"]),
        },
        "_check": {
            "sum_mm": summed,
            "total_mm": _r(total_mm),
            "delta_pct": None if delta_pct is None else round(delta_pct, 6),
            "tolerance": THICKNESS_TOL,
            "self_consistent": ok,
        },
    }
    return result, warnings, missing


def normalize_nets(raw_nets: list | None, ctx: units.UnitContext
                   ) -> tuple[list[dict], dict, list[str], list[dict]]:
    """
    把按网络聚合后的原始图元统计整理成 extract.json 的 `nets` 段。

    三条原则：
      - 宽度与孔径只报**最不利值**（最细的线、最小的孔）—— 载流看的就是这个
      - 没有走线的网络（纯焊盘、纯覆铜）宽度写 null，不拿 0 或标称值顶替
      - 没有名字的图元（板框线、丝印文字）不算网络，单独计数，不塞进 nets
    """
    warnings: list[str] = []
    missing: list[dict] = []
    nets: list[dict] = []
    unnamed = 0

    for rec in (raw_nets or []):
        name = _text(rec.get("name"))
        if not name:
            # 板框线、丝印文字、没挂网络的焊盘（实测 555 板上就有 2 个）都落在这里。
            # 注意字段名：JS 侧把焊盘数叫 pins（和网表的引脚数同一个字段），
            # 早期这里读的是 pads，于是未命名焊盘被静默漏计，恒为 0。
            unnamed += (int(rec.get("lines") or 0) + int(rec.get("vias") or 0)
                        + int(rec.get("pins") or rec.get("pads") or 0))
            continue

        lines = int(rec.get("lines") or 0)
        vias = int(rec.get("vias") or 0)
        pins = int(rec.get("pins") or 0)
        pours = int(rec.get("pours") or 0)

        width_raw = rec.get("min_width")
        width_mm = ctx.geom_mm(width_raw)
        if width_mm is None:
            if lines:
                # 有走线却读不到宽度 = 抽取失败，不是「没有走线」
                missing.append({"path": f"nets[{name}].min_width_mm",
                                "reason": f"该网络有 {lines} 条走线但读不到线宽"})

        drills = [d for d in (rec.get("drills") or []) if d is not None]
        drill_mm = ctx.geom_mm(min(drills)) if drills else None
        if vias and drill_mm is None:
            missing.append({"path": f"nets[{name}].via_drill_mm",
                            "reason": f"该网络有 {vias} 个过孔但读不到孔径"})

        # 孔环：JS 侧已按 (外径-孔径)/2 算好，这里只换算单位。
        # 单位仍是 mil，所以要走同一个 ctx.geom_mm —— 不是 mm 直通。
        rings_mm = [r for r in (ctx.geom_mm(x) for x in (rec.get("rings") or []))
                    if r is not None]
        if vias and not rings_mm:
            missing.append({"path": f"nets[{name}].min_ring_mm",
                            "reason": f"该网络有 {vias} 个过孔但读不到外径，孔环无法计算"})

        nets.append({
            "name": name,
            "pins": pins,
            "min_width_mm": _r(width_mm),
            "vias": vias,
            "via_drill_mm": _r(drill_mm),
            "min_ring_mm": _r(min(rings_mm)) if rings_mm else None,
            "is_plane": pours > 0,
            "_lines": lines,
            "_pours": pours,
            "_rings": [_r(r) for r in rings_mm],
        })

    # 引脚多的网络排前面：读报告的人先看到电源与地，不是先看到一堆信号网
    nets.sort(key=lambda n: (-n["pins"], n["name"]))

    counts = {
        "nets": len(nets),
        "with_traces": sum(1 for n in nets if n["_lines"]),
        "pins": sum(n["pins"] for n in nets),
        "vias": sum(n["vias"] for n in nets),
        "unnamed_primitives": unnamed,
    }
    if not nets:
        missing.append({"path": "nets", "reason": "网表为空（板子可能还没导入网表）"})
    return nets, counts, warnings, missing


def read_payload(path: str | Path) -> dict:
    """
    读一份原始载荷，两种形态都认：
      - 纯载荷：探针自己 return 的那个对象
      - 采信外壳：`lceda-pro invoke` 的整段输出 `{"ok":true,"value":{载荷}}`
    文件里可能混着 Electron 的日志行，所以从第一个 `{` 开始截。
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    start = text.find("{")
    if start < 0:
        raise SystemExit(f"{path} 里找不到 JSON")
    data = json.loads(text[start:])
    # invoke 的外壳：ok/value/logs/durationMs
    if isinstance(data, dict) and isinstance(data.get("value"), dict) \
            and "durationMs" in data:
        data = data["value"]
    return data


def normalize_components(raw: object) -> tuple[list[classify.Component], list[str], list[dict]]:
    """把 JS 拍平的器件数组转成 classify.Component。

    这里只做两件事：字段缺省归一（None/空串统一成 ""）、焊盘网络去空白。
    **不做任何分类判断** —— 那是 model/classify.py 的职责，且必须能脱离编辑器单测。
    """
    warnings: list[str] = []
    missing: list[dict] = []
    comps: list[classify.Component] = []
    if not isinstance(raw, list) or not raw:
        return comps, warnings, missing

    no_des: list[str] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        des = (item.get("designator") or "").strip()
        if not des:
            # 位号为空无法在报告里指名，但仍要保留在 judgements 里，
            # 否则「有一颗管子没位号」这件事会彻底消失
            no_des.append(f"#{idx}")
            des = f"(无位号{idx})"
        pads = [
            classify.Pad(number=str(p.get("n") or ""), net=(p.get("net") or "").strip())
            for p in (item.get("pads") or []) if isinstance(p, dict)
        ]
        comps.append(classify.Component(
            designator=des,
            footprint=(item.get("footprint") or "").strip(),
            name=(item.get("name") or "").strip(),
            supplier_id=(item.get("supplierId") or "").strip(),
            props={k: v for k, v in (item.get("props") or {}).items() if v not in (None, "")},
            pads=pads,
        ))

    if no_des:
        warnings.append(f"有 {len(no_des)} 颗器件没有位号（{', '.join(no_des[:5])}），"
                        f"报告里只能按序号指代")
    return comps, warnings, missing


def normalize_mech(raw: object,
                   ctx: units.UnitContext,
                   components: list[classify.Component],
                   judgements: list[classify.Judgement],
                   coords: dict[str, dict]) -> tuple[dict | None, list[str], list[dict]]:
    """
    E4：板框 / 安装孔 / 连接器。

    这一层只做两件事：**换算单位、把判定交给 model/mech.py**。
    几何拼接、面积、孔到板边距离、发现清单全在纯函数里，能脱离编辑器单测。

    `coords` 是位号 -> 原始坐标（mil），来自载荷里的 components 段 ——
    classify.Component 刻意不带坐标（它只服务相识别），所以坐标另取。

    **这里不翻转任何坐标轴。** 上一版对板框的 Y 取反（依据是官方文档那句
    「多边形源是 SVG 坐标系」），而孔、器件的 Y 不取反 —— 于是板框和孔
    被放进了两个不同的坐标系再比距离。Gerber 实测证明多边形源和图元坐标
    数值直接对应，取反是错的（详见 model/mech.parse_polygon_source 的说明）。
    """
    warnings: list[str] = []
    missing: list[dict] = []

    if not isinstance(raw, dict):
        missing.append({"path": "mech",
                        "reason": "探针未返回 E4 段（旧载荷不含板框与孔）"})
        return None, warnings, missing

    outline_raw = raw.get("outline") or {}
    parse_notes: list[str] = []

    def to_mm(x, y) -> tuple[float, float] | None:
        """原始 mil -> mm。X、Y 同样处理，不取反（理由见函数说明）。"""
        xm, ym = ctx.geom_mm(x), ctx.geom_mm(y)
        if xm is None or ym is None:
            return None
        return (xm, ym)

    segments: list[tuple] = []
    arc_count = 0
    prim_count = 0

    for poly in (outline_raw.get("polylines") or []):
        prim_count += 1
        pts_raw, arcs, notes = mech_model.parse_polygon_source(poly.get("source"))
        arc_count += arcs
        for note in notes:
            if note not in parse_notes:
                parse_notes.append(note)
        pts = [p for p in (to_mm(x, y) for x, y in pts_raw) if p is not None]
        if len(pts) < 2:
            warnings.append(f"板框折线 {poly.get('id')} 解析后不足两点，已跳过")
            continue
        segments.extend(mech_model.chains_to_segments(pts))

    for ln in (outline_raw.get("lines") or []):
        prim_count += 1
        a = to_mm(ln.get("x1"), ln.get("y1"))
        b = to_mm(ln.get("x2"), ln.get("y2"))
        if a and b:
            segments.append((a, b))

    for ar in (outline_raw.get("arcs") or []):
        prim_count += 1
        a = to_mm(ar.get("x1"), ar.get("y1"))
        b = to_mm(ar.get("x2"), ar.get("y2"))
        if a and b:
            segments.append((a, b))
            arc_count += 1

    loops, leftovers = mech_model.stitch_loops(segments)

    # ---- 孔 ----
    holes: list[mech_model.Hole] = []
    skipped_component_holes = 0
    for item in (raw.get("holes") or []):
        if item.get("from_component"):
            skipped_component_holes += 1      # 器件焊盘孔归 E3/DFM，不算板级结构孔
            continue
        drill_raw, shape = mech_model.parse_hole(item.get("hole"))
        drill_mm = ctx.geom_mm(drill_raw)
        pad_mm = ctx.geom_mm(mech_model.pad_diameter(item.get("pad")))
        if drill_mm is None:
            missing.append({"path": f"mech.holes[{item.get('padNumber')}].drill_mm",
                            "reason": "平台未返回孔直径"})
        net = (item.get("net") or "").strip() or None
        plated = bool(item.get("plated"))
        holes.append(mech_model.Hole(
            designator=_text(item.get("padNumber")),
            x_mm=ctx.geom_mm(item.get("x")),
            y_mm=ctx.geom_mm(item.get("y")),
            drill_mm=drill_mm,
            pad_mm=pad_mm,
            plated=plated,
            net=net,
            layer=item.get("layer"),
            source="pad",
            kind=mech_model.classify_hole(plated, net, False),
        ))
        if shape and shape.upper() == "SLOT":
            warnings.append(f"孔 {item.get('padNumber')} 是槽孔（SLOT），"
                            f"本版按圆孔直径报，槽长需人工确认")

    # ---- 连接器：复用 E3 的多证据分类，只取 kind=connector ----
    connectors: list[dict] = []
    for comp, judge in zip(components, judgements):
        if judge.kind != classify.KIND_CONNECTOR:
            continue
        c = coords.get(comp.designator) or {}
        pad_nets = [p.net for p in comp.pads]
        connectors.append({
            "designator": comp.designator,
            "footprint": comp.footprint or None,
            "pins": len(comp.pads),
            "pad_nets": pad_nets,
            "nets": sorted({n for n in pad_nets if n}),
            "x_mm": ctx.geom_mm(c.get("x")),
            "y_mm": ctx.geom_mm(c.get("y")),
            "rotation": c.get("rotation"),
            "confidence": judge.confidence,
        })

    doc = mech_model.summarize(loops, leftovers, prim_count, arc_count,
                              holes, connectors,
                              outline_missing_reason=None)
    if parse_notes:
        doc["outline"]["_parse_notes"] = parse_notes
    doc["_counts"]["component_holes_skipped"] = skipped_component_holes
    return doc, warnings, missing


def _phase_to_doc(p: classify.Phase) -> dict:
    """classify.Phase -> extract.json 的 phases[] 条目（report.py 认的键名）。"""
    return {
        "name": p.name,
        "name_source": p.name_source,
        "switch": p.switch,
        "inductor": p.inductor,
        "shunt": p.shunt,
        "min_width_mm": _r(p.min_width_mm),
        "vias": p.vias,
        "via_drill_mm": _r(p.via_drill_mm),
        "mosfet_limit_a": p.mosfet_limit_a,
        "inductor_sat_a": p.inductor_sat_a,
        "mosfet_peak_a": None,        # 峰值电流需要器件脉冲能力，平台不给，留空不编
        "switching_net": p.switching_net,
        "bus_net": p.bus_net,
        "confidence": p.confidence,
        "evidence": p.evidence,
    }


def assemble(payload: dict) -> dict:
    """
    把 JS 探针的原始载荷组装成 extract.json。

    只填 E1；其余阶段一律进 `_missing`，写清是哪一阶段没做，
    这样报告层不会把「没抽」误当「没有」。
    """
    ctx = units.UnitContext()
    warnings: list[str] = list(payload.get("warnings") or [])
    missing: list[dict] = []

    if not payload.get("ok"):
        warnings.append(f"探针未成功：{payload.get('error') or '未返回错误信息'}")

    proj = payload.get("project") or {}
    project = {
        "name": proj.get("name"),
        "revision": None,
        "eda_version": None,
    }
    for key, reason in (("revision", "工程无版本号字段"),
                        ("eda_version", "平台未暴露版本号，需另查（E1 不含）")):
        if project[key] is None:
            missing.append({"path": f"project.{key}", "reason": reason})

    stackup, w, m = normalize_stackup(payload.get("stackup"), ctx)
    warnings += w
    missing += m

    nets, net_counts, w2, m2 = normalize_nets(payload.get("nets"), ctx)
    warnings += w2
    missing += m2

    # ---- E3 器件与相 ----
    components, w3, m3 = normalize_components(payload.get("components"))
    warnings += w3
    missing += m3

    net_index = {n["name"]: n for n in nets}
    phase_result = classify.build_phases(components, net_index)
    warnings += phase_result.problems
    phases = [_phase_to_doc(p) for p in phase_result.phases]
    if not components:
        missing.append({"path": "components",
                        "reason": "探针未返回器件（E3 之前抽取的载荷不含该段）"})

    # ---- E4 结构与固定接口 ----
    # 坐标单独取：classify.Component 不带坐标（它只服务相识别），
    # 而连接器位置与安装孔校验都要坐标。
    coords = {
        (item.get("designator") or "").strip(): {
            "x": item.get("x"), "y": item.get("y"), "rotation": item.get("rotation")}
        for item in (payload.get("components") or []) if isinstance(item, dict)
    }
    gear, w4, m4 = normalize_mech(payload.get("mech_raw"), ctx, components,
                                  phase_result.judgements, coords)
    warnings += w4
    missing += m4

    # ---- E5 制板 / 贴装风险 ----
    # 官方 DFM 可用就采信官方；不可用就只报预检，并把原因写进 _missing。
    # 两种情况都**不产生**「放行」结论 —— 那是 pipeline 的事。
    dfm_doc, m5 = dfm_model.build(payload.get("dfm_raw"), nets, baseline_tier())
    missing += m5
    if not dfm_doc["available"]:
        warnings.append(f"官方 DFM 未执行：{dfm_doc['reason_zh']}；"
                        f"本次只出本地预检（{len(dfm_doc['precheck'])} 条），"
                        f"不代表制板风险已被官方判定。")

    # 双路径互校结果：不一致说明分组逻辑有问题，必须显式喊出来，
    # 不能让它躺在 JSON 里等人自己发现。
    verify = payload.get("verify") or {}
    if verify.get("ok") is False:
        bad = verify.get("mismatch") or []
        warnings.append(
            f"两条抽取路径结果不一致（{len(bad)} 处，例："
            + "；".join(f"{x.get('net')}.{x.get('field')} {x.get('all')} vs {x.get('byNet')}"
                        for x in bad[:3])
            + "）—— 本次数字不可信，先修分组逻辑。")

    for stage, desc in PENDING_STAGES.items():
        missing.append({"path": stage, "reason": f"未实现：{desc}"})

    all_warnings = list(dict.fromkeys(ctx.warnings + warnings))  # 去重保序
    return {
        "_extracted_by": "tools/extract.py",
        "_stage": "E1 叠层 + E2 网络与几何 + E3 器件与相 + E4 结构与固定接口 + E5 DFM 采信",
        "units": {
            "primitive": ctx.primitive_unit,
            "stackup": ctx.stackup_unit,
            "warnings": all_warnings,
            "_note": ("R0 实测：PCB 图元与叠层内部单位均为 mil，见 docs/NOTES_units.md；"
                      "本文件里所有 *_mm 字段已换算完毕，可直接用于计算"),
        },
        "project": project,
        "stackup": stackup,
        "nets": nets,
        "phases": phases,
        "_phase_evidence": {
            "judgements": [
                {"designator": j.designator, "kind": j.kind, "confidence": j.confidence,
                 "evidence": j.evidence, "conflicts": j.conflicts}
                for j in phase_result.judgements
            ],
            "notes": phase_result.notes,
            "problems": phase_result.problems,
            "_note": "相识别是推定不是断言：每条相都带 switching_net/evidence，可逐条查",
        },
        "_net_counts": net_counts,
        "mech": gear,
        "dfm": dfm_doc,
        "_verify": verify or None,
        "board": payload.get("board") or None,
        "_missing": missing,
    }


# --------------------------------------------------------------------------
# 在线通道：启动/复用编辑器会话
# --------------------------------------------------------------------------

def lceda_bin() -> str:
    env = os.environ.get("LCEDA_PRO")
    if env:
        return env
    for cand in (r"C:\Program Files\lceda-pro\lceda-pro.exe",
                 r"C:\Program Files\lceda-pro\lceda-pro",
                 "/Applications/lceda-pro.app/Contents/MacOS/lceda-pro"):
        if Path(cand).exists():
            return cand
    found = shutil.which("lceda-pro")
    if not found:
        raise SystemExit("找不到 lceda-pro，请设环境变量 LCEDA_PRO 指向可执行文件")
    return found


def _clean_stdout(raw: str) -> str:
    """平台会在 stdout 混日志行，只取第一段 JSON 对象。"""
    lines = [ln for ln in raw.splitlines()
             if ln.strip() and not ln.lstrip().startswith(("ERROR", "Warning", "[WARN"))]
    text = "\n".join(lines)
    start = text.find("{")
    if start < 0:
        raise SystemExit(f"探针没有返回 JSON，原始输出：\n{raw[:2000]}")
    return text[start:]


def run_invoke(binary: str, session: str, timeout_ms: int = 120000) -> dict:
    cmd = [binary, "invoke", "--session", session,
           "--code-file", str(PAYLOAD), "--timeout", str(timeout_ms)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    outer = json.loads(_clean_stdout(proc.stdout))
    # `invoke` 的外壳是 {ok, value, logs, durationMs}；探针自己的返回值在 value 里。
    # 不剥这一层的话，assemble 会拿着外壳当载荷：ok=true 却一个字段都读不到，
    # 最后渲染成「叠层 0 层、工程名 None」—— 看起来像板子空，其实是读错层。
    if isinstance(outer.get("value"), dict) and "durationMs" in outer:
        return outer["value"]
    return outer


def open_session(binary: str, project: str) -> str:
    """用本地 .eprj3 起一个无头会话（含 workspace，才能读 PCB）。"""
    subprocess.run([binary, "open", "--path", project, "--headless", "true"],
                   capture_output=True, text=True, timeout=180)
    out = subprocess.run([binary, "session", "list"],
                         capture_output=True, text=True, encoding="utf-8")
    try:
        sessions = json.loads(_clean_stdout(out.stdout)).get("value") or []
    except Exception:  # noqa: BLE001
        raise SystemExit(f"读不出会话列表：{out.stdout[:500]}")
    if not sessions:
        raise SystemExit("open 之后没有活跃会话，请手动执行：\n"
                         f'  {binary} open --path "{project}" --headless true')
    sess = sessions[-1]
    return sess.get("id") or sess.get("sessionId") or sess.get("uuid")


def build_dfm_file(doc: dict, case_name: str) -> dict:
    """extract.json 的 dfm 段 -> case 目录用的 dfm_issues.json。

    这个文件是 `pipeline.load_case` 的**唯一**入口，所以它必须自己说清楚
    「是不是真的跑过官方 DFM」。`available=false` 时 `issues` 是空的，
    但**空不等于通过** —— 这一点由 `pipeline` 检查 `available` 字段兜底。

    预检条目单独放在 `precheck`，不混进 `issues`：前者是我量的，
    后者是官方判的，混在一起以后就分不出谁说的了。
    """
    d = doc.get("dfm") or {}
    mech = doc.get("mech") or {}
    outline = mech.get("outline") or {}
    stack = doc.get("stackup") or {}
    summary = stack.get("_summary") or {}

    size = None
    if outline.get("width_mm") and outline.get("height_mm"):
        size = [outline["width_mm"], outline["height_mm"]]

    # 层数要报铜层数，不是叠层条目数 —— 2 层板在平台里是 9 个条目
    # （含丝印/阻焊/助焊与 zIndex 跳空），直接 len(layers) 会写成「9 层板」。
    copper = [l for l in (stack.get("layers") or []) if l.get("kind") == "copper"]
    copper.sort(key=lambda l: l.get("zIndex") or 0)
    outer_cu = copper[0].get("thickness") if copper else None
    inner = [l.get("thickness") for l in copper[1:-1] if l.get("thickness")]
    inner_cu = min(inner) if inner else None

    board = {
        "size_mm": size,
        "layers": summary.get("copper_layers") or (len(copper) or None),
        # 叠层内部是 mm，这里统一换成 μm：档位表与工艺单都用 μm。
        "outer_copper_um": round(outer_cu * 1000, 1) if outer_cu else None,
        "inner_copper_um": round(inner_cu * 1000, 1) if inner_cu else None,
        "quantity": None,
        "rev": None,
    }

    return {
        "_comment": ("FabLoop 导出：issues 只装官方 PCB_Dfm.checkDfm() 条目，"
                     "precheck 是本工具自有的几何预检（非官方判定）。"),
        "_invariant": ("len(issues) 必须等于官方返回条数；available=false 时 issues 为空"
                       "且**不得**被解释为「无风险」。FabLoop 不新增、不删除官方条目。"),
        "_source": d.get("engine") or "PCB_Dfm.checkDfm",
        "_generated_by": "tools/extract.py --dfm-out",
        "case": case_name,
        "available": d.get("available", False),
        "reason": d.get("reason", ""),
        "reason_zh": d.get("reason_zh", ""),
        "build_type": d.get("build_type", ""),
        "attempts": d.get("attempts") or [],
        "availability_raw": d.get("availability_raw"),
        "failedItems": d.get("failed_items"),
        "warnings": d.get("warnings") or [],
        "board": board,
        "issues": d.get("issues") or [],
        "precheck": {
            "baseline": d.get("precheck_baseline", ""),
            "items": d.get("precheck") or [],
            "notes": d.get("precheck_notes") or [],
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="T05 抽取：.eprj3 -> extract.json（只读）")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--raw", help="已保存的探针原始载荷 JSON（离线）")
    src.add_argument("--project", help="本地 .eprj3 路径（自动起无头会话）")
    src.add_argument("--session", help="复用已存在的会话 uuid")
    ap.add_argument("--out", help="输出路径；不给则打到标准输出")
    ap.add_argument("--dfm-out", help="另存一份 case 用的 dfm_issues.json（含官方条目与预检）")
    ap.add_argument("--dfm-replay",
                    help="离线载荷缺 dfm_raw 时，注入一份实测记录（tests/data/dfm_availability_record.json）。"
                         "可用性是**机器属性**，同一构建下可回放；issues 从不回放。")
    ap.add_argument("--keep-raw", help="把探针原始载荷另存一份，便于复核换算过程")
    args = ap.parse_args(argv)

    if args.raw:
        payload = read_payload(args.raw)
        if args.dfm_replay and "dfm_raw" not in payload:
            rec = json.loads(Path(args.dfm_replay).read_text(encoding="utf-8"))
            if "dfm_raw" not in rec:
                raise SystemExit(f"{args.dfm_replay} 里没有 dfm_raw 段，无法回放")
            payload["dfm_raw"] = rec["dfm_raw"]
            payload.setdefault("warnings", []).append(
                "DFM 可用性为离线回放（实测记录），非本次现场探测")
    else:
        binary = lceda_bin()
        session = args.session or open_session(binary, args.project or "")
        payload = run_invoke(binary, session)
        if args.keep_raw:
            Path(args.keep_raw).parent.mkdir(parents=True, exist_ok=True)
            Path(args.keep_raw).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    doc = assemble(payload)
    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")

    if args.dfm_out:
        case_name = Path(args.dfm_out).resolve().parent.name
        Path(args.dfm_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.dfm_out).write_text(
            json.dumps(build_dfm_file(doc, case_name), ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
        print(f"dfm_issues.json 已写出：{args.dfm_out}", file=sys.stderr)

    st = doc.get("stackup") or {}
    chk = st.get("_check") or {}
    print(f"工程：{doc['project']['name']}　叠层 {len(st.get('layers') or [])} 层，"
          f"总厚 {chk.get('total_mm')} mm", file=sys.stderr)
    if chk.get("self_consistent") is False:
        print(f"[!] 叠层不自洽，偏差 {chk.get('delta_pct'):.2%}", file=sys.stderr)
    for w in doc["units"]["warnings"]:
        print(f"[!] {w}", file=sys.stderr)
    dfm = doc.get("dfm") or {}
    if dfm.get("available"):
        print(f"官方 DFM：可用，{len(dfm.get('issues') or [])} 条风险", file=sys.stderr)
    else:
        print(f"官方 DFM：不可用（{dfm.get('reason') or '未说明'}），"
              f"预检 {len(dfm.get('precheck') or [])} 条 —— 不等于「无风险」", file=sys.stderr)
    print(f"缺失项 {len(doc['_missing'])} 条（未实现阶段已列出）", file=sys.stderr)

    if not args.out:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/extract.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
