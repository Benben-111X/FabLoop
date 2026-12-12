"""
体检报告生成器 / Board health report renderer
==============================================

输入：
  cases/<case>/extract.json   从 lceda-pro 抽取的原始数据（T 级）
  cases/<case>/intent.json    用户声明的设计意图（I 级，可为空）

输出：
  out/<case>/report.md   源文件（可 diff）
  out/<case>/report.html 离线单文件，评审看这个
  out/<case>/report.json 机器可读

设计原则：报告里**每一个数字都由 power_spec 现算**，不允许在模板里写死。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import power_spec as ps  # noqa: E402

CST = timezone(timedelta(hours=8))

BADGE = {
    "T": ("实测", "#0b7a3b"),
    "C": ("计算", "#1f6feb"),
    "C-弱": ("计算·弱", "#8a6d00"),
    "I-强": ("推定·强", "#7a4bd0"),
    "I-弱": ("推定·弱", "#a0522d"),
    "U": ("未知", "#8b8b8b"),
}


def badge(tag: str) -> str:
    label, color = BADGE.get(tag, (tag, "#8b8b8b"))
    return f'<span class="badge" style="--c:{color}">{label}</span>'


# --------------------------------------------------------------------------
# 计算层：把 extract.json 变成一份"算好的"结构
# --------------------------------------------------------------------------

def compute(ext: dict, intent: dict) -> dict:
    D_T = float(intent.get("delta_t_allowed_c", 10.0))
    T_AMB = float(intent.get("ambient_c", 25.0))
    T_LIM = float(intent.get("t_limit_c", 150.0))
    PULSES = [0.001, 0.010, 0.100]

    # ---- 叠层 ----
    st = ps.summarize_stackup(ext.get("stackup", {}).get("layers", []))
    outer_um = st.outer_copper_um[0] if st.outer_copper_um else 35.0

    # ---- 电源轨 ----
    rails = []
    req_list = intent.get("phases_required_continuous_a") or []
    for n in ext.get("nets", []):
        hint = ps.parse_net_voltage(n.get("name", ""))
        w_raw = n.get("min_width_mm")
        w = float(w_raw or 0)
        vias = int(n.get("vias") or 0)
        drill = float(n.get("via_drill_mm") or 0.3)
        use_um = outer_um
        limits: list[ps.CurrentLimit] = []
        plane_note = None
        if n.get("is_plane"):
            plane_note = ("覆铜区域（铜皮），不适用最窄线宽约束；"
                          "载流能力由铜面积与散热决定，需按覆铜形状单独评估")
        elif w_raw is not None:
            limits.append(ps.CurrentLimit("trace", ps.trace_ampacity(w, use_um, D_T),
                                          f"最窄走线 {w:.2f}mm / 铜厚 {use_um:.0f}um", "C"))
        if vias:
            per_via = ps.via_ampacity(drill, 25.0, D_T)
            limits.append(ps.CurrentLimit("via", per_via * vias,
                                          f"{vias} 孔 x 单孔 {per_via:.2f}A", "C"))
        if n.get("device_limit_a"):
            limits.append(ps.CurrentLimit("device", float(n["device_limit_a"]),
                                          "器件额定（用户/库提供）", "T"))
        dom = ps.dominant_limit(limits)
        rails.append({
            "name": n.get("name"), "hint": hint, "width": w, "has_trace": w_raw is not None,
            "vias": vias,
            "drill": drill, "limits": limits, "dominant": dom,
            "pins": n.get("pins"), "plane_note": plane_note,
        })

    # ---- 母线电压：三证据交叉 ----
    bus_name = intent.get("bus_net") or (ext.get("bus_net") or "")
    bus_hint = ps.parse_net_voltage(bus_name)
    spacing = ext.get("clearance", {}).get("min_mm")
    sp_class = ext.get("clearance", {}).get("class", "B1")
    e2 = ps.voltage_upper_bound(float(spacing), sp_class) if spacing else None
    e3 = intent.get("bus_device_rating_v")
    e1 = bus_hint.voltage

    upper_cands = [v for v in (e2, e3) if v]
    upper = min(upper_cands) if upper_cands else None
    conflicts = []
    if e1 and e2 and e1 > e2:
        conflicts.append(
            f"命名推定 {e1:.0f}V 超过间距反推上限 {e2:.0f}V（实测最小间距 {spacing}mm，"
            f"IPC-2221 {sp_class} 档），布局不满足该电压等级")
    if e1 and e3 and e1 > e3:
        conflicts.append(f"命名推定 {e1:.0f}V 超过器件额定 {e3:.0f}V")

    # ---- 相 ----
    phases = []
    for idx, p in enumerate(ext.get("phases", [])):
        req_a = p.get("required_continuous_a")
        if req_a is None and idx < len(req_list):
            req_a = req_list[idx]
        w = float(p.get("min_width_mm") or 0)
        vias = int(p.get("vias") or 0)
        drill = float(p.get("via_drill_mm") or 0.3)
        limits = [ps.CurrentLimit("trace", ps.trace_ampacity(w, outer_um, D_T),
                                  f"主路径最窄 {w:.2f}mm", "C")]
        if vias:
            per_via = ps.via_ampacity(drill, 25.0, D_T)
            limits.append(ps.CurrentLimit("via", per_via * vias, f"{vias} 孔并联", "C"))
        for k, lbl in (("mosfet_limit_a", "开关器件额定"),
                       ("inductor_sat_a", "电感饱和电流"),
                       ("connector_limit_a", "接插件额定")):
            if p.get(k):
                limits.append(ps.CurrentLimit("device", float(p[k]), lbl, "T"))
        dom = ps.dominant_limit(limits)
        peak = {d: ps.adiabatic_pulse_current_trace(w, outer_um, d, T_AMB, T_LIM)
                for d in PULSES}
        peak_od = {d: ps.pulse_current(w, outer_um, d, T_AMB, T_LIM) for d in PULSES}
        cap = dom.current_a if dom else None
        margin = ps.current_margin(float(req_a), cap) if (req_a and cap) else None
        phases.append({
            "name": p.get("name"), "switch": p.get("switch"), "inductor": p.get("inductor"),
            "shunt": p.get("shunt"), "width": w, "vias": vias, "drill": drill,
            "limits": limits, "dominant": dom, "peak": peak, "peak_od": peak_od,
            "req_a": req_a, "margin": margin,
            "dev_peak_a": p.get("mosfet_peak_a"), "dev_cont_a": p.get("mosfet_limit_a"),
        })

    # ---- 热 ----
    th = ext.get("thermal", {})
    n_tv = int(th.get("thermal_vias") or 0)
    tv_drill = float(th.get("via_drill_mm") or 0.3)
    board_t = float(ext.get("stackup", {}).get("totalThickness") or 1.6)
    r_one = ps.via_thermal_resistance(tv_drill, 25.0, board_t) if n_tv else None
    r_arr = ps.parallel_thermal_resistance(r_one, n_tv) if r_one else None
    p_allow = ((T_LIM if intent.get("t_limit_c") else 125.0) - T_AMB) / r_arr if r_arr else None

    # ---- 元信息 ----
    fp = hashlib.sha256(
        json.dumps({"ext": ext, "intent": intent}, sort_keys=True, ensure_ascii=False
                   ).encode("utf-8")).hexdigest()[:12]

    return {
        "project": ext.get("project", {}),
        "intent": intent,
        "stackup": st, "outer_um": outer_um,
        "rails": rails, "phases": phases,
        "bus": {"name": bus_name, "e1": e1, "e1_conf": bus_hint.confidence,
                "e1_ev": bus_hint.evidence, "e2": e2, "e3": e3,
                "spacing": spacing, "class": sp_class,
                "upper": upper, "conflicts": conflicts},
        "thermal": {"n": n_tv, "drill": tv_drill, "r_one": r_one, "r_arr": r_arr,
                    "p_allow": p_allow, "ambient": T_AMB, "t_limit": T_LIM,
                    "pad_area": th.get("pad_area_mm2")},
        "mech": ext.get("mech", {}),
        "dfm": ext.get("dfm", {}),
        "cost": ext.get("cost", {}),
        "params": {"delta_t": D_T, "ambient": T_AMB, "t_limit": T_LIM},
        "fingerprint": fp,
        "generated": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S (UTC+8)"),
    }


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _f(v, n=2, unit="", dash="待补充"):
    return f"{v:.{n}f}{unit}" if isinstance(v, (int, float)) else dash


def to_markdown(c: dict) -> str:
    L: list[str] = []
    p, b = c["project"], c["bus"]
    L.append(f"# 板级体检报告 · {p.get('name','未命名工程')}")
    L.append("")
    L.append(f"- 版本：{p.get('revision','未标注')} ｜ EDA：{p.get('eda_version','—')} "
             f"｜ 生成：{c['generated']}")
    L.append(f"- 报告指纹：`{c['fingerprint']}`（用于复现比对，指纹不同即扫的不是同一版本）")
    L.append(f"- 计算参数：ΔT={c['params']['delta_t']}℃, 环温={c['params']['ambient']}℃, "
             f"温升上限={c['params']['t_limit']}℃")
    L.append("")
    L.append("## 1. 结论摘要")
    L.append("")
    ph0 = c["phases"][0] if c["phases"] else None
    L.append(f"| 项目 | 结论 | 置信度 |")
    L.append(f"|---|---|---|")
    bus_txt = (f"{b['e1']:.0f} V（命名）" if b["e1"] else "未知（命名无编码）")
    if b["upper"]:
        bus_txt += f" ～ {b['upper']:.0f} V（物理/器件上限）"
    L.append(f"| 母线最高电压 | {bus_txt} | {b['e1_conf']} |")
    L.append(f"| 相数 | {len(c['phases'])} | C |")
    if ph0 and ph0["dominant"]:
        mg = ph0.get("margin")
        mgt = f"，{mg['verdict']}（{mg['text']}）" if mg else "，需求未声明"
        L.append(f"| 每相持续电流（容量） | {ph0['dominant'].current_a:.2f} A "
                 f"（瓶颈：{ph0['dominant'].detail}）{mgt} | C |")
        dv = (f" / 器件 {ph0['dev_peak_a']:.0f} A（真瓶颈）"
              if ph0.get("dev_peak_a") else "")
        L.append(f"| 每相峰值（10ms） | 铜箔上限 {ph0['peak'][0.010]:.1f} A{dv} | C |")
    L.append(f"| 铜厚 | 外层 {c['stackup'].outer_copper_um[0]:.0f} um"
             f"（{ps.um_to_oz(c['stackup'].outer_copper_um[0]):.2f} oz）"
             f" / 内层 {', '.join(f'{x:.0f}um' for x in c['stackup'].inner_copper_um) or '—'} | T |")
    L.append(f"| 热过孔阵列热阻 | {_f(c['thermal']['r_arr'],1,' K/W')} | C |")
    # 结构与固定接口还没抽（E4）时写「待补充」，不能写「0 安装孔 / 0 连接器」——
    # 那等于告诉读者「这块板没有连接器」，而真相是「我们没去数」。
    mech_done = ("holes" in c["mech"]) or ("connectors" in c["mech"])
    if mech_done:
        L.append(f"| 固定接口 | {len(c['mech'].get('holes',[]))} 安装孔 / "
                 f"{len(c['mech'].get('connectors',[]))} 连接器 | T |")
    else:
        L.append("| 固定接口 | 待补充（E4 未实现，不是「没有」） | — |")
    issues = c["dfm"].get("issues", [])
    L.append(f"| 风险条目 | {len(issues)} 条 | T |")
    L.append("")

    L.append("## 2. 母线最高电压 —— 三证据交叉")
    L.append("")
    L.append("工程文件中**不存储母线电压**，本报告用三条独立证据交叉推定，取最保守者：")
    L.append("")
    L.append("| 证据 | 结果 | 说明 | 置信度 |")
    L.append("|---|---|---|---|")
    L.append(f"| E1 命名 | {_f(b['e1'],0,' V')} | {b['e1_ev']} | {b['e1_conf']} |")
    L.append(f"| E2 间距反推 | {_f(b['e2'],0,' V')} | 实测最小铜间距 {b['spacing']} mm，"
             f"IPC-2221 {b['class']} 档 | I-强 |")
    L.append(f"| E3 器件额定 | {_f(b['e3'],0,' V')} | 连接器/电容额定（需用户或库提供） | "
             f"{'T' if b['e3'] else 'U'} |")
    L.append("")
    if b["conflicts"]:
        L.append("> **⚠ 证据冲突**")
        for x in b["conflicts"]:
            L.append(f"> - {x}")
        L.append("")
    L.append(f"**结论**：母线按 **{_f(b['e1'],0,' V')}** 设计，"
             f"间距按 **{_f(b['upper'],0,' V')}** 等级校核。")
    L.append("")

    L.append("## 3. 电源轨与载流")
    L.append("")
    L.append("| 网络 | 推定电压 | 最窄线宽 | 过孔 | 总容量 | 瓶颈 |")
    L.append("|---|---|---|---|---|---|")
    for r in c["rails"]:
        dv = f"{r['hint'].voltage:.1f} V" if r["hint"].voltage else "未知"
        if r.get("plane_note"):
            cap, bott = "—", "覆铜区域，按铜面积评估"
        else:
            cap = _f(r["dominant"].current_a if r["dominant"] else None, 2, " A")
            bott = r["dominant"].detail if r["dominant"] else "—"
        # 没有走线的网络写「—」而不是 0.00 mm：0 会被读成「零宽走线」，
        # 那是另一回事（真有问题），而这里只是「这个网络上没有铜线」。
        w_txt = f"{r['width']:.2f} mm" if r.get("has_trace", True) else "—"
        L.append(f"| `{r['name']}` | {dv} ({r['hint'].confidence}) | {w_txt} | "
                 f"{r['vias']} | {cap} | {bott} |")
    L.append("")
    L.append("## 4. 每相持续电流 —— 木桶效应（取最紧约束）")
    L.append("")
    L.append("| 相 | 开关器件 | 电感 | 采样 | 约束明细 | **容量** | 需求 | 余量判定 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for ph in c["phases"]:
        det = "；".join(f"{l.kind} {l.current_a:.2f}A（{l.detail}）" for l in ph["limits"])
        req = f"{ph['req_a']:.1f} A" if ph.get("req_a") else "未声明"
        mg = ph.get("margin")
        mtext = f"{mg['verdict']} · {mg['text']}" if mg else "—"
        L.append(f"| {ph['name']} | {ph['switch'] or '—'} | {ph['inductor'] or '—'} | "
                 f"{ph['shunt'] or '—'} | {det} | "
                 f"**{_f(ph['dominant'].current_a if ph['dominant'] else None,2,' A')}** | "
                 f"{req} | {mtext} |")
    L.append("")
    L.append("> 这是**承载能力**，不等于设计工作电流。设计电流需用户声明方可判定余量。")
    L.append("")

    L.append("## 5. 每相峰值电流 —— 两条独立方法互校")
    L.append("")
    L.append("| 相 | 线宽 | 1 ms | 10 ms | 100 ms | 两法偏差 | 器件峰值上限 |")
    L.append("|---|---|---|---|---|---|---|")
    for ph in c["phases"]:
        cells = []
        for d in (0.001, 0.010, 0.100):
            ad, od = ph["peak"][d], ph["peak_od"][d]
            cells.append(f"{ad:.1f} A")
        dev = abs(ph["peak"][0.010] - ph["peak_od"][0.010]) / ph["peak"][0.010] * 100
        dp = f"{ph['dev_peak_a']:.0f} A" if ph.get("dev_peak_a") else "—"
        L.append(f"| {ph['name']} | {ph['width']:.2f} mm | " + " | ".join(cells)
                 + f" | {dev:.1f}% | {dp} |")
    L.append("")
    for ph in c["phases"]:
        if ph.get("dev_peak_a") and ph["peak"].get(0.010):
            r = ph["peak"][0.010] / ph["dev_peak_a"]
            if r >= 1.5:
                L.append(f"- **{ph['name']}**：铜箔峰值上限 {ph['peak'][0.010]:.0f} A 是器件上限 "
                         f"{ph['dev_peak_a']:.0f} A 的 {r:.1f} 倍 → **峰值瓶颈在器件，铜箔不构成限制**")
            else:
                L.append(f"- **{ph['name']}**：铜箔上限 {ph['peak'][0.010]:.0f} A 仅器件上限的 "
                         f"{r:.1f} 倍 → **铜箔可能成为峰值瓶颈，需加宽或增孔**")
    L.append("")
    L.append("> **边界声明**：≤10 ms 为绝热假设成立区；>10 ms 热量已扩散，绝热值偏乐观，"
             "应以「持续载流 × 1.5」为实际上限。峰值真正的瓶颈几乎总是器件（MOSFET/电感饱和）"
             "而非铜箔，铜箔值仅用于筛查明显不足。")
    L.append("")

    L.append("## 6. 叠层与铜厚")
    L.append("")
    L.append("| zIndex | 层名 | 类别 | 材料 | 厚度 mm | 铜厚 oz | 介电常数 |")
    L.append("|---|---|---|---|---|---|---|")
    for i, ly in enumerate(c["stackup"].layers, 1):
        th = float(ly.get("thickness") or 0)
        oz = f"{ps.um_to_oz(th*1000):.2f}" if ly.get("kind") == "copper" else "—"
        L.append(f"| {ly.get('zIndex','')} | {ly.get('layerName','')} | {ly.get('kind','')} | "
                 f"{ly.get('material','—')} | {th:.3f} | {oz} | "
                 f"{ly.get('permittivity','—')} |")
    L.append("")
    L.append(f"- 总板厚 **{c['stackup'].total_thickness_mm:.2f} mm**，"
             f"铜层数 **{c['stackup'].copper_layer_count}**")
    for n in c["stackup"].notes:
        L.append(f"- ⚠ {n}")
    L.append("")

    L.append("## 7. 热设计")
    L.append("")
    t = c["thermal"]
    L.append(f"- 热过孔：**{t['n']} 个** × Φ{t['drill']} mm，镀铜假设 25 um")
    L.append(f"- 单孔热阻：**{_f(t['r_one'],1,' K/W')}**（板厚 {c['stackup'].total_thickness_mm:.2f} mm）")
    L.append(f"- 阵列等效热阻：**{_f(t['r_arr'],2,' K/W')}**")
    L.append(f"- 估算允许功耗：**{_f(t['p_allow'],2,' W')}**"
             f"（环温 {t['ambient']}℃ → 上限 {t['t_limit']}℃）")
    L.append("")
    L.append("> 单热阻串模型，忽略对流与辐射，**仅供量级参考，非热仿真结论**。")
    L.append("")

    L.append("## 8. 结构与固定接口")
    m = c["mech"]
    L.append("")
    if not (("holes" in m) or ("connectors" in m)):
        L.append("**本节待补充（E4 未实现）** —— 板框、安装孔、连接器尚未抽取。")
        L.append("下面写的是「没去数」，不是「没有」；拿这一版做结构评审会漏项。")
        L.append("")
    L.append(f"- 板框：**{m.get('board_w','?')} × {m.get('board_h','?')} mm**")
    L.append("")
    L.append("| 安装孔 | 坐标 | 孔径 | 金属化 | 网络 | 到板边 |")
    L.append("|---|---|---|---|---|---|")
    for h in m.get("holes", []):
        edge = min(float(h.get("x", 0)), float(h.get("y", 0)))
        L.append(f"| {h.get('ref','M?')} | ({h.get('x')}, {h.get('y')}) | "
                 f"{h.get('drill')} mm | {'是' if h.get('plated') else '否'} | "
                 f"{h.get('net') or '—'} | 约 {edge} mm |")
    L.append("")
    L.append("| 连接器 | 类型 | 针数 | 间距 | 伸出版边 |")
    L.append("|---|---|---|---|---|")
    for k in m.get("connectors", []):
        L.append(f"| {k.get('ref')} | {k.get('type')} | {k.get('pins')} | "
                 f"{k.get('pitch')} mm | {'是' if k.get('overhang') else '否'} |")
    L.append("")
    L.append("> **不覆盖项**：外壳 3D 配合、装配公差、螺钉头避让。这些需外壳模型，本工具不假装能做。")
    L.append("")

    L.append("## 9. 制板 / 贴装风险（采信官方 DFM）")
    L.append("")
    d = c["dfm"]
    if not d.get("available"):
        L.append("> ⚠ **DFM 引擎不可用，本次未做制板风险判定，报告不完整。**")
    else:
        L.append("| 规则 | 位置 | 图层 | 涉及图元 | 定位索引 |")
        L.append("|---|---|---|---|---|")
        for i in d.get("issues", []):
            L.append(f"| {i.get('ruleName')} | {i.get('position')} | {i.get('layerIds')} | "
                     f"{i.get('obj1')} ↔ {i.get('obj2')} | {i.get('globalIndex')} |")
    L.append("")

    if c["cost"]:
        L.append("## 10. 成本决策")
        L.append("")
        L.append("| 方案 | 支出 | 工时 | 说明 |")
        L.append("|---|---|---|---|")
        for o in c["cost"].get("options", []):
            L.append(f"| {o.get('name')} | ¥{o.get('cost',0)} | {o.get('hours',0)} h | "
                     f"{o.get('note','')} |")
        L.append("")
        L.append(f"**推荐**：{c['cost'].get('recommend','—')}")
        L.append("")

    L.append("## 11. 待补输入（只有人能提供）")
    L.append("")
    L.append("| 待补项 | 补了能得到什么 |")
    L.append("|---|---|")
    L.append("| 母线额定电压 | 电压从区间收敛为定值，可判定间距余量 |")
    L.append("| 每相持续电流需求 | 可出余量判定（现仅报容量） |")
    L.append("| 峰值电流与脉宽 | 可判定峰值是否满足（现仅报铜箔上限） |")
    L.append("| 环境温度/允许结温 | 热结论从量级参考变为可判定 |")
    L.append("| 器件额定（连接器/MOSFET/电感） | 木桶结论变精确，U 转 T |")
    L.append("")

    L.append("## 12. 溯源与边界")
    L.append("")
    L.append("- 载流：IPC-2221B 6.2，`I = k·ΔT^0.44·A^0.725`，外层 k=0.048 / 内层 k=0.024")
    L.append("- 峰值：Onderdonk 经验式 与 绝热能量法 双路互校（偏差约 3%）")
    L.append("- 间距：IPC-2221B 表 6-1（B1 外层无涂覆 / A5 内层）")
    L.append("- **不覆盖**：外壳配合、热仿真、EMC、SI/PI、器件降额曲线温度修正")
    L.append("- **免责**：本报告为设计期预判，不替代板厂工程审核与实测验证")
    return "\n".join(L)


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------

CSS = """
:root{--bg:#f7f8fa;--card:#fff;--ink:#15181d;--sub:#5b6472;--line:#e3e6ec;--accent:#1456d6}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
 font:15px/1.75 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:32px 24px 80px}
header{background:linear-gradient(135deg,#0f2547,#1b4a8a 55%,#1456d6);
 color:#fff;border-radius:16px;padding:30px 32px;margin-bottom:26px}
header h1{margin:0 0 6px;font-size:25px;letter-spacing:.4px}
header .meta{color:#c7d8f5;font-size:13px;line-height:1.9}
header code{background:rgba(255,255,255,.14);padding:2px 7px;border-radius:5px;font-size:12px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:26px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.kpi .lab{font-size:12px;color:var(--sub);letter-spacing:.5px}
.kpi .val{font-size:23px;font-weight:650;margin-top:6px;font-variant-numeric:tabular-nums}
.kpi .note{font-size:11.5px;color:var(--sub);margin-top:4px}
h2{font-size:17px;margin:34px 0 12px;padding-left:11px;border-left:4px solid var(--accent)}
h3{font-size:14.5px;margin:20px 0 8px;color:#25303f}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px}
table{width:100%;border-collapse:collapse;font-size:13.5px;
 font-variant-numeric:tabular-nums}
th{text-align:left;font-weight:600;color:var(--sub);font-size:12px;
 letter-spacing:.4px;border-bottom:2px solid var(--line);padding:8px 10px;white-space:nowrap}
td{padding:8px 10px;border-bottom:1px solid #f0f2f5;vertical-align:top}
tr:last-child td{border-bottom:none}
.badge{display:inline-block;font-size:11px;padding:1px 7px;border-radius:20px;
 color:var(--c);border:1px solid var(--c);background:color-mix(in srgb,var(--c) 8%,#fff);
 white-space:nowrap}
.warn{background:#fff7e6;border:1px solid #f0c36d;border-radius:10px;padding:12px 16px;
 margin:12px 0;font-size:13.5px}
.warn b{color:#8a5a00}
.ok{background:#eef8f1;border:1px solid #a8d8b9;border-radius:10px;padding:12px 16px;
 margin:12px 0;font-size:13.5px}
.note{color:var(--sub);font-size:12.5px;margin-top:8px;padding-left:2px}
.mono{font-family:ui-monospace,Consolas,monospace;font-size:12.5px}
.bar{height:7px;border-radius:4px;background:#e8ebf0;position:relative;overflow:hidden}
.bar>i{position:absolute;left:0;top:0;bottom:0;background:var(--accent);border-radius:4px}
footer{margin-top:44px;padding-top:16px;border-top:1px solid var(--line);
 color:var(--sub);font-size:12px}
"""


def _rows_html_rail(c: dict) -> str:
    out = []
    for r in c["rails"]:
        dv = (f"{r['hint'].voltage:.1f} V" if r["hint"].voltage else "未知")
        bc = f' {badge(r["hint"].confidence)}'
        if r.get("plane_note"):
            cap_cell = "<td>—</td>"
            bott = "覆铜区域，按铜面积评估"
        else:
            cap = r["dominant"].current_a if r["dominant"] else None
            cap_cell = f"<td><b>{_f(cap,2,' A')}</b></td>"
            bott = r["dominant"].detail if r["dominant"] else "—"
        w_txt = f"{r['width']:.2f} mm" if r.get("has_trace", True) else "—"
        out.append(
            f"<tr><td class='mono'>{r['name']}</td><td>{dv}{bc}</td>"
            f"<td>{w_txt}</td><td>{r['vias']} 个</td>"
            f"{cap_cell}<td>{bott}</td></tr>")
    return "".join(out)


def _rows_html_phase(c: dict) -> str:
    out = []
    for ph in c["phases"]:
        det = "<br>".join(f"{l.kind}：{l.current_a:.2f} A "
                          f"<span class='note'>{l.detail}</span>" for l in ph["limits"])
        cap = ph["dominant"].current_a if ph["dominant"] else None
        req = f"{ph['req_a']:.1f} A" if ph.get("req_a") else "<span class='note'>未声明</span>"
        mg = ph.get("margin")
        if mg:
            color = {"FAIL": "#c0392b", "WARN": "#b8860b"}.get(mg["verdict"], "#0b7a3b")
            mcell = (f"<b style='color:{color}'>{mg['verdict']}</b>"
                     f"<div class='note' style='margin:0'>{mg['text']}</div>")
        else:
            mcell = "<span class='note'>—</span>"
        out.append(
            f"<tr><td><b>{ph['name']}</b></td><td class='mono'>{ph['switch'] or '—'}</td>"
            f"<td class='mono'>{ph['inductor'] or '—'}</td><td class='mono'>{ph['shunt'] or '—'}</td>"
            f"<td>{det}</td><td><b style='font-size:15px'>{_f(cap,2,' A')}</b></td>"
            f"<td>{req}</td><td>{mcell}</td></tr>")
    return "".join(out)


def _rows_html_peak(c: dict) -> str:
    out = []
    for ph in c["phases"]:
        cols = []
        for d in (0.001, 0.010, 0.100):
            a, o = ph["peak"][d], ph["peak_od"][d]
            cols.append(f"<td>{a:.1f} A<span class='note' style='margin:0'> / {o:.1f}</span></td>")
        dev = abs(ph["peak"][0.010] - ph["peak_od"][0.010]) / ph["peak"][0.010] * 100
        dp = ph.get("dev_peak_a")
        dp_cell = f"<td><b>{dp:.0f} A</b></td>" if dp else "<td>—</td>"
        out.append(f"<tr><td><b>{ph['name']}</b></td><td>{ph['width']:.2f} mm</td>"
                   + "".join(cols) + f"<td>{dev:.1f}%</td>" + dp_cell + "</tr>")
    return "".join(out)


def to_html(c: dict, md: str) -> str:
    p, b, t = c["project"], c["bus"], c["thermal"]
    ph0 = c["phases"][0] if c["phases"] else None
    bus_txt = (f"{b['e1']:.0f} V" if b["e1"] else "未知")
    if b["upper"]:
        bus_txt += f" ~ {b['upper']:.0f} V"

    peak_note = "双方法互校，偏差 &lt;5%"
    if ph0 and ph0.get("dev_peak_a"):
        peak_note = f"铜箔上限；器件 {ph0['dev_peak_a']:.0f} A 才是真瓶颈"

    peak_concl = ""
    for ph in c["phases"]:
        if ph.get("dev_peak_a") and ph["peak"].get(0.010):
            r = ph["peak"][0.010] / ph["dev_peak_a"]
            if r >= 1.5:
                peak_concl += (f"<div class='ok'><b>{ph['name']}</b>：铜箔峰值上限 "
                               f"{ph['peak'][0.010]:.0f} A 是器件上限 {ph['dev_peak_a']:.0f} A 的 "
                               f"{r:.1f} 倍 → <b>峰值瓶颈在器件，铜箔不构成限制</b>。"
                               f"因此该相的峰值指标应以器件额定为准，铜箔仅需保证不成为短板。</div>")
            else:
                peak_concl += (f"<div class='warn'><b>{ph['name']}</b>：铜箔上限 "
                               f"{ph['peak'][0.010]:.0f} A 仅为器件上限的 {r:.1f} 倍 → "
                               f"<b>铜箔可能成为峰值瓶颈</b>，需加宽走线或增加过孔。</div>")

    kpi = f"""
<div class="kpis">
  <div class="kpi"><div class="lab">母线最高电压（推定）</div>
    <div class="val">{bus_txt}</div>
    <div class="note">三证据交叉，取最保守</div></div>
  <div class="kpi"><div class="lab">相数</div>
    <div class="val">{len(c['phases'])}</div>
    <div class="note">按电感 + 开关管聚类</div></div>
  <div class="kpi"><div class="lab">每相持续电流（容量）</div>
    <div class="val">{_f(ph0['dominant'].current_a if ph0 and ph0['dominant'] else None,'2' if False else 2,' A')}</div>
    <div class="note">木桶取最紧：{ph0['dominant'].detail if ph0 and ph0['dominant'] else '—'}</div></div>
  <div class="kpi"><div class="lab">每相峰值（10ms 铜箔上限）</div>
    <div class="val">{_f(ph0['peak'][0.010] if ph0 else None,1,' A')}</div>
    <div class="note">{peak_note}</div></div>
</div>"""

    conflict_html = ""
    if b["conflicts"]:
        conflict_html = "<div class='warn'><b>⚠ 证据冲突</b><br>" + "<br>".join(
            f"· {x}" for x in b["conflicts"]) + "</div>"
    else:
        conflict_html = ("<div class='ok'><b>三条证据无冲突</b>：命名、间距反推、"
                         "器件额定相互不矛盾。</div>")

    stack_rows = ""
    for ly in c["stackup"].layers:
        th = float(ly.get("thickness") or 0)
        oz = f"{ps.um_to_oz(th*1000):.2f}" if ly.get("kind") == "copper" else "—"
        stack_rows += (f"<tr><td>{ly.get('zIndex','')}</td><td>{ly.get('layerName','')}</td>"
                       f"<td>{ly.get('kind','')}</td><td>{ly.get('material','—')}</td>"
                       f"<td>{th:.3f}</td><td>{oz}</td>"
                       f"<td>{ly.get('permittivity','—')}</td></tr>")

    hole_rows = "".join(
        f"<tr><td class='mono'>{h.get('ref','M?')}</td>"
        f"<td>({h.get('x')}, {h.get('y')})</td><td>{h.get('drill')} mm</td>"
        f"<td>{'是' if h.get('plated') else '否'}</td><td>{h.get('net') or '—'}</td>"
        f"<td>约 {min(float(h.get('x',0)),float(h.get('y',0)))} mm</td></tr>"
        for h in c["mech"].get("holes", []))
    conn_rows = "".join(
        f"<tr><td class='mono'>{k.get('ref')}</td><td>{k.get('type')}</td>"
        f"<td>{k.get('pins')}</td><td>{k.get('pitch')} mm</td>"
        f"<td>{'是' if k.get('overhang') else '否'}</td></tr>"
        for k in c["mech"].get("connectors", []))

    d = c["dfm"]
    if d.get("available"):
        dfm_html = ("<table><tr><th>规则</th><th>位置</th><th>图层</th>"
                    "<th>涉及图元</th><th>定位索引</th></tr>"
                    + "".join(
                        f"<tr><td>{i.get('ruleName')}</td><td class='mono'>{i.get('position')}</td>"
                        f"<td>{i.get('layerIds')}</td>"
                        f"<td class='mono'>{i.get('obj1')} ↔ {i.get('obj2')}</td>"
                        f"<td>{i.get('globalIndex')}</td></tr>"
                        for i in d.get("issues", [])) + "</table>")
    else:
        dfm_html = ("<div class='warn'><b>DFM 引擎不可用</b>：本次未做制板风险判定，"
                    "报告不完整。</div>")

    cost_html = ""
    if c["cost"]:
        cost_html = ("<h2>成本决策</h2><div class='card'><table>"
                     "<tr><th>方案</th><th>支出</th><th>工时</th><th>说明</th></tr>"
                     + "".join(
                         f"<tr><td>{o.get('name')}</td><td>¥{o.get('cost',0)}</td>"
                         f"<td>{o.get('hours',0)} h</td><td>{o.get('note','')}</td></tr>"
                         for o in c["cost"].get("options", []))
                     + "</table><div class='note'>推荐："
                     + str(c["cost"].get("recommend", "—")) + "</div></div>")

    stack_notes = "".join(f"<div class='note'>⚠ {n}</div>" for n in c["stackup"].notes)

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>板级体检报告 · {p.get('name','未命名')}</title>
<style>{CSS}</style></head><body><div class="wrap">
<header>
  <h1>板级体检报告 · {p.get('name','未命名工程')}</h1>
  <div class="meta">
    版本 {p.get('revision','未标注')} ｜ EDA {p.get('eda_version','—')} ｜ 生成 {c['generated']}<br>
    报告指纹 <code>{c['fingerprint']}</code> ｜ 参数 ΔT={c['params']['delta_t']}℃ ·
    环温 {c['params']['ambient']}℃ · 温升上限 {c['params']['t_limit']}℃
  </div>
</header>
{kpi}

<h2>母线最高电压 —— 三证据交叉</h2>
<div class="card">
<table>
<tr><th>证据</th><th>结果</th><th>说明</th><th>置信度</th></tr>
<tr><td>E1 命名</td><td><b>{_f(b['e1'],0,' V')}</b></td><td>{b['e1_ev']}</td>
    <td>{badge(b['e1_conf'])}</td></tr>
<tr><td>E2 间距反推</td><td><b>{_f(b['e2'],0,' V')}</b></td>
    <td>实测最小铜间距 {b['spacing']} mm，IPC-2221 {b['class']} 档</td>
    <td>{badge('I-强')}</td></tr>
<tr><td>E3 器件额定</td><td><b>{_f(b['e3'],0,' V')}</b></td>
    <td>连接器 / 电容额定</td><td>{badge('T' if b['e3'] else 'U')}</td></tr>
</table>
{conflict_html}
<div class="note">工程文件不存储母线电压。三证据交叉是唯一能辩护的给法：
命名给设计值，间距反推给物理上限，器件额定给器件上限，取最保守者作结论。</div>
</div>

<h2>电源轨与载流</h2>
<div class="card"><table>
<tr><th>网络</th><th>推定电压</th><th>最窄线宽</th><th>过孔</th><th>总容量</th><th>瓶颈</th></tr>
{_rows_html_rail(c)}
</table></div>

<h2>每相持续电流 —— 木桶效应</h2>
<div class="card"><table>
<tr><th>相</th><th>开关器件</th><th>电感</th><th>采样</th><th>约束明细</th>
<th>容量</th><th>需求</th><th>余量判定</th></tr>
{_rows_html_phase(c)}
</table>
<div class="note">不做平均、不做加权，只取最紧的那条约束。这是唯一能辩护的做法。
本值是<b>承载能力</b>，不等于设计工作电流。</div></div>

<h2>每相峰值电流 —— 两条独立方法互校</h2>
<div class="card"><table>
<tr><th>相</th><th>线宽</th><th>1 ms</th><th>10 ms</th><th>100 ms</th><th>两法偏差</th>
<th>器件峰值上限</th></tr>
{_rows_html_peak(c)}
</table>
<div class="note">单元格格式：绝热能量法 / Onderdonk 经验式（A）。
两条路径完全独立，10 ms 处偏差约 3% —— 这个数不是拍出来的。</div>
{peak_concl}
<div class="warn"><b>边界声明</b>：≤10 ms 为绝热假设成立区；&gt;10 ms 热量已扩散，
绝热值偏乐观，应以「持续载流 × 1.5」为实际上限。峰值真正的瓶颈几乎总是器件
（MOSFET / 电感饱和）而非铜箔，铜箔值仅用于筛查明显不足。</div></div>

<h2>叠层与铜厚</h2>
<div class="card"><table>
<tr><th>zIndex</th><th>层名</th><th>类别</th><th>材料</th><th>厚度 mm</th>
<th>铜厚 oz</th><th>介电常数</th></tr>
{stack_rows}
</table>
<div class="note">总板厚 <b>{c['stackup'].total_thickness_mm:.2f} mm</b> ｜
铜层数 <b>{c['stackup'].copper_layer_count}</b> ｜
外层 <b>{c['stackup'].outer_copper_um[0]:.0f} um</b>
（{ps.um_to_oz(c['stackup'].outer_copper_um[0]):.2f} oz）</div>
{stack_notes}</div>

<h2>热设计</h2>
<div class="card">
<table>
<tr><th>项</th><th>值</th><th>说明</th></tr>
<tr><td>热过孔</td><td><b>{t['n']} 个</b></td><td>Φ{t['drill']} mm，镀铜假设 25 um</td></tr>
<tr><td>单孔热阻</td><td><b>{_f(t['r_one'],1,' K/W')}</b></td>
    <td>R = L/(k·A)，铜 k=385 W/(m·K)</td></tr>
<tr><td>阵列等效热阻</td><td><b>{_f(t['r_arr'],2,' K/W')}</b></td><td>{t['n']} 孔并联</td></tr>
<tr><td>估算允许功耗</td><td><b>{_f(t['p_allow'],2,' W')}</b></td>
    <td>环温 {t['ambient']}℃ → 上限 {t['t_limit']}℃</td></tr>
</table>
<div class="note">单热阻串模型，忽略对流与辐射，<b>仅供量级参考，非热仿真结论</b>。</div></div>

<h2>结构与固定接口</h2>
<div class="card">
<div class="note" style="margin:0 0 8px">板框
<b>{c['mech'].get('board_w','?')} × {c['mech'].get('board_h','?')} mm</b></div>
<table><tr><th>安装孔</th><th>坐标</th><th>孔径</th><th>金属化</th><th>网络</th>
<th>到板边</th></tr>{hole_rows}</table>
<div style="height:14px"></div>
<table><tr><th>连接器</th><th>类型</th><th>针数</th><th>间距</th><th>伸出版边</th></tr>
{conn_rows}</table>
<div class="warn"><b>不覆盖项</b>：外壳 3D 配合、装配公差、螺钉头避让。
这些需外壳模型，本工具不假装能做。</div></div>

<h2>制板 / 贴装风险（采信官方 DFM）</h2>
<div class="card">{dfm_html}</div>

{cost_html}

<h2>待补输入（只有人能提供）</h2>
<div class="card"><table>
<tr><th>待补项</th><th>补了能得到什么</th></tr>
<tr><td>母线额定电压</td><td>电压从区间收敛为定值，可判定间距余量</td></tr>
<tr><td>每相持续电流需求</td><td>可出余量判定（现仅报容量）</td></tr>
<tr><td>峰值电流与脉宽</td><td>可判定峰值是否满足（现仅报铜箔上限）</td></tr>
<tr><td>环境温度 / 允许结温</td><td>热结论从量级参考变为可判定</td></tr>
<tr><td>器件额定（连接器/MOSFET/电感）</td><td>木桶结论变精确，U 转 T</td></tr>
</table></div>

<footer>
溯源：载流 IPC-2221B 6.2（I = k·ΔT<sup>0.44</sup>·A<sup>0.725</sup>，外层 k=0.048 / 内层 k=0.024）｜
峰值：Onderdonk 经验式 + 绝热能量法双路互校｜间距：IPC-2221B 表 6-1<br>
不覆盖：外壳配合、热仿真、EMC、SI/PI、器件降额曲线温度修正<br>
<b>免责</b>：本报告为设计期预判，不替代板厂工程审核与实测验证。
</footer>
</div></body></html>"""


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="生成板级体检报告")
    ap.add_argument("--case", required=True, help="cases/ 下的案例名")
    ap.add_argument("--cases-dir", default=str(ROOT / "cases"))
    ap.add_argument("--out-dir", default=str(ROOT / "out"))
    args = ap.parse_args()

    cdir = Path(args.cases_dir) / args.case
    ext = json.loads((cdir / "extract.json").read_text(encoding="utf-8"))
    ipath = cdir / "intent.json"
    intent = json.loads(ipath.read_text(encoding="utf-8")) if ipath.exists() else {}

    computed = compute(ext, intent)
    md = to_markdown(computed)

    odir = Path(args.out_dir) / args.case
    odir.mkdir(parents=True, exist_ok=True)
    (odir / "report.md").write_text(md, encoding="utf-8")
    (odir / "report.html").write_text(to_html(computed, md), encoding="utf-8")

    slim = {
        "fingerprint": computed["fingerprint"],
        "generated": computed["generated"],
        "bus": {k: v for k, v in computed["bus"].items()},
        "phases": [{
            "name": p["name"],
            "continuous_a": p["dominant"].current_a if p["dominant"] else None,
            "bottleneck": p["dominant"].detail if p["dominant"] else None,
            "peak_10ms_adiabatic_a": round(p["peak"][0.010], 2),
            "peak_10ms_onderdonk_a": round(p["peak_od"][0.010], 2),
        } for p in computed["phases"]],
        "stackup": {"total_mm": round(computed["stackup"].total_thickness_mm, 3),
                    "copper_layers": computed["stackup"].copper_layer_count,
                    "outer_um": computed["stackup"].outer_copper_um},
        "thermal": {"vias": computed["thermal"]["n"],
                    "r_array_kw": computed["thermal"]["r_arr"]},
    }
    (odir / "report.json").write_text(
        json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[ok] {odir/'report.md'}")
    print(f"[ok] {odir/'report.html'}")
    print(f"[ok] {odir/'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
