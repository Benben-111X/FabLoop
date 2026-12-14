# 提交材料与自查清单

> 适用赛事：**AI驱动硬件开发 — 工具生态热身赛**，赛道 **AI Agent**
> 报名与提交：2026-12-03 — **2027-02-12 23:59**（评审公示 2027-03-01 — 03-08）
> 统一参赛话题（README 与视频简介都必须**完整保留**）：

```
#嘉立创EDA AI生态热身赛
```

---

## 一、报名页可粘贴的项目说明

**一句话**：采信嘉立创 EDA 官方 DFM 判定，把每条违规同时交给「改版图」与「升工艺档」两条出路，
用双账本（客户账 + 板厂账）求总代价最低的组合，再用 Gerber 与复现校验证明它没在编。

**目标用户**：小批量硬件团队里「既画板又要对成本负责」的那个人；
以及把 DFM 接进流水线、希望门禁只拦新增问题的工程团队。

**具体痛点**：官方 DFM 只说「哪里不合规」，不说「改板还是加钱」。
只算客户支出的工具会系统性把用户推向升档，而这会把成本转嫁给板厂（换线、调机、良率）。
两本账一起算，推荐解才站得住。

---

## 二、官方要求逐条对照

| # | 官方要求 | 现状 | 在哪 |
|---|---|---|---|
| 1 | GitHub 公开仓库 | ✅ | https://github.com/Benben-111X/FabLoop |
| 2 | 中文 README | ✅ | `README.md` |
| 3 | README 含目标验收表 | ✅ | README「目标验收表（AC-01 ~ AC-10）」；完整版 `docs/PLAN.md` §三 |
| 4 | 从项目启动起连续真实的 Commit / PR 记录 | ✅ | 仓库提交历史；本赛事期间新立项 |
| 5 | 至少 3 个可运行测试案例（安装步骤 / 运行命令 / 预期结果） | ✅ | `docs/CASES.md`（8 个案例，逐个写明三项） |
| 6 | 演示视频：使用场景 / 操作演示 / 完成情况 | ⬜ 待录制 | 脚本见 §五 |
| 7 | 模型接入 + 可复现运行记录（至少一家厂商，注明模型与版本） | ✅ DeepSeek（服务端返回 `deepseek-flash`） | `docs/MODEL_INTEGRATION.md` §五；实测记录 `out/agent/deepseek-chat.json`（`live=true`，`replay` 可复算） |
| 8 | README 保留统一话题 | ✅ | README 首屏 |
| 9 | 视频简介保留统一话题 | ⬜ 录制时填 | 本文档顶部 |

> 第 7 项已由一次真实调用坐实（2026-12-14）：`out/agent/deepseek-chat.json` 里 `live=true`，
> `provider.modelReturned` 是服务端返回的模型名，`memoSha256` 能在无 Key 的机器上
> 用 `python -m agent.cli replay out/agent/deepseek-chat.json` 复算并 `[PASS]`。
> 仓库自带的 `agent/recordings/demo_3ph_motor.json` 仍是离线夹具（`live=false`），
> 只用于 CI 与无 Key 复算，**不能**当作厂商实测。
> 换厂商时不要手抄表格：跑完用 `python -m agent.cli row <记录>` 生成行再粘贴——
> `row` 对 `live=false` 的记录会告警并返回退出码 1，这条退出码就是「这行不能计入厂商数」。

---

## 三、三个可运行测试案例（评审最常点的三条）

完整版见 `docs/CASES.md`。这里的命令都在**干净 clone + 只装 requirements** 的前提下成立。

| # | 案例 | 运行命令 | 预期 | 证明了什么 |
|---|---|---|---|---|
| 1 | `demo_3ph_motor` | `python tools/cli.py check cases/demo_3ph_motor --gate serious --brief` | 退出码 0；`有条件可投产 89/100 B`；`必须改 0` | 判定与成本由数据算出，不是模板 |
| 2 | `demo_fab` | `python tools/cli.py check cases/demo_fab --brief` | 退出码 **3**；stderr 写明 `reason=NOT_PRIVATE`；**不产出报告** | 没有官方判定时明确拒绝放行 |
| 3 | `ab_asis` + `ab_fixed` | `python tools/verify_gerber.py --a out/order/FabLoop_AB_ASIS_gerber.zip --b out/order/FabLoop_AB_FIXED_gerber.zip --case cases/ab_asis` | 板框 60×50 mm；铜 60 点 / 孔 10 个，0 个落在板框外；恰好 1 处变更 | 不读自己的报告，直接从 Gerber 反算 |

再加一条总闸（一条命令跑完全部 8 个案例）：

```bash
python tools/replay.py        # 预期：8/8 个案例与基准一致
```

---

## 四、模型路径（含可复现证明）

```bash
export DEEPSEEK_API_KEY="sk-..."       # PowerShell: $env:DEEPSEEK_API_KEY="sk-..."

python -m agent.cli probe --model deepseek-chat
python -m agent.cli run "这块板能不能直接下单？如果不行，改板还是升档更划算？" \
  --model deepseek-chat --record out/agent/deepseek-chat.json \
  --note "DeepSeek 官方 API"
python -m agent.cli replay out/agent/deepseek-chat.json    # 无 Key 也能复算
python -m agent.cli row out/agent/deepseek-chat.json       # 记录 → 厂商表格行，直接粘进文档
```

没有 Key 的机器（评审、CI）跑这条：

```bash
python -m agent.cli demo      # 用仓库自带的离线记录复算全链路
```

细节、记录字段、多厂商表格见 `docs/MODEL_INTEGRATION.md`。

---

## 五、演示视频脚本（建议 3 分 30 秒）

官方要求的三个部分，一段都不能少。**不要求露脸，不要求专业剪辑**。

### 1. 使用场景（0:00 — 0:40）

- 画面：一块已经画完的板 + 官方 DFM 报告页（一屏红黄）
- 旁白要点：小批量团队里谁在承担这个决策；官方 DFM 只报问题、不说改板还是加钱；
  只算客户支出的工具会一律推人升档，把成本转给板厂。

### 2. 操作演示（0:40 — 2:40）

按这个顺序录，每一步都要出现**真实输入与可核验输出**：

1. `python -m agent.cli run "这块板能不能直接下单？改板还是升档更划算？"`（终端 + 备忘单）
2. 再跑一次 `python tools/cli.py check cases/demo_3ph_motor --gate serious --brief`，
   对照备忘单里的数字与 CLI 的数字**完全一致**（同一份分析，不是模型口述）
3. 演示异常处理（这是加分点，不是减分点）：
   - 换到 `cases/demo_fab`：退出码 **3**，工具明确拒绝给结论
   - 或把说明里的数字改坏：说明整段被丢弃，备忘单写明「避免编数」

### 3. 完成情况（2:40 — 3:30）

- 对照 `README` 的验收表逐条说：哪些 🟢 已验、哪些 🟡 只有代码、哪些 🔴 没做
- 明确限制：不自动重布线、不改官方规则集、本轮未打板、AC-02/AC-05 未做
- 复现方法：一句 `python tools/replay.py` + `python -m agent.cli demo`
- 结尾字幕：`#嘉立创EDA AI生态热身赛`

---

## 六、提交前 10 分钟检查清单

```bash
# 1. 工作区干净（提交前不要带未提交改动）
git status --short

# 2. 全部测试
python -m pytest tests/ -q

# 3. 复现校验 8/8
python tools/replay.py

# 4. 一键自检 13 项
python tools/verify_all.py

# 5. Agent 离线链路
python -m agent.cli demo

# 6. 文档一致性（话题、测试数量、退出码）
python tools/check_docs.py

# 7. 仓库里没有第三方二进制
git ls-files | grep -Ei '\.(exe|dll|so|dylib|bin|jar|whl)$' || echo "无"

# 8. 运行记录真的入库了（空输出 = 记录只在你自己硬盘上）
git ls-files out/agent

# 9. 厂商表格行由记录生成（退出码 0 = live=true，可计入厂商数）
python -m agent.cli row out/agent/deepseek-chat.json
```

人工确认：

- [ ] README 首屏有 `#嘉立创EDA AI生态热身赛`
- [ ] 视频简介有同一个话题（字符一个不差）
- [ ] `docs/MODEL_INTEGRATION.md` 的厂商表已用**真实运行**填好，`live=true`
- [ ] 表格行是 `row` 输出后粘贴的，不是手抄的 `modelRequested`
- [ ] 记录文件 `out/agent/*.json` 已 commit（第 8 条命令不能是空的）
- [ ] 视频里出现的是真实终端，不是 PPT
- [ ] 报名页填的是同一个项目名，且只用本人账号
- [ ] 仓库 Settings → Branches：`main` 已开 `Require a pull request` +
      `Require review from Code Owners`（否则 `.github/CODEOWNERS` 只是一份声明，豁免/基线可被 PR 自行改绿）

---

## 七、六条「不予立项」自查

官方明确排除的六种情形，逐条对照：

| 情形 | 本项目 | 依据 |
|---|---|---|
| 只换界面/加按钮，没解决新问题 | 否 | 新增的是「改板 vs 升档」的成本决策与闭环复核，官方 DFM 没有这个能力 |
| 说不清场景与痛点 | 否 | §一 已写：小批量团队的成本决策；只管客户账会转嫁板厂 |
| 简单复刻已有工具、无明显提升 | 否 | 双账本 + 档位枚举 + 棘轮门禁 + Gerber 反算，四件都指向「可核验的性价比」 |
| 未实质接入 EDA 工程 / 用假结果代替运行 | **需注意** | 检测采信官方 `checkDfm()`；工程抽取走 `lceda-pro` CLI；`cases/` 是**录制的真实返回**而非手写 |
| 赛前已有成品改名换壳 | 否 | 赛事期间新立项，提交历史连续 |
| 与其他项目核心功能高度雷同 | 否 | 差异点在「板厂账」与「三态混合解」，不在检测 |

> 第 4 条是唯一需要主动说明的：`cases/*/dfm_issues.json` 是官方引擎的真实导出（含 `reason=NOT_PRIVATE` 的案例），
> **不是手写样例**。这一点在视频里要说，且 `docs/NOTES_platform.md` 有逐条实测记录。

---

## 八、可能被问到的问题（准备答案，不必背）

| 问题 | 一句话回答 | 证据 |
|---|---|---|
| 模型在这里是不是贴牌？ | 模型只解析意图与组织说明；判定和金额一行都不经过它，它还受数字审计约束 | `agent/runtime.py`、`tests/test_agent.py` |
| 你们凭什么说比人肉直觉好？ | 同一块板，推荐解联合代价 560，全改版图 1065，无脑升档 759；翻转点由测试钉在 4.86 h | `tools/ledger_demo.py`、`tests/test_bench.py` |
| 官方 DFM 不可用怎么办？ | 退出码 3，拒绝放行，不产出报告——「没测到」绝不写成「没问题」 | `model/pipeline.py`、`docs/CASES.md` 案例 2 |
| 会不会把板子改坏？ | 修复只做加余量方向；改动前后比拓扑指纹，不一致就中止并留现场 | `tools/repair.py`、AC-04 |
| 数据是真的吗？ | 8 个案例 + 2 个 Gerber 包入库；每个金额带 `[假设]/[价目]` 标签，档位来源未补齐就标假设 | `docs/VERIFY.md`、`data/process_tiers.json` |
| 没打板，凭什么信？ | 不打板也能证的部分（Gerber 反算、复现校验、破坏测试）全做了；要实物的部分明确标未做 | `docs/VERIFY.md` §四 |

---

## 九、交付物：评审点开仓库能看到什么

一条命令产出的全套文件（`out/` 下的产物不入库，但**生成命令与预期结果都在这里**）：

```bash
python tools/cli.py scan cases/demo_3ph_motor --out out/scan
```

| 文件 | 内容 | 谁用 |
|---|---|---|
| `verdict.json` | 判定、评分、每条处置、两条出路与成本 | 流水线 / 二次开发 |
| `report.md` / `report.html` | 电性能与结构：载流、峰值、间距、叠层、热、成本（第 1~9 节） | 硬件工程师 |
| `onepager.html` | 一页结论单：放不放行、改几处、花多少钱、先改哪条 | 采购 / 项目负责人 |
| `summary.md` | 本次扫描的索引：结论、产物清单、跳过了什么、口径 | 存档 / 自查 |
| `assembly.json` | 二维器件干涉：焊盘包络互压、压孔、出界（**不含三维**） | 结构 / 贴装 |
| `report.sarif` | `check --format sarif` 产出，GitHub Code Scanning 可直接吃 | CI |

**关于「可编辑的 PCB 工程」**，必须说准确：

- 仓库里**没有** `.eprj3`。规则规定工程文件不入库（体积大、含第三方资源），
  且 `tests/test_meta.py` 会验证这条忽略规则还在；
- 可编辑工程由 `python tools/repair.py apply --case <case> --project <*.eprj3>` 写回，
  改完回读实际值并重新抽取复核，**在你本机产生**；
- 仓库交付的是「可复算的输入 + 生成命令 + 校验脚本」（`cases/` 载荷、`out/order/` 的
  Gerber 包与 `manifest.json` 的 sha256），评审据此可以复现同一块板与同一份结论。

> 把这句话换一种写法（「交付可编辑 PCB 工程」）会更好听，但那不准确：
> 拿到仓库的人不会凭空得到一块能打开的板。技术文档里，准确比好听值钱。
