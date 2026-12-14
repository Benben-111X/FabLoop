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

## 五、演示视频脚本（3 分 30 秒 — 4 分钟）

官方要求的三个部分一段都不能少：**使用场景 / 操作演示 / 完成情况**。
不要求露脸、不要求专业剪辑；要的是**真实终端**和**可核验的数字**。

### 0. 录前准备（这些不要录进画面）

1. 关通知：设置 → 系统 → 通知 → 专注助手「仅闹钟」；退出微信/QQ/邮件。
2. 终端用 Windows Terminal（PowerShell），字号 18–20，窗口约 1600×900；
   先 `chcp 65001` 再 `cls`，中文才不乱码。
3. 提前 `cd` 到仓库根目录，视频里不要出现 `cd`，更不要出现你的 Key。
4. Key 在开录前设好，画面里**不得出现** `$env:DEEPSEEK_API_KEY=...` 这一行；录完立刻吊销。
5. 先删旧产物，让录制时确实是新生成的：

   ```powershell
   Remove-Item out\scan, out\asm -Recurse -Force -ErrorAction SilentlyContinue
   ```

6. 录屏：OBS Studio（免费）或 `Win+G`；1920×1080、30fps、采集屏幕 + 麦克风。
7. 关掉录屏先完整预演一遍，确认每条命令的退出码与本文一致。

### 1. 使用场景（0:00 — 0:40）

画面（二选一）：

- 有工程文件：用嘉立创 EDA 打开板子，停在 DFM 面板，一屏红黄停留 5 秒；
- 只有仓库：`start out\scan\report.html`，停在「违规项」表。

旁白（照着念）：

> 小批量硬件团队里，画板的人和付钱的人常常是同一个人。板子画完，官方 DFM 报出几处违规——
> 它只说哪里不合规，不说该改板还是该加钱。
> 只算客户支出的工具，几乎一定会推你去升工艺档，因为加钱不心疼；但换线、调机的代价落在板厂身上。
> FabLoop 把两本账一起算：客户账，和板厂账。它给的不是「最便宜的档位」，
> 而是总代价最低的组合，并且每个数字都能追溯、整条链路可复现。

### 2. 操作演示（0:40 — 2:40）

#### 2.1 一条命令出全套（0:40 — 1:05）

```powershell
python tools/cli.py scan cases/demo_3ph_motor --out out/scan
```

预期第一行 `有条件可投产　89/100（B）　案例 demo_3ph_motor`，随后 5 个产物路径。

旁白：一条命令，判定、报告、一页纸、摘要一次出全；判定只算一次，JSON 和报告同源，不会两处打架。

#### 2.2 打开一页纸（1:05 — 1:25）

```powershell
start out\scan\onepager.html
```

鼠标指向三个数：结论 `89/100 B`、推荐方案联合 `560 元`、比全改版图省 `506 元`。

旁白：每个金额都带标签——有来源的标「价目」，没来源的标「假设」；没来源的金额不许冒充报价。

#### 2.3 数字不是模型写的（1:25 — 1:50）

```powershell
python tools/cli.py check cases/demo_3ph_motor --gate serious --brief
```

预期 `结论  有条件可投产   89/100 B`，退出码 0，与一页纸完全一致。

旁白：模型只负责把结论组织成人话，数字全部来自确定性管线；模型要是写出工具没算过的数，
整段说明会被丢弃——这条有测试钉住。

#### 2.4 真跑过的记录 + 无 Key 复算（1:50 — 2:15）

```powershell
python -m agent.cli replay out/agent/deepseek-chat.json
```

预期先出现 `[PASS] memo 指纹一致 …；记录 live=True model=deepseek/deepseek-flash`，然后是备忘单。

旁白：这是 12 月 14 日用 DeepSeek 官方 API 真跑的一次，记录已入库；
没有 Key 的机器也能复算——重跑整条管线，指纹一致才算可复现。

#### 2.5 该拒答就拒答（2:15 — 2:40）

```powershell
python tools/cli.py check cases/demo_fab --brief
```

预期退出码 **3**，stderr 写明 `拒绝出结论：官方 DFM 未执行（reason=NOT_PRIVATE）`，且不产出报告。

旁白：标准构建里官方 DFM 引擎不可用，它就拒绝给放行结论，也不产出报告。
把「没测到」说成「没问题」，是这类工具最容易犯的错。

### 3. 完成情况（2:40 — 3:30）

```powershell
python tools/replay.py        # 8/8 个案例与基准一致
python tools/verify_all.py    # 13 项通过
```

再打开 `README.md` 的验收表，念三条限制：不自动重布线；不改官方规则集；
本轮没打板，AC-02 实测与 AC-05 档位映射未做；二维干涉不含三维高度。

结尾定格字幕并口头念出：`#嘉立创EDA AI生态热身赛`

旁白：复现只要两条命令——`tools/replay.py` 和 `agent.cli demo`。

### 4. 后期与上传

- 剪辑：剪映（免费）足够：剪掉等待与敲错，加字幕，开头 3 秒放标题
  「FabLoop：改板还是加钱，算总账」。
- 导出 1080p H.264 MP4；字幕要看得清，别压太狠。
- 标题建议：`FabLoop：让 DFM 报告直接回答「改板还是加钱」｜嘉立创EDA AI生态热身赛`
- **简介必须完整包含**：`#嘉立创EDA AI生态热身赛`（复制粘贴，不要改字符、不要多空格）
- 简介模板（可直接用）：

  ```
  FabLoop —— 采信嘉立创 EDA 官方 DFM 判定，把「改版图」与「升工艺档」放进同一张双账本求总代价最低解，
  并用 Gerber 反算与复现校验证明它没在编。
  仓库：https://github.com/Benben-111X/FabLoop
  复现：python tools/replay.py   /   python -m agent.cli demo
  #嘉立创EDA AI生态热身赛
  ```

### 5. 录完自检（对照官方三项要求）

| 官方要求 | 视频里在哪 | 怎么证明不是摆拍 |
|---|---|---|
| 使用场景 | 0:00 — 0:40 | 出现真实的板 / 真实的 DFM 违规列表 |
| 操作演示 | 0:40 — 2:40 | 每条命令现场敲、现场出结果；含一次拒绝结论 |
| 完成情况 | 2:40 — 3:30 | 跑 `replay.py`、`verify_all.py`，并主动念限制 |
| 统一话题 | 简介 + 结尾字幕 | 逐字对照 `#嘉立创EDA AI生态热身赛` |

### 6. 常见翻车点

- 画面里出现 Key、聊天窗口、别人家的工程 → 重录或打码；
- 命令跑太快，输出一闪而过 → 每条命令敲完停 2 秒；
- 用了提前生成的 `out/scan` → 评审会怀疑是录好的结果，先删再跑；
- 只录成功路径 → 白丢一个加分点，2.5 的 `exit 3` 必须录；
- 简介漏话题或多一个空格 → 提交前逐字比对。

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
