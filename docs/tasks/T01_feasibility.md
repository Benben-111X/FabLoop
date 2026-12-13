# T01 · 可行性验证：四条技术风险，先验后写

**阶段**：P0　**预计**：1–2 天　**负责人**：CodeBuddy
**重要**：本任务**不写业务代码**。交付物是一份结论报告，不是功能。

---

## 为什么先做这个

整个项目的架构建立在一个假设上：**官方 DFM 引擎可用、且规则参数可调**。
如果这个假设不成立，架构要推倒重来。所以先花一天验，比先写两周代码强。

四条风险按优先级排列，**R1 不过就直接停，回来找架构师改方案**。
不要尝试自己绕过 R1——绕过方案由架构师决定。

---

## 前置：准备一个测试工程

需要一个含真实 PCB 的 `.eprj3` 工程（至少 1 块板、有器件、有焊盘、有过孔）。

优先级：
1. 你自己手上已完成的板子（最快，且更真实）
2. 官方教程参考工程 `easyeda/using-easyeda-cli-to-design-pcb-with-ai` 中的 rev3-4layer
3. 实在没有：在 GUI 里新建一块 30×30mm 双层板，放 10 个 0603 + 2 个 SOIC-8 + 5 个过孔

**记录该工程的来源与许可**：写在 `docs/NOTES_platform.md` 里。若许可不明，只能本地测试，
**不得提交进仓库**。

---

## R1（生死线）· DFM 检查在本机到底能不能跑

**要回答的问题**：`getDfmAvailability()` 返回什么？`available` 是 true 吗？`reason` 是什么？

**步骤**：

```bash
S=$(lceda-pro open --path "<工程路径>" | python -c "import sys,json;print(json.load(sys.stdin)['value']['sessionId'])")
echo $S
```

然后 `invoke` 执行（用 `--code-file`，不要用 `--code` 塞长代码）：

```javascript
const av = await eda.pcb_Dfm.getDfmAvailability();
return { availability: av, mode: eda.sys_Environment.isClient(),
         halfOffline: eda.sys_Environment.isHalfOfflineMode(),
         version: eda.sys_Environment.getEditorCurrentVersion() };
```

**分别在三种条件下各跑一次**：在线模式 / 半离线模式 / 全离线模式（用 `lceda-pro mode switch` 切换）。

**通过标准**：至少一种模式下 `available === true`。
**若全部为 false**：停止任务，把 `reason` 和 `buildType` 原样贴回来。

---

## R2 · 违规能不能真的拿到

**步骤**：

1. `getDfmRules()` —— 打印**全部规则**：`name`、`category`、`ruleType`、`unit`、`isSetDefault`、
   `form`（完整键值，不要截断）。
2. `checkDfm({})` —— 不传 rules，跑全部可用规则。
3. 打印 `issues` 的**前 10 条完整 JSON**（含 `ruleName`、`errorType`、`layerIds`、`position`、`obj1`、`obj1Type`、`obj2`、`obj2Type`、`globalIndex`、`subtype`），以及 `issues.length`、`failedItems`、`warnings`。

**要回答**：
- 规则总数是多少？其中哪些属于我们关注的四类（阻焊桥 / 间距 / 丝印压焊盘 / 板边）？
- 返回的 `warnings` 里有没有 `DFM_NOT_CONFIGURED`？如果有，规则如何配置？
- `obj1` / `obj2` 里装的是什么（ID？对象快照？），能否据此反查到图元？
- `position` 的坐标系与单位是什么？

**通过标准**：`issues` 非空，且能从 `obj1` 或 `globalIndex` 反查到具体图元。
**注意**：`checkDfm` 返回 `ok:true` 只代表 JS 跑完，**业务结果看 `value`**；
`failedItems > 0` 说明结果不完整，必须如实记录。

---

## R3 · 规则参数能不能改（工艺档位的技术前提）

**步骤**：

1. 从 R2 拿到一条与「间距」相关的规则，记录它 `form` 的键值结构。
2. 在**测试工程副本**上，把该规则的一个参数改成更严格/更宽松的值。
3. 重新 `checkDfm()`，观察违规数量是否随之变化。
4. 记录：改了哪个键、从什么值到什么值、违规数从几条变几条。

**要回答**：`form` 的键名语义是什么？单位是 mm 还是 mil？
规则修改是**当前会话有效**还是**需写入工程**？是否可撤销？

**通过标准**：参数改动能让 DFM 判定结果发生**可预测**的变化。
**若不可改**：记录清楚，架构师会把「升工艺档」路径改为「只输出建议，不自动应用」。

---

## R4 · 改回去会不会把工程弄坏

**步骤**（**必须在工程副本上做，不要动原件**）：

1. 先备份：整个 `.eprj3` 目录复制一份。
2. 用 `PCB_PrimitiveComponent.modify()` 把**一个器件**移动 1mm。
3. 立即 `PCB_PrimitiveComponent.get()` 读回，确认位置已变。
4. `lceda-pro session close --destroy` 后重新 `open` 该工程。
5. 重启后确认：器件位置保留了？工程能打开？跑一次 DRC 看有无异常？
6. 记录耗时：从 modify 到磁盘落盘需要多久？是否需要等待屏障
   （`sch_Document.waitForAllDocsConsistent()` 或类似）？

**通过标准**：改动落盘、重启保留、工程未损坏、DRC 正常。
**若损坏**：立即停止，把操作序列和报错原样贴回来——这条不过，整个「闭环修复」路线不成立。

---

## 交付物

1. **`docs/NOTES_platform.md`** —— 四条风险的实测结论，每条含：
   - 结论（可用 / 不可用 / 有条件可用）
   - **原始 JSON 输出**（关键字段不截断）
   - 踩到的坑与规避方法
   - 测到的 API 签名（**以本机 `doc api` 输出为准，不要信记忆**）

2. **`docs/FEASIBILITY.md`** —— 一页纸结论表：

   | 风险 | 结论 | 证据位置 | 对架构的影响 |
   |---|---|---|---|
   | R1 DFM 可用性 | … | … | 不可用则走备选路线 |
   | R2 违规获取 | … | … | … |
   | R3 参数可调 | … | … | 不可调则只出建议 |
   | R4 写回安全 | … | … | 不安全则砍掉闭环 |

3. **`tools/check_env.py`** —— 环境自检（Python / lceda-pro / 工程路径可读），
   沿用 PowerLoop 里的写法，去掉 ngspice 相关部分。

## 硬约束

- **不改任何业务代码**，不建架构、不写扫描器、不做报告。
- **不在原始工程上做写操作**，一律用副本。
- 不直接读写 `.eprj3` 目录下的文件，只走 `invoke`。
- 关闭会话时带 `--destroy`，且**只关自己开的会话**。
- 所有 API 签名以本机 `lceda-pro doc api --class-name X` 输出为准。

## 非目标（做了要打回）

- 不写扫描器、不做违规分类
- 不做成本模型、不做档位表
- 不做修复逻辑
- 不做任何 UI / 报告 / 图表
- 不尝试自动重布线

## 卡住时怎么办

任何一条跑不通，**不要自己找替代方案**（比如改用 Gerber 解析、改为读 `.epcb2` 文件）。
把原始报错、执行序列、`doctor` 输出一起贴回来，由架构师决定改路线。
**自行改路线是这类项目最常见的翻车原因。**
