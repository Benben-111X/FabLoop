"""Agent 层的测试 / Tests for the agent layer.

三条原则，对应 Agent 层最容易骗人的三个地方：

1. **不联网**：默认全部离线。真实端点只用 ``127.0.0.1`` 上临时起的假服务验证协议，
   这样 CI 不依赖任何厂商、也不需要 Key。
2. **不许编数**：模型写出的数字必须能在工具输出里找到，否则说明整段丢弃。
3. **必须可复现**：录制的 transcript 回放一次，备忘单指纹要逐字节一致。
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import intent as it  # noqa: E402
from agent import memo as memo_mod  # noqa: E402
from agent import provider as prov  # noqa: E402
from agent import runtime  # noqa: E402

RECORD = ROOT / "agent" / "recordings" / "demo_3ph_motor.json"
CASES = ROOT / "cases"


# --------------------------------------------------------------------------
# 解析与校验
# --------------------------------------------------------------------------

def test_tool_call_with_code_fence_is_accepted():
    raw = '```json\n{"tool":"analyze","args":{"case":"demo_3ph_motor"}}\n```'
    step = it.parse_tool_or_final(raw)
    assert isinstance(step, it.ToolCall)
    assert step.tool == "analyze"
    assert step.args["case"] == "demo_3ph_motor"


def test_final_with_surrounding_text_is_accepted():
    raw = '好的，结论如下：{"say":"这块板可以下单。"} 以上。'
    step = it.parse_tool_or_final(raw)
    assert isinstance(step, it.Final)
    assert step.say == "这块板可以下单。"


def test_unknown_tool_is_rejected():
    with pytest.raises(it.IntentError) as e:
        it.parse_tool_or_final('{"tool":"rm_rf","args":{}}')
    assert "analyze" in str(e.value)


def test_intent_requires_existing_case():
    with pytest.raises(it.IntentError) as e:
        it.parse_intent({"case": "no_such_case"}, ["demo_3ph_motor"])
    assert "demo_3ph_motor" in str(e.value)


def test_intent_rejects_out_of_range_lambda_and_gate():
    with pytest.raises(it.IntentError):
        it.parse_intent({"case": "demo_3ph_motor", "lam": 999}, ["demo_3ph_motor"])
    with pytest.raises(it.IntentError):
        it.parse_intent({"case": "demo_3ph_motor", "gate": "strict"}, ["demo_3ph_motor"])


def test_intent_defaults_are_conservative():
    got = it.parse_intent({"case": "demo_3ph_motor"}, ["demo_3ph_motor"])
    assert got.gate == "serious"
    assert got.lam == 1.0
    assert got.quantity is None


# --------------------------------------------------------------------------
# 数字审计
# --------------------------------------------------------------------------

def test_number_audit_passes_grounded_numbers():
    ok, bad = it.audit_numbers("有 2 处建议改，联合代价 560 元。",
                               grounded_text=['{"counts":{"should_fix":2},"jointCny":560}'])
    assert ok and bad == []


def test_number_audit_rejects_invented_numbers():
    ok, bad = it.audit_numbers("这样能省 37%，只要 12 分钟。",
                               grounded_text=['{"jointCny":560}'])
    assert not ok
    assert "37" in bad and "12" in bad


def test_number_audit_tolerates_int_float_equivalence():
    ok, _ = it.audit_numbers("联合代价 560.0 元", grounded_text=['{"jointCny":560}'])
    assert ok


# --------------------------------------------------------------------------
# Provider：不联网的协议测试
# --------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    status = 200
    payload: dict = {}
    seen: dict = {}
    responses: list = []

    def do_POST(self):  # noqa: N802 - http.server 的约定
        length = int(self.headers.get("Content-Length") or 0)
        _Handler.seen["body"] = json.loads(self.rfile.read(length) or b"{}")
        _Handler.seen["auth"] = self.headers.get("Authorization")
        if _Handler.responses:
            status, payload = _Handler.responses.pop(0)
        else:
            status, payload = _Handler.status, _Handler.payload
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 静音
        pass


@pytest.fixture()
def fake_endpoint():
    _Handler.responses = []
    _Handler.seen = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()


def _completion(content: str, model: str = "fake-model-v1") -> dict:
    return {"model": model, "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2}}


def test_provider_posts_chat_completion_and_reads_returned_model(fake_endpoint):
    _Handler.status = 200
    _Handler.payload = _completion('{"ok":true}')
    p = prov.OpenAICompatibleProvider(model="fake-model", base_url=fake_endpoint,
                                      api_key="sk-test", vendor="local")
    comp = p.complete([{"role": "user", "content": "hi"}])
    assert comp.content == '{"ok":true}'
    assert comp.model_returned == "fake-model-v1"
    assert p.model.vendor == "local"
    assert _Handler.seen["body"]["temperature"] == 0.0
    assert _Handler.seen["auth"] == "Bearer sk-test"


def test_provider_401_is_actionable(fake_endpoint):
    _Handler.status = 401
    _Handler.payload = {"error": {"message": "invalid api key"}}
    p = prov.OpenAICompatibleProvider(model="m", base_url=fake_endpoint,
                                      api_key="sk-bad", vendor="local")
    with pytest.raises(prov.ProviderError) as e:
        p.complete([{"role": "user", "content": "hi"}])
    assert "鉴权" in str(e.value)


def test_provider_without_key_fails_loudly(monkeypatch):
    for name in prov.API_KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(prov.ProviderError) as e:
        prov.OpenAICompatibleProvider(model="m")
    msg = str(e.value)
    assert "DEEPSEEK_API_KEY" in msg and "agent.cli demo" in msg


@pytest.mark.parametrize(("base_url", "vendor"), [
    ("https://api.deepseek.com/v1", "deepseek"),
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen"),
    ("https://open.bigmodel.cn/api/paas/v4", "zhipu"),
    ("https://api.moonshot.cn/v1", "moonshot"),
    ("http://127.0.0.1:8000/v1", "local"),
    ("https://some-proxy.example.com/v1", "openai-compatible"),
])
def test_vendor_is_guessed_from_base_url(base_url, vendor):
    """MODEL_INTEGRATION §五 承诺「换个 base_url 就认得出厂商、不用手填 --vendor」。

    这条把承诺钉在代码上：多厂商表格里的 vendor 列由它自动填，
    写错就等于把 A 家的记录算到 B 家头上。
    """
    assert prov._guess_vendor(base_url) == vendor


def test_provider_retries_without_response_format(fake_endpoint):
    """有些兼容端点不认 response_format：降级重试，而不是直接失败。"""
    _Handler.responses = [
        (400, {"error": {"message": "Invalid parameter: response_format"}}),
        (200, _completion('{"ok":true}')),
    ]
    p = prov.OpenAICompatibleProvider(model="m", base_url=fake_endpoint, api_key="sk", vendor="local")
    assert p.complete([{"role": "user", "content": "hi"}]).content == '{"ok":true}'
    assert "response_format" not in _Handler.seen["body"]


def test_provider_404_points_at_base_url(fake_endpoint):
    _Handler.responses = [(404, {"error": "not found"})]
    p = prov.OpenAICompatibleProvider(model="m", base_url=fake_endpoint, api_key="sk", vendor="local")
    with pytest.raises(prov.ProviderError) as e:
        p.complete([{"role": "user", "content": "hi"}])
    assert "base_url" in str(e.value)


def test_provider_empty_content_is_rejected(fake_endpoint):
    _Handler.responses = [(200, {"choices": [{"message": {"content": "   "}}]})]
    p = prov.OpenAICompatibleProvider(model="m", base_url=fake_endpoint, api_key="sk", vendor="local")
    with pytest.raises(prov.ProviderError):
        p.complete([{"role": "user", "content": "hi"}])


def test_provider_accepts_segmented_content(fake_endpoint):
    _Handler.responses = [(200, {"model": "seg-v1", "choices": [{"message": {
        "content": [{"text": "a"}, {"text": "b"}]}}]})]
    p = prov.OpenAICompatibleProvider(model="m", base_url=fake_endpoint, api_key="sk", vendor="local")
    comp = p.complete([{"role": "user", "content": "hi"}])
    assert comp.content == "ab" and comp.model_returned == "seg-v1"


def test_provider_probe_reports_returned_model(fake_endpoint):
    _Handler.responses = [(200, _completion('{"ok":true}', model="probe-v9"))]
    p = prov.OpenAICompatibleProvider(model="m", base_url=fake_endpoint, api_key="sk", vendor="local")
    info = p.probe()
    assert info["ok"] is True and info["modelReturned"] == "probe-v9"


def test_recorded_provider_exhaustion_is_explicit():
    r = prov.RecordedProvider(["only-one"], model=prov.ModelRef(vendor="x", requested="x"))
    r.complete([{"role": "user", "content": "a"}])
    with pytest.raises(prov.ProviderError) as e:
        r.complete([{"role": "user", "content": "b"}])
    assert "重新录制" in str(e.value)


# --------------------------------------------------------------------------
# 运行时：录制回放与数字审计串起来
# --------------------------------------------------------------------------

def _scripted(turns: list[str]) -> prov.RecordedProvider:
    return prov.RecordedProvider(
        turns, model=prov.ModelRef(vendor="test", requested="test", returned="test"))


def _analyze_turn(case: str = "demo_3ph_motor") -> str:
    return json.dumps({"tool": "analyze", "args": {"case": case, "gate": "serious"}},
                      ensure_ascii=False)


def test_run_agent_with_recorded_turns_returns_memo_and_exit_code():
    run = runtime.run_agent(
        "看看 demo_3ph_motor",
        _scripted(['{"tool":"list_cases","args":{}}', _analyze_turn(),
                   '{"say":"没有必须改的严重项。"}']))
    assert run.analysis.case == "demo_3ph_motor"
    assert run.exit_code == 0
    assert "## 结论" in run.memo
    assert run.model.label.startswith("test/")


def test_run_agent_rejects_fabricated_number_in_say():
    run = runtime.run_agent(
        "看看 demo_3ph_motor",
        _scripted(['{"tool":"list_cases","args":{}}', _analyze_turn(),
                   '{"say":"这样能省 37%，非常划算。"}']))
    assert run.say_status == "rejected"
    assert "37" in run.offending_numbers
    assert "37%" not in run.memo
    assert "已丢弃" in run.memo


def test_run_agent_requires_analyze_before_final():
    with pytest.raises(runtime.AgentRunError) as e:
        runtime.run_agent("看看", _scripted(['{"say":"没问题。"}']))
    assert "analyze" in str(e.value)


def test_record_round_trip_replays_identically():
    record = runtime.load_record(RECORD)
    run, same = runtime.replay_record(record)
    assert same, "离线记录回放后的 memo 指纹应与记录一致"
    assert run.memo_sha256 == record["memoSha256"]
    assert record["schema"] == runtime.RUN_SCHEMA


def test_replay_detects_drift():
    record = runtime.load_record(RECORD)
    tampered = dict(record, memoSha256="0" * 64)
    _, same = runtime.replay_record(tampered)
    assert not same


def test_memo_money_lines_carry_source_labels():
    record = runtime.load_record(RECORD)
    run, _ = runtime.replay_record(record)
    money_lines = [ln for ln in run.memo.splitlines() if "元" in ln]
    assert money_lines
    for line in money_lines:
        assert memo_mod.LABEL_ASSUME in line or memo_mod.LABEL_PRICE in line


def test_memo_has_no_timestamp():
    """备忘单进 sha256 比对，任何时间戳都会让回放永远不一致。"""
    record = runtime.load_record(RECORD)
    run, _ = runtime.replay_record(record)
    assert "T0" not in run.memo.replace("T1_", "")
    assert "202" not in run.memo


def test_list_cases_marks_unavailable_dfm():
    cases = {c["name"]: c for c in runtime.list_cases(CASES)}
    assert "demo_3ph_motor" in cases
    assert cases["demo_3ph_motor"]["officialDfmAvailable"] is True
    assert cases["demo_fab"]["officialDfmAvailable"] is False


# --------------------------------------------------------------------------
# CLI：四个子命令都要能在无网络、无 Key 的环境里给出确定的退出码
# --------------------------------------------------------------------------

def test_cli_demo_runs_offline(capsys):
    from agent import cli

    assert cli.main(["demo"]) == 0
    assert "决策备忘单" in capsys.readouterr().out


def test_cli_replay_missing_record_is_usage_error(tmp_path):
    from agent import cli

    assert cli.main(["replay", str(tmp_path / "nope.json")]) == 2


def test_cli_run_without_key_is_usage_error(monkeypatch):
    from agent import cli

    for name in prov.API_KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    assert cli.main(["run", "看看这块板"]) == 2


def test_cli_run_writes_replayable_record(tmp_path, monkeypatch, capsys):
    from agent import cli

    turns = ['{"tool":"list_cases","args":{}}', _analyze_turn(),
             '{"say":"没有必须改的严重项。"}']
    monkeypatch.setattr(cli, "_provider", lambda ns: _scripted(turns))
    rec_path = tmp_path / "run.json"

    assert cli.main(["run", "看看 demo_3ph_motor", "--record", str(rec_path)]) == 0
    capsys.readouterr()
    record = runtime.load_record(rec_path)
    assert record["schema"] == runtime.RUN_SCHEMA
    assert record["live"] is False, "RecordedProvider 生成的记录不能自称 live"
    assert record["provider"]["vendor"] == "test"
    assert record["memoSha256"]

    # 记录必须能被自己复算
    assert cli.main(["replay", str(rec_path)]) == 0


def test_cli_run_json_output_is_parseable(monkeypatch, capsys):
    from agent import cli

    turns = ['{"tool":"list_cases","args":{}}', _analyze_turn(),
             '{"say":"可以下单。"}']
    monkeypatch.setattr(cli, "_provider", lambda ns: _scripted(turns))
    assert cli.main(["run", "看看 demo_3ph_motor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["record"]["result"]["case"] == "demo_3ph_motor"
    assert "## 结论" in payload["memo"]


def test_cli_probe_without_key_is_usage_error(monkeypatch):
    from agent import cli

    for name in prov.API_KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    assert cli.main(["probe"]) == 2


def test_cli_row_refuses_offline_fixture(capsys):
    """离线夹具能出台格行，但必须告警且不给 0 —— 否则「验证了几家厂商」会注水。"""
    from agent import cli

    assert cli.main(["row", str(RECORD)]) == 1
    out = capsys.readouterr()
    assert out.out.startswith("| ")
    assert out.out.count("|") >= 7, "表格行要有 6 列"
    assert "live=false" in out.err


def test_cli_row_of_live_record_is_pasteable(tmp_path, capsys):
    from agent import cli

    record = runtime.load_record(RECORD)
    record["live"] = True
    record["provider"] = dict(record["provider"], vendor="deepseek",
                              modelRequested="deepseek-chat",
                              modelReturned="deepseek-chat-2026-12",
                              baseUrl="https://api.deepseek.com/v1")
    record["recordedAt"] = "2026-12-20T10:00:00+08:00"
    path = tmp_path / "deepseek.json"
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    assert cli.main(["row", str(path)]) == 0
    row = capsys.readouterr().out.strip()
    assert row.startswith("| deepseek | deepseek-chat-2026-12 |")
    assert "`https://api.deepseek.com/v1`" in row
    assert "2026-12-20" in row
    assert row.endswith("|"), "行尾的竖线不能漏，否则表格不闭合"


# --------------------------------------------------------------------------
# 运行时错误分支：模型乱来时必须报错，而不是给出一个半成品
# --------------------------------------------------------------------------

def test_duplicate_analyze_is_refused():
    turns = ['{"tool":"list_cases","args":{}}', _analyze_turn(), _analyze_turn(),
             '{"say":"没有必须改的严重项。"}']
    run = runtime.run_agent("看看 demo_3ph_motor", _scripted(turns))
    assert [s["tool"] for s in run.steps] == ["list_cases", "analyze"]


def test_malformed_step_is_corrected_once():
    turns = ['{"tool":"list_cases"}',
             '{"nonsense":1}',
             '{"tool":"analyze","args":{"case":"demo_3ph_motor"}}',
             '{"say":"没有必须改的严重项。"}']
    run = runtime.run_agent("看看 demo_3ph_motor", _scripted(turns))
    assert run.analysis.case == "demo_3ph_motor"


def test_empty_request_is_rejected():
    with pytest.raises(runtime.AgentRunError):
        runtime.run_agent("   ", _scripted(['{"say":"x"}']))


def test_record_schema_mismatch_is_rejected():
    with pytest.raises(runtime.AgentRunError):
        runtime.replay_record({"schema": "other/1", "transcript": ["{}"]})

