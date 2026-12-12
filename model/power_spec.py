"""
FabLoop 电气规格推定内核 / Power spec inference core
=====================================================

职责边界（非常重要，写在代码顶部而不是只写在文档里）：
  1. 本模块**不做合格/不合格判定**。制板与贴装判定一律采信官方 PCB_Dfm.checkDfm()。
  2. 本模块只做「量级推定」与「容量计算」，每个输出都必须带 confidence 标签。
  3. 表值来自 IPC-2221，用途是**反向推定电压等级上限**，不是替代 DFM 规则。

置信度标签（全项目统一，报告里每个数字都必须有）：
  T (True)     —— 工程数据直接读取，无需换算
  C (Computed) —— 由 T 级数据经开列公式计算得出，公式可复现
  I (Inferred) —— 推定值，来自命名约定/间距反推/器件额定，必须附依据
  U (Unknown)  —— 无依据，禁止编造，报告里写"待补充"

公式出处：
  [1] IPC-2221B 6.2 导体截面积-电流-温升关系：I = k * dT^0.44 * A^0.725
      外层 k=0.048，内层 k=0.024；A 单位 mil^2，I 单位 A，dT 单位 degC
  [2] IPC-2221B 表 6-1 电气间隙（本模块只编 B1 外层无涂覆/海拔<=3050m 与 A5 内层两列）
  [3] 铜泊厚度换算：1 oz = 34.798 um（1.37 mil）

已用已知参考点校验（见 tests/test_power_spec.py）：
  1 oz 外层、温升 10 degC、1 A  -> 线宽约 0.30 mm（业界通用对照表 0.3 mm）
  0.3 mm 钻孔、25 um 镀铜、温升 10 degC -> 单孔约 0.9 A（业界经验值 1 A/孔）
  0.3 mm 钻孔、25 um 镀铜、板厚 1.6 mm -> 单孔热阻约 176 K/W（业界 100~200 K/W）
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable, Literal

from model import units

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

OZ_TO_UM: float = 34.798          # 1 oz 铜厚
# 单位换算只有一处定义，见 model/units.py（R0 实测：PCB 内部单位为 mil）
UM_PER_MIL: float = units.MM_PER_UNIT["mil"] * 1000.0
MIL2_PER_MM2: float = 1.0 / 0.00064516
K_EXTERNAL: float = 0.048         # IPC-2221 外层系数
K_INTERNAL: float = 0.024         # IPC-2221 内层系数
COPPER_K: float = 385.0           # 铜导热系数 W/(m*K)

Layer = Literal["external", "internal"]


# --------------------------------------------------------------------------
# 基础换算
# --------------------------------------------------------------------------

def oz_to_um(oz: float) -> float:
    """铜泊盎司 -> 微米"""
    return oz * OZ_TO_UM


def um_to_oz(um: float) -> float:
    """微米 -> 盎司（保留名义档位时请用 nearest_oz）"""
    return um / OZ_TO_UM


def nearest_oz(um: float) -> float:
    """把实测微米归到最近的名义档位（0.5 / 1 / 2 / 3 oz）"""
    cands = (0.25, 0.33, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0)
    return min(cands, key=lambda c: abs(oz_to_um(c) - um))


# --------------------------------------------------------------------------
# [1] 载流：IPC-2221 闭式公式
# --------------------------------------------------------------------------

def _k(layer: Layer) -> float:
    if layer == "external":
        return K_EXTERNAL
    if layer == "internal":
        return K_INTERNAL
    raise ValueError(f"unknown layer: {layer!r}")


def area_mil2_for_current(current_a: float, dT_c: float, layer: Layer = "external") -> float:
    """给定电流与允许温升，求所需导体截面积（mil^2）"""
    if current_a <= 0:
        return 0.0
    if dT_c <= 0:
        raise ValueError("dT_c must be > 0")
    return (current_a / (_k(layer) * dT_c ** 0.44)) ** (1.0 / 0.725)


def current_for_area(area_mil2: float, dT_c: float, layer: Layer = "external") -> float:
    """给定截面积与允许温升，求可持续电流（A）"""
    if area_mil2 <= 0:
        return 0.0
    if dT_c <= 0:
        raise ValueError("dT_c must be > 0")
    return _k(layer) * dT_c ** 0.44 * area_mil2 ** 0.725


def trace_area_mil2(width_mm: float, copper_um: float) -> float:
    """走线截面积：宽(mm) x 铜厚(um) -> mil^2"""
    if width_mm <= 0 or copper_um <= 0:
        return 0.0
    # width_mm*1000 -> um；再乘 copper_um(已是 um) -> um^2
    area_um2 = (width_mm * 1000.0) * copper_um
    return area_um2 / 1e6 * MIL2_PER_MM2


def trace_ampacity(width_mm: float, copper_um: float, dT_c: float = 10.0,
                   layer: Layer = "external") -> float:
    """
    单根走线的持续载流能力（A）。
    注意：这是**容量**，不是设计需求。报告里两者必须分列。
    """
    return current_for_area(trace_area_mil2(width_mm, copper_um), dT_c, layer)


def required_width_mm(current_a: float, copper_um: float, dT_c: float = 10.0,
                      layer: Layer = "external") -> float:
    """反算：要通过给定电流所需最小线宽（mm）"""
    if current_a <= 0:
        return 0.0
    area = area_mil2_for_current(current_a, dT_c, layer)      # mil^2
    area_mm2 = area / MIL2_PER_MM2
    return area_mm2 / (copper_um / 1000.0)


# --------------------------------------------------------------------------
# 过孔：载流与热阻
# --------------------------------------------------------------------------

def via_barrel_area_mil2(drill_mm: float, plating_um: float = 25.0) -> float:
    """
    孔壁铜环截面积。以中径计算：A = pi * (D - t) * t
    D 为钻孔直径，t 为镀铜厚度。默认 25 um（IPC Class 2 典型值）。
    """
    if drill_mm <= 0 or plating_um <= 0:
        return 0.0
    d_um = drill_mm * 1000.0
    area_um2 = math.pi * (d_um - plating_um) * plating_um
    return area_um2 / 1e6 * MIL2_PER_MM2


def via_ampacity(drill_mm: float, plating_um: float = 25.0, dT_c: float = 10.0,
                 layer: Layer = "internal") -> float:
    """
    单个过孔持续载流能力（A）。孔壁被介质包围，取内层系数（保守）。
    """
    return current_for_area(via_barrel_area_mil2(drill_mm, plating_um), dT_c, layer)


def via_thermal_resistance(drill_mm: float, plating_um: float = 25.0,
                           length_mm: float = 1.6) -> float:
    """
    单个过孔轴向热阻（K/W）。R = L / (k * A)
    length_mm 建议取板厚（贯穿孔）或介质层厚（盲埋孔）。
    """
    if drill_mm <= 0 or plating_um <= 0 or length_mm <= 0:
        return float("inf")
    area_m2 = via_barrel_area_mil2(drill_mm, plating_um) / MIL2_PER_MM2 * 1e-6
    if area_m2 <= 0:
        return float("inf")
    return (length_mm / 1000.0) / (COPPER_K * area_m2)


def parallel_thermal_resistance(r_each: float, n: int) -> float:
    """n 个同规格过孔并联的等效热阻"""
    if n <= 0:
        return float("inf")
    return r_each / n


def vias_needed_for_current(current_a: float, drill_mm: float, plating_um: float = 25.0,
                            dT_c: float = 10.0) -> int:
    """满足载流所需过孔数量（向上取整，至少 1）"""
    per = via_ampacity(drill_mm, plating_um, dT_c)
    if per <= 0:
        return 0
    return max(1, math.ceil(current_a / per))


# --------------------------------------------------------------------------
# 峰值电流：Onderdonk 绝热脉冲式
# --------------------------------------------------------------------------

def onderdonk_pulse_current(area_mil2: float, duration_s: float,
                           t_ambient_c: float = 25.0,
                           t_limit_c: float = 150.0) -> float:
    """
    绝热条件下，给定截面积在 duration_s 的脉冲内、从 t_ambient 升到 t_limit
    所能承受的峰值电流（A）。出处：[4] Onderdonk 熔断式（IPC-2152 亦引用其思想）

        I = A * sqrt( log10( (Tm - Ta) / (234 + Ta) + 1 ) / (33 * t) )

    A 单位 circular mil（1 cmil = pi/4 mil^2），t 单位 s，Ta/Tm 单位 degC。

    为什么用它：连续载流按稳态热平衡算，脉冲按**绝热**算 —— 两者是完全不同的
    物理过程。报告里"持续电流"和"峰值电流"必须用两套公式，否则数字没有意义。

    重要边界：这只给出**铜箔自身**的瞬态承载上限，与器件（MOSFET/电感/驱动）
    的峰值能力无关。真实峰值电流由驱动与器件决定，必须实测。报告里必须写明。
    """
    if area_mil2 <= 0 or duration_s <= 0:
        return 0.0
    if t_limit_c <= t_ambient_c:
        raise ValueError("t_limit_c must exceed t_ambient_c")
    area_cmil = area_mil2 / (math.pi / 4.0)
    log_term = math.log10((t_limit_c - t_ambient_c) / (234.0 + t_ambient_c) + 1.0)
    return area_cmil * math.sqrt(log_term / (33.0 * duration_s))


def pulse_current(width_mm: float, copper_um: float, duration_s: float,
                  t_ambient_c: float = 25.0, t_limit_c: float = 150.0) -> float:
    """走线的脉冲峰值承载（A），见 onderdonk_pulse_current 的边界说明"""
    return onderdonk_pulse_current(trace_area_mil2(width_mm, copper_um),
                                   duration_s, t_ambient_c, t_limit_c)


# 铜的物性（用于绝热能量法）
RHO_CU_MASS: float = 8960.0        # kg/m^3
C_CU: float = 385.0                # J/(kg*K)
RHO_CU_ELEC: float = 2.0e-8        # Ohm*m，取 25~150 degC 区间的温度平均电阻率


def adiabatic_pulse_current(area_mil2: float, duration_s: float,
                            t_ambient_c: float = 25.0,
                            t_limit_c: float = 150.0) -> float:
    """
    绝热能量法的脉冲峰值承载（A）—— 与 Onderdonk 经验式**互相独立**的第二条路。

    推导：I^2 * R * t = m * c * dT，其中 R = rho_e*L/A，m = rho_m*A*L
        => I = A * sqrt( rho_m * c * dT / (rho_e * t) )

    这个式子假设脉冲短到热量来不及扩散（纯绝热），因此它是**上限**。
    两条独立方法在 10 ms 量级应给出相近结果 —— 见 tests 里的互校断言。
    """
    if area_mil2 <= 0 or duration_s <= 0:
        return 0.0
    if t_limit_c <= t_ambient_c:
        raise ValueError("t_limit_c must exceed t_ambient_c")
    area_m2 = area_mil2 / MIL2_PER_MM2 * 1e-6
    dT = t_limit_c - t_ambient_c
    return area_m2 * math.sqrt(RHO_CU_MASS * C_CU * dT / (RHO_CU_ELEC * duration_s))


def adiabatic_pulse_current_trace(width_mm: float, copper_um: float, duration_s: float,
                                  t_ambient_c: float = 25.0,
                                  t_limit_c: float = 150.0) -> float:
    """走线的绝热脉冲承载（A）"""
    return adiabatic_pulse_current(trace_area_mil2(width_mm, copper_um),
                                   duration_s, t_ambient_c, t_limit_c)


# --------------------------------------------------------------------------
# [2] 电气间隙 <-> 电压（IPC-2221 表 6-1 子集）
# --------------------------------------------------------------------------

# (电压上限 V, 最小间隙 mm)，按电压升序。只保留"档位抬升点"，
# 相邻档位间隙相同的行已合并（如 0-15V 与 16-30V 同为 0.05，只留 30）。
_SPACING_B1 = [  # 外层无涂覆，海拔 <= 3050 m
    (30, 0.05), (100, 0.10), (300, 0.20), (500, 0.25),
]
_SPACING_A5 = [  # 内层
    (30, 0.05), (100, 0.10), (300, 0.20), (500, 0.25),
]

_TABLES = {"B1": _SPACING_B1, "A5": _SPACING_A5}


def _table(cls: str):
    key = cls.upper()
    if key not in _TABLES:
        raise ValueError(f"unknown spacing class {cls!r}, 目前支持 B1 / A5")
    return _TABLES[key]


def min_spacing_mm(voltage: float, cls: str = "B1") -> float:
    """给定工作电压（取 DC 或 AC 峰值），返回 IPC-2221 要求的最小电气间隙（mm）"""
    if voltage < 0:
        raise ValueError("voltage must be >= 0")
    tbl = _table(cls)
    for upper, spacing in tbl:
        if voltage <= upper:
            return spacing
    # 超过 500 V：每增加 1 V 再加 0.0025 mm
    return 0.25 + 0.0025 * (voltage - 500.0)


def voltage_upper_bound(spacing_mm: float, cls: str = "B1") -> float:
    """
    反向推定：板子上实测到的最小铜间距，在 IPC-2221 下最多能承受多少伏。
    返回该间距能支撑的**最高电压**；超过 500 V 段按外推。

    用途：给「母线最高电压」一个**独立于命名的物理上限**。
    若实际母线电压 > 此值，则布局本身不满足该电压等级 —— 这是真问题。
    """
    if spacing_mm <= 0:
        return 0.0
    tbl = _table(cls)
    prev_upper = 0.0
    for upper, req in tbl:
        if spacing_mm < req:
            return prev_upper
        prev_upper = upper
    return 500.0 + (spacing_mm - 0.25) / 0.0025


# --------------------------------------------------------------------------
# 网名 -> 电压推定
# --------------------------------------------------------------------------

@dataclass
class VoltageHint:
    voltage: float | None
    confidence: Literal["I-强", "I-弱", "U"]
    evidence: str


# 弱命名族：只知道"这是电源"，不知道多少伏
_WEAK_POWER_NAMES = {
    "VBUS": "通用母线命名（USB 语境下多为 5V，电机语境下可为 24/48V），单凭名称不可定值",
    "VIN": "输入端通称，电压未知",
    "VM": "电机电源通称（VM/Vmotor），电压未知",
    "VPH": "相电压通称，电压未知",
    "HV": "高压标识，具体电压未知 —— 但可确定属于高压区，间距应按高压校核",
    "PWR": "电源通称，电压未知",
    "VCC": "逻辑电源通称，通常 3.3/5V，但需器件确认",
    "VDD": "逻辑电源通称，通常 1.8/3.3V，但需器件确认",
}

# 形如 3V3 / 5V0 / 12V / 24V / +48V / V1P8 / 1V8
_RE_VBV = re.compile(r"(?<![A-Za-z0-9])(\d{1,3})V(\d)(?![0-9])", re.I)   # 3V3 -> 3.3
_RE_VNUM = re.compile(r"(?<![A-Za-z0-9])\+?(\d{1,3})V(?![A-Za-z0-9])", re.I)  # 12V -> 12
_RE_VXPY = re.compile(r"V(\d)P(\d)", re.I)                                # V1P8 -> 1.8
_RE_DV = re.compile(r"(\d{1,3}\.\d)V", re.I)


def parse_net_voltage(net_name: str) -> VoltageHint:
    """
    从网络名推定电压。**永不返回"确定值"**，最高只给 I-强。
    因为命名是人写的，人可能写错；必须与器件额定/间距反推交叉验证。
    """
    if not net_name:
        return VoltageHint(None, "U", "网络名为空")

    m = _RE_VBV.search(net_name)
    if m:
        v = float(f"{m.group(1)}.{m.group(2)}")
        return VoltageHint(v, "I-强", f"网名含显式电压编码 {m.group(0)}")

    m = _RE_VXPY.search(net_name)
    if m:
        v = float(f"{m.group(1)}.{m.group(2)}")
        return VoltageHint(v, "I-强", f"网名含显式电压编码 {m.group(0)}")

    m = _RE_DV.search(net_name)
    if m:
        return VoltageHint(float(m.group(1)), "I-强", f"网名含显式电压 {m.group(0)}")

    m = _RE_VNUM.search(net_name)
    if m:
        return VoltageHint(float(m.group(1)), "I-强", f"网名含显式电压 {m.group(0)}")

    up = net_name.upper()
    for key, why in _WEAK_POWER_NAMES.items():
        if up == key or up.startswith(key + "_") or up.startswith(key + "-") or up.endswith("_" + key):
            return VoltageHint(None, "I-弱", why)

    return VoltageHint(None, "U", "网名无电压线索")


# --------------------------------------------------------------------------
# 叠层汇总
# --------------------------------------------------------------------------

@dataclass
class StackupSummary:
    total_thickness_mm: float = 0.0
    copper_layer_count: int = 0
    outer_copper_um: list[float] = field(default_factory=list)
    inner_copper_um: list[float] = field(default_factory=list)
    layers: list[dict] = field(default_factory=list)
    asymmetric: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def min_copper_um(self) -> float:
        vals = self.outer_copper_um + self.inner_copper_um
        return min(vals) if vals else 0.0

    @property
    def nominal_oz(self) -> float:
        return nearest_oz(self.min_copper_um) if self.min_copper_um else 0.0


def summarize_stackup(layers: Iterable[dict]) -> StackupSummary:
    """
    layers 元素需含：layerName, kind('copper'|'dielectric'), thickness,
    material, permittivity, zIndex；单位假定为 mm（调用方负责换算）。
    """
    s = StackupSummary()
    coppers: list[dict] = []
    for it in layers:
        s.layers.append(it)
        if str(it.get("kind", "")).lower() != "copper":
            continue
        th = float(it.get("thickness") or 0.0)
        coppers.append({"name": it.get("layerName"), "thickness_mm": th})
        s.copper_layer_count += 1
        s.outer_copper_um.append(th * 1000.0)
    # 总厚
    s.total_thickness_mm = sum(float(it.get("thickness") or 0.0) for it in s.layers)

    # 内外层拆分：按 zIndex 排序，首尾为外层，其余为内层
    coppers_sorted = sorted(coppers, key=lambda c: next(
        (float(it.get("zIndex") or 0) for it in s.layers if it.get("layerName") == c["name"]), 0))
    if len(coppers_sorted) >= 2:
        s.outer_copper_um = [coppers_sorted[0]["thickness_mm"] * 1000.0,
                             coppers_sorted[-1]["thickness_mm"] * 1000.0]
        s.inner_copper_um = [c["thickness_mm"] * 1000.0 for c in coppers_sorted[1:-1]]
        if abs(s.outer_copper_um[0] - s.outer_copper_um[1]) > 1.0:
            s.asymmetric = True
            s.notes.append(
                f"上下外层铜厚不一致（{s.outer_copper_um[0]:.1f} / "
                f"{s.outer_copper_um[1]:.1f} um），存在翘曲风险，需与板厂确认")
    elif len(coppers_sorted) == 1:
        s.outer_copper_um = [coppers_sorted[0]["thickness_mm"] * 1000.0]
        s.inner_copper_um = []

    # 铜厚低于 1 oz 提示（载流会明显下降）
    if s.min_copper_um and s.min_copper_um < oz_to_um(1.0) - 2:
        s.notes.append(
            f"最薄铜厚 {s.min_copper_um:.1f} um（约 {um_to_oz(s.min_copper_um):.2f} oz）"
            f"低于 1 oz，大电流路径需按实际铜厚复核载流")
    return s


# --------------------------------------------------------------------------
# 相/轨 载流汇总
# --------------------------------------------------------------------------

@dataclass
class CurrentLimit:
    """一条载流约束。current_a 是该约束允许的上限。"""
    kind: str                     # trace / via / pad / connector / device
    current_a: float
    detail: str
    confidence: Literal["T", "C", "I", "U"] = "C"


def dominant_limit(limits: Iterable[CurrentLimit]) -> CurrentLimit | None:
    """
    取最紧的那条约束 —— 木桶效应。
    这条函数是整个报告"每相持续电流"的唯一出口，
    避免出现"我给个平均值"这种没法辩护的做法。
    """
    items = [l for l in limits if l.current_a and l.current_a > 0]
    if not items:
        return None
    return min(items, key=lambda l: l.current_a)


def current_margin(required_a: float, capacity_a: float) -> dict:
    """余量计算，报告里每条电流都配这个"""
    if required_a <= 0 or capacity_a <= 0:
        return {"ratio": None, "verdict": "U", "text": "需求或容量缺失，无法计算余量"}
    ratio = capacity_a / required_a
    if ratio < 1.0:
        verdict, text = "FAIL", f"容量 {capacity_a:.2f}A < 需求 {required_a:.2f}A，不满足"
    elif ratio < 1.3:
        verdict, text = "WARN", f"余量仅 {(ratio - 1) * 100:.0f}%，偏紧（建议 >=30%）"
    elif ratio < 3.0:
        verdict, text = "PASS", f"余量 {(ratio - 1) * 100:.0f}%，满足"
    else:
        verdict, text = "PASS+", f"余量 {(ratio - 1) * 100:.0f}%，充足"
    return {"ratio": ratio, "verdict": verdict, "text": text}
