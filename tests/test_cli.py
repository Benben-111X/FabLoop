"""
CLI 的测试重点：**退出码和输出格式**。

CI 只认退出码，平台只认 SARIF/JSON。所以这里断言的不是「跑起来了」，
而是「0/1/2 的语义没串」「SARIF 结构能被平台解析」——
这两件事错了，工具在任何一个流水线里都装不上。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools" / "cli.py"
DEMO = ROOT / "cases" / "demo_3ph_motor"


def run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CLI), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          cwd=str(cwd or ROOT))


def test_stdout_is_utf8_even_when_locale_is_cp1252():
    """非中文 Windows 上系统代码页是 cp1252，写不出「：」。

    入口必须把 stdout 切到 UTF-8，否则子进程直接 UnicodeEncodeError，
    整个工具在英文 Windows 上是「一跑就崩」——GitHub 的 windows-latest 就是这种环境。
    """
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    proc = subprocess.run([sys.executable, str(CLI), "check", str(DEMO),
                           "--gate", "serious", "--format", "json"],
                          capture_output=True, env=env, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    payload = json.loads(proc.stdout.decode("utf-8"))
    assert payload["verdict"]["stateKey"] == "conditional"


@pytest.fixture
def case(tmp_path: Path) -> Path:
    """复制一份 demo 案例，避免测试污染仓库里的 waiver.json。"""
    dst = tmp_path / "case"
    shutil.copytree(DEMO, dst)
    (dst / "waiver.json").unlink(missing_ok=True)
    return dst


# --------------------------------------------------------------------------
# 退出码
# --------------------------------------------------------------------------

def test_blocked_returns_gate_failure(case):
    """λ=0 时推荐标准档，严重项未被覆盖 -> 必须失败。"""
    r = run("check", str(case), "--lam", "0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "必须改" in r.stdout


def test_passing_case_returns_zero(case):
    r = run("check", str(case), "--lam", "1")
    assert r.returncode == 0, r.stdout + r.stderr


def test_missing_case_returns_usage_error(tmp_path):
    r = run("check", str(tmp_path / "nope"))
    assert r.returncode == 2
    assert "找不到" in r.stderr


def test_gate_none_never_fails(case):
    r = run("check", str(case), "--lam", "0", "--gate", "none")
    assert r.returncode == 0
    assert "[PASS]" in r.stdout


def test_gate_general_catches_general(case):
    """门槛降到 general 后，一般项也要拦。"""
    r = run("check", str(case), "--lam", "1", "--gate", "general")
    assert r.returncode == 1
    assert "一般" in r.stdout


# --------------------------------------------------------------------------
# 豁免：改变放行，不改变分数
# --------------------------------------------------------------------------

def test_waiver_unblocks_but_keeps_score(case):
    """
    这是整个功能最重要的一条断言：
    签署豁免后 CI 绿灯，但分数一毫米不许涨 —— 板子没变。
    """
    before = run("check", str(case), "--lam", "0", "--format", "json")
    assert before.returncode == 1
    score_before = json.loads(before.stdout)["verdict"]["score"]

    add = run("waiver", "add", str(case), "--id", "V1",
              "--reason", "试产批次客户书面指定接受该处桥宽，量产前必改",
              "--signer", "王瑾瑞", "--expires", "2099-12-31")
    assert add.returncode == 0, add.stdout + add.stderr

    after = run("check", str(case), "--lam", "0", "--format", "json")
    assert after.returncode == 0, after.stdout + after.stderr
    data = json.loads(after.stdout)
    assert data["verdict"]["score"] == score_before
    assert data["verdict"]["stateKey"] == "waived"
    assert data["verdict"]["signers"] == ["王瑾瑞"]

    item = next(i for i in data["items"] if i["id"] == "V1")
    assert item["bucket"] == "waived"
    assert item["waiver"]["signer"] == "王瑾瑞"
    assert "量产前必改" in item["waiver"]["reason"]


def test_no_waiver_flag_ignores_signed_waiver(case):
    run("waiver", "add", str(case), "--id", "V1",
        "--reason", "试产批次客户书面指定接受该处桥宽，量产前必改",
        "--signer", "王瑾瑞", "--expires", "2099-12-31")
    r = run("check", str(case), "--lam", "0", "--no-waiver")
    assert r.returncode == 1


def test_waiver_add_rejects_short_reason(case):
    r = run("waiver", "add", str(case), "--id", "V1", "--reason", "ok",
            "--signer", "王瑾瑞", "--expires", "2099-12-31")
    assert r.returncode == 2
    assert "理由" in r.stderr


def test_waiver_add_rejects_missing_signer(case):
    r = run("waiver", "add", str(case), "--id", "V1",
            "--reason", "试产批次客户书面指定接受，量产前必改", "--signer", "")
    assert r.returncode == 2
    assert "--signer" in r.stderr


def test_waiver_add_requires_expiry_for_serious(case):
    r = run("waiver", "add", str(case), "--id", "V1",
            "--reason", "试产批次客户书面指定接受，量产前必改", "--signer", "王瑾瑞")
    assert r.returncode == 2
    assert "expires" in r.stderr


def test_waiver_add_rejects_unknown_id(case):
    r = run("waiver", "add", str(case), "--id", "V99",
            "--reason", "试产批次客户书面指定接受，量产前必改", "--signer", "王瑾瑞")
    assert r.returncode == 2
    assert "V99" in r.stderr


def test_waiver_add_rejects_unknown_fingerprint(case):
    """手写指纹必须拒绝 —— 否则会造出一条永不生效的豁免，看着像签过了。"""
    r = run("waiver", "add", str(case), "--fingerprint", "deadbeef",
            "--reason", "试产批次客户书面指定接受，量产前必改", "--signer", "王瑾瑞")
    assert r.returncode == 2
    assert "永不生效" in r.stderr


def test_signed_waiver_is_written_with_audit_fields(case):
    run("waiver", "add", str(case), "--id", "V1",
        "--reason", "试产批次客户书面指定接受该处桥宽，量产前必改",
        "--signer", "王瑾瑞", "--expires", "2099-12-31")
    data = json.loads((case / "waiver.json").read_text(encoding="utf-8"))
    w = data["waivers"][0]
    assert data["schema"] == "fabiloop.waiver/1"
    for k in ("fingerprint", "reason", "signer", "date", "expires"):
        assert w.get(k), k
    assert len(w["fingerprint"]) == 16


def test_prune_is_dry_run_by_default(case):
    """预演必须先跑，删东西不能一次到位。"""
    run("waiver", "add", str(case), "--id", "V1",
        "--reason", "试产批次客户书面指定接受该处桥宽，量产前必改",
        "--signer", "王瑾瑞", "--expires", "2099-12-31")
    # 再塞一条匹配不到任何违例的（模拟「板子改过、位置变了」）
    path = case / "waiver.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["waivers"].append({"fingerprint": "0" * 16, "reason": "上版遗留的豁免，此处已无违例",
                            "signer": "王瑾瑞", "date": "2026-01-01",
                            "severity_hint": "general"})
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    before = len(data["waivers"])

    r = run("waiver", "prune", str(case))
    assert r.returncode == 0
    assert "预演" in r.stdout
    after = len(json.loads(path.read_text(encoding="utf-8"))["waivers"])
    assert after == before

    # --yes 才真的删
    r2 = run("waiver", "prune", str(case), "--yes")
    assert r2.returncode == 0
    left = json.loads(path.read_text(encoding="utf-8"))["waivers"]
    assert len(left) == before - 1
    assert all(w["fingerprint"] != "0" * 16 for w in left)


def test_shadowed_waiver_is_flagged(case):
    """
    λ=1 时推荐升档，V1 被档位自然覆盖 —— 这时豁免是多余的，
    报告必须直接说「这条可以删了」，否则豁免簿只增不减。
    """
    run("waiver", "add", str(case), "--id", "V1",
        "--reason", "试产批次客户书面指定接受该处桥宽，量产前必改",
        "--signer", "王瑾瑞", "--expires", "2099-12-31")
    r = run("check", str(case), "--lam", "1")
    assert r.returncode == 0
    assert "可以删了" in r.stdout


# --------------------------------------------------------------------------
# 输出格式
# --------------------------------------------------------------------------

def test_json_payload_schema(case):
    r = run("check", str(case), "--format", "json")
    d = json.loads(r.stdout)
    assert d["schema"] == "fabiloop.report/1"
    for k in ("case", "board", "verdict", "items", "recommended", "waivers", "gate"):
        assert k in d, k
    assert d["verdict"]["counts"].keys() >= {"must_fix", "should_fix", "waived"}
    # 每条都带可回指的指纹
    assert all(len(i["fingerprint"]) == 16 for i in d["items"])


def test_sarif_structure_is_valid(case):
    r = run("check", str(case), "--format", "sarif")
    d = json.loads(r.stdout)
    assert d["version"] == "2.1.0"
    assert "$schema" in d
    run0 = d["runs"][0]
    assert run0["tool"]["driver"]["name"] == "FabLoop"
    rules = run0["tool"]["driver"]["rules"]
    assert rules and all({"id", "shortDescription"} <= set(x) for x in rules)
    for res in run0["results"]:
        assert {"ruleId", "ruleIndex", "level", "message", "locations"} <= set(res)
        assert res["level"] in ("error", "warning", "note")
        assert res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        assert "fabiloop/v1" in res["partialFingerprints"]


def test_sarif_marks_waiver_as_native_suppression(case):
    """豁免必须走 SARIF 原生 suppressions，而不是我们自定义一个字段。"""
    run("waiver", "add", str(case), "--id", "V1",
        "--reason", "试产批次客户书面指定接受该处桥宽，量产前必改",
        "--signer", "王瑾瑞", "--expires", "2099-12-31")
    r = run("check", str(case), "--lam", "0", "--format", "sarif")
    d = json.loads(r.stdout)
    sup = [x for x in d["runs"][0]["results"] if x.get("suppressions")]
    waived = [x for x in sup if x["suppressions"][0]["kind"] == "external"]
    assert len(waived) == 1
    s = waived[0]["suppressions"][0]
    assert s["kind"] == "external"
    assert "王瑾瑞" in s["justification"]


def test_text_output_shows_fingerprint_for_copying(case):
    """终端里必须能看到指纹，否则用户没法把它贴进 waiver add。"""
    r = run("check", str(case))
    assert "fp " in r.stdout
    fp = next(l for l in r.stdout.splitlines() if "fp " in l).split("fp ")[1].strip()
    assert len(fp) == 8 and all(c in "0123456789abcdef" for c in fp)


def test_out_file_is_written(case, tmp_path):
    target = tmp_path / "r.sarif"
    r = run("check", str(case), "--format", "sarif", "--out", str(target))
    assert r.returncode in (0, 1)
    assert json.loads(target.read_text(encoding="utf-8"))["version"] == "2.1.0"


# --------------------------------------------------------------------------
# 基线：存量冻结，只卡新增
# --------------------------------------------------------------------------

def test_baseline_roundtrip_and_ratchet(case, tmp_path):
    base = tmp_path / "base.json"
    r = run("check", str(case), "--write-baseline", str(base))
    assert r.returncode in (0, 1)
    assert json.loads(base.read_text(encoding="utf-8"))["schema"] == "fabiloop.baseline/1"

    same = run("check", str(case), "--baseline", str(base), "--format", "json")
    diff = json.loads(same.stdout)["diff"]["counts"]
    assert diff == {"new": 0, "fixed": 0, "persisting": diff["persisting"]}
    assert diff["persisting"] > 0


def test_new_serious_issue_fails_ratchet(case, tmp_path):
    base = tmp_path / "base.json"
    run("check", str(case), "--write-baseline", str(base))

    # 造一处新违例（换位置 = 新指纹）
    p = case / "dfm_issues.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    clone = json.loads(json.dumps(d["issues"][0]))
    clone["position"] = [50.5, 8.25]
    clone["fabloop"]["id"] = "V6"
    d["issues"].append(clone)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    r = run("check", str(case), "--baseline", str(base), "--fail-on-new",
            "--gate", "none")
    assert r.returncode == 1
    assert "新增" in r.stdout + r.stderr


def test_fail_on_new_requires_baseline(case):
    r = run("check", str(case), "--fail-on-new")
    assert r.returncode == 2
    assert "baseline" in r.stderr.lower()


# --------------------------------------------------------------------------
# 豁免文件自检
# --------------------------------------------------------------------------

def test_waiver_check_subcommand(case):
    assert run("waiver", "check", str(case)).returncode == 0
    (case / "waiver.json").write_text(
        json.dumps({"schema": "fabiloop.waiver/1",
                    "waivers": [{"fingerprint": "a" * 16, "reason": "ok",
                                 "signer": "", "date": ""}]}), encoding="utf-8")
    r = run("waiver", "check", str(case))
    assert r.returncode == 1
    assert "签署人" in r.stdout


# --------------------------------------------------------------------------
# scan：一条命令跑完判定 + 电性能报告 + 一页纸（+ 二维干涉）
# --------------------------------------------------------------------------

def test_scan_writes_all_artifacts(tmp_path):
    """四个产物都在，且 verdict.json 与 check --format json 同源。"""
    out = tmp_path / "scan"
    r = run("scan", str(DEMO), "--out", str(out))
    assert r.returncode == 0, r.stderr

    for name in ("report.md", "report.html", "verdict.json", "onepager.html", "summary.md"):
        assert (out / name).exists(), f"缺产物 {name}"

    verdict = json.loads((out / "verdict.json").read_text(encoding="utf-8"))
    check = json.loads(run("check", str(DEMO), "--format", "json").stdout)
    assert verdict["verdict"]["state"] == check["verdict"]["state"]
    assert verdict["verdict"]["score"] == check["verdict"]["score"]
    assert len(verdict["items"]) == len(check["items"]), "两处条目数不一致 = 不是同一次计算"

    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert verdict["verdict"]["state"] in summary
    assert "产物" in summary


def test_scan_refuses_when_dfm_unavailable(tmp_path):
    """官方 DFM 不可用时不出结论：没有 onepager、没有 verdict，但报告照出。"""
    out = tmp_path / "scan"
    r = run("scan", "demo_fab", "--out", str(out))
    assert r.returncode == 3
    assert (out / "report.md").exists(), "电性能报告不依赖 DFM，应该照出"
    assert not (out / "onepager.html").exists(), "不能给一张漂亮的「放行」单"
    assert not (out / "verdict.json").exists()
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "拒绝" in summary


def test_scan_declares_missing_payload(tmp_path):
    """没有器件载荷时要说「未做」，不能给一张空的干涉表。"""
    out = tmp_path / "scan"
    run("scan", str(DEMO), "--out", str(out))
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "二维器件干涉未做" in summary
    assert not (out / "assembly.json").exists()


def test_scan_with_external_payload_skips_case_outline(tmp_path):
    """外部载荷 + 本案例板框 = 坐标原点不同，会全判出界。这条守的是「不混源」。"""
    out = tmp_path / "scan"
    payload = ROOT / "tests" / "data" / "components_555_raw.json"
    r = run("scan", str(DEMO), "--out", str(out), "--payload", str(payload))
    assert r.returncode == 0, r.stderr
    doc = json.loads((out / "assembly.json").read_text(encoding="utf-8"))
    assert doc["available"] is True
    assert len(doc["boxes"]) == 11
    assert not [c for c in doc["conflicts"] if c["kind"] == "outside"], \
        "外部载荷不该被套上本案例板框"
    assert any("不同源" in n for n in json.loads(
        run("scan", str(DEMO), "--out", str(out), "--payload", str(payload),
            "--json").stdout)["skipped"])


def test_scan_unavailable_still_gives_assembly_and_report(tmp_path):
    """标准构建没有官方判定，但电性能报告与二维干涉不依赖它，必须照给。"""
    out = tmp_path / "scan"
    payload = ROOT / "tests" / "data" / "components_555_raw.json"
    r = run("scan", "demo_fab", "--out", str(out), "--payload", str(payload))
    assert r.returncode == 3
    assert (out / "assembly.json").exists(), "干涉检查与 DFM 判定是两条独立通道"
    assert (out / "report.md").exists()
    assert not (out / "onepager.html").exists(), "仍然不能给一页「放行」单"
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "assembly.json" in summary
    assert "拒绝" in summary
