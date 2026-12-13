"""
FabLoop 一页结论单 / One-page verdict sheet
===========================================

渐进披露的第一层：新手不用读 12 节表格，只看这一页就能决定「下不下单」。

设计原则（按读者视线顺序，一条都不能乱）：
  1. 能不能下单            -> 大徽章，占视觉最高权重
  2. 要改几处              -> 五个计数，一眼扫完（含已覆盖、已豁免）
  3. 要花多少钱/多久        -> 两条出路对照，左边钱右边时间
  4. 最该看的是哪几条       -> 带「不改会怎样」，用后果说服而不是用术语
  5. 豁免与失效提醒         -> 签字放行的要看得见，失效的更要点出来
  6. 边界声明              -> 不做超出能力的承诺

**本文件不做任何判断。**
结论、豁免、成本、推荐方案全部来自 ``model.pipeline.analyze()``，
与 CLI、SARIF、JSON 用的是同一次计算。这样「一页单说已豁免、CLI 说必须改」
这类自相矛盾在结构上就不可能出现。

用法：
    python tools/onepager.py --case demo_3ph_motor
    python tools/onepager.py --case demo_3ph_motor --no-waiver    # 忽略豁免簿
    python tools/onepager.py --case demo_3ph_motor --no-plan      # 只看结论，不显示钱
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import pipeline as pl  # noqa: E402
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
  flex: 0 0 156px; text-align: center; padding: 15px 8px;
  border-radius: 4px; border: 1.5px solid; font-size: 17px; font-weight: 700;
  letter-spacing: .01em; line-height: 1.35;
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
.counts { display: grid; grid-template-columns: repeat(5, 1fr); gap: 1px;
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
.lb { font-size: 10px; font-weight: 400; color: var(--faint);
  vertical-align: 1px; letter-spacing: 0; }

/* ---- 条目 ---- */
h2 { font-size: 12px; font-weight: 700; letter-spacing: .06em; color: var(--ink-2);
  padding-bottom: 7px; border-bottom: 1px solid var(--line); margin-bottom: 2px; }
h2.mt { margin-top: 20px; }
.item { padding: 11px 0 11px 13px; border-bottom: 1px solid var(--line-2);
  border-left: 2.5px solid var(--line); }
.item:last-child { border-bottom: none; }
.item.serious { border-left-color: var(--bad); }
.item.general { border-left-color: var(--warn); }
.item.accept  { border-left-color: var(--faint); }
.item.waived  { border-left-color: var(--warn); background: #fffdf7; }
.item.odo     { border-left-color: var(--ok); }
.item-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.item-head b { font-size: 13.5px; }
.tag { font-size: 10px; padding: 1px 5px; border-radius: 2px; letter-spacing: .02em; }
.tag.must   { background: var(--bad-bg);  color: var(--bad);  border: 1px solid var(--bad-line); }
.tag.should { background: var(--warn-bg); color: var(--warn); border: 1px solid var(--warn-line); }
.tag.ignore { background: var(--line-2);  color: var(--muted); border: 1px solid var(--line); }
.tag.waive  { background: var(--warn-bg); color: var(--warn); border: 1px solid var(--warn-line); }
.tag.done   { background: var(--ok-bg);   color: var(--ok);   border: 1px solid var(--ok-line); }
.spec { font-size: 11px; color: var(--muted); font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; }
.loc { font-size: 10.5px; color: var(--faint); font-family: ui-monospace, Consolas, monospace; margin-left: auto; }
.plain { font-size: 13px; margin-top: 4px; color: var(--ink-2); }
.risk { font-size: 11.5px; color: var(--muted); margin-top: 3px; line-height: 1.5; }
.risk em { font-style: normal; color: var(--ink-2); font-weight: 500; }
.risk.accept-risk em { color: var(--muted); }
.risk.waive-risk em { color: var(--warn); }

/* ---- 豁免提醒 ---- */
.alert { margin-top: 16px; border: 1px solid var(--warn-line); background: var(--warn-bg);
  border-radius: 3px; padding: 11px 14px; font-size: 12px; line-height: 1.6; color: var(--ink-2); }
.alert b { color: var(--warn); }
.alert code { font-family: ui-monospace, Consolas, monospace; font-size: 11px; }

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


# 金额来源标签（README 第六节）：一页纸会被单独转发给采购，
# 只在这儿松开标签，CLI/JSON 标得再严也等于没标。
LABEL_PRICE = "[价目]"
LABEL_ASSUME = "[假设]"


def tier_label(tier) -> str:
    """档位的来源标签。没补 URL 的档位一律按假设处理，不猜。"""
    return str(getattr(tier, "source_label", "") or LABEL_ASSUME)


def money(x: float, tier) -> str:
    """带来源标签的金额。页面上的每个非零金额都必须走这里。"""
    return f'{cny(x)}<span class="lb">{tier_label(tier)}</span>'


TAG_CLASS = {"must_fix": "must", "should_fix": "should",
             "can_ignore": "ignore", "needs_human": "should", "waived": "waive"}

# 徽章配色：waived 用「可下单但要留意」的琥珀色，不是绿色 ——
# 签字放行不等于板子干净，颜色不能替用户做这个心理暗示。
BADGE_CLASS = {"ok": "ok", "conditional": "cond", "waived": "cond", "blocked": "blk"}

ORDER = {"must_fix": 0, "needs_human": 1, "should_fix": 2,
         "can_ignore": 3, "waived": 4}


def render_items(v: vd.Verdict, limit: int = 5) -> str:
    items = sorted(v.items, key=lambda i: (ORDER.get(i.bucket, 9), i.id))
    items = [i for i in items if i.bucket != "resolved"]
    shown, rest = items[:limit], items[limit:]

    out = []
    for i in shown:
        loss = float(i.measured_mm or 0) - float(i.required_mm or 0)
        if i.bucket == "waived":
            cls, risk_cls = "waived", "risk waive-risk"
        else:
            cls = "serious" if i.severity == "serious" else (
                "accept" if i.bucket == "can_ignore" else "general")
            risk_cls = "risk accept-risk" if i.bucket == "can_ignore" else "risk"

        loc = (f"({i.position[0]:.1f}, {i.position[1]:.1f})"
               if i.position else i.id)
        gap_txt = (f"（差 {abs(loss):.3f} mm）"
                   if i.measured_mm is not None and i.required_mm is not None else "")

        if i.bucket == "waived":
            # 豁免项的说服方向是反的：不是「不改会怎样」，而是
            # 「谁替你担了这个风险、担到什么时候」。
            w = i.waiver
            who = w.get("signer") or "（未署名）"
            when = w.get("date") or "（无日期）"
            until = w.get("expires")
            exp = f"，有效期至 {until}" if until else "，未设到期日"
            risk_html = (f'<div class="{risk_cls}">由 <em>{who}</em> 于 {when} '
                         f'签署放行{exp}：<em>{w.get("reason") or "（无理由）"}</em></div>')
        else:
            risk_html = f'<div class="{risk_cls}">不改会怎样：<em>{i.entry.if_ignored}</em></div>'

        out.append(f"""
      <div class="item {cls}">
        <div class="item-head">
          <span class="tag {TAG_CLASS.get(i.bucket, 'should')}">{vd.BUCKET_LABEL[i.bucket]}</span>
          <b>{i.rule_label}</b>
          <span class="spec">{i.spec_text}</span>
          <span class="loc">{loc}</span>
        </div>
        <div class="plain">{i.entry.plain}{gap_txt}</div>
        {risk_html}
      </div>""")

    if rest:
        out.append(f"""
      <div class="item have-rest">
        <div class="plain" style="color:var(--muted)">另有 {len(rest)} 处（{'、'.join(i.rule_label for i in rest)}），
        见完整报告。</div>
      </div>""")

    # 升档覆盖掉的项：必须让用户看到「这笔钱换来了什么」
    resolved = v.bucket("resolved")
    if resolved:
        names = "、".join(i.rule_label for i in resolved)
        out.append(f"""
      <div class="item odo">
        <div class="item-head">
          <span class="tag done">已覆盖</span>
          <b>升档换来的：{len(resolved)} 处不用你动手</b>
        </div>
        <div class="plain" style="color:var(--ink-2)">{names}</div>
        <div class="risk" style="color:var(--ok)">这几条在标准工艺下会要求你改版图，升档后自动通过 —— 这就是升档加价买到的东西。</div>
      </div>""")
    return "".join(out)


def render_waiver_notice(a: pl.Analysis) -> str:
    """
    豁免簿的「坏消息」集中显示：失效、多余、文件本身有错。

    这一块存在的理由：豁免最危险的失败模式不是「没签」，
    而是「以为签了、其实没生效」。默认全静默，用户就会带着这个错觉下单。
    """
    bits: list[str] = []
    m = a.match

    if a.book.source is not None and not a.book.error_free:
        probs = "；".join(str(p) for p in a.book.problems[:3])
        more = f" 等 {len(a.book.problems)} 处" if len(a.book.problems) > 3 else ""
        bits.append(f"<b>豁免文件有问题，本次一条都没采信</b>："
                    f"<code>{a.book.source.name}</code> —— {probs}{more}。"
                    f"请先 <code>fabiloop waiver list</code> 修好再复核。")

    if m.expired:
        names = "、".join(f"{w.rule or w.fingerprint}" for w in m.expired)
        bits.append(f"<b>{len(m.expired)} 条豁免已过期</b>：{names}。"
                    f"这几条已回到「必须处理」状态，不要以为还盖着章。")

    if m.escalated:
        names = "、".join(f"{w.rule or w.fingerprint}（{why}）" for w, why in m.escalated)
        bits.append(f"<b>{len(m.escalated)} 条豁免因严重度升高而失效</b>：{names}。"
                    f"签的时候是一般项，现在升级了，原签字不再成立。")

    if m.scope_skipped:
        names = "、".join(f"{w.rule or w.fingerprint}" for w in m.scope_skipped)
        bits.append(f"<b>{len(m.scope_skipped)} 条豁免的板号不匹配</b>：{names}。"
                    f"可能是抄了别的板子的豁免文件，本板不适用。")

    if a.shadowed:
        names = "、".join(f"{w.rule or w.fingerprint}" for w in a.shadowed)
        bits.append(f"提醒：<b>{len(a.shadowed)} 条豁免已多余</b>（{names}）—— "
                    f"这几条已被工艺档覆盖，签字不再需要，可以用 "
                    f"<code>fabiloop waiver prune</code> 删掉，免得以后误读。")

    if not bits:
        return ""
    lis = "".join(f"<div>{b}</div>" for b in bits)
    return f'<div class="alert">{lis}</div>'


def render_actions(a: pl.Analysis, show_plan: bool = True) -> str:
    """
    自动生成「下一步做什么」。这一块是给新手的最直接价值：
    不是告诉他哪几条有问题，而是告诉他按什么顺序动手。
    """
    v, plan, cost = a.verdict, a.plan, a.cost
    steps: list[tuple[str, str, str]] = []
    n = 1

    if not show_plan:
        steps.append((str(n), f"<b>先处理 {v.count('must_fix')} 处必须改</b>"
                              f"<span>，它们会让板厂直接退回</span>", "—"))
        n += 1
        steps.append((str(n), f"打开详细报告，按每条给出的改法逐项修改，共 "
                              f"{v.count('must_fix') + v.count('should_fix')} 处", "—"))
        body = "".join(f'<div class="step"><div class="no">{k}</div>'
                       f'<div class="bd">{t}</div><div class="est">{e}</div></div>'
                       for k, t, e in steps)
        return f'<div class="actions"><div class="hd">下一步</div>{body}</div>'

    repairs = v.bucket("must_fix") + [i for i in v.bucket("should_fix") if i.action == "repair"]
    if repairs:
        names = "、".join(i.rule_label for i in repairs)
        steps.append((str(n), f"<b>改版图 {len(repairs)} 处</b><span>：{names}。"
                              f"每条的改法在详细报告里，照做即可</span>",
                      f"{plan.hours(cost):.1f} h"))
    else:
        steps.append((str(n), "<b>版图不用动</b>"
                              "<span>：所有问题都能靠工艺档或接受风险解决</span>", "0 h"))
    n += 1

    if plan.tier.surcharge_cny > 0:
        steps.append((str(n),
                      f"<b>下单时选「{plan.tier.short_name}」档</b>"
                      f"<span>，加价 {money(plan.tier.surcharge_cny, plan.tier)}，"
                      f"可省掉 {v.count('resolved')} 处修改</span>",
                      f"+{money(plan.tier.surcharge_cny, plan.tier)}"))
        n += 1

    if v.count("can_ignore"):
        acc = [i.rule_label for i in v.bucket("can_ignore")]
        steps.append((str(n),
                      f"<b>这 {len(acc)} 处建议接受</b><span>：{'、'.join(acc)}。"
                      f"改它的成本高于风险，报告中已列出期望损失</span>", "¥0"))
        n += 1

    if v.count("waived"):
        who = "、".join(v.signers())
        steps.append((str(n),
                      f"<b>{v.count('waived')} 处已由 {who} 签字放行</b>"
                      f"<span>，本次不用动。有效期到了必须重签，"
                      f"否则自动回到必须改</span>", "¥0"))
        n += 1

    if a.match.any_inactive:
        steps.append((str(n),
                      "<b>先清掉失效豁免</b><span>：上面黄色提醒里的那几条，"
                      "续签或删除，别带着它下单</span>", "—"))
        n += 1

    steps.append((str(n),
                  "<b>改完点「二次复核」</b><span>：确认这几条从列表里消失，再下单</span>", "—"))

    body = "".join(
        f'<div class="step"><div class="no">{k}</div><div class="bd">{t}</div>'
        f'<div class="est">{e}</div></div>' for k, t, e in steps)
    return f'<div class="actions"><div class="hd">下一步（照做即可）</div>{body}</div>'


def joint_line(plan, base, lam: float) -> str:
    """
    「这两条出路差在哪」的一句话。

    λ=0 时 joint() 只剩板厂账，会算出「联合代价 ¥0、省 100%」——
    数字没错（那本账确实是 0），但印在一张给客户看的单子上是误导。
    所以 λ=0 时不报加权值，直接把两本账摊开写。
    """
    if lam <= 0:
        return (f"客户 {money(plan.customer_cny, plan.tier)} ＋ "
                f"板厂 {money(plan.factory_cny, plan.tier)}；"
                f"「全部改版图」为 客户 {money(base.customer_cny, base.tier)} ＋ "
                f"板厂 {money(base.factory_cny, base.tier)}（本次 λ=0，只按板厂账排序）。")
    bj = base.joint(lam)
    if bj <= 0:
        return f"联合代价 {money(plan.joint(lam), plan.tier)}。"
    saved = 1 - plan.joint(lam) / bj
    return (f"联合代价 {money(plan.joint(lam), plan.tier)}，"
            f"比「全部改版图」省 {saved:.0%}。")


def build_html(a: pl.Analysis, show_plan: bool = True, tiers_note: str = "") -> str:
    case, v, plan, cost, board = a.case, a.verdict, a.plan, a.cost, a.board
    cls = BADGE_CLASS.get(v.state_key, "cond")

    # ---- 两条出路 ----
    if show_plan and a.alternatives:
        cheapest = min(a.alternatives, key=lambda p: p.customer_cny)
        hours = plan.hours(cost)
        delta_money = plan.customer_cny - cheapest.customer_cny
        delta_factory = cheapest.factory_cny - plan.factory_cny
        money_block = f"""
    <div class="money">
      <div class="opt rec">
        <div class="t"><span>推荐方案</span><em>{plan.tier.short_name}</em></div>
        <div class="v">{money(plan.customer_cny, plan.tier)} <span style="font-size:12px;font-weight:400;color:var(--muted)">客户支出</span></div>
        <div class="s">升档加价 {money(plan.tier.surcharge_cny, plan.tier)} ＋ 改板工时 {hours:.1f} 小时。
        {joint_line(plan, a.baseline_a, a.lam)}</div>
      </div>
      <div class="opt">
        <div class="t"><span>客户最省的那条</span><em>不推荐</em></div>
        <div class="v">{money(cheapest.customer_cny, cheapest.tier)} <span style="font-size:12px;font-weight:400;color:var(--muted)">{cheapest.tier.short_name}</span></div>
        <div class="s">{'与推荐方案同价，但板厂侧成本更高。' if abs(delta_money) < 1 else f'比推荐方案少花 {money(delta_money, plan.tier)}，'}板厂侧要多付 {money(max(delta_factory, 0), cheapest.tier)} 的换线与良率成本 ——
        这笔钱不在报价单上，却真实存在。</div>
      </div>
    </div>"""
    else:
        money_block = ""

    # ---- 环节分布 ----
    sc = v.stage_counts()
    chips = "".join(f'<span class="chip">{k} <b>{sc.get(k, 0)}</b> 处</span>'
                    for k in ["制板", "钢网", "贴装", "拼板"])
    chips += f'<span class="chip">已解决 <b>{v.count("resolved")}</b> 处</span>'
    if v.count("waived"):
        chips += f'<span class="chip">已豁免 <b>{v.count("waived")}</b> 处</span>'

    revived = v.state_key == "waived"
    badge_sub = "下单结论" if not revived else "签字后放行"
    size = board.get("size_mm", [0, 0]) or [0, 0]

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>FabLoop 体检单 · {case}</title>
<style>{CSS}</style></head>
<body>
<div class="sheet">

  <div class="masthead">
    <div class="brand">FabLoop 板级体检单<span>制造闭环 Agent</span></div>
    <div class="meta">
      <b>{case}</b>　·　{board.get("layers", "?")} 层　·　{size[0]:.0f}×{size[1]:.0f} mm　·　{board.get("quantity", 5)} 片<br>
      {date.today().isoformat()}　·　检测采信官方 DFM 引擎
    </div>
  </div>

  <div class="verdict">
    <div class="badge-big {cls}">{v.state}<small>{badge_sub}</small></div>
    <div class="verdict-text">
      <div class="sentence">{vd.brief_sentence(v, plan if show_plan else None, cost, label=tier_label(plan.tier))}</div>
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
    <div class="cnt{' zero' if v.count('waived') == 0 else ''}"><div class="k">已签豁免</div><div class="n">{v.count('waived')}</div></div>
  </div>

  {money_block}

  {render_waiver_notice(a)}

  <h2{' class="mt"' if not money_block else ''}>最该看的这几条</h2>
  {render_items(v)}

  {render_actions(a, show_plan)}

  <div class="stages">{chips}</div>

  <div class="foot">
    <b>边界声明</b>　检测结论 100% 采信嘉立创 EDA 官方 <code>PCB_Dfm.checkDfm()</code>，本工具不新增、不删除任何违规项。
    金额与时长为量级估算，仅用于方案之间排序，实际以厂商报价为准。{tiers_note}
    金额标签：<b>{LABEL_PRICE}</b> 已附公开价目来源 / <b>{LABEL_ASSUME}</b> 工程假设或未附来源的估算 ——
    本页所有非零金额都带标签，<b>没有标签的金额不许进这张单子</b>。
    本单不构成可投产担保，最终判定以板厂 CAM 复核为准。完整数据分析见 <code>report.html</code> 与 <code>ledger.md</code>。
  </div>

</div>
</body></html>"""


def render(a: pl.Analysis, show_plan: bool = True, tiers_note: str = "") -> str:
    """给外部（CLI / 测试）用的入口：只渲染，不判断。"""
    return build_html(a, show_plan=show_plan, tiers_note=tiers_note)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成一页结论单（判断复用 pipeline.analyze）")
    ap.add_argument("--case", default="demo_3ph_motor", help="案例名或目录")
    ap.add_argument("--no-plan", action="store_true",
                    help="隐藏成本决策区块；结论仍与 CLI 完全一致")
    ap.add_argument("--no-waiver", action="store_true", help="忽略豁免簿（模拟未签字状态）")
    ap.add_argument("--waiver", help="指定豁免文件（默认用 case 目录下的 waiver.json）")
    ap.add_argument("--lam", type=float, default=pl.DEFAULT_LAM,
                    help="客户成本权重 λ（0=只看板厂，1=等权，越大越偏向客户）")
    ap.add_argument("--quantity", type=int, default=None, help="片数，覆盖 case 里的 board.quantity")
    ap.add_argument("--out", help="输出目录（默认 out/<case>）")
    args = ap.parse_args()

    case_dir = Path(args.case)
    if not case_dir.exists():
        case_dir = ROOT / "cases" / args.case
    if not case_dir.exists():
        print(f"错误：找不到 case 目录 {case_dir}", file=sys.stderr)
        return 2

    try:
        a = pl.analyze(case_dir, lam=args.lam,
                       waiver_path=args.waiver,
                       use_waivers=not args.no_waiver,
                       quantity=args.quantity)
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except pl.DfmUnavailable as exc:
        # 结论单的全部内容就是「放不放行」。没有官方判定时，
        # 渲染一张漂亮的一页纸比不给更危险 —— 它会被直接转发给采购。
        print(f"拒绝出结论单：{exc}", file=sys.stderr)
        print("  想看结构与载流部分可用：python tools/report.py --case "
              f"{case_dir.name}（第 9 节会标明「未判定」）。", file=sys.stderr)
        return 3

    note = "" if not args.no_waiver else "本次未采信任何豁免（--no-waiver）。"
    if a.waiver_source is not None and not a.book.error_free:
        note = "豁免文件有问题，本次未采信任何豁免。"

    html = render(a, show_plan=not args.no_plan, tiers_note=note)

    out = Path(args.out) if args.out else ROOT / "out" / a.case
    out.mkdir(parents=True, exist_ok=True)
    (out / "onepager.html").write_text(html, encoding="utf-8")

    v = a.verdict
    print(f"{v.state}　{v.score}/100（{v.grade}）")
    sentence = vd.brief_sentence(v, a.plan if not args.no_plan else None, a.cost,
                                 label=tier_label(a.plan.tier))
    print(f"  {sentence}")
    print(f"  必须改 {v.count('must_fix')}　建议改 {v.count('should_fix')}　"
          f"可不改 {v.count('can_ignore')}　已覆盖 {v.count('resolved')}　"
          f"已豁免 {v.count('waived')}")
    if a.book.source is not None and not a.book.error_free:
        print(f"  [!] 豁免文件有问题，未采信：{a.book.source}")
    for label, n in (("过期", len(a.match.expired)), ("失配", len(a.match.stale)),
                     ("升级", len(a.match.escalated)), ("板号不符", len(a.match.scope_skipped))):
        if n:
            print(f"  [!] {n} 条豁免{label}")
    print(f"[ok] {out / 'onepager.html'}")
    return 0


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/onepager.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
