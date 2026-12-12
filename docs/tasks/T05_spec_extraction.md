# T05 · 从 .eprj3 抽取体检数据（extract.json）

## 背景

`model/power_spec.py` 与 `tools/report.py` 已完成并通过 46 项校验，
现在吃的是 `cases/demo_3ph_motor/extract.json`（**合成数据**）。

本任务把这份 JSON 换成**从真实工程抽出来的**。做完这一步，
"真实接入嘉立创 EDA"这条硬规则才算满足。

## 目标

实现 `tools/extract.py`，输入工程路径，输出与 `cases/demo_3ph_motor/extract.json`
**结构完全一致**的 JSON。之后 `python tools/report.py --case <name>` 无需改动即可出报告。

## 硬约束

1. 一切数据经 `lceda-pro invoke` 取，**绝不直接读写 `.eprj3` 目录下的文件**。
2. `extract.py` 是**纯只读**：不调用任何 `create / modify / delete`。
3. 所有单位换算集中在 `to_mm()` / `to_um()` 两个函数，每处换算必须写注释说明原单位。
4. 拿不到的字段写 `null` 并记入 `_missing` 数组，**禁止估算填值**。
5. API 签名一律以 `lceda-pro doc api --class-name X --method-name Y` 实测为准，
   不许凭记忆写参数。

## 子任务（按顺序，前一个不过不做后一个）

### R0 单位体系确认（**必先做，这是全链路的地基**）  ✅ 已完成 2026-12-12

> **结论**：PCB 图元坐标/长度与叠层厚度，内部单位均为 **mil**（1 mil = 0.0254 mm）。
> 实测证据：板厚 62.993112 → 1.6000 mm、1oz 铜 1.3789524 → 0.0350 mm、
> 阻焊 0.3937007 → 0.0100 mm、焊盘写 60 读回 60（官方示例注释即「60mil」）。
> 换算唯一入口 `model/units.py`（含物理量级自检，能抓 mm/mil 误判），
> 证据与边界见 `docs/NOTES_units.md`，18 项测试在 `tests/test_units.py`。
> 未证伪项：切换显示单位到 mm 后图元字段是否跟着变 —— 代码已按「默认 mil + 验算降级」保守处理。

`IPCB_Stackup.unit` 给出叠层单位，但图元坐标/线宽/孔径的单位**文档未明示**。
从 `doc api` 的示例看，`create(..., x, y, ... , 10, false)` 中 `10` 与
`['ELLIPSE', 60, 60]` 推测可能是 `0.01mm` 或 `mil`。

**验证方法**：在一块已知尺寸的板上，读板框图元的包围盒宽度，
与该板在 GUI 里显示的板宽对比。比值即为换算系数。

**这一步不确认，后面所有尺寸都是错的。** 结论写进 `docs/NOTES_units.md`。

### E1 叠层

- `PCB_Layer.getStackup()` → `IPCB_Stackup{layers, totalThickness, unit}`
- 每层要 `layerName / layerType / kind / material / thickness / permittivity /
  lossTangent / zIndex`
- 校验：`sum(thickness) ≈ totalThickness`，偏差 >1% 要报警

### E2 网络与几何

- `PCB_Net.getAllNetsName()` 拿全部网络名
- 每个网络：`PCB_Net.getAllPrimitivesByNet(netName)` 拿图元
- 从 `PCB_PrimitiveLine.getAll(net)` 取 `getState_LineWidth()` 求最小值 → `min_width_mm`
- 从 `PCB_PrimitiveVia.getAll(net)` 统计 `vias` 数、`getState_HoleDiameter()` → `via_drill_mm`
- 网络引脚数：`getAllPrimitivesByNet` 中 pad 类图元的计数 → `pins`
- 覆铜判定：若该网络存在 `PCB_PrimitivePour/Poured/PourFill` 图元 → `is_plane: true`

### E3 相识别

- `PCB_PrimitiveComponent.getAll()` 拿全部器件，`getState_Name()` + `getState_Designator()`
- 分类规则（写成 `model/classify.py`，**可单测**）：
  - 电感：名称含 `Inductor / L / 电感` 或位号前缀 `L`，且 ≥2 引脚
  - MOSFET：名称含 `MOSFET / MOS / 场效应` 或位号前缀 `Q`
  - 采样电阻：位号 `R` 且阻值 < 0.1Ω（若 `getState_OtherProperty` 有阻值）
- 相聚类：以电感为中心，取与其相连的网络上的 MOSFET 与采样电阻为一相
- 相名优先用网络名族（`PH_U/PH_V/PH_W`、`U/V/W`），否则用 `CH1..n`

### E4 结构与固定接口

- 板框：`PCB_PrimitiveLine` 中 layer 属于板框层的图元，求包围盒 → `board_w/board_h`
- 安装孔：`Pad.getState_Hole()` 非空 且 `getState_PadType()` 为 NPTH/安装孔类
  → `ref / x / y / drill / plated(Metallization) / net`
- 连接器：器件名称含 `Connector / 排针 / 端子 / Header / XH / PH` 等
  → `ref / type / pins / pitch / overhang(包围盒是否超出板框)`

### E5 DFM

- `PCB_Dfm.getDfmAvailability()` 先查可用性 → `dfm.available`
- `PCB_Dfm.checkDfm(options)` 取 `issues / failedItems / warnings`
- 每条映射：`ruleName / position / layerIds / obj1 / obj1Type / obj2 / obj2Type / globalIndex`
- 若 `DFM_NOT_CONFIGURED` → `available: false` 并在 `_missing` 记录原因

## 验收标准

| 编号 | 标准 | 通过条件 |
|---|---|---|
| AC-T05-1 | 单位换算有据 | `docs/NOTES_units.md` 写明系数来源与验证方法，附实测对比 |
| AC-T05-2 | 结构一致 | 输出 JSON 与 `demo_3ph_motor/extract.json` 键集完全一致（多一个 `_missing` 允许） |
| AC-T05-3 | 板框自洽 | 读出的板宽与 GUI 显示值偏差 <0.1 mm |
| AC-T05-4 | 叠层自洽 | `sum(thickness)` 与 `totalThickness` 偏差 <1% |
| AC-T05-5 | 只读 | 代码里可 grep 不到 `.create( / .modify( / .delete(` |
| AC-T05-6 | 缺数据不编 | 随机删掉一条器件的 `Name`，输出应为 `null` 且进 `_missing` |
| AC-T05-7 | 端到端 | `python tools/extract.py --project X --out cases/X/extract.json` 后，`python tools/report.py --case X` 直接出报告 |

## 非目标（做了要打回）

- ❌ 不做 DFM 判定逻辑（采信官方，别自己写规则）
- ❌ 不做修复/写回（那是 T03）
- ❌ 不做成本模型与档位表（那是 T04）
- ❌ 不改 `model/power_spec.py` 的公式（只允许加字段适配）
- ❌ 不做 GUI、不上传 .eprj3、不把 `tools/ngspice` 之外的二进制带进仓库

## 交付

```
tools/extract.py        抽取主程序
model/classify.py       器件分类与相聚类（可单测）
tests/test_classify.py  分类规则测试（用造出来的器件名，不依赖真实工程）
docs/NOTES_units.md     单位体系结论
cases/<name>/extract.json  抽出来的真实数据
```

## 卡住时怎么办

- R0 单位确认不了 → **立刻停下**，把板框原始值与 GUI 显示值贴回来
- `getStackup` 返回空 → 贴原始 JSON，可能是该工程未设叠层
- `checkDfm` 报 `DFM_NOT_CONFIGURED` → 正常，按 available:false 走，不要试图自己配规则
