"""
R0 单位体系 / Unit system
=========================

全链路只允许在这里做长度换算。任何地方出现 `* 0.0254` 或 `* 25.4` 都是 bug。

实测结论（2026-12-12，方法见 `docs/NOTES_units.md`）：

  - **PCB 图元几何**（x / y / 焊盘外形 / 线宽 / 孔径）：内部单位 **mil**
  - **叠层厚度**：数值同样是 mil，`IPCB_Stackup.unit` 报的是**当前文档显示单位**
  - 1 mil = 0.0254 mm；1 mm = 39.3700787 mil

为什么不能只信 `stackup.unit`：它是「显示单位」，不是「存储单位」。
今天这份环境报 `mil`，用户把单位切到 mm 之后它就会报 `mm` ——
但图元字段里的数字会不会跟着变，平台文档没写。所以本模块的做法是：

  1. 默认按 mil 解读图元（官方格式文档明文：PCB 文档坐标/长度用 mil）
  2. **不信任，验算**：把换算结果跟物理常识比一遍（`resolve_unit`）
  3. 只有在「按 mil 明显荒谬、按 mm 恰好合理」时才改用 mm，并留下警告

第 3 条是刻意的单向降级：把 mm 当 mil 会得到小 25.4 倍的尺寸（焊盘 60mm→1.5mm），
板子看起来「没问题」，是最难发现的一类错误。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ESYS_Unit 枚举（`lceda-pro doc api --class-name ESYS_Unit`）的全部取值
MM_PER_UNIT: dict[str, float] = {
    "mm": 1.0,
    "mil": 0.0254,
    "inch": 25.4,
    "in": 25.4,       # 枚举里 IN 的描述写的是「英尺」，实际按英寸处理
    "cm": 10.0,
    "dm": 100.0,
    "m": 1000.0,
}

# 图元几何的默认单位。不是猜的：官方格式文档写明 PCB 文档用 mil，
# 且实测 create(…, ['ELLIPSE',60,60]) 读回仍是 60，与示例注释「直径 60mil」一致。
PRIMITIVE_UNIT = "mil"

# 平台的**尺寸存储网格**：0.1 mil，且量化是四舍五入。
#
# 实测（2026-12-12，探针 tools/r_probe_units.js，原始输出 out/r_probe/raw3.json）：
#   请求盘径 0.6000 mm  → 回读 23.6 mil = 0.599440 mm（差 −0.00056）
#   请求盘径 0.5500 mm  → 回读 21.7 mil = 0.551180 mm（差 +0.00118）
#   请求盘径 0.5588 mm  → 回读 22.0 mil = 0.558800 mm（无差）
#   请求盘径 0.5650 mm  → 回读 22.2 mil = 0.563880 mm（差 −0.00112）
# 六次请求的回读值全部是 0.1 mil 的整数倍。
#
# 为什么要单列这个常量：做「修到刚好达标」时，0.130 mm = 5.1181 mil 会被
# 四舍五入成 5.1 mil = 0.12954 mm —— 修完仍然不达标，而且差得看不出来。
# 任何把目标值写入平台的地方都必须先按这个网格**向上**取整（tools/repair.py: quant_up）。
STORAGE_GRID_MIL = 0.1
STORAGE_GRID_MM = STORAGE_GRID_MIL * MM_PER_UNIT[PRIMITIVE_UNIT]

# 备选单位：只有自检判定 mil 荒谬时才考虑
FALLBACK_UNIT = "mm"


class UnitError(ValueError):
    """未知单位。绝不静默按 1 处理 —— 那等于把错误藏在结果里。"""


def normalize(unit: str | None) -> str:
    u = (unit or "").strip().lower()
    if not u:
        raise UnitError("单位为空：不允许默认按 mm 处理")
    if u not in MM_PER_UNIT:
        raise UnitError(f"未知单位 {unit!r}，可选 {sorted(MM_PER_UNIT)}")
    return u


def to_mm(value: float | None, unit: str = PRIMITIVE_UNIT) -> float | None:
    """把原始数值换算成 mm。None 原样透传（缺失就是缺失，不补 0）。"""
    if value is None:
        return None
    return float(value) * MM_PER_UNIT[normalize(unit)]


def to_um(value: float | None, unit: str = PRIMITIVE_UNIT) -> float | None:
    mm = to_mm(value, unit)
    return None if mm is None else mm * 1000.0


def from_mm(mm: float | None, unit: str = PRIMITIVE_UNIT) -> float | None:
    """反向换算：写回图元时用（E3 修复阶段需要，单位必须和读出来的一致）。"""
    if mm is None:
        return None
    return float(mm) / MM_PER_UNIT[normalize(unit)]


# --------------------------------------------------------------------------
# 物理量级自检
# --------------------------------------------------------------------------

# 每项给「合理的物理区间（mm）」。区间刻意放得很宽 —— 目的是抓 25.4 倍这种
# 量级错误，而不是替用户判断工艺是否合理（那是 DFM 的职责）。
PLAUSIBLE_MM: dict[str, tuple[float, float]] = {
    "board_w": (5.0, 2000.0),
    "board_h": (5.0, 2000.0),
    "min_line": (0.02, 6.0),
    "line_width": (0.02, 6.0),
    "via_drill": (0.05, 10.0),
    "drill": (0.05, 10.0),
    "pad_size": (0.05, 60.0),
    "thickness": (0.2, 10.0),
    "pitch": (0.2, 60.0),
    "clearance": (0.01, 20.0),
}

LABEL: dict[str, str] = {
    "board_w": "板宽", "board_h": "板高", "min_line": "最小线宽",
    "line_width": "线宽", "via_drill": "过孔孔径", "drill": "孔径",
    "pad_size": "焊盘尺寸", "thickness": "板厚", "pitch": "引脚间距",
    "clearance": "间距",
}


def plausible(name: str, mm: float | None) -> bool | None:
    """返回是否符合物理量级；未知指标或缺失值时返回 None（不表态）。"""
    if mm is None:
        return None
    rng = PLAUSIBLE_MM.get(name)
    if rng is None:
        return None
    return rng[0] <= mm <= rng[1]


def _score(samples: dict[str, float], unit: str) -> tuple[int, list[str]]:
    """按某个单位试算，返回 (通过项数, 失败项)。"""
    ok, bad = 0, []
    for name, raw in samples.items():
        if name not in PLAUSIBLE_MM or raw is None:
            continue
        mm = raw * MM_PER_UNIT[unit]
        if PLAUSIBLE_MM[name][0] <= mm <= PLAUSIBLE_MM[name][1]:
            ok += 1
        else:
            bad.append(f"{LABEL.get(name, name)}={mm:.4g}mm")
    return ok, bad


@dataclass
class UnitDecision:
    unit: str
    warnings: list[str] = field(default_factory=list)

    @property
    def suspect(self) -> bool:
        return bool(self.warnings)


def resolve_unit(samples: dict[str, float],
                 declared: str = PRIMITIVE_UNIT) -> UnitDecision:
    """
    用一批原始数值判定图元单位。

    ``samples`` 是 {指标名: 原始数值}，名字要在 `PLAUSIBLE_MM` 里。
    判定顺序：
      1. 按 declared（默认 mil）试算，全部通过 -> 采信，无警告
      2. declared 不通过、FALLBACK_UNIT 全通过 -> 改用 mm，并警告（说明发生了什么）
      3. 两者都不通过 -> 保留 declared，警告「量级异常，请人工确认」

    只有 declared 完全不成立时才换单位：宁可多报一次可疑，
    也不要因为一个指标偶然落在区间里就把全板尺寸缩小 25.4 倍。
    """
    declared = normalize(declared)
    usable = {k: v for k, v in samples.items() if k in PLAUSIBLE_MM and v is not None}
    if not usable:
        return UnitDecision(declared, [])

    ok_d, bad_d = _score(usable, declared)
    ok_f, bad_f = _score(usable, FALLBACK_UNIT)

    total = len(usable)
    if ok_d == total:
        return UnitDecision(declared, [])

    if declared != FALLBACK_UNIT and ok_f == total:
        return UnitDecision(FALLBACK_UNIT, [
            f"按 {declared} 解读不合理（{('、'.join(bad_d))}），"
            f"按 {FALLBACK_UNIT} 解读全部合理 —— 已改用 {FALLBACK_UNIT}。"
            f"若本板确实如此请在报告中注明，否则这是单位误判。",
        ])

    return UnitDecision(declared, [
        f"量级可疑：按 {declared} 换算后 {'、'.join(bad_d)} 超出物理常识区间。"
        f"未自动改判，请人工确认后再采信本报告。",
    ])


# --------------------------------------------------------------------------
# 文档级上下文
# --------------------------------------------------------------------------

@dataclass
class UnitContext:
    """
    一次抽取的单位上下文。叠层与图元分开记 —— 因为它们的来源不同：
    叠层自带 `unit` 字段，图元没有。
    """
    stackup_unit: str = PRIMITIVE_UNIT
    primitive_unit: str = PRIMITIVE_UNIT
    warnings: list[str] = field(default_factory=list)

    def thickness_mm(self, raw: float | None) -> float | None:
        return to_mm(raw, self.stackup_unit)

    def geom_mm(self, raw: float | None) -> float | None:
        return to_mm(raw, self.primitive_unit)

    def geom_um(self, raw: float | None) -> float | None:
        return to_um(raw, self.primitive_unit)

    def audit(self) -> list[str]:
        """写进报告的「单位声明」，让读报告的人知道数字是怎么来的。"""
        lines = [
            f"图元几何按 {self.primitive_unit} 换算（1 {self.primitive_unit} = "
            f"{MM_PER_UNIT[self.primitive_unit] * 1000:.4g} µm）",
            f"叠层厚度按 stackup.unit = {self.stackup_unit} 换算",
        ]
        return lines + list(self.warnings)
