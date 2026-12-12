# NOTES · 单位体系（R0）

> 结论先行：**PCB 图元的坐标与长度、叠层厚度，内部一律是 mil；1 mil = 0.0254 mm。**
> 本文记录这个结论是怎么得到的，以及它在什么情况下会不成立。

## 1 为什么这是「地基」

抽取层的每个数字都要过这一次换算。系数错 25.4 倍，输出**不会报错**——
板宽 60mm 会变成 1.52mm，看起来只是「这块板比较小」。这类错误在评审现场
最难自证，因为它长得像正常数据。所以 R0 必须实测，不能按 API 名字猜。

## 2 三条独立证据

### 2.1 官方格式文档（明文）

`lceda-pro` 自带 `docs/easyeda-format.md` 第 29 行：

> coordinates/lengths use `10 mil` (`0.01 inch`) in schematic documents
> (e.g. `SCH_PAGE`, `SYMBOL`) and **`mil` in PCB documents** (e.g. `PCB`, `FOOTPRINT`)
> unless otherwise specified

这条说的是 `.eprj3` 文件格式。原理图用 `10 mil`（0.01 inch）为单位，
PCB 用 `mil` —— 两种单位的区别恰好是 1/10，抄错了连「差 10 倍」都对不上。

### 2.2 API 示例自带单位（明文）

`lceda-pro doc api --class-name IPCB_PrimitivePad --method-name create`：

```javascript
// 1. 生成本次运行专用的坐标，在顶层放置一个圆形贴片焊盘（直径 60mil）
const pad = await eda.pcb_PrimitivePad.create(1, '1', x, 3000, 0, ['ELLIPSE', 60, 60], ...);
```

注释写「直径 60mil」，参数就是 `60`。**参数即 mil，不是 0.01mm**：
若按 0.01mm 解读，60 = 0.6mm，那不是贴片焊盘，是 0402 器件的半个焊盘。

### 2.3 实测（决定性）

在临时工程的空板上写一个 60mil 焊盘再读回，同时读叠层：

| 观测项 | 原始值 | × 0.0254 | 物理含义 | 判定 |
|---|---|---|---|---|
| 板厚 `totalThickness` | 62.993112 | **1.6000 mm** | 1.6mm 标准板厚 | ✓ |
| 顶层铜厚 | 1.3789524 | **0.03502 mm** | 1oz（35µm）标准铜厚 | ✓ |
| 阻焊层厚 | 0.3937007 | **0.01000 mm** | 10µm 标准阻焊 | ✓ |
| 介质层厚 | 59.448806 | 1.5100 mm | 4 层板常规芯板 | ✓ |
| 焊盘 `['ELLIPSE',60,60]` 读回 | 60 | 1.5240 mm | 60mil 焊盘 | ✓ |
| `stackup.unit` | `"mil"` | — | 显示单位 mil | ✓ |

四个「整数值」是关键：1.6mm / 1oz / 10µm 都是嘉立创的**标准工艺常量**，
它们在内部被存成 62.993112 / 1.3789524 / 0.3937007 —— 这些数字只可能由
「mm 标准值 ÷ 0.0254」得来。如果内部单位是 0.01mm，整数值会原样保留成
160 / 3.5 / 1，不会出现 62.99 这种尾巴。

同时，`create` 写入 60、`getState_Pad()` 读回 60、`getAll()` 再读还是 60 ——
**读写对称，中间没有隐式换算层**。

## 3 已知边界（诚实记录）

1. **`stackup.unit` 是显示单位，不是存储单位。** 本次环境它报 `mil`。
   如果用户把单位切成 mm，这个字段会变成 `"mm"`，但图元字段里的数字**是否跟着变**
   平台没有文档说明，我们也**没能证伪**——切换单位需要 GUI 操作，API 侧没有 `setStackup`。
2. 因此代码采取的是一条**故意保守**的策略（`model/units.py::resolve_unit`）：
   - 默认按 mil 解读图元；
   - 用物理量级验算（板宽 / 线宽 / 孔径 / 板厚）；
   - 只有「按 mil 明显荒谬、按 mm 恰好合理」才改判，并写警告；
   - 两边都不合理就只报警、不改判。
3. 未验证：`getState_LineWidth()` / `getState_HoleDiameter()` 是否与焊盘共用同一单位。
   实测只覆盖了焊盘与外框坐标。这两个量在 E2 首次真实抽取时，用同一套量级自检复核。
4. 原理图侧（`10 mil` 单位）本阶段不用，但 `SCH_PAGE` 若将来要做丝印/器件核对，
   换算系数是 0.254 mm，**不是** 0.0254。

## 4 落地要求（写进 `tools/extract.py` 的硬约束）

1. 所有换算只走 `model/units.py`，代码里禁止出现裸 `0.0254` / `25.4`。
2. `extract.json` 顶层必须带 `units` 块：

   ```json
   "units": {"primitive": "mil", "stackup": "mil", "warnings": []}
   ```

3. `resolve_unit()` 返回的 `warnings` 非空时，报告首页必须显示，
   **不允许**只在日志里。
4. 缺失值写 `null`，不许用 0 或估算值顶替 —— 单位问题的第一症状就是
   「一堆 0 和整数」，用 null 能把症状暴露出来。

## 5 复现方法

```bash
# 1. 建临时工程（会落盘到 Documents/LCEDA-Pro/projects，测完删掉）
#    用 lceda-pro invoke 跑 eda.dmt_Project.createProject
# 2. 打开该工程的 .eprj3 文件，得到 session
lceda-pro open --path <project>.eprj3 --headless true
# 3. 跑探针（建板 → 写 60mil 焊盘 → 读回 → 读叠层 → 删板）
lceda-pro invoke --session <id> --code-file tools/probe_units.js --timeout 140000
```

探针脚本保留在 `tools/probe_units.js`，只在临时工程里跑，结束前 `deleteBoard`。
