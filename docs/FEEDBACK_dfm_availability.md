# 反馈：DFM 三个接口的错误语义不一致，且 `getDfmAvailability()` 的返回值无对外文档

> 状态：**待提交**（可直接粘到官方反馈页 / issue）
> 记录人：FabLoop（嘉立创 EDA「AI 驱动硬件开发工具生态热身赛」参赛项目）
> 记录日期：2026-12-12

## 一、环境

| 项 | 值 |
|---|---|
| 嘉立创 EDA 专业版 | 4.1.100.53085c8e（`C:\Program Files\lceda-pro\lceda-pro.EXE`） |
| 构建类型 | 标准（在线）构建，非私有化部署 |
| CLI | `lceda-pro`，`invoke` + `doc api` 可用；`doctor` 报 `endpoint=JLCEDAProc2d33d51 connected=True` |
| 被测文档 | PCB 文档（`docType=PCB`），三相电机驱动板，60×50 mm，2 层 |

## 二、现象：三个接口对「不可用」给出三种不同形状的回答

| 调用 | 实际返回 / 抛出 | 形状 |
|---|---|---|
| `eda.pcb_Dfm.getDfmAvailability()` | `{ available: false, reason: "NOT_PRIVATE", buildType: "unknown" }` | 结构化对象，**不抛错** |
| `eda.pcb_Dfm.getDfmRules()` | 抛出 `DFM 仅在私有化构建可用` | **字符串异常** |
| `eda.pcb_Dfm.checkDfm()` | 抛出 `DFM 仅在私有化构建可用` | **字符串异常** |
| `eda.pcb_Dfm.checkDfm({ rules: [] })` | 抛出 `DFM 仅在私有化构建可用` | **字符串异常**（与上一条完全相同） |

附带发现：`eda.dmt_EditorControl.getCurrentDocumentInfo()` 调用抛
`eda.dmt_EditorControl.getCurrentDocumentInfo is not a function`——
文档里存在该方法，实际运行时不存在。

## 三、最小复现

```js
// lceda-pro invoke 里执行，百毫秒级，全只读，不改任何图元
const out = {};
try { out.availability = await eda.pcb_Dfm.getDfmAvailability(); }
catch (e) { out.availability = { thrown: String(e && e.message || e) }; }

try { out.rules = await eda.pcb_Dfm.getDfmRules(); }
catch (e) { out.rules_error = String(e && e.message || e); }

for (const [label, opt] of [['no-arg', undefined], ['empty-rules', { rules: [] }]]) {
  try {
    out[label] = await (opt === undefined ? eda.pcb_Dfm.checkDfm() : eda.pcb_Dfm.checkDfm(opt));
    out[label].ok = true;
  } catch (e) {
    out[label] = { ok: false, thrown: String(e && e.message || e) };
  }
}
return out;
```

实测输出（原样，未改写）：

```json
{
  "availability": { "available": false, "reason": "NOT_PRIVATE", "buildType": "unknown" },
  "rules_error": "DFM 仅在私有化构建可用",
  "no-arg":      { "ok": false, "thrown": "DFM 仅在私有化构建可用" },
  "empty-rules": { "ok": false, "thrown": "DFM 仅在私有化构建可用" }
}
```

原始记录：`out/e5/probe.json`；离线回放夹具：`tests/data/dfm_availability_record.json`。

## 四、具体问题（按影响排序）

**1. `reason` / `buildType` 的取值集合没有对外文档。**
`reason: "NOT_PRIVATE"` 和 `buildType: "unknown"` 都是裸字符串。调用方无法判断
这是「构建不支持」「许可证过期」还是「我传错了文档类型」，也无法写穷举分支。
建议在 API 文档里给出枚举表，或至少给出 `available=false` 时的完整可能取值。

**2. 同一个事实，两个接口两个语义。**
`getDfmAvailability()` 说不支持的方式是**返回 false**，`getDfmRules()` / `checkDfm()`
说不支持的方式是**抛字符串**。于是每个调用方都要写两套判定：

```js
const av = await eda.pcb_Dfm.getDfmAvailability();
if (!av.available) { /* 分支 A */ }
try { await eda.pcb_Dfm.checkDfm(); } catch (e) { /* 分支 B：还得靠正则匹配中文字符串 */ }
```

**靠匹配中文文案来判断错误类型尤其脆弱**——文案一改，调用方的分支就静默失效。
建议：抛结构化错误（含 `code`），或让 `checkDfm()` 在不可用时也走
`{ ok: false, reason }` 而不是 throw。

**3. 用异常表达「没跑成」，极易被误读成「跑通了」。**
异常在 `try/catch` 里被吞掉是常态。任何 `catch { return [] }` 的写法都会把
「引擎不存在」变成「零条问题」，进而输出**假放行**。这不是调用方的疏忽就能解释的，
接口形状本身在诱导这个错误。

**4. `checkDfm()` 无参与 `checkDfm({ rules: [] })` 的差异未定义。**
「省略 rules」是否等于「用默认规则集」，文档没写；实测两者抛同一句错误，
无法据此推断正常构建下的行为。建议明确：省略 = 默认规则集，`[]` = 空规则集（必然不完整）。

**5. `getCurrentDocumentInfo` 文档有、运行时无。**
`eda.dmt_EditorControl.getCurrentDocumentInfo()` → `... is not a function`。
要么补实现，要么从文档撤下。

## 五、我们目前的绕行做法（供官方参考，也供其他参赛队避坑）

采信型工具的底线是：**「没跑成」和「没问题」必须分开**。
`model/dfm.py` 把官方结果分成四态，只有第一态才允许出现「放行」字样：

| 态 | 触发 | 对外措辞 |
|---|---|---|
| `issues` | `checkDfm()` 返回且 `failedItems == 0` | 可引用官方判定 |
| `INCOMPLETE_RESULT` | 返回但 `failedItems > 0` | **不算通过**，明确标「结果不完整」 |
| `UNAVAILABLE` | `available=false` | 只出本地预检，并注明「不代表制板风险已被官方判定」 |
| `MISSING` | 没有 dfm 数据文件 | **拒绝给结论**，退出码 2 |

判定逻辑在 `model/dfm.py`，四态渲染的回归测试在 `tests/test_dfm.py`
（含一条「未检查不得渲染成已放行」的全文断言）。

## 六、期望的最小改动

1. 给 `IPCB_DfmAvailability` 补文档：`reason` / `buildType` 枚举 + 语义
2. `checkDfm()` 在不可用时返回 `{ ok:false, reason }`，或抛带 `code` 的错误
3. 文档写明 `rules` 省略与空数组的差别
4. `getCurrentDocumentInfo` 补实现或撤文档

前两条任一落地，调用方就能删掉「正则匹配中文报错」这类代码。
