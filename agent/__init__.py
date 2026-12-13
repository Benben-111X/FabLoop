"""Agent 层包 / FabLoop agent package.

对外只有三样东西值得记：

- :func:`agent.runtime.run_agent`：一次真实（或回放）的 Agent 运行
- :func:`agent.runtime.replay_record`：用运行记录离线复算
- :data:`agent.provider.OpenAICompatibleProvider`：任何 OpenAI 兼容端点

版本号与 CLI 保持一致，跑 ``python -m agent.cli --version`` 可查。
"""

AGENT_VERSION = "1.0.0"

__all__ = ["AGENT_VERSION"]
