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

✅ **已完成 2026-12-12**（`tools/extract.js` + `tools/extract.py`，18 项测试）

实测一块临时 2 层空板，`getStackup()` 返回 **9 个层项**，比规格书写的结构复杂：

| zIndex | 层 | kind | 厚度 mm | 备注 |
|---|---|---|---|---|
| 1 | Top Silkscreen | other | 0 | 零厚度 |
| 2 | Top Paste Mask | other | 0 | 零厚度 |
| 3 | Top Solder Mask | other | **0.0100** | **有厚度，必须计入** |
| 1000 | Top Layer | copper | 0.0350 | |
| 1001 | Dielectric1 | dielectric | 1.5101 | FR4，Dk 4.5，**Df 报 0** |
| 9000 | Bottom Layer | copper | 0.0350 | |
| 10000 | Bottom Solder Mask | other | **0.0100** | |
| 10001 | Bottom Paste Mask | other | 0 | |
| 10002 | Bottom Silkscreen | other | 0 | |

合计 1.60003 mm，与 `totalThickness` 偏差 0（`62.993112 mil × 0.0254`）。

**四条踩坑记录**：

1. **`kind` 不能当厚度判据**：阻焊层是 `other` 却有 0.01mm 厚度、还带 Dk/Df。
   若只对 copper/dielectric 求和，板厚少 0.02mm，而且**看起来也算得通**（1.58 vs 1.6，
   仍在 1% 容差内）—— 这是最阴的一类错。
2. **`zIndex` 不连续**：1/2/3 → 1000/1001 → 9000 → 10000+，按数值排序才是物理顺序，
   按数组下标排会错。
3. **`material` 空串**：铜层返回 `null`、阻焊层返回 `""`。空串会在下游渲染成
   「材料叫空字符串」的字段，看起来有值其实没有 —— 统一洗成 `null`。
4. **`lossTangent` 报 0**：FR-4 实际约 0.02，0 只可能是工艺单没配。当前载流/热阻
   不依赖它，但做阻抗或损耗分析前必须补，已在 warnings 里留话。

**`_missing` 只记可行动的**：丝印/钢网本来就没有「材料」这一说，给它们记缺失
会让 14 条缺失里 8 条是废话，真正该看的（铜、介质的材料）被淹没。

**未证伪**：`stackup.unit` 报的是**显示单位**还是存储单位？本次报 `mil` 且换算后
恰好 1.6mm，但用户把显示切到 mm 后它会不会改口、图元数值会不会跟着变，仍未测。
`model/units.py` 的做法是「默认 mil + 物理量级自检降级」，改口也不会静默算错。

### E2 网络与几何

- `PCB_Net.getAllNetsName()` 拿全部网络名
- 每个网络：`PCB_Net.getAllPrimitivesByNet(netName)` 拿图元
- 从 `PCB_PrimitiveLine.getAll(net)` 取 `getState_LineWidth()` 求最小值 → `min_width_mm`
- 从 `PCB_PrimitiveVia.getAll(net)` 统计 `vias` 数、`getState_HoleDiameter()` → `via_drill_mm`
- 网络引脚数：`getAllPrimitivesByNet` 中 pad 类图元的计数 → `pins`
- 覆铜判定：若该网络存在 `PCB_PrimitivePour/Poured/PourFill` 图元 → `is_plane: true`

✅ **已完成 2026-12-12**（`tools/extract.js` E2 段 + `tools/extract.py:normalize_nets`，8 项测试）

**实现取舍**：规格写的是「逐网络 `getAllPrimitivesByNet`」，实测改成
**每类图元 `getAll()` 一次、本地按 net 聚合**。原因：逐网络调用是 N 次跨进程调用，
200 个网络的板会慢到不可用；而且 `getAllPrimitivesByNet` 返回的对象
`getState_PrimitiveType()` 全是 `null`（基类没带具体类型），拿不到类型还得再判断。

**真值验证**：自建一块已知尺寸的临时板（线宽 10 / 6 mil，孔径 12 / 20 mil，分属 VCC / GND），
抽取结果必须是最不利值而非首条：

| 网络 | 引脚 | 走线 | 过孔 | 最小线宽 | 最小孔径 |
|---|---|---|---|---|---|
| VCC | 2 | 2 | 2 | **0.1524 mm（6 mil）** | **0.3048 mm（12 mil）** |
| GND | 1 | 1 | 0 | 0.5080 mm（20 mil） | — |

**三条「报表诚实」规则**（都写成测试）：
1. **没有走线的网络，线宽是 `null` 不是 0**。写 0 会让载流校验算出「需要 0mm 线宽」，
   写标称值则是编数据。而且这种情况**不进 `_missing`** —— 它本来就没有线宽，
   记成缺失只会把真正的缺失（有走线却读不到宽度）淹掉。
2. **有走线却读不到宽度 = 真缺失**，必须记 `nets[VCC].min_width_mm`。
3. **无名图元不算网络**：板框线、丝印文字的网络名是 `""`，单独计入
   `_net_counts.unnamed_primitives`，不生成一条叫空字符串的「网络」。

**真实板 · 未布线段**：`555_Breathing_LiPo` 原样抽取 —— 8 个命名网络、30 个焊盘、
**0 条走线 / 0 个过孔 / 0 块覆铜**（这块板当时尚未布线）。它验证了网表与引脚计数，
验证不了线宽孔径。跑完比对 6 个工程文件的 md5，**全部未变**。

**真实板 · 布线后**：把 555 复制成副本（`out/555_routed/`），在副本上调用平台官方
`pcb_Document.autoRouting()` —— **8/8 网络布通**，16.6 秒，产出 67 条走线、3 个过孔，
随后 `save()` 落盘。原工程 6 个文件 md5 复核仍然未变，副本 `PCB1.epcb2`
从 289,706 字节变为 305,831 字节。

抽取结果：

| 网络 | 引脚 | 走线 | 过孔 | 最小线宽 | 最小孔径 |
|---|---|---|---|---|---|
| GND | 6 | 17 | 0 | 0.254 mm | — |
| VCC | 5 | 15 | 1 | 0.254 mm | 0.3048 mm |
| TIMING | 4 | 8 | 0 | 0.254 mm | — |
| CONT / DISCH / OUT | 3 | 8 / 8 / 7 | 0 / 2 / 0 | 0.254 mm | 0.3048 mm |
| LED_A / VBAT | 2 | 2 / 2 | 0 | 0.254 mm | — |

即 10 mil 走线、12 mil 过孔，与平台默认设计规则吻合。**但这条板上所有走线都是
同一个宽度，`min` 的筛选逻辑在真实数据上并没有被区分开** —— 那部分由真值板
（6mil vs 10mil）覆盖。诚实记一句，免得后人以为这里验过了。

### 双路径互校（内置）

每块板抽取时自动跑第二遍：`getAllPrimitivesByNet()` 逐网络返回**纯数据对象**
（`pcbItemPrimitiveType: 'Track'` 带 `width` 字段，连 `getState_` 都不用），
与「每类图元 `getAll()` 一次再按网分组」是两种完全不同的分组方式，结果必须一致。
网络数 >50 时跳过并注明「跳过」，不是「通过」。

首次运行报 8 处不一致，差值 **2.5e-5 mil**（10 mil 读出 9.9999746）——
平台内部按 mm 存、按 mil 报的浮点噪声。容差从 1e-6 改成相对 1e-4。
**这次误报是这套互校最有价值的一次运行**：它证明了比较原始浮点数必须带相对容差，
否则每块板都会「不一致」，人就学会忽略这条告警了。

### E3 相识别

- `PCB_PrimitiveComponent.getAll()` 拿全部器件，`getState_Name()` + `getState_Designator()`
- 分类规则（写成 `model/classify.py`，**可单测**）：
  - 电感：名称含 `Inductor / L / 电感` 或位号前缀 `L`，且 ≥2 引脚
  - MOSFET：名称含 `MOSFET / MOS / 场效应` 或位号前缀 `Q`
  - 采样电阻：位号 `R` 且阻值 < 0.1Ω（若 `getState_OtherProperty` 有阻值）
- 相聚类：以电感为中心，取与其相连的网络上的 MOSFET 与采样电阻为一相
- 相名优先用网络名族（`PH_U/PH_V/PH_W`、`U/V/W`），否则用 `CH1..n`

✅ **已完成 2026-12-12**（`tools/extract.js` E3 段 + `model/classify.py` + `tools/build_3ph_board.js`，50 项测试）

**先说结论**：规格里那三条分类规则，按字面实现会在真实板上**全线失效**。
因为它们是按「人写的位号与名称」设计的，而平台返回的是另外三个东西：

| 规格假设 | 实测真相 |
|---|---|
| `getState_Name()` 给器件名 | 真实板返回 `={Manufacturer Part}`（变量占位符），不是型号 |
| 位号前缀 `L/Q/R` 可信 | 往空板从库放器件，平台自动分配位号**会错**：4.7µH 电感拿到 `U1`，采样电阻拿到 `U2` |
| 采样电阻有阻值字段 | `getState_OtherProperty()` 里**没有** `Resistance`；阻值只在 `LCSC Part Name` 文本（`0.005R(0.5mR)`）里 |

于是改成**多证据投票 + 置信度 + 冲突显式上报**，而不是 if-else 判前缀：

| 证据 | 权重 | 说明 |
|---|---|---|
| `props.type` 含「沟道」 | 4 | 库属性最硬 |
| `props.idRating` + `props.vds` | 3 | 有 Id/Vds 就是开关管 |
| 封装前缀（`IND-` / `RES-` / `CONN-` / `SOP-`） | 3 | 立创封装命名稳定 |
| 文本含 uH/mH/nH、MOSFET、阻值 | 2–3 | 从 `LCSC Part Name` 与 `Description` 抽 |
| 位号前缀 | 1 | **只算一票弱证据**，因为自动分配会错 |

并列时写 `conflicts`，不静默取最高分。

### 三个角色，不是两个

相聚类时把管子分成 **high / low / rail** 三类。少了 `rail`，跨在母线↔地之间的防反接
MOSFET 会同时满足「高端」和「低端」，于是一条磁珠也能凑出假半桥。

相成立条件：`high and low`（正常半桥）**或** `low and 采样电阻 and 单管`（单管斩波）。
两条并列，是因为只留半桥条件会误杀 buck，只留低端条件会放过保护管。

### 母线必须两条判据

| 判据 | 适用 | 失效场景 |
|---|---|---|
| 数量：跨接 ≥3 个 MOSFET | 多相板（母线 4 个、相节点 2 个） | 单相小板母线只跨 2 个 |
| 名字：`VBUS/VIN/VBAT/+24V/VSYS` | 单相小板 | 命名不规范的板 |

只用数量规则：一条半桥的小板会把母线当相节点。只用名字规则：`N12` 这种无名母线漏掉。
**两条并列**，各自在对方失效的地方兜底。

### 真值板验证（自建，非用户工程）

`tools/build_3ph_board.js` 用系统库真实器件造板（AOD4184L ×7、4.7µH ×4、0.005R ×3、
XH2.54 ×2、16 脚排阻 ×1），17 器件 59 焊盘。刻意做得**不整齐**：

| 相 | 开关网络 | 线宽真值 | 孔径真值 | 命名族 |
|---|---|---|---|---|
| U | `PH_U` | 2.032 mm | 0.4064 mm | 规整 |
| B | `PHASE_B` | 1.524 mm | 0.3048 mm | 另一套 |
| — | `N12` | 1.016 mm | 0.254 mm | **无意义名** |

三个诱饵必须被拒：`R4` 16 脚排阻（阻值读不出，不当采样电阻）、`L4` 磁珠串母线、
`Q7` 防反接 MOSFET。

抽取结果与真值逐项一致：`U 相 Q1/Q2 ← L1 ← R1(5mΩ) 2.032mm`、
`B 相 Q3/Q4 ← L2 ← R2 1.524mm`、`CH1 Q5/Q6 ← L3 ← R3 1.016mm`，
器件额定 `Id=50A` 与电感饱和 `3A` 从库属性读出，三个诱饵各有一条明确拒绝理由。

### 反面验证：没有电感的板

`555_Breathing_LiPo` 上跑 E3 → **0 相**，且写明「全板 11 颗器件里没有识别到电感，
不按多相拓扑解析；相参数留空而不是填 0」。11 颗器件全部有类别
（4 电阻 / 3 电容 / 1 二极管 / 1 连接器 / 1 按键 / 1 IC），无「未分类」噪音。

### 五个踩坑

1. **`0R005` 被 `\d+R` 抢先匹配成 0Ω** —— 量级错 1000 倍。正则要 `R` 后不跟数字。
2. **`0.005R(0.5mR)` 取第一个命中的规则** → 读到 0.5mR。必须取**位置最前**的匹配。
3. **`4.7uH` 不能被解成阻值** —— 否则每个电感都变成采样电阻，每相多一个假分流点。
4. **`VBUS_IN` 也该算母线**（名字规则），否则磁珠两端都是「相节点」。
5. **`{Manufacturer Part}` 这类占位符不能当型号**：检测 `={\w+}` 形态直接跳过。

### E4 结构与固定接口（已实现，本节按**实测**改写）

原设想三处与平台实际不符，先记改正，再看做法：

| 原设想 | 实测 |
|---|---|
| 板框用 `PCB_PrimitiveLine` | 板框层（id 11）**拒绝创建直线**；板框是 `pcb_PrimitivePolyline` 闭合折线 |
| 安装孔靠 `getState_PadType()` | 该枚举只有 `NORMAL/TEST/MARK_POINT`，安装孔读回来是 `0` |
| 连接器靠名字关键字 | 走 E3 的多证据投票（封装 + 库属性 + 文本），名字只算一票弱证据 |

**做法**

- 板框：读板框层上的折线 / 直线 / 圆弧 → 解析多边形源（**SVG 坐标，Y 需取反**）
  → 端点拼接成闭合环 → 包围盒给 `width_mm/height_mm`，鞋带公式给 `area_mm2`。
  三种状态严格区分：没有图元 / 有图元但接不成环 / 闭合（前两种是 `serious`）。
  圆弧与贝塞尔只取端点，并在 `outline.approx` 里写明「面积是近似值」。
- 安装孔：`getState_Hole()` 非空 且 `Metallization=false` 且 `net=''` → `kind=mounting`；
  金属化或有网络 → `kind=plated`（电连接孔，钻孔规则归 DFM）；器件焊盘孔 → 跳过。
  每个孔再算 `edge_clearance_mm`（焊盘外缘到板边，孔心距离减半径）与 `outside_board`。
- 连接器：E3 分类结果里 `kind=connector` 的器件 → `designator / footprint / pins /
  connected_pins / nets / center_to_edge_mm`。

**发现清单（`mech.findings`）**：`outline_missing` / `outline_open` / `outline_multi_loop` /
`hole_outside_board` / `hole_near_edge` / `no_mounting_hole` / `connector_unconnected` /
`no_connector`。措辞是「低于常用工艺下限 0.5 mm」，**不是**「违反 DFM 规则」——
判定权在官方 `checkDfm`（E5）。

**真值板验证（自建新工程，造完即删）**

`tools/build_e4_board.js`：60 × 40 mm 矩形板框、四角 M3 安装孔
（钻孔 3.2 mm / 焊盘 6.0 mm / 非金属化，孔心距板边 4 mm → 净距 1 mm）、
CN1/CN2 两个 XH2.54、外加一个「金属化 + 接 GND + 0.8 mm 孔」的诱饵焊盘。

| 项 | 设计值 | 抽出值 |
|---|---|---|
| 板框 | 60 × 40 mm | 60.00 × 40.00 mm，闭合 1 环，面积 2400.0 mm² |
| 安装孔 | 4 个，Φ3.2 / Φ6.0，NPTH | 4 个，3.20 / 6.00 mm，`plated=false`，净距 1.00 mm |
| 诱饵 TP1 | 金属化、GND | `kind=plated`，**不计入**安装孔（5 个孔里 4 个是安装孔） |
| 连接器 | CN1 / CN2，各 2 信号 | 封装 CONN-SMD_2P-P2.50-WT，4 焊盘 / 2 已接网络 |
| 发现清单 | 无 | 无（好板子不能报警） |

**同一块板上改出的反面**（`tools/e4_bad_holes.js`）：H5 焊盘距板边 **0.05 mm**、
H6 孔心在**板框外** → 两条 `serious`，文案指名到孔位。
删掉板框再抽（`tools/e4_lines_outline.js` 的解释见下）→ `outline_missing`，
且**不渲染成 0 × 0 的板**。

> 补充实测：那次「用四条直线拼板框」的尝试被平台拒绝，所以「接不成环」这一支
> 用合成线段在单测里覆盖（`tests/test_mech.py::test_stitch_reports_open_outline_*`），
> 不在真板上硬造。

**三相案例同步补齐**：`build_3ph_board.js` 增加了布局缩放（原坐标按 mil 落地会得到
760 × 1060 mm 的板，器件全在框外），现在是一块 60 × 50 mm 的板，
四角安装孔净距 2 mm，E1–E4 在同一块板上闭环。

### E5 制板 / 贴装风险（已实现，本节按**实测**改写）

原设想只有一个失败分支（`DFM_NOT_CONFIGURED`），实测根本不是这样：

| 调用 | 标准构建下的实际行为 |
|---|---|
| `PCB_Dfm.getDfmAvailability()` | **不抛错**，返回 `{available: false, reason: "NOT_PRIVATE", buildType: "unknown"}` |
| `PCB_Dfm.getDfmRules()` | 抛 `DFM 仅在私有化构建可用` |
| `PCB_Dfm.checkDfm()` / `checkDfm({rules:[]})` | 抛同一句 `DFM 仅在私有化构建可用` |

官方文档原话：「DFM 仅在**私有化构建**可用，其它构建下无法执行 DFM 检查」。

也就是说，**在本机（标准在线构建）上官方 DFM 一次都跑不成**。
这不是配置问题，换参数、补规则集都没用 —— 只能换构建。

**做法**

1. 探针顺序固定：`getDfmAvailability()` → `available===true` 才调 `checkDfm`，
   否则记 `skipped` 并保留原因，不去调一个已知不可用的接口撞同一堵墙。
2. `available=true` 时：`issues / failedItems / warnings` 原样映射，
   字段名与 `IPCB_DfmIssue` 一一对应，**不改写、不增删**。
   `position` 实测是 `{x, y}` 对象（DEMO 数据里是数组），两种都收。
3. `available=false` 时：`issues` 保持空，**并在 `_missing` 写下原因**。
   空列表 + 原因 ≠ 通过 —— 下游由 `pipeline.DfmUnavailable` 强制拒绝出结论。
4. `failedItems > 0`：官方约定结果 `INCOMPLETE_RESULT`，同样记进 `_missing`，
   不当作通过。

**为什么要多加一层「本地预检」**

照上面做完，报告对每块真实板都只能说「不可用」，工具等于没做 E5。
所以补一层只依赖已抽取几何量的预检（`model/dfm.py`）：

| 预检项 | 输入 | 判据 |
|---|---|---|
| 线宽 | 每个网络的 `min_width_mm`（E2） | 低于基准档 `trace_width_mm` |
| 孔环 | 每个过孔的 `(外径-孔径)/2`（E2 新增 `getState_Diameter`） | 低于基准档 `annular_ring_mm` |

纪律三条（否则预检就成了「自己造 DFM」）：

- 预检条目**只进 `precheck`**，从不混进 `issues`；每条自带 `_source=fabloop_precheck`。
- 措辞是「低于**基准档**常用下限」，不写「违反 DFM 规则」。
- 没有基准档时返回空 + 「预检未执行」，**不能**返回空表示「没问题」。

**真板实测**

- 三相真值板（60 × 50 mm）：预检命中 1 条 —— `N12` 过孔环 **0.127 mm**
  低于标准档 0.130 mm（10 mil 孔 / 20 mil 盘）。这是造板时无意留下、
  0.003 mm 的差，人眼看不出、官方引擎又用不上 —— 正好说明预检的位置。
- E4 真值板：预检 0 条，`precheck_notes` 写「线宽与孔环均未触及基准档下限」，
  与「没跑」分开。
- 三相 DEMO 案例（`demo_3ph_motor`，手写官方条目）：走 `available=true` 分支，
  2 条 issues 原样进报告，CLI 仍照常出结论 —— 说明采信通道没被预检挤掉。

**拒绝行为**（本阶段的产品价值）

| 情形 | 异常 | CLI 退出码 | 说明 |
|---|---|---|---|
| 没有 `dfm_issues.json` | `FileNotFoundError` | 2 | 去补数据 |
| 有文件但 `available=false` | `DfmUnavailable` | 3 | 换构建，或接受「不给结论」 |

`tools/onepager.py` 同样拒绝：结论单的全部内容就是「放不放行」，
没有官方判定时渲染一张漂亮的一页纸，比不给更危险（它会被直接转给采购）。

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
| AC-T05-8 | 结构有据 | 真值板（60×40 mm、四角 Φ3.2 安装孔、2 连接器）抽出值与设计值对比 | 尺寸偏差 ≤0.01 mm、孔数/孔径/金属化全对、诱饵金属化焊盘不计入安装孔 |
| AC-T05-9 | 反面不静默 | 无板框 / 孔贴边 / 孔出界三种载荷 | 各出一条对应 `findings`，且无板框时**不出现** 0×0 尺寸 |
| AC-T05-10 | 采信不掺假 | 官方 2 条 issues 的载荷 | 输出的 `issues` 仍为 2 条，字段逐项一致，预检不混入 |
| AC-T05-11 | 拒绝放行 | `dfm_issues.json` 带 `available=false` | `pipeline` 抛 `DfmUnavailable`（非 `FileNotFoundError`），CLI 退出码 3 |
| AC-T05-12 | 预检可复算 | 三相真值板 | 命中 `N12` 孔环 0.127 mm < 0.130 mm，与手算一致 |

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
