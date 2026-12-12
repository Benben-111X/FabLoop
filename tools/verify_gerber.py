"""Gerber 文件级反算：不打板也能验的事，和只有打板才能验的事，分开。

为什么要有这个工具：

`bench.py` 的实测列只能由板子来填，谁都不许猜。但「导出的 Gerber 到底写了什么」
这件事**不需要板子**——文件就在那里，可以逐字节读出来。两者混为一谈，
就会得出「反正没板子，什么也验不了」的错误结论，或者更糟：拿设计常量冒充实测值。

本工具只做后一半，且明确标注来源为 `[文件]`：

1. 解析 Gerber 孔径表（`%ADD..%`）与每支药水的实际用量（D01 画线 / D03 闪光）
2. 解析钻孔文件（`TxxC..`）的孔径与实际孔数
3. 与 `design.json` 的常量逐个对照：设计值是否**真的**进了文件，数量对不对
4. A/B 两版按「实际绘制」比对，未使用的孔径定义单独列出——
   否则一个空定义就能把「单一变量」的说辞搞脏

用法：
    python tools/verify_gerber.py --a out/order/xxx_A_gerber.zip --case cases/ab_asis
    python tools/verify_gerber.py --a A.zip --b B.zip --case cases/ab_asis

退出码：0 全部对上 / 1 有对不上的项 / 2 用法或文件错误
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import sys
import zipfile

# %ADD20C,0.508*%   /  %ADD11R,6.49986X5.99948*%
_APERTURE = re.compile(r"%ADD(\d+)([A-Z]+),([0-9.X]+)\*%")
# G54D20* 或 D20*
_SELECT = re.compile(r"^(?:G54)?D(\d+)\*$")
# 坐标行：可带 D01/D02/D03
_DRAW = re.compile(r"D0[123]\*?$")
_DRILL_TOOL = re.compile(r"^T(\d+)C([0-9.]+)$")

TOP_LAYER = "Gerber_TopLayer.GTL"
DRILL_VIA = "Drill_PTH_Through_Via.DRL"
DRILL_NPTH = "Drill_NPTH_Through.DRL"


class GerberError(Exception):
    pass


def parse_apertures(text: str) -> dict[str, tuple[str, str]]:
    """孔径号 -> (形状, 尺寸串)。尺寸串保留原文，避免浮点来回折腾。"""
    out: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        m = _APERTURE.search(line)
        if m:
            out[m.group(1)] = (m.group(2), m.group(3))
    return out


def count_usage(text: str) -> dict[str, dict[str, int]]:
    """孔径号 -> {flash, draw, move}。D03 是放盘，D01 是画线，D02 是空走。

    区分这两者很重要：走线用的孔径一个闪光都没有，
    只数 D03 会把 2.032 mm 的电源线误判成「未使用定义」。
    """
    usage: dict[str, dict[str, int]] = collections.defaultdict(
        lambda: {"flash": 0, "draw": 0, "move": 0}
    )
    cur: str | None = None
    for line in text.splitlines():
        s = line.strip()
        m = _SELECT.match(s)
        if m:
            cur = m.group(1)
            continue
        if cur is None or not _DRAW.search(s):
            continue
        if "D03" in s:
            usage[cur]["flash"] += 1
        elif "D01" in s:
            usage[cur]["draw"] += 1
        elif "D02" in s:
            usage[cur]["move"] += 1
    return dict(usage)


def parse_drill(text: str) -> dict[str, tuple[float, int]]:
    """刀号 -> (孔径 mm, 孔数)。"""
    dia: dict[str, float] = {}
    hits: collections.Counter[str] = collections.Counter()
    cur: str | None = None
    for line in text.splitlines():
        s = line.strip()
        m = _DRILL_TOOL.match(s)
        if m:
            dia[m.group(1)] = float(m.group(2))
            continue
        if re.match(r"^T\d+$", s):
            cur = s[1:]
            continue
        if cur and s.startswith("X") and "Y" in s:
            hits[cur] += 1
    return {k: (dia[k], hits[k]) for k in dia if hits[k]}


def read_member(zip_path: pathlib.Path, name: str) -> str:
    try:
        with zipfile.ZipFile(zip_path) as z:
            if name not in z.namelist():
                raise GerberError(f"{zip_path.name} 里没有 {name}")
            return z.read(name).decode("utf-8", errors="replace")
    except zipfile.BadZipFile as exc:
        raise GerberError(f"{zip_path} 不是有效的 zip：{exc}") from exc


def inventories(zip_path: pathlib.Path) -> dict:
    """一份 Gerber 包的「实际绘制」清单。"""
    ap = parse_apertures(read_member(zip_path, TOP_LAYER))
    use = count_usage(read_member(zip_path, TOP_LAYER))
    drawn, unused = {}, {}
    for code, (shape, size) in ap.items():
        u = use.get(code, {"flash": 0, "draw": 0, "move": 0})
        if u["flash"] or u["draw"]:
            drawn[(shape, size)] = {"code": code, "count": u["flash"] + u["draw"]}
        else:
            unused[(shape, size)] = code
    return {
        "apertures": ap,
        "drawn": drawn,
        "unused": unused,
        "via_drills": parse_drill(read_member(zip_path, DRILL_VIA)),
        "npth_drills": parse_drill(read_member(zip_path, DRILL_NPTH)),
    }


def _mm(s: str) -> float:
    """尺寸串（可能是 6.49986X5.99948）取最大边，用于和设计值比直径。"""
    return max(float(x) for x in s.split("X"))


def expected_from_design(design: dict) -> list[tuple[str, float, str]]:
    """从 design.json 推出「文件里应该出现什么」。"""
    exp: list[tuple[str, float, str]] = []
    for name, v in (design.get("vias") or {}).items():
        pad = round(v["drill_mm"] + 2 * v["ring_mm"], 4)
        exp.append(("C", pad, f"{name} 焊盘 = 孔 {v['drill_mm']} + 2×环 {v['ring_mm']}"))
        exp.append(("DRL", v["drill_mm"], f"{name} 过孔钻孔"))
    for name, w in (design.get("traces") or {}).items():
        exp.append(("C", w, f"{name} 线宽"))
    mh = design.get("mounting_holes") or {}
    if mh:
        exp.append(("DRL", mh["drill_mm"], f"安装孔钻孔 ×{mh.get('count')}"))
        if mh.get("pad_mm"):
            exp.append(("C", mh["pad_mm"], f"安装孔焊盘 ×{mh.get('count')}"))
    return exp


def check_against_design(inv: dict, design: dict, tol: float = 0.0015) -> list[str]:
    """返回对不上的项（空列表 = 全对）。只判「在不在」，不复算工艺。"""
    copper = {_mm(sz) for (shape, sz) in inv["drawn"] if shape == "C"}
    drills = {d for (d, _n) in inv["via_drills"].values()}
    drills |= {d for (d, _n) in inv["npth_drills"].values()}
    missing: list[str] = []
    for kind, val, desc in expected_from_design(design):
        pool = drills if kind == "DRL" else copper
        if not any(abs(val - x) <= tol for x in pool):
            missing.append(f"{desc}：文件里找不到 {val} mm")
    return missing


def diff_drawn(a: dict, b: dict) -> tuple[list[str], int]:
    """按实际绘制比对两版。返回 (说明行, 变更处数)。

    一个尺寸消失、另一个尺寸出现，是**一处替换**而不是两处差异——
    否则「改了一个盘径」会被报成「两处不符」，把单一变量误判成不成立。
    """
    ka, kb = set(a["drawn"]), set(b["drawn"])
    common = ka & kb
    only_a = sorted(ka - kb, key=lambda t: (t[0], _mm(t[1])))
    only_b = sorted(kb - ka, key=lambda t: (t[0], _mm(t[1])))
    changed = [
        k for k in sorted(common, key=lambda t: (t[0], _mm(t[1])))
        if a["drawn"][k]["count"] != b["drawn"][k]["count"]
    ]

    lines: list[str] = []
    for k in changed:
        ca, cb = a["drawn"][k]["count"], b["drawn"][k]["count"]
        lines.append(f"{k[0]} {k[1]} mm 的用量 {ca} → {cb}")

    n = len(changed)
    if only_a or only_b:
        n += max(len(only_a), len(only_b))
        if len(only_a) == len(only_b):
            pa = "、".join(f"{s} {z}" for s, z in only_a)
            pb = "、".join(f"{s} {z}" for s, z in only_b)
            lines.append(f"替换：A 的 [{pa}] → B 的 [{pb}]")
        else:
            for k in only_a:
                lines.append(f"{k[0]} {k[1]} mm 只在 A 出现（{a['drawn'][k]['count']} 处）")
            for k in only_b:
                lines.append(f"{k[0]} {k[1]} mm 只在 B 出现（{b['drawn'][k]['count']} 处）")
    return lines, n


def render(inv: dict, title: str) -> list[str]:
    out = [f"## {title}", "", "| 孔径 | 形状 | 尺寸 mm | 实际用量 |", "|---|---|---|---|"]
    for (shape, size), v in sorted(inv["drawn"].items(), key=lambda kv: _mm(kv[0][1])):
        out.append(f"| D{v['code']} | {shape} | {size} | {v['count']} |")
    if inv["unused"]:
        names = "、".join(f"{s} {sz}" for (s, sz) in inv["unused"])
        out += ["", f"> 未使用的孔径定义（不影响图形，但会让文件比对出现假差异）：{names}"]
    if inv["via_drills"] or inv["npth_drills"]:
        out += ["", "| 钻孔 | 孔径 mm | 孔数 |", "|---|---|---|"]
        for label, group in (("过孔", inv["via_drills"]), ("NPTH", inv["npth_drills"])):
            for d, n in sorted(group.values()):
                out.append(f"| {label} | {d} | {n} |")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gerber 文件级反算（来源标注 [文件]，不是实测）")
    ap.add_argument("--a", required=True, type=pathlib.Path, help="A 版 zip")
    ap.add_argument("--b", type=pathlib.Path, help="B 版 zip（给了就做单一变量比对）")
    ap.add_argument("--case", type=pathlib.Path, help="对照用的 cases/<case>（读 design.json）")
    args = ap.parse_args(argv)

    try:
        inv_a = inventories(args.a)
        inv_b = inventories(args.b) if args.b else None
    except GerberError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    print("# Gerber 文件级反算")
    print()
    print("> 来源标注 `[文件]`：读的是 Gerber 里写的内容，**不是**实测值，不能替代打板量测。")
    print()
    print("\n".join(render(inv_a, f"A 版 {args.a.name}")))
    if inv_b:
        print()
        print("\n".join(render(inv_b, f"B 版 {args.b.name}")))

    bad = 0
    design_path = args.case / "design.json" if args.case else None
    if design_path and design_path.exists():
        design = json.loads(design_path.read_text(encoding="utf-8"))
        missing = check_against_design(inv_a, design)
        print()
        print("## 与 design.json 的对照（A 版）")
        print()
        if missing:
            bad += len(missing)
            for m in missing:
                print(f"- ✗ {m}")
        else:
            print("- ✓ 设计里的每个线宽/盘径/钻孔都在文件里找到了同值同源的实例")

    if inv_b:
        print()
        print("## 单一变量比对（只比实际绘制）")
        print()
        d, n = diff_drawn(inv_a, inv_b)
        if n == 0:
            print("- 两版实际绘制完全相同（这本身就不该发生，A 版应该是被拦的那版）")
            bad += 1
        elif n == 1:
            for line in d:
                print(f"- {line}")
            print("- ✓ 恰好 1 处变更，满足「单一变量」")
        else:
            bad += n - 1
            for line in d:
                print(f"- {line}")
            print(f"- ✗ 共 {n} 处变更，超过 1 处即不满足「单一变量」")

    print()
    print("**这个结果不能写进实测列。** 它只说明导出的文件是什么样，",
          "板子做出来偏不偏仍要靠量。")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
