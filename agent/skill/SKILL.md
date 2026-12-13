---
name: fabiloop-dfm
description: 用 FabLoop 对一个嘉立创 EDA 工程做 DFM 体检，并把每条违规同时按「改版图」与「升工艺档」两条出路算成本，给出总代价最低的组合。当用户问某块板能不能投产、要改几处、改板还是加钱、或要把体检结果接进 CI 时使用。
---

# FabLoop · DFM 决策 Skill

## 这个 Skill 解决什么

嘉立创 EDA 内置的 `PCB_Dfm.checkDfm()` 会告诉你**哪里不合规**，但不会告诉你
**该改板还是该加钱**。FabLoop 补的就是这一步：

- 检测结论 **100% 采信官方**，不新增、不删除任何违规项
- 每条违规同时评估「改版图（花工时）」与「升工艺档（加钱）」
- 枚举档位、联合求解，给出 `λ·客户支出 + 板厂成本` 最低的组合
- 金额、分数、条数全部由确定性代码算出；模型只负责理解需求与组织说明

## 什么时候用

| 用户说的话 | 该做什么 |
|---|---|
| 「这块板能不能投产 / 有什么问题」 | `python tools/cli.py check <case> --gate serious --brief` |
| 「改板还是加钱划算 / 要花多少钱」 | `python -m agent.cli run "<原话>"`（需要模型 Key） |
| 「接进 CI / 只拦新增问题」 | `python tools/cli.py check <case> --baseline .fabiloop/base.json --fail-on-new` |
| 「某条违规我们决定接受」 | `python tools/cli.py waiver add <case> --id V3 --reason ... --signer ...` |
| 「这条豁免还有效吗」 | `python tools/cli.py waiver list <case>` |

## 前置

```bash
python -m pip install -r requirements.txt
python tools/check_env.py          # 离线路径不需要嘉立创 EDA 客户端
```

模型路径额外需要一个 OpenAI 兼容端点：

```bash
# PowerShell
$env:DEEPSEEK_API_KEY = "sk-..."
# bash / zsh
export DEEPSEEK_API_KEY="sk-..."
```

## 三条可复制的调用

```bash
# 1) 纯离线：直接看结论（CI、评审、没有 Key 的机器都行）
python tools/cli.py check cases/demo_3ph_motor --gate serious --brief

# 2) Agent 路径：中文需求 → 调工具 → 确定性备忘单
python -m agent.cli run "这块板能不能直接下单？如果不行，改板还是升档更划算？"

# 3) 留证据：把这次运行写成可回放的记录
python -m agent.cli run "同上" --record out/agent/deepseek-run.json
python -m agent.cli replay out/agent/deepseek-run.json     # 别人无 Key 也能复算
```

## 输出契约

- 退出码：`0` 通过 / `1` 门槛未过 / `2` 用法或输入错误 / `3` 官方 DFM 不可用（拒绝放行）
- `3` 不是失败，是**明确拒绝给结论**：没有官方判定就不许放行，也不许把「没测到」写成「没问题」
- 每个金额都带 `[价目]` 或 `[假设]` 标签；没有来源标签的金额不允许出现
- Agent 备忘单由模板渲染，模型写的说明若含工具输出之外的数字，整段丢弃

## 不要做的事

- 不要绕开 `tools/cli.py` 自己算结论或改 JSON 里的判定字段
- 不要在官方 DFM 不可用时「估算一个放行」
- 不要用模型生成的比例/金额，除非它出现在工具输出里
- 不要自动重布线、不要改官方规则集、不要代替人工决定豁免

## 失败时怎么报

1. 先看退出码：`2` 是用法/输入，`3` 是环境没有官方判定能力，`1` 是门槛没过
2. `3` 的处理是换环境（私有化构建）或接受「不给结论」，**不是**改数据
3. 模型相关失败（401/404/超时）先跑 `python -m agent.cli probe` 定位，再改 Key/base_url
