# 可运行测试案例 / Runnable test cases

> 官方要求：**至少 3 个可运行测试案例，每个写明安装步骤、运行命令、预期结果**。
> 这里把仓库里 8 个案例全部列出，并额外给出 4 个「不依赖案例目录」的独立校验。
> 全部命令在 **Windows / Linux / macOS + Python 3.10~3.13** 下成立，且**不需要嘉立创 EDA 客户端**。

---

## 安装步骤（所有案例共用，只做一次）

```bash
git clone https://github.com/Benben-111X/FabLoop.git
cd FabLoop
python -m pip install -r requirements.txt
python tools/check_env.py          # 退出码 0；没有 EDA 客户端时会给 [warn] 但仍为 0
```

Windows 用户如果 `python` 被 Microsoft Store 占位符劫持（表现为无输出、退出码 49），
可直接双击 `verify.cmd`，它会自己挑一个能用的解释器。

---

## 案例总表

`exit 3` 不是失败：它是**明确拒绝放行**——官方 DFM 引擎只在私有化构建里提供，
没有官方判定就不许给「能不能投产」的结论，也不许产出报告。

| # | 案例 | 运行命令 | 预期结果 | 证明了什么 |
|---|---|---|---|---|
| 1 | `demo_3ph_motor` | `python tools/cli.py check cases/demo_3ph_motor --gate serious --brief` | 退出码 **0**；`有条件可投产 89/100 B`；`已解决 2 · 必须改 0 · 建议改 2 · 可不改 1`；`[PASS] 未发现达到 serious 门槛的未处理项` | 判定与成本由数据算出；推荐解优于两条基线 |
| 2 | `demo_fab` | `python tools/cli.py check cases/demo_fab --brief` | 退出码 **3**；stderr：`拒绝出结论：官方 DFM 未执行（reason=NOT_PRIVATE）`；**不产出报告文件** | 「没测到」不会被写成「没问题」 |
| 3 | `ab_asis` | `python tools/cli.py check cases/ab_asis --brief` | 退出码 **3**，`reason=NOT_PRIVATE` | 同一拒绝语义在不同板上一致 |
| 4 | `ab_fixed` | `python tools/cli.py check cases/ab_fixed --brief` | 退出码 **3**，`reason=NOT_PRIVATE` | 同上；与 3 构成 A/B 对照的一侧 |
| 5 | `demo_3ph_board` | `python tools/cli.py check cases/demo_3ph_board --brief` | 退出码 **3**，`reason=NOT_PRIVATE` | 自建三相真值板同样不给假结论 |
| 6 | `demo_e4_board` | `python tools/cli.py check cases/demo_e4_board --brief` | 退出码 **3**，`reason=NOT_PRIVATE` | 结构与固定接口（E4）案例 |
| 7 | `demo_e4_badholes` | `python tools/cli.py check cases/demo_e4_badholes --brief` | 退出码 **3**，`reason=NOT_PRIVATE` | 反面案例：孔贴边/出界 |
| 8 | `demo_repair` | `python tools/cli.py check cases/demo_repair --brief` | 退出码 **3**，`reason=NOT_PRIVATE` | 修复回归案例的判定仍然拒绝放行 |
| 9 | `demo_3ph_motor`（一键扫描） | `python tools/cli.py scan cases/demo_3ph_motor --out out/scan` | 退出码 **0**；`out/scan/` 下 5 个产物；`summary.md` 里 `有条件可投产 89/100（B）`；`verdict.json` 与 `check --format json` 同源 | 一条命令出全套交付物，且判定只算一次 |
| 10 | 二维器件干涉（载荷） | `python tools/assembly.py --payload tests/data/components_555_raw.json --out out/asm` | 退出码 **0**；`11 个器件 · 0 处疑似`；提醒里写明「未提供板框，出板框检查已跳过」 | 焊盘包络能算；缺几何时明说跳过，不冒充「无干涉」 |

> 第 9、10 行不是独立案例：第 9 行验证「一条命令出全套产物」，第 10 行验证
> 「二维干涉能算且缺几何时会明说」。`tools/replay.py` 只覆盖前 8 个案例的判定基准。
>
> 板框的来源也分两档：优先用 `extract.json` 的 `mech.outline.bbox_mm`（平台事实）；
> 案例只有 `board_w/h` 时按 (0,0) 起算——这是**假设**，会原样写进 `assembly.json`
> 的 `warnings`。坐标若以板中心为原点，出界检查会因此误报，所以不允许静默。

一条命令跑完全部 8 个：

```bash
python tools/replay.py
```

预期：

```
[ok   ] ab_asis: exit=3
[ok   ] ab_fixed: exit=3
[ok   ] demo_3ph_board: exit=3
[ok   ] demo_3ph_motor: exit=0
[ok   ] demo_e4_badholes: exit=3
[ok   ] demo_e4_board: exit=3
[ok   ] demo_fab: exit=3
[ok   ] demo_repair: exit=3

8/8 个案例与基准一致
```

`replay.py --case demo_3ph_motor` 可只校验一个；`--write` 会刷新基准（正常提交时不要用）。

---

## 四个独立校验（不读工具自己的报告）

### A. Gerber 反算：文件里到底改了什么

```bash
python tools/verify_gerber.py \
  --a out/order/FabLoop_AB_ASIS_gerber.zip \
  --b out/order/FabLoop_AB_FIXED_gerber.zip \
  --case cases/ab_asis
```

预期：板框 **60.000 × 50.000 mm**；铜 **60 点**全部在板框内；钻孔 **10 个**全部在板框内；
A/B **恰好 1 处变更**。

为什么这条最硬：它不读 FabLoop 的任何报告，直接解压 Gerber、从坐标算板框与落点。

### B. 下单包完整性：sha256 与成员清单

```bash
python -m pytest tests/test_order_package.py -q
```

预期：`3 passed`（bytes / sha256 / 成员清单 / CRC / GKO 存在性）。

### C. 修复计划：只出计划，不动板子

```bash
python tools/repair.py plan --case cases/demo_repair
```

预期：打印两条改动（`N12:via` 孔 0.254 → ≥0.30226 mm、外径 → ≥0.56388 mm；
`N12:width` 0.08 → ≥0.127 mm），并单列「向上取整到 0.1 mil 网格」表。
**不会修改任何文件。**

### D. 打板对照：没填实测值时不许冒充通过

```bash
python tools/bench.py check --case cases/ab_asis
```

预期：14 项全部为 `未测`，`TUR` 与阈值照常打印，**不出现任何「通过」**。

---

## 常见疑问

**Q：为什么只有 `demo_3ph_motor` 能出结论？**
A：官方 DFM 引擎只在私有化构建里提供。其余 7 个案例的 `dfm_issues.json` 里
`available=false`（`reason=NOT_PRIVATE`），工具据此拒绝放行。这是设计要求，不是缺陷。

**Q：`cases/` 里的数据是手写的吗？**
A：不是。`dfm_issues.json` 是官方 `PCB_Dfm.checkDfm()` 的真实导出，含返回的
`obj1/obj2/globalIndex` 与拒绝原因；`extract.json` 来自 `lceda-pro` 的 CLI 抽取。
各文件 `_provenance` 字段记了来源与录制时间。

**Q：能在 CI 里跑吗？**
A：能，而且 CI 跑的就是这些：`python -m pytest tests/ -q`、`python tools/replay.py`、
`python -m agent.cli demo`，全程不需要 EDA 客户端，也不需要模型 Key。
