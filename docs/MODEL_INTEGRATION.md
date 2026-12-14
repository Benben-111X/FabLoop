# 模型接入与可复现运行记录

> 赛事原文要求：AI Agent 赛道的作品**须接入大模型**，并提供**可复现的运行记录**，
> **至少验证一家厂商**；每家通过的厂商须注明**模型名称及版本**，并附测试样例、预期结果、运行命令。
> 本文就是这份材料，以及生成它的全部步骤。

---

## 一、模型在 FabLoop 里到底做什么

这一点必须先说清，否则「接入大模型」会变成一句贴标签的话。

```
用户一句中文需求
   │
   ├─ 模型（唯一职责 A）：把它翻成对工具的结构化调用
   │     {"tool":"list_cases"} → {"tool":"analyze","args":{"case":…,"gate":…,"lam":…}}
   │
   ├─ 确定性工具（model/ 与 tools/）：跑管线、算账、判定
   │     DFM 判定、评分、双账本、档位枚举、门槛 —— 一行都不经过模型
   │
   └─ 模型（唯一职责 B）：把工具结果讲成不超过 3 句人话
        写出的数字必须能在工具输出里找到，否则整段丢弃（见 §四）
```

**模型不参与的事**：判定合格与否、计算金额、计算分数、决定门槛是否通过。
这不是能力限制，而是设计立场——同一个数字经过模型转述就可能变形，
而 FabLoop 的全部价值恰恰在「数字站得住」。

实现位置：

| 文件 | 职责 |
|---|---|
| `agent/provider.py` | OpenAI 兼容端点 / 录制回放；`temperature=0` |
| `agent/intent.py` | 解析与校验模型输出的 JSON，拒绝不存在的案例、越界的 λ |
| `agent/runtime.py` | 工具循环、数字审计、运行记录 |
| `agent/memo.py` | 确定性备忘单（模板渲染，不写死任何金额） |
| `agent/cli.py` | `run` / `replay` / `probe` / `demo` |

---

## 二、复现一家厂商（以 DeepSeek 为例）

### 1. 装依赖（与主项目共用，不需要额外 SDK）

```bash
python -m pip install -r requirements.txt
```

### 2. 配 Key（只读环境变量，不落盘、不进仓库）

```powershell
# PowerShell
$env:DEEPSEEK_API_KEY = "sk-..."
```

```bash
# bash / zsh
export DEEPSEEK_API_KEY="sk-..."
```

变量优先级：`FABILOOP_API_KEY` > `DEEPSEEK_API_KEY` > `OPENAI_API_KEY`。

### 3. 探活（一条最小请求，不消耗实质额度）

```bash
python -m agent.cli probe --model deepseek-chat --base-url https://api.deepseek.com/v1
```

预期：输出一段 JSON，`ok=true`，且 `modelReturned` 是服务端**真实返回**的模型名。

### 4. 跑一次并留记录

```bash
python -m agent.cli run "这块板能不能直接下单？如果不行，改板还是升档更划算？" \
  --model deepseek-chat \
  --record out/agent/deepseek-chat.json \
  --note "DeepSeek 官方 API，2027-01-xx"
```

> **记录必须入库。** `out/*` 默认被忽略，但 `.gitignore` 已单独放行 `out/agent/`
> （`python tools/check_docs.py` 会检查这条规则还在）——因为「可复现运行记录」
> 如果只留在录制者的硬盘上，评审就没有任何东西可复算。跑完直接
> `git add out/agent/deepseek-chat.json`，不要用 `git add -f`。

预期（与 `cases/demo_3ph_motor` 当前数据一致时）：

```
## 结论
有条件可投产 · 89/100 B
已解决 2 · 必须改 0 · 建议改 2 · 可不改 1
```

### 5. 让别人无 Key 复算

```bash
python -m agent.cli replay out/agent/deepseek-chat.json
```

预期最后一行：`[PASS] memo 指纹一致 …`

复算会重跑整条确定性管线，并把新备忘单的 sha256 与记录里的比对。
**任何一处数据或代码变了都会不一致**——这正是「可复现」的含义。

---

## 三、运行记录里有什么

`fabiloop.agentrun/1`：

| 字段 | 含义 | 为什么必须有 |
|---|---|---|
| `live` | 这次是否真的调用了厂商 | 离线夹具与实测记录必须能被区分 |
| `provider.vendor` | 厂商标识 | 兼容性加分按厂商计 |
| `provider.modelRequested` | 我们请求的模型名 | 复现用 |
| `provider.modelReturned` | **服务端返回的模型名/版本** | 只写请求名等于自证 |
| `request` | 用户的原始中文需求 | 测试样例 |
| `transcript` | 每一步模型的原始输出 | 无 Key 回放的全部依据 |
| `steps` | 实际调了哪些工具、参数是什么 | 证明它真的在调工具，不是背答案 |
| `result` | 案例、结论、分数、退出码 | 预期结果 |
| `memoSha256` | 备忘单指纹 | 复算一致性的判据 |
| `notes` | 人工备注 | 标注厂商与日期 |

> 仓库里自带的 `agent/recordings/demo_3ph_motor.json` 是 **`live=false` 的离线夹具**，
> 用途只有两个：CI 跑通链路、评审在没有 Key 的机器上复算。
> **它不是厂商实测记录，不能当作模型接入证明。** 真正的证明必须用 §2.4 的 `--record` 现跑一份。

---

## 四、模型想编数时会发生什么

模型很擅长写「这样能省 37%」，而 37% 根本没被算过。处理方式：

1. `runtime` 从工具返回的 JSON 里抽出全部数字，构成白名单；
2. 检查模型说明里的每个数字是否在白名单里（整数/小数等价视为有据）；
3. 有越界数字 → **整段说明丢弃**，备忘单改印
   「模型这次写出的说明里含有工具输出之外的数字，整段丢弃，以避免编数」。

这条有测试钉住：`tests/test_agent.py::test_run_agent_rejects_fabricated_number_in_say`。
可以自己复现：

```bash
python -m pytest tests/test_agent.py -q -k fabricated
```

---

## 五、多厂商兼容性（赛事加分项）

规则：同一作品版本 + 同一组测试样例验证不同厂商；只统计实测通过的厂商；
同一家只计一次；须注明模型名称与版本。

**做法**：换 `--model` / `--base-url` / Key 环境变量，跑同一句需求，各留一份记录。

已在代码里认得的 OpenAI 兼容端点（`agent/provider.py::_guess_vendor` 会自动填 `vendor`，
所以 `--vendor` 可以省；非 DeepSeek 的 Key 放 `FABILOOP_API_KEY` 即可）：

| 厂商 | base_url | 模型名举例 | Key 环境变量 | 地址来源 |
|---|---|---|---|---|
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | `DEEPSEEK_API_KEY` | 官方 API 文档 |
| 阿里云百炼（千问） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | `FABILOOP_API_KEY` | 百炼「OpenAI 兼容」文档，访问 2026-12-13 |
| 智谱（GLM） | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-plus` | `FABILOOP_API_KEY` | 智谱「OpenAI API 兼容」文档，访问 2026-12-13 |

> 这张表只说明**地址怎么填**，不代表已经跑通。厂商会改端点与模型名，跑之前先 `probe`；
> 表格里最终那一行必须由 `row` 从真实记录生成。

```bash
python -m agent.cli probe --model qwen-plus \
  --base-url https://dashscope.aliyuncs.com/compatible-mode/v1   # 先确认通不通
python -m agent.cli run "这块板能不能直接下单？…" --model qwen-plus \
  --base-url https://dashscope.aliyuncs.com/compatible-mode/v1 \
  --record out/agent/qwen-plus.json --note "阿里云百炼，2027-01-xx"
```

```bash
python -m agent.cli run "这块板能不能直接下单？…" --vendor deepseek \
  --model deepseek-chat --base-url https://api.deepseek.com/v1 \
  --record out/agent/deepseek-chat.json
```

跑完**不要手抄表格**——把记录交给 `row`，它从记录里读 `modelReturned`（服务端真实返回的
模型名/版本）、`baseUrl`、`recordedAt`，拼出一行 Markdown：

```bash
python -m agent.cli row out/agent/deepseek-chat.json
# | deepseek | deepseek-flash | `https://api.deepseek.com/v1` | `out/agent/deepseek-chat.json` | 有条件可投产 · 89/100 B | 2026-12-14 |
```

手抄有两个典型事故：把 **请求名** 抄成模型名（等于自证），以及漏掉日期（无法回溯）。
`row` 对 `live=false` 的记录返回**退出码 1** 并在 stderr 告警：那行可以贴，但不能计入厂商数。
先在仓库自带的夹具上试一次，能看到这条告警：

```bash
python -m agent.cli row agent/recordings/demo_3ph_motor.json   # 预期：退出码 1 + [!] 告警
```

| 厂商 | 模型（服务端返回） | base_url | 记录文件 | 结论 | 日期 |
|---|---|---|---|---|---|
| deepseek | deepseek-flash | `https://api.deepseek.com/v1` | `out/agent/deepseek-chat.json` | 有条件可投产 · 89/100 B | 2026-12-14 |
| 待填 | | | | | |

> 第一行由 `python -m agent.cli row out/agent/deepseek-chat.json` 生成，未手改。
> 请求名是 `deepseek-chat`，服务端返回 `deepseek-flash`（官方把该别名路由到了新模型）——
> 表里写返回名，因为「我们请求了什么」不能当证据。

> 这张表必须由**实际运行**填满，不许先写后跑。空着比编一行体面。

---

## 六、常见失败

| 现象 | 原因 | 处理 |
|---|---|---|
| `没有找到模型 API Key` | 环境变量没设 | 按 §2.2 设置；或改用 `python -m agent.cli demo` |
| `模型端点拒绝鉴权（HTTP 401/403）` | Key 错、过期、与 base_url 不匹配 | 换 Key；确认 base_url 与 Key 同属一家 |
| `端点不存在（HTTP 404）` | base_url 少写 `/v1` 或多写路径 | 一般写到 `/v1` 这一级 |
| `连不上模型端点` | 代理 / 证书吊销检查被拦 | 配 `HTTPS_PROXY`；公司网络下让 IT 放行 |
| `模型连续给出不合法的输出` | 小模型不遵守 JSON 协议 | 换更强的模型；或在系统提示里加一句「只输出 JSON」 |
| `录制内容已用完` | 代码路径改了，步数变多 | 重新录制 |
| memo 指纹不一致 | 案例数据/代码在录制后变过 | 重新录制；这也是它该有的反应 |

---

## 七、边界

- 模型调用**不参与 CI 门禁**：CI 只跑离线回放，避免把构建绑在某个厂商的可用性上。
- 端点只支持 OpenAI 兼容协议（`POST {base}/chat/completions`）；不兼容的厂商需要加适配层。
- 备忘单不含时间戳，否则指纹比对永远不可能一致；时间信息在运行记录的 `recordedAt` 里。
- 本层的所有金额仍受 `model/factory_ledger.py` 的 `ESTIMATE_NOTICE` 约束：
  量级估算，只用于方案排序，不用于报价。
