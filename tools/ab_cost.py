"""A/B 两块板的成本对照：同一条越界，走「升档」还是走「改版图」。

为什么单独一个脚本
------------------
「改版图比升档便宜」这句话如果由我写数字，读者只能选择信或不信。
交给 `model/factory_ledger.py` 算，参数在 `data/process_tiers.json` 里逐项可查，
读者可以自己改一个价再跑 —— 这才叫可复核。

两条路线的定义（与 PLAN.md 的爆点一致）：

  A 版（原样）  版图不动，选一个能覆盖 0.127 mm 环宽的档位 -> 加价、加换线、掉良率
  B 版（改版图）留在标准档，把 N12 过孔盘从 20 mil 改到 22 mil -> 只花工时的钱

输出是一张对照表 + 一行结论。不做推荐，因为「值不值」还取决于批量与工期。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import factory_ledger as fl  # noqa: E402

TIERS = ROOT / "data" / "process_tiers.json"


def ring_violation(measured_mm: float, required_mm: float,
                   repair_hours: float) -> fl.Violation:
    """把 E5 预检命中的那条变成一条可定价的违例。

    severity 取 `notice`：环宽 0.003 mm 的越界不会立刻报废，但它确实在标准档能力之外。
    repair_hours 是「打开工程、改一个焊盘、重跑检查」的工时估计 —— 这是假设，不是实测。
    """
    return fl.Violation(
        id="ring_N12",
        rule="AnnularRing",
        severity="notice",
        rule_label="过孔环宽偏小",
        capability_key="annular_ring_mm",
        measured_mm=measured_mm,
        required_mm=required_mm,
        repair_hours=repair_hours,
        human=f"N12 过孔环宽 {measured_mm:.3f} mm，低于标准档 {required_mm:.3f} mm",
        if_ignored="板厂工程复核可能退回，或按最小环宽调整孔径",
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A/B 两块板的成本对照")
    ap.add_argument("--measured", type=float, default=0.127, help="环宽实测值 mm")
    ap.add_argument("--required", type=float, default=0.13, help="标准档下限 mm")
    ap.add_argument("--repair-hours", type=float, default=0.2,
                    help="改一个过孔盘的工时（假设值，默认 0.2 h = 12 min）")
    ap.add_argument("--markdown", action="store_true", help="输出 Markdown 表")
    args = ap.parse_args(argv)

    tiers = fl.load_tiers(TIERS)
    cost = fl.CostModel()
    v = ring_violation(args.measured, args.required, args.repair_hours)

    upgrade = fl.baseline_all_upgrade([v], tiers, cost)
    repair = fl.baseline_all_repair([v], tiers, cost)

    rows = []
    for p in (repair, upgrade):
        rows.append({
            "route": "B 改版图" if p is repair else "A 升档",
            "plan": p,
            "tier": p.tier.short_name,
            "surcharge": p.tier.surcharge_cny,
            "overhead": p.factory_overhead_cny,
            "customer": p.customer_cny,
            "factory": p.factory_cny,
            "joint": p.joint(),
            "hours": p.hours(cost),
            "lead": p.tier.lead_time_days,
            "yield": p.tier.yield_delta_pp,
        })

    delta = rows[1]["joint"] - rows[0]["joint"]
    if args.markdown:
        print("| 路线 | 档位 | 加价 | 板厂一次性 | 客户侧 | 板厂侧 | 联合 | 工时 | 工期 | 良率 |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for r in rows:
            print(f"| **{r['route']}** | {r['tier']} | ¥{r['surcharge']:.0f} | "
                  f"¥{r['overhead']:.0f} | ¥{r['customer']:.0f} | ¥{r['factory']:.0f} | "
                  f"¥{r['joint']:.0f} | {r['hours']:.2f} h | "
                  f"{r['lead']:+.1f} d | {r['yield']:+.1f} pp |")
        print()
        print(f"联合成本差：A 比 B 贵 **¥{delta:.0f}**"
              f"（A ¥{rows[1]['joint']:.0f} / B ¥{rows[0]['joint']:.0f}）。")
    else:
        for r in rows:
            print(f"{r['route']:<8} 档位={r['tier']:<28} 加价=¥{r['surcharge']:.0f} "
                  f"一次性=¥{r['overhead']:.0f} 客户=¥{r['customer']:.0f} "
                  f"板厂=¥{r['factory']:.0f} 联合=¥{r['joint']:.0f}")
        print(f"\n联合成本差：A 比 B 贵 ¥{delta:.0f}")
    return 0


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/ab_cost.py
        from console import ensure_utf8
    ensure_utf8()
    sys.exit(main())
