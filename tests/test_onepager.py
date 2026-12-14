"""
一页结论单的测试重点：**它不许自己算。**

历史故障：onepager 曾自行拼一遍 load → enumerate → classify，不认豁免。
结果是「一页单说可以下单、CLI 说必须改」。这类矛盾出现在答辩现场，
再好的模型也没人信。

所以这里断言的不是「HTML 生成了」，而是：
  1. 一页单的 state/score/计数 == CLI JSON 的 state/score/计数（同一份数据，两条出口）
  2. 豁免真正生效时，一页单必须显示签署人和放行状态，而不是「必须改」
  3. 失效豁免必须在一页单上看得见（最危险的失败模式是「以为签了、其实没生效」）
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools" / "cli.py"
ONEPAGER = ROOT / "tools" / "onepager.py"
DEMO = ROOT / "cases" / "demo_3ph_motor"

sys.path.insert(0, str(ROOT))

from model import pipeline as pl  # noqa: E402

COUNT_KEYS = ("must_fix", "should_fix", "can_ignore", "resolved", "waived")


def cli_verdict(case: str, *extra: str) -> dict:
    out = subprocess.run([sys.executable, str(CLI), "check", case, "--format", "json", *extra],
                         capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert out.returncode in (0, 1), out.stderr
    return json.loads(out.stdout)["verdict"]


def onepager_html(case: str, *extra: str, out: Path | None = None) -> tuple[str, str]:
    """跑一页单并取回 HTML。out 显式指定，避免不同 case 抢同一个输出目录。"""
    target = out or (ROOT / "out" / Path(case).name)
    cmd = [sys.executable, str(ONEPAGER), "--case", case, "--out", str(target), *extra]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert r.returncode == 0, r.stderr
    return r.stdout, (target / "onepager.html").read_text(encoding="utf-8")


@pytest.fixture
def case(tmp_path: Path) -> Path:
    """复制一份 demo 案例，并写入一条**测试自备**的豁免。

    不在仓库的 waiver.json 上做测试：那份文件是给 CLI/评审用的数据，
    不该同时承担 fixture 职责 —— 否则「删掉多余豁免」会连带弄红 4 项测试。
    """
    dst = tmp_path / "demo_3ph_motor"
    shutil.copytree(DEMO, dst)
    (dst / "waiver.json").write_text(json.dumps({
        "schema": "fabiloop.waiver/1",
        "waivers": [{
            "fingerprint": "7e2c882d74ac2ba2",
            "reason": "测试夹具：已知桥宽接受，用于验证豁免渲染与失效路径",
            "signer": "王瑾瑞",
            "date": "2026-12-12",
            "expires": "2027-03-31",
            "rule": "SolderMaskBridgeWidth",
            "severity_hint": "serious",
            "note": "fixture",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    return dst


# --------------------------------------------------------------------------
# 不变量：一页单与 CLI 同源

@pytest.mark.parametrize("extra", [
    [],                       # 默认 λ=1
    ["--lam", "0"],           # 只看板厂成本 -> 标准档 -> 只能靠豁免放行
    ["--lam", "100"],         # 强烈偏向客户 -> 直接升最高档
    ["--no-waiver"],          # 不采信豁免
    ["--no-waiver", "--lam", "0"],
])
def test_onepager_matches_cli(extra: list[str]) -> None:
    """同一条命令的两种出口，结论必须逐字一致。"""
    cv = cli_verdict("demo_3ph_motor", *extra)
    stdout, html = onepager_html("demo_3ph_motor", *extra)

    assert cv["state"] in stdout
    assert f"{cv['score']}/100" in stdout
    assert f"等级 {cv['grade']}" in html

    for k in COUNT_KEYS:
        # 计数在页面上按「必须改 N」形式出现
        assert f'{cv["counts"][k]}' in html
    # 五个计数格都出现在 HTML 里，且数值来自同一次分析
    a = pl.analyze(DEMO, lam=float(extra[extra.index("--lam") + 1]) if "--lam" in extra else 1.0,
                   use_waivers="--no-waiver" not in extra)
    for k in COUNT_KEYS:
        assert a.verdict.count(k) == cv["counts"][k], f"{k} 计数不一致"


def test_html_has_no_none_leak() -> None:
    """渲染层最容易犯的错是把 None 直接打进页面。"""
    _stdout, html = onepager_html("demo_3ph_motor")
    assert ">None<" not in html
    assert '"None"' not in html
    assert "¥None" not in html


def test_every_money_amount_carries_source_label() -> None:
    """
    一页纸会被单独转发给采购，它是金额标签的最后一道关。

    历史缺口：标签只落在 CLI/JSON 和备忘单里，一页纸的金额光秃秃，
    于是「README 说每个金额都有来源」在评审手上变成一句空话。
    非零金额后面必须紧跟 ``[价目]``/``[假设]``，零元不在此列。
    """
    _stdout, html = onepager_html("demo_3ph_motor")
    # 结尾的 (?![\d,]) 是防回溯：没有它，"¥194<span..." 会退回匹配 "¥19" 而误报。
    pattern = re.compile(r'¥([\d,]+)(?![\d,])(?!<span class="lb">\[(?:价目|假设)\])')
    bare = [m.group(0) for m in pattern.finditer(html)
            if int(m.group(1).replace(",", "")) > 0]
    assert not bare, f"这些金额没有来源标签：{bare}"


def test_labels_share_one_definition() -> None:
    """四个出口的标签必须来自同一处定义。

    原来每个模块各写一遍常量，靠「两处相等」兜着 —— 只能证明被发现的两处一致。
    现在断言 ``is``：它们是同一个对象，不是四个恰好写得一样。
    """
    from agent import memo as memo_mod  # noqa: PLC0415
    from model import labels as lb  # noqa: PLC0415
    from tools import emit as em  # noqa: PLC0415
    from tools import onepager as op  # noqa: PLC0415
    from tools import report as rp  # noqa: PLC0415

    for mod in (em, op, rp, memo_mod):
        assert mod.LABEL_ASSUME is lb.LABEL_ASSUME, f"{mod.__name__} 的 [假设] 不是同一处定义"
    for mod in (em, op, memo_mod):
        assert mod.LABEL_PRICE is lb.LABEL_PRICE, f"{mod.__name__} 的 [价目] 不是同一处定义"


def test_tier_label_defaults_to_assumption() -> None:
    """没补来源的档位必须落回 [假设]；只有显式声明 [价目] 才升级。"""
    from model import labels as lb  # noqa: PLC0415

    class T:
        source_label = ""

    class P:
        source_label = lb.LABEL_PRICE

    assert lb.tier_label(T()) == lb.LABEL_ASSUME
    assert lb.tier_label(P()) == lb.LABEL_PRICE
    assert lb.tier_label(object()) == lb.LABEL_ASSUME


# --------------------------------------------------------------------------
# 豁免：签了字就要在页面上看得见

def test_waived_state_renders_signer(case: Path) -> None:
    """
    λ=0 时推荐标准档，严重的阻焊桥宽只能靠豁免放行 ——
    这时一页单必须是「已签署豁免放行」，不能是「必须改」。
    """
    cv = cli_verdict(str(case), "--lam", "0")
    assert cv["stateKey"] == "waived", f"前置条件不成立：{cv['state']}"
    assert cv["counts"]["waived"] == 1

    stdout, html = onepager_html(str(case), "--lam", "0", out=case / "out")
    assert "已签署豁免放行" in html
    assert "王瑾瑞" in html                      # 签署人必须点名
    assert "2027-03-31" in html                  # 到期日必须显示
    assert "不是修好了" in html                   # 措辞不能被柔化成「已解决」
    assert "只靠签字" not in html                 # 也不许暗示板子变干净
    assert "签字后放行" in html                   # 徽章副标题
    assert f"{cv['score']}/100" in stdout
    # 页面颜色不能是「通过」的绿色徽章
    assert f'badge-big cond">{cv["state"]}' in html


def test_waiver_ignored_when_file_broken(case: Path) -> None:
    """豁免文件写坏时，一条都不采信，页面上必须写明。"""
    wf = case / "waiver.json"
    data = json.loads(wf.read_text(encoding="utf-8"))
    del data["waivers"][0]["signer"]          # 缺签署人 -> 该条不合法
    wf.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    cv = cli_verdict(str(case), "--lam", "0")
    assert cv["stateKey"] == "blocked", "签署人缺失的豁免不该生效"

    _stdout, html = onepager_html(str(case), "--lam", "0", out=case / "out")
    assert "豁免文件有问题" in html
    assert "一条都没采信" in html


def test_shadowed_waiver_is_reported(case: Path) -> None:
    """λ=1 时豁免被档位覆盖 -> 页面要提示「这条豁免多余了」。"""
    _stdout, html = onepager_html(str(case), out=case / "out")
    assert "已多余" in html
    assert "waiver prune" in html


def test_expired_waiver_is_loud(case: Path) -> None:
    """过期豁免必须显式告警，且该条退回必须处理。"""
    wf = case / "waiver.json"
    data = json.loads(wf.read_text(encoding="utf-8"))
    data["waivers"][0]["expires"] = "2026-01-01"
    wf.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    cv = cli_verdict(str(case), "--lam", "0")
    assert cv["stateKey"] == "blocked"

    stdout, html = onepager_html(str(case), "--lam", "0", out=case / "out")
    assert "过期" in html
    assert "一条都没采信" in html
    assert "[!]" in stdout


# --------------------------------------------------------------------------
# 渲染入口本身

def test_render_is_pure() -> None:
    """render() 只取 Analysis，不重新分析 —— 同一份 Analysis 渲染两次结果相同。"""
    from tools import onepager as op  # noqa: PLC0415

    a = pl.analyze(DEMO)
    assert op.render(a) == op.render(a)
    assert str(a.verdict.score) in op.render(a)


def test_cli_sheet_is_byte_identical(tmp_path: Path) -> None:
    """
    `check --sheet` 必须和单独跑 onepager 逐字节相同。
    只要有人偷偷在一处加了自己的判断，这条立刻红。
    """
    sheet = tmp_path / "sheet.html"
    r = subprocess.run([sys.executable, str(CLI), "check", "demo_3ph_motor",
                        "--format", "json", "--sheet", str(sheet)],
                       capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)                    # 日志不能污染 JSON
    assert sheet.exists()

    _stdout, standalone = onepager_html("demo_3ph_motor", out=tmp_path / "standalone")
    assert sheet.read_text(encoding="utf-8") == standalone

    v = payload["verdict"]
    assert v["state"] in standalone
    assert f'<span class="score">{v["score"]}<small>/100</small>' in standalone
