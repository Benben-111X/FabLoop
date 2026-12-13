# T02 · 采信层：扫描、归一化、定位

**阶段**：P1　**预计**：3 天　**负责人**：CodeBuddy　**验收**：AC-01 AC-02

> **状态：已完成。** 实际交付为 `tools/extract.js`（编辑器内）与 `tools/extract.py`（宿主侧）；
> 下文 `collect.js` / `scan.py` 是规划期命名，落地时未采用。

---

## 目标

一条命令扫出一块板的全部 DFM 违规，**与官方 `checkDfm()` 返回逐条一致**，
并把每条违规定位到具体图元（ID + 坐标 + 图层 + 包围盒）。

## 铁律：只加标签，不增删违规

我们的输出必须满足：`set(findings.rule+obj) == set(official.issues.rule+obj)`。

**不允许**：
- 过滤掉"看起来不重要"的违规（要不要修是决策层的事，不是采信层的事）
- 合并重复违规
- 自己补充"官方没报但我觉得有问题"的项

要加自己的判断，加在**标签字段**里（`category` / `repair_family` / `confidence`），不要动违规集合本身。
这条铁律让 AC-01 可以用一个脚本自动断言。

## 要做的事

1. **`model/collect.js`**（编辑器内执行）：
   - 调 `getDfmAvailability()`，不可用则明确报错退出
   - 调 `getDfmRules()` 拿规则元数据（`name` / `category` / `form`）
   - 调 `checkDfm({})` 拿 `issues`
   - 对每条 issue，用 `obj1` / `globalIndex` **反查图元**，补：`primitiveId`、`type`、
     `bbox`、`layerName`、关键尺寸
   - 返回 `{ availability, rules, issues, meta }`

2. **`tools/scan.py`**（宿主侧）：
   - `lceda-pro open --path <工程>` → sessionId
   - `invoke --code-file model/collect.js`
   - 校验 `ok` **和** `value`（`ok:true` 不代表业务成功）
   - 归一化成 `out/<case>/findings.json`
   - `session close --destroy`

3. **归一化 schema**（固定字段，后续所有模块只依赖这个）：

```json
{
  "schema_version": 1,
  "project": {"name": "...", "path": "...", "layers": 2},
  "dfm": {"available": true, "rules_total": 42, "failed_items": 0, "warnings": []},
  "findings": [
    {
      "id": "F0001",
      "rule": "<官方 ruleName>",
      "error_type": "<官方 errorType>",
      "category": "solder_mask | clearance | silkscreen | board_edge | other",
      "repair_family": "move_silk | move_component | resize_pad | adjust_mask | panel | manual",
      "location": {"x": 12.34, "y": 56.78, "unit": "mil"},
      "layers": [{"id": 1, "name": "TopLayer"}],
      "primitives": [{"id": "...", "type": "pad|via|line|string|component", "bbox": {...}}],
      "raw": { "...官方返回原样保留..." }
    }
  ]
}
```

**`raw` 字段必须保留官方原始返回**，一个字段都不许丢。评审要核验时，这是唯一证据。

4. **分类映射表** `data/rule_map.json`：`ruleName` → `category` + `repair_family`。
   初始只覆盖四类（`solder_mask` / `clearance` / `silkscreen` / `board_edge`），
   其余一律落 `other` + `manual`，**不要硬猜**。

5. **AC-01 断言脚本** `tests/test_fidelity.py`：重新调 `checkDfm`，
   与 `findings.json` 比对违规集合，断言完全相等。

## 验收标准

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | AC-01 采信一致性 | `pytest tests/test_fidelity.py` 通过；违规数、rule、obj 全等 |
| 2 | AC-02 定位精度 | 抽查 10 条：图元 ID 正确、坐标误差 ≤ 1 mil、图层正确 |
| 3 | `raw` 完整性 | 随机抽 3 条，`raw` 与官方返回逐字段相同 |
| 4 | 非四类违规 | 全部落 `other`/`manual`，无强制分类 |
| 5 | 一键运行 | `python tools/scan.py --project <路径>` 一条命令出 findings.json |
| 6 | 会话安全 | 运行前后，用户已打开窗口数不变 |

## 硬约束

- 不直接读写 `.eprj3` 目录文件
- 不改工程任何内容（本任务纯只读）
- 不对 `findings` 做任何取舍
- API 签名以 `doc api` 实测为准

## 非目标

- 不做修复、不做成本、不做档位
- 不做报告/图表/HTML
- 不写"自己的规则"（例如自创载流规则）
