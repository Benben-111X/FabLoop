# 能力对照：这五条产品条件，做到了哪几条

> 用途：对外说明「FabLoop 到底能做什么」时，口径统一到这一页。
> 每一条都给出**当场可跑的命令**与**做不到的地方**——不做的地方写清楚，
> 比含糊地说「已支持」更经得起追问。
>
> 判定口径与 [PLAN.md](PLAN.md) §三 的验收表（AC-01 ~ AC-10）一致：
> 🟢 现在就能复算 / 🟡 部分 / 🔴 该做没做。

---

## 一、结论

| # | 条件 | 现状 | 一句话 |
|---|---|---|---|
| 1 | 选定板厂与贴片工艺边界 | 🟡 | 选的是**抽象工艺档**（三档能力表），不是某家板厂；档位来源未附 URL，金额一律 `[假设]` |
| 2 | 一键深度扫描制板/钢网/贴装 | 🟡 | 一条 `scan` 出全套文件；但**制板与贴装判定权在官方 `checkDfm()`**，标准构建上它不可用，工具会拒答 |
| 3 | 隐患定位到焊盘/过孔/铜皮/走线 | 🟡 | 官方条目带 `obj1/obj2/globalIndex` + 坐标，报告有「涉及图元」列；但**本地无法自证对得上**（抽取产物无焊盘级 ID） |
| 4 | 综合电气/结构/成本求最优闭环 | 🟡 | 电气与成本是真的（双账本 + 档位枚举 + 帕累托）；结构只到**二维焊盘包络**，**没有三维高度干涉** |
| 5 | 原地修复 + DRC/DFM 二次复核 | 🟡 | 修复写回工程并回读复核；二次复核只到**预检层**，官方 DFM 不能重跑 |
| 6 | 交付可编辑工程 + 量化对照报告 | 🟡 | 报告齐（md/html/json/SARIF/一页纸/A-B 对照）；**可编辑工程不随仓库交付**，`.eprj3` 按规则不入库 |

**没有一条能按字面打满**，原因是三处硬边界（见 §三），不是没实现。

---

## 二、逐条证据

### 1. 板厂与工艺边界

```bash
python -c "import json;d=json.load(open('data/process_tiers.json'));print([t['id'] for t in d['tiers']])"
# ['T0_standard', 'T1_fine', 'T2_advanced']
```

- 三档各有能力下限（线宽/线距/环宽/板边/孔径/阻焊桥）与成本参数；
- **不是**「嘉立创 6 层沉金 2oz」这种具体工艺选择，也没有第二家板厂的能力表；
- `source_url` 为空 → `source_label` 只能是 `[假设]`，见 AC-06。
- 钢网厚度是**假设值** 0.12 mm（平台没有这项数据），`model/stencil.py` 会算出
  「减薄到多少能救回这批开口」，并把这个假设写进产物。

### 2. 一键扫描

```bash
python tools/cli.py scan cases/demo_3ph_motor --out out/scan
# 退出码 0；out/scan 下：verdict.json / report.md / report.html / onepager.html / summary.md
python tools/cli.py scan cases/demo_fab --out out/scan_fab
# 退出码 3；只有 report.md/.html + summary.md，没有 onepager、没有 verdict.json
```

覆盖范围：

| 环节 | 来源 | 说明 |
|---|---|---|
| 制板 8 条规则 / 贴装 3 条 | 官方 `PCB_Dfm.checkDfm()` | 标准构建返回 `reason=NOT_PRIVATE`，此时**拒答** |
| 钢网 2 条 | 本地 IPC-7525 面积比 / 宽厚比 | 只依赖开口尺寸与钢网厚度，可离线算 |
| 拼板 2 条 | 官方规则（若有） | 归类在 `model/verdict.py` 的 stage 映射 |
| 电性能（载流/峰值/间距/热） | `model/power_spec.py` | 在 `report.md` 第 1~9 节，与 DFM 判定互不覆盖 |
| 二维器件干涉 | `model/assembly.py` | 需 `components.json`，无载荷时明说「未做」 |

### 3. 定位精度

```bash
python tools/cli.py check cases/demo_3ph_motor --brief     # 每条带 (x, y) 与指纹
python tools/report.py --case demo_3ph_motor               # 报告有「涉及图元」与「定位索引」列
```

- 官方条目原样透传 `obj1`（如 `pad_1024`）、`obj2`、`globalIndex`、`layerIds`、坐标；
- **但不能自证**：`extract.json` 不含焊盘级 ID/坐标，违规引用的图元在本地查无对照物；
- 因此 AC-02 标红：抽查 10 条、误差 ≤ 1 mil 这件事**没做**。

### 4. 电气 / 结构 / 成本的联合求解

```bash
python tools/ledger_demo.py        # 同板：推荐解联合代价 vs 全改版图 vs 无脑升档
python -m pytest tests/test_factory_ledger.py -q
```

- 电气：`power_spec.py`（IPC-2221B 载流 + Onderdonk/绝热双路互校）；
- 结构：`mech.py` 板框闭合/安装孔/连接器 + `assembly.py` 二维焊盘包络（互压/压孔/出界）；
- 成本：`factory_ledger.py` 双账本，`enumerate_plans` 枚举档位组合，`pareto_front` 去劣，
  `recommend` 按 λ 加权；翻转点由测试钉在 4.86 h。

**「最优」的准确含义**：在给定档位能力表、成本参数与 λ 下的**枚举最优**。
换一组参数，推荐会变——这不是缺陷，而是它必须把参数摊开给你看的原因。

### 5. 修复与二次复核

```bash
python tools/repair.py plan  --case cases/demo_3ph_board        # 只出计划，不动板子
python tools/repair.py apply --case cases/demo_3ph_board --project <*.eprj3>
```

- 只改「加余量」方向（孔环只加外径、线宽只加宽），目标值按平台 0.1 mil 网格**向上**取整；
- 改完回读实际值 + 重新抽取 + 重新预检，不一致就中止并留现场；
- **官方 DFM 不能重跑**（同 `exit 3` 的根因），所以「DFM 二次复核」这四个字要改成
  「预检二次复核」，这一条在 AC-03/AC-05 里已写明。

### 6. 交付物

- 报告：`report.md` / `report.html` / `report.json`、`onepager.html`、`ledger.md`、SARIF；
- 对照：`tools/bench.py pair --a cases/ab_asis --b cases/ab_fixed` 逐字段比对，唯一差异 =
  过孔盘径 20→22 mil；
- 文件：`out/order/` 两个 Gerber 包 + `manifest.json`（sha256 可核）；
- **可编辑工程**：由 `repair.py apply` 在**你本机**写回 `.eprj3`。仓库里没有 `.eprj3`，
  这是规则（第三方二进制/工程不入库），不是遗漏。

---

## 三、三处硬边界

1. **官方 DFM 只在私有化构建可用**。标准构建上工具只能给「我量到了什么」（线宽、孔环、
   二维干涉），不能给「我判过了」。试图绕过这一点（用本地规则冒充官方判定）会同时
   破坏 AC-01 与整个项目的可信度。
2. **焊盘级几何没有进抽取产物**。补 AC-02 需要 `extract.py` 增加 `pads[]`，并有一块能跑
   DFM 的板做 10 条抽查留档——需要硬件与私有化环境，不是写代码能解决的。
3. **三维干涉不做**。需要器件高度与外壳模型，载荷里都没有。`assembly.py` 的产物里
   明写「不含三维高度干涉」，任何对外表述都不许省掉这半句。

---

## 四、如果要把某条从 🟡 变 🟢

| 条件 | 最小动作 | 需要什么 |
|---|---|---|
| 1 板厂边界 | 三档补 `source_url`/`source_accessed`/`source_version`，`source_label` 改 `[价目]` | 公开价目页，半天 |
| 2 一键扫描 | 已在 `scan` 完成；要「深度」就只能在私有化构建上跑 | 私有化 DFM 环境 |
| 3 定位精度 | `extract.py` 输出 `pads[]` + 录一块 ≥10 条违规的板 + GUI 抽查留档 | 一块真板 + 半天 |
| 4 结构 | 若要三维：需器件高度表（`props` 里没有）与外壳模型 | 数据源 |
| 5 二次复核 | 私有化构建下重跑 `checkDfm()` 并与修复前比对 | 私有化 DFM 环境 |
| 6 可编辑工程 | 交付「生成步骤 + 校验脚本」，而不是工程文件本身 | 已具备，只差写进提交说明 |

> 这张表的用法：被问到「这个条件满足吗」，先答现状，再指向具体命令；
> 被问到「为什么不满足」，指向 §三，而不是解释成「时间不够」。
