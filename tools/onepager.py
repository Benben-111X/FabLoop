"""
FabLoop 一页结论单 / One-page verdict sheet
===========================================

渐进披露的第一层：新手不用读 12 节表格，只看这一页就能决定「下不下单」。

设计原则（按读者视线顺序，一条都不能乱）：
  1. 能不能下单            -> 大徽章，占视觉最高权重
  2. 要改几处              -> 四个计数，一眼扫完
  3. 要花多少钱/多久        -> 两条出路对照，左边钱右边时间
  4. 最该看的是哪几条       -> 带「不改会怎样」，用后果说服而不是用术语
  5. 边界声明              -> 不做超出能力的承诺

用法：
    python tools/onepager.py --case demo_3ph_motor
    python tools/onepager.py --case demo_3ph_motor --no-plan   # 只看检测结论
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import factory_ledger as fl  # noqa: E402
from model import verdict as vd  # noqa: E402

CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
:root {
  --ink: #18181b; --ink-2: #3f3f46; --muted: #71717a; --faint: #a1a1aa;
  --line: #e4e4e7; --line-2: #f4f4f5; --bg: #ffffff; --paper: #fafaf9;
  --ok: #15803d; --ok-bg: #f0fdf4; --ok-line: #bbf7d0;
  --warn: #b45309; --warn-bg: #fffbeb; --warn-line: #fde68a;
  --bad: #b91c1c; --bad-bg: #fef2f2; --bad-line: #fecaca;
  --accent: #1e40af;
}
body {
  font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  background: var(--paper); color: var(--ink);
  -webkit-font-smoothing: antialiased; padding: 24px 16px;
  font-variant-numeric: tabular-nums;
}
.sheet {
  width: 820px; max-width: 100%; margin: 0 auto; background: var(--bg);
  padding: 40px 44px 32px; border: 1px solid var(--line);
  box-shadow: 0 1px 3px rgba(0,0,0,.05), 0 12px 32px -12px rgba(0,0,0,.08);
}

/* ---- 抬头 ---- */
.masthead { display: flex; justify-content: space-between; align-items: baseline;
  padding-bottom: 12px; border-bottom: 2px solid var(--ink); }
.brand { font-size: 15px; font-weight: 700; letter-spacing: .04em; }
.brand span { color: var(--muted); font-weight: 400; letter-spacing: 0; margin-left: 8px; font-size: 12px; }
.meta { font-size: 11.5px; color: var(--muted); text-align: right; line-height: 1.6; }
.meta b { color: var(--ink-2); font-weight: 600; }

/* ---- 结论区 ---- */
.verdict { display: flex; gap: 24px; align-items: center; padding: 22px 0 18px; }
.badge-big {
  flex: 0 0 148px; text-align: center; padding: 16px 8px;
  border-radius: 4px; border: 1.5px solid; font-size: 19px; font-weight: 700;
  letter-spacing: .02em;
}
.ok   { color: var(--ok);   background: var(--ok-bg);   border-color: var(--ok-line); }
.cond { color: var(--warn); background: var(--warn-bg); border-color: var(--warn-line); }
.blk  { color: var(--bad);  background: var(--bad-bg);  border-color: var(--bad-line); }
.badge-big small { display: block; font-size: 10.5px; font-weight: 400;
  letter-spacing: .06em; margin-top: 5px; opacity: .75; }

.verdict-text { flex: 1; }
.sentence { font-size: 15.5px; line-height: 1.62; color: var(--ink); }
.sentence b { color: var(--ink); }
.score-row { display: flex; align-items: baseline; gap: 8px; margin-top: 12px; }
.score { font-size: 30px; font-weight: 700; line-height: 1; letter-spacing: -.02em; }
.score small { font-size: 12px; color: var(--muted); font-weight: 400; }
.grade { font-size: 12px; color: var(--muted); border: 1px solid var(--line);
  border-radius: 3px; padding: 1px 7px; margin-left: 2px; }
.score-note { font-size: 10.5px; color: var(--faint); margin-left: auto; }

/* ---- 计数条 ---- */
.counts { display: grid; grid-template-columns: repeat(4, 1fr); gap: 1px;
  background: var(--line); border: 1px solid var(--line); margin: 4px 0 20px; }
.cnt { background: var(--bg); padding: 11px 12px; }
.cnt .k { font-size: 10.5px; color: var(--muted); letter-spacing: .03em; }
.cnt .n { font-size: 21px; font-weight: 700; margin-top: 3px; line-height: 1.1; }
.cnt.zero .n { color: var(--faint); }

/* ---- 花钱对照 ---- */
.money { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 20px; }
.opt { border: 1px solid var(--line); padding: 13px 15px; border-radius: 3px; }
.opt.rec { border-color: var(--accent); border-width: 1.5px; background: #f8faff; }
.opt .t { font-size: 10.5px; letter-spacing: .05em; color: var(--muted);
  text-transform: uppercase; display: flex; justify-content: space-between; }
.opt .t em { font-style: normal; color: var(--accent); font-weight: 700; letter-spacing: 0; }
.opt .v { font-size: 18px; font-weight: 700; margin: 7px 0 3px; }
.opt .s { font-size: 11.5px; color: var(--muted); line-height: 1.55; }

/* ---- 条目 ---- */
h2 { font-size: 12px; font-weight: 700; letter-spacing: .06em; color: var(--ink-2);
  padding-bottom: 7px; border-bottom: 1px solid var(--line); margin-bottom: 2px; }
.item { padding: 11px 0 11px 13px; border-bottom: 1px solid var(--line-2);
  border-left: 2.5px solid var(--line); }
.item:last-child { border-bottom: none; }
.item.serious { border-left-color: var(--bad); }
.item.general { border-left-color: var(--warn); }
.item.accept  { border-left-color: var(--faint); }
.item-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.item-head b { font-size: 13.5px; }
.tag { font-size: 10px; padding: 1px 5px; border-radius: 2px; letter-spacing: .02em; }
.tag.must   { background: var(--bad-bg);  color: var(--bad);  border: 1px solid var(--bad-line); }
.tag.should { background: var(--warn-bg); color: var(--warn); border: 1px solid var(--warn-line); }
.tag.ignore { background: var(--line-2);  color: var(--muted); border: 1px solid var(--line); }
.spec { font-size: 11px; color: var(--muted); font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; }
.loc { font-size: 10.5px; color: var(--faint); font-family: ui-monospace, Consolas, monospace; margin-left: auto; }
.plain { font-size: 13px; margin-top: 4px; color: var(--ink-2); }
.risk { font-size: 11.5px; color: var(--muted); margin-top: 3px; line-height: 1.5; }
.risk em { font-style: normal; color: var(--ink-2); font-weight: 500; }
.risk.accept-risk em { color: var(--muted); }

/* ---- 下一步 ---- */
.actions { margin-top: 18px; border: 1px solid var(--line); border-radius: 3px; }
.actions .hd { font-size: 11px; letter-spacing: .06em; color: var(--muted);
  padding: 8px 14px; border-bottom: 1px solid var(--line); background: var(--paper); }
.step { display: flex; gap: 11px; padding: 10px 14px; border-bottom: 1px solid var(--line-2); }
.step:last-child { border-bottom: none; }
.step .no { flex: 0 0 18px; height: 18px; border-radius: 50%; background: var(--ink);
  color: #fff; font-size: 10.5px; font-weight: 700; display: flex;
  align-items: center; justify-content: center; }
.step .bd { flex: 1; font-size: 12.5px; line-height: 1.55; }
.step .bd b { color: var(--ink); }
.step .bd span { color: var(--muted); }
.step .est { flex: 0 0 auto; font-size: 11px; color: var(--muted);
  font-family: ui-monospace, Consolas, monospace; }

/* ---- 底栏 ---- */
.stages { display: flex; gap: 6px; margin: 18px 0 14px; flex-wrap: wrap; }
.chip { font-size: 11px; color: var(--ink-2); border: 1px solid var(--line);
  border-radius: 999px; padding: 3px 10px; }
.chip b { color: var(--ink); }
.foot { border-top: 1px solid var(--line); padding-top: 11px; font-size: 10.5px;
  color: var(--faint); line-height: 1.65; }
.foot b { color: var(--muted); font-weight: 600; }
"""


def cny(x: float) -> str:
    return f"¥{x:,.0f}"


TAG_CLASS = {"must_fix": "must", "should_fix": "should",
             "can_ignore": "ignore", "needs_human": "should"}


def render_items(v: vd.Verdict, limit: int = 5) -> str:
    order = {"must_fix": 0, "needs_human": 1, "should_fix": 2, "can_ignore": 3}
    items = sorted(v.items, key=lambda i: (order.get(i.bucket, 9), i.id))
    items = [i for i in items if i.bucket != "resolved"]
    shown, rest = items[:limit], items[limit:]

    out = []
    for i in shown:
        loss = float(i.measured_mm or 0) - float(i.required_mm or 0)
        cls = "serious" if i.severity == "serious" else (
            "accept" if i.bucket == "can_ignore" else "general")
        risk_cls = "risk accept-risk" if i.bucket == "can_ignore" else "risk"
        loc = (f"({i.position[0]:.1f}, {i.position[1]:.1f})"
               if i.position else i.id)
        out.append(f"""
      <div class="item {cls}">
        <div class="item-head">
          <span class="tag {TAG_CLASS.get(i.bucket, 'should')}">{vd.BUCKET_LABEL[i.bucket]}</span>
          <b>{i.rule_label}</b>
          <span class="spec">{i.spec_text}</span>
          <span class="loc">{loc}</span>
        </div>
        <div class="plain">{i.entry.plain}{f"（差 {abs(loss):.3f} mm）" if i.measured_mm is not None and i.required_mm is not None else ""}</div>
        <div class="{risk_cls}">不改会怎样：<em>{i.entry.if_ignored}</em></div>
      </div>""")

    if rest:
        out.append(f"""
      <div class="item" style="border-left-color:var(--line)">
        <div class="plain" style="color:var(--muted)">另有 {len(rest)} 处（{'、'.join(i.rule_label for i in rest)}），
        见完整报告。</div>
      </div>""")

    # 升档覆盖掉的项：必须让用户看到「这笔钱换来了什么」
    resolved = [i for i in v.items if i.bucket == "resolved"]
    if resolved:
        names = "、".join(i.rule_label for i in resolved)
        out.append(f"""
      <div class="item" style="border-left-color:var(--ok)">
        <div class="item-head">
          <span class="tag" style="background:var(--ok-bg);color:var(--ok);border:1px solid var(--ok-line)">已覆盖</span>
          <b>升档换来的：{len(resolved)} 处不用你动手</b>
        </div>
        <div class="plain" style="color:var(--ink-2)">{names}</div>
        <div class="risk" style="color:var(--ok)">这几条在标准工艺下会要求你改版图，升档后自动通过 —— 这就是升档加价买到的东西。</div>
      </div>""")
    return "".join(out)


def render_actions(v: vd.Verdict, plan, plans, cost) -> str:
    """
    自动生成「下一步做什么」。这一块是给新手的最直接价值：
    不是告诉他哪几条有问题，而是告诉他按什么顺序动手。
    """
    if plan is None:
        n = v.count("must_fix") + v.count("should_fix")
        return f"""
      <div class="actions"><div class="hd">下一步</div>
        <div class="step"><div class="no">1</div><div class="bd">
          <b>先处理 {v.count('must_fix')} 处必须改</b><span>，它们会让板厂直接退回</span></div>
          <div class="est">—</div></div>
        <div class="step"><div class="no">2</div><div class="bd">
          打开详细报告，按每条给出的改法逐项修改，共 {n} 处</div>
          <div class="est">—</div></div>
      </div>"""

    repairs = [i for i in v.items if i.action == "repair"]
    steps = []
    n = 1

    if repairs:
        names = "、".join(f"{i.rule_label}" for i in repairs)
        steps.append((str(n), f"<b>改版图 {len(repairs)} 处</b><span>：{names}。"
                              f"每条的改法在详细报告里，照做即可</span>",
                      f"{plan.hours(cost):.1f} h"))
        n += 1
    else:
        steps.append((str(n), "<b>版图不用动</b><span>：所有问题都能靠工艺档或接受风险解决</span>", "0 h"))
        n += 1

    if plan.tier.surcharge_cny > 0:
        steps.append((str(n),
                      f"<b>下单时选「{plan.tier.short_name}」档</b>"
                      f"<span>，加价 {cny(plan.tier.surcharge_cny)}，"
                      f"可省掉 {v.count('resolved')} 处修改</span>",
                      f"+{cny(plan.tier.surcharge_cny)}"))
        n += 1

    if v.count("can_ignore"):
        acc = [i.rule_label for i in v.bucket("can_ignore")]
        steps.append((str(n),
                      f"<b>这 {len(acc)} 处建议接受</b><span>：{'、'.join(acc)}。"
                      f"改它的成本高于风险，报告中已列出期望损失</span>", "¥0"))
        n += 1

    steps.append((str(n),
                  "<b>改完点「二次复核」</b><span>：确认这几条从列表里消失，再下单</span>", "—"))

    body = "".join(
        f'<div class="step"><div class="no">{k}</div><div class="bd">{t}</div>'
        f'<div class="est">{e}</div></div>' for k, t, e in steps)
    return f'<div class="actions"><div class="hd">下一步（照做即可）</div>{body}</div>'


def build_html(case: str, v: vd.Verdict, plan, plans, cost, board: dict,
               tiers_note: str, baseline_a=None) -> str:
    cls = {"ok": "ok", "conditional": "cond", "blocked": "blk"}[v.state_key]

    # ---- 两条出路 ----
    if plan is not None:
        a = min(plans, key=lambda p: p.customer_cny)          # 最省客户的
        hours = plan.hours(cost)
        money = f"""
    <div class="money">
      <div class="opt rec">
        <div class="t"><span>推荐方案</span><em>{plan.tier.short_name}</em></div>
        <div class="v">{cny(plan.customer_cny)} <span style="font-size:12px;font-weight:400;color:var(--muted)">客户支出</span></div>
        <div class="s">升档加价 {cny(plan.tier.surcharge_cny)} ＋ 改板工时 {hours:.1f} 小时。
        联合代价 {cny(plan.joint())}，比「全部改版图」省 {(1 - plan.joint() / max(baseline_a.joint(), 1)):.0%}。</div>
      </div>
      <div class="opt">
        <div class="t"><span>客户最省的那条</span><em>不推荐</em></div>
        <div class="v">{cny(a.customer_cny)} <span style="font-size:12px;font-weight:400;color:var(--muted)">{a.tier.short_name}</span></div>
        <div class="s">比推荐方案少花 {cny(plan.customer_cny - a.customer_cny)}，
        但板厂侧要多付 {cny(a.factory_cny - plan.factory_cny)} 的换线与良率成本 ——
        这笔钱不在报价单上，却真实存在。</div>
      </div>
    </div>"""
    else:
        money = ""

    # ---- 环节分布 ----
    sc = v.stage_counts()
    order = ["制板", "钢网", "贴装", "拼板"]
    chips = "".join(f'<span class="chip">{k} <b>{sc.get(k, 0)}</b> 处</span>'
                    for k in order)
    chips += f'<span class="chip">已解决 <b>{v.count("resolved")}</b> 处</span>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>FabLoop 体检单 · {case}</title>
<style>{CSS}</style></head>
<body>
<div class="sheet">

  <div class="masthead">
    <div class="brand">FabLoop 板级体检单<span>制造闭环 Agent</span></div>
    <div class="meta">
      <b>{case}</b>　·　{board.get("layers", "?")} 层　·　{board.get("size_mm", [0, 0])[0]:.0f}×{board.get("size_mm", [0, 0])[1]:.0f} mm　·　{board.get("quantity", 5)} 片<br>
      {date.today().isoformat()}　·　检测采信官方 DFM 引擎
    </div>
  </div>

  <div class="verdict">
    <div class="badge-big {cls}">{v.state}<small>下单结论</small></div>
    <div class="verdict-text">
      <div class="sentence">{vd.brief_sentence(v, plan, cost)}</div>
      <div class="score-row">
        <span class="score">{v.score}<small>/100</small></span>
        <span class="grade">等级 {v.grade}</span>
        <span class="score-note">评分 ＝ 100 − 15×严重 − 5×一般 − 1×提示；<b>分数不代表能否投产</b></span>
      </div>
    </div>
  </div>

  <div class="counts">
    <div class="cnt{' zero' if v.count('must_fix') == 0 else ''}"><div class="k">必须改</div><div class="n">{v.count('must_fix')}</div></div>
    <div class="cnt{' zero' if v.count('should_fix') == 0 else ''}"><div class="k">建议改</div><div class="n">{v.count('should_fix')}</div></div>
    <div class="cnt{' zero' if v.count('can_ignore') == 0 else ''}"><div class="k">可不改</div><div class="n">{v.count('can_ignore')}</div></div>
    <div class="cnt{' zero' if v.count('resolved') == 0 else ''}"><div class="k">已被覆盖</div><div class="n">{v.count('resolved')}</div></div>
  </div>

  {money}

  <h2>最该看的这几条</h2>
  {render_items(v)}

  {render_actions(v, plan, plans, cost)}

  <div class="stages">{chips}</div>

  <div class="foot">
    <b>边界声明</b>　检测结论 100% 采信嘉立创 EDA 官方 <code>PCB_Dfm.checkDfm()</code>，本工具不新增、不删除任何违规项。
    金额与时长为量级估算，仅用于方案之间排序，实际以厂商报价为准。{tiers_note}
    本单不构成可投产担保，最终判定以板厂 CAM 复核为准。完整数据分析见 <code>report.html</code> 与 <code>ledger.md</code>。
  </div>

</div>
</body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser(description="生成一页结论单")
    ap.add_argument("--case", default="demo_3ph_motor")
    ap.add_argument("--no-plan", action="store_true", help="只出检测结论，不做成本决策")
    args = ap.parse_args()

    case_dir = ROOT / "cases" / args.case
    raw = fl.load_violations(case_dir / "dfm_issues.json")
    import json
    board = json.loads((case_dir / "dfm_issues.json").read_text(encoding="utf-8")).get("board", {})

    gl = vd.Glossary.load()
    cost = fl.CostModel(quantity=int(board.get("quantity", 5)))

    if args.no_plan:
        plan, plans, note = None, [], "未启用成本决策（--no-plan）。"
    else:
        tiers = fl.load_tiers(ROOT / "data" / "process_tiers.json")
        plans = fl.enumerate_plans(raw, tiers, cost)
        plan = fl.recommend(plans)
        note = ""

    v = vd.classify(raw, plan=plan, glossary=gl)
    a = None
    if plan is not None:
        tiers = fl.load_tiers(ROOT / "data" / "process_tiers.json")
        a = fl.baseline_all_repair(raw, tiers, cost)
    html = build_html(args.case, v, plan, plans, cost, board, note, a)

    out = ROOT / "out" / args.case
    out.mkdir(parents=True, exist_ok=True)
    (out / "onepager.html").write_text(html, encoding="utf-8")

    print(f"{v.state}　{v.score}/100（{v.grade}）")
    print(f"  {vd.brief_sentence(v, plan, cost)}")
    print(f"  必须改 {v.count('must_fix')}　建议改 {v.count('should_fix')}　"
          f"可不改 {v.count('can_ignore')}　已覆盖 {v.count('resolved')}")
    print(f"[ok] {out / 'onepager.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
