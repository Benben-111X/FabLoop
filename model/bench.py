"""E6 打板实测对照：把「设计值 / 工具预测 / 实物实测」放在同一张表上判定。

为什么要有这一层
----------------
前面 E1~E5 的所有数字都是**从工程文件里读出来的**，没有一个被实物验证过。
读者没有理由相信「工具说 2.032 mm，板子上就真是 2.032 mm」。
这一层就是回答那个问题，而且回答方式必须可复核：

- 设计值：造板脚本里写死的常量（`design.json`），不是工具算的；
- 预测值：工具从工程里抽出来的（`extract.json`）；
- 实测值：卡尺/影像仪量出来的（`measurements.json`，人工填）。

三方一摆，两件事同时被验证：
  predicted ≈ design  → 抽取没跑偏（不需要打板就能验）
  measured  ≈ predicted → 工具的数字对应得上实物（要打板）

为什么还要判「量具够不够格」
----------------------------
本项目栽过一次同构的跟头：阻焊层 0.01 mm 被漏算，误差却仍在 1% 容差内，
于是「算错了，校验还放行」（NOTES_units.md）。判定阈值定得比量具分辨力还小，
结果一定是「全部合格」—— 那不是测量，是仪式。

所以每个测量项都要算 **TUR（test uncertainty ratio）= 判定阈值 / 量具不确定度**：

    TUR >= 4   可以判（量具不确定度只占阈值的 1/4 以下）
    2 <= TUR < 4   勉强可判，结论必须标注「边际」
    TUR < 2    判不了 —— 输出 `cannot_resolve`，不输出 `pass`

`cannot_resolve` 是这一层最重要的输出。它意味着「这个结论我不给」，
而不是「这个项目没问题」。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

# TUR 分档阈值
TUR_OK = 4.0
TUR_MARGINAL = 2.0


# --------------------------------------------------------------------------
# 量具
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Instrument:
    """一件量具。accuracy 指单次测量的不确定度（不是分辨力）。

    分辨力（resolution）只是「能读出几位」，accuracy 才是「读出来的数有多准」。
    两者混用是自制量具表最常见的错 —— 卡尺能读 0.01，但量 60 mm 时误差有 0.02。
    """
    key: str
    name: str
    resolution_mm: float
    accuracy_mm: float
    price_cny: float | None = None
    note: str = ""


# 价格是 2026-12 电商常见的量级，用于「这套对照要花多少钱」的估算，不作采购依据。
DEFAULT_INSTRUMENTS: dict[str, Instrument] = {
    "caliper": Instrument(
        "caliper", "数显卡尺 150 mm", 0.01, 0.02, 60,
        "量得动板框、板厚、安装孔；量不了 0.25 mm 的过孔和 0.15 mm 的环宽"),
    "pin_gauge": Instrument(
        "pin_gauge", "针规组（0.1 mm 步进）", 0.01, 0.01, 80,
        "量通孔直径最直接：能过 / 不能过就是判据，比卡尺量内孔可靠"),
    "micro": Instrument(
        "micro", "USB 数码显微镜 + 标尺校准", 0.005, 0.015, 120,
        "量走线宽度与过孔；环宽要在孔口正上方对焦，边缘判定带主观性"),
    "cross_section": Instrument(
        "cross_section", "切片 + 金相（破坏性）", 0.002, 0.005, None,
        "环宽（孔壁铜厚）的**唯一**可靠量法；要切板、灌胶、研磨、拍照，本次不做"),
}

# 各测量项的默认量具：取「够用里最便宜的那件」。
# 环宽默认给显微镜而不是切片 —— 明知它不够格，让它被判成 cannot_resolve，
# 比直接写「本次不测环宽」更有信息量：读者能看到「差多少才算够格」。
ITEM_INSTRUMENT = {
    "board_width": "caliper",
    "board_height": "caliper",
    "board_thickness": "caliper",
    "mount_hole_drill": "pin_gauge",
    "mount_hole_inset": "caliper",
    "trace_width": "micro",
    "via_drill": "micro",
    "ring": "micro",
}

# 判定阈值：工艺容差与「这项量到多少算一致」的取舍。
# 数值取向：板厂常规公差（±0.1 mm / ±10%）为下限，细结构按 10%~15% 名义值。
def tolerance_for(kind: str, nominal: float) -> tuple[float, str]:
    """-> (阈值 mm, 依据说明)。"""
    if kind in ("board_width", "board_height"):
        return max(0.10, 0.002 * abs(nominal)), "板厂外形公差常见 ±0.1 mm / ±0.2%"
    if kind == "board_thickness":
        return max(0.10, 0.10 * abs(nominal)), "板厚公差常见 ±10%"
    if kind == "mount_hole_drill":
        return max(0.05, 0.02 * abs(nominal)), "钻孔公差常见 ±0.05 mm"
    if kind == "mount_hole_inset":
        return max(0.10, 0.002 * abs(nominal)), "孔位公差常见 ±0.1 mm"
    if kind == "trace_width":
        return max(0.02, 0.10 * abs(nominal)), "线宽公差常见 ±10%"
    if kind == "via_drill":
        return max(0.03, 0.08 * abs(nominal)), "过孔钻孔公差常见 ±0.03 mm"
    if kind == "ring":
        return max(0.02, 0.15 * abs(nominal)), "环宽公差按 15% 名义值，下限 0.02 mm"
    return max(0.05, 0.05 * abs(nominal)), "未归类项按 5%"


# --------------------------------------------------------------------------
# 测量项
# --------------------------------------------------------------------------

@dataclass
class Item:
    key: str
    label: str
    kind: str
    design_mm: float | None
    predicted_mm: float | None
    tolerance_mm: float
    tolerance_basis: str
    instrument: Instrument
    note: str = ""

    @property
    def tur(self) -> float:
        if self.instrument.accuracy_mm <= 0:
            return math.inf
        return self.tolerance_mm / self.instrument.accuracy_mm


@dataclass
class Result:
    item: Item
    measured_mm: float | None
    n: int = 0
    dev_from_predicted: float | None = None
    dev_from_design: float | None = None
    verdict: str = "unresolved"     # pass / fail / unresolved / cannot_resolve
    reason: str = ""

    def as_dict(self) -> dict:
        i = self.item
        return {
            "key": i.key,
            "label": i.label,
            "design_mm": i.design_mm,
            "predicted_mm": i.predicted_mm,
            "measured_mm": self.measured_mm,
            "n": self.n,
            "dev_from_predicted_mm": _round(self.dev_from_predicted),
            "dev_from_design_mm": _round(self.dev_from_design),
            "tolerance_mm": i.tolerance_mm,
            "tur": _round(i.tur, 3),
            "instrument": i.instrument.key,
            "verdict": self.verdict,
            "reason": self.reason,
        }


def _round(v, n=4):
    return None if v is None else round(float(v), n)


# --------------------------------------------------------------------------
# 从抽取结果取预测值
# --------------------------------------------------------------------------

def _get(d: dict, *path, default=None):
    cur = d
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        elif isinstance(cur, (list, tuple)) and isinstance(p, int) and 0 <= p < len(cur):
            cur = cur[p]
        else:
            return default
    return cur


def _mean(vals: list[float]) -> float | None:
    vals = [v for v in vals if isinstance(v, (int, float))]
    return sum(vals) / len(vals) if vals else None


def build_items(extract_doc: dict, design_doc: dict,
                instruments: dict[str, Instrument] | None = None) -> list[Item]:
    """把一份 extract.json + 一份 design.json 变成待测清单。

    预测值一律取抽取结果（工具认为的实物），设计值一律取 design.json（造板时的意图）。
    任何一侧缺失就留 None —— 不拿另一侧顶替，否则「验证」就成了自证。
    """
    inst = dict(DEFAULT_INSTRUMENTS)
    inst.update(instruments or {})
    mech = extract_doc.get("mech") or {}
    outline = mech.get("outline") or {}
    holes = [h for h in (mech.get("holes") or []) if h.get("kind") == "mounting"]
    nets = {n.get("name"): n for n in (extract_doc.get("nets") or [])}

    items: list[Item] = []

    def add(key, label, kind, design, predicted, note=""):
        tol, basis = tolerance_for(kind, predicted if predicted is not None else (design or 0.0))
        items.append(Item(
            key=key, label=label, kind=kind,
            design_mm=design, predicted_mm=predicted,
            tolerance_mm=tol, tolerance_basis=basis,
            instrument=inst[ITEM_INSTRUMENT.get(kind, "caliper")],
            note=note,
        ))

    d_board = design_doc.get("board_mm") or [None, None]
    add("board_width", "板框宽", "board_width", d_board[0], outline.get("width_mm"))
    add("board_height", "板框高", "board_height", d_board[1], outline.get("height_mm"))
    add("board_thickness", "板厚", "board_thickness",
        design_doc.get("thickness_mm"), _get(extract_doc, "stackup", "_check", "total_mm"))

    d_hole = design_doc.get("mounting_holes") or {}
    add("mount_hole_drill", "安装孔孔径（4 孔均值）", "mount_hole_drill",
        d_hole.get("drill_mm"), _mean([h.get("drill_mm") for h in holes]),
        note=f"{len(holes)} 孔" if holes else "未抽到安装孔")
    # 到板边：孔心到**最近**那条板边的距离（不是 min(x, y) —— 那会把右上角的孔
    # 算成 x 与 y 里较小的那个，得到 5 mm 而实际离右边 5 mm、离下边 45 mm 的荒谬值）。
    bw = outline.get("width_mm")
    bh = outline.get("height_mm")

    def _nearest_edge(h):
        x, y = h.get("x_mm"), h.get("y_mm")
        if x is None or y is None or bw is None or bh is None:
            return None
        return min(x, bw - x, y, bh - y)

    add("mount_hole_inset", "安装孔心到最近板边（4 孔均值）", "mount_hole_inset",
        d_hole.get("inset_mm"), _mean([_nearest_edge(h) for h in holes]))

    for net, w in (design_doc.get("traces") or {}).items():
        add(f"trace_width_{net}", f"{net} 线宽", "trace_width",
            w, _get(nets, net, "min_width_mm", default=None))

    for net, spec in (design_doc.get("vias") or {}).items():
        add(f"via_drill_{net}", f"{net} 过孔钻孔", "via_drill",
            spec.get("drill_mm"), _get(nets, net, "via_drill_mm", default=None))
        add(f"ring_{net}", f"{net} 过孔环宽", "ring",
            spec.get("ring_mm"), _get(nets, net, "min_ring_mm", default=None),
            note="（盘径-孔径）/2")

    return items


# --------------------------------------------------------------------------
# 判定
# --------------------------------------------------------------------------

def judge(item: Item, measured_mm: float | None, n: int = 0,
          instrument_key: str | None = None) -> Result:
    """单条判定。量具不够格时**不给 pass**，这是本模块的核心纪律。"""
    it = item
    if instrument_key and instrument_key != it.instrument.key:
        base = DEFAULT_INSTRUMENTS.get(instrument_key)
        if base:
            it = Item(it.key, it.label, it.kind, it.design_mm, it.predicted_mm,
                      it.tolerance_mm, it.tolerance_basis, base, it.note)
    r = Result(item=it, measured_mm=measured_mm, n=n)

    if measured_mm is None:
        r.verdict = "unresolved"
        r.reason = "未测：实物到货后补填 measurements.json" if it.predicted_mm is not None \
            else "未测，且工具也没预测出这项"
        return r

    if it.predicted_mm is None:
        r.verdict = "cannot_resolve"
        r.reason = "工具有实测值但缺预测值，无从对照（多半是抽取没覆盖该项）"
        return r

    r.dev_from_predicted = measured_mm - it.predicted_mm
    if it.design_mm is not None:
        r.dev_from_design = measured_mm - it.design_mm

    tur = it.tur
    within = abs(r.dev_from_predicted) <= it.tolerance_mm
    if tur < TUR_MARGINAL:
        r.verdict = "cannot_resolve"
        r.reason = (f"量具不够格：{it.instrument.name} 不确定度 ±{it.instrument.accuracy_mm} mm，"
                    f"判定阈值 {it.tolerance_mm} mm，TUR={tur:.2f} < {TUR_MARGINAL:g}。"
                    f"偏差 {r.dev_from_predicted:+.4f} mm 落在量具噪声里，"
                    f"合格与否都不能由它判定" + ("（需切片）" if it.kind == "ring" else ""))
        return r

    if not within:
        r.verdict = "fail"
        r.reason = (f"实测与预测差 {r.dev_from_predicted:+.4f} mm，超阈值 {it.tolerance_mm} mm")
        if it.design_mm is not None:
            r.reason += f"；与设计值差 {r.dev_from_design:+.4f} mm"
        return r

    r.verdict = "pass"
    r.reason = f"差 {r.dev_from_predicted:+.4f} mm，在阈值 {it.tolerance_mm} mm 内"
    if tur < TUR_OK:
        r.reason += f"；但 TUR={tur:.2f} 属边际，结论不宜单独引用"
    return r


def compare(items: list[Item], measurements: dict) -> list[Result]:
    """measurements['values'][key] = {value_mm, instrument?, n?}"""
    values = (measurements or {}).get("values") or {}
    out = []
    for it in items:
        rec = values.get(it.key)
        if isinstance(rec, dict):
            out.append(judge(it, rec.get("value_mm"), int(rec.get("n") or 1),
                             rec.get("instrument")))
        elif isinstance(rec, (int, float)):
            out.append(judge(it, float(rec), 1))
        else:
            out.append(judge(it, None, 0))
    return out


@dataclass
class Summary:
    counts: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """有 fail 就是不过；有 cannot_resolve 不算过 —— 但也不算失败，是「没结论」。"""
        return self.counts.get("fail", 0) == 0

    @property
    def conclusive(self) -> bool:
        return self.counts.get("unresolved", 0) == 0 and self.counts.get("cannot_resolve", 0) == 0


def summarize(results: list[Result]) -> Summary:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.verdict] = counts.get(r.verdict, 0) + 1
    return Summary(counts)


# --------------------------------------------------------------------------
# 单一变量证明：两块板的抽取结果逐字段比对
# --------------------------------------------------------------------------

# 这些字段必然不同，且与「设计差异」无关：它们是身份信息。
IDENTITY_PATHS = {"board.boardName", "board.pcbName", "board.pcbUuid"}


def flatten(obj, prefix: str = "") -> dict:
    out: dict = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else k))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = obj
    return out


def pair_diff(extract_a: dict, extract_b: dict) -> list[dict]:
    """返回 A/B 抽取结果的全部差异，并标注是否只是身份字段。

    用途：`单一变量` 这句话不能靠嘴保证。535 个字段里哪 15 个不同、
    每个不同的原因是什么，列出来才叫证明。
    """
    fa, fb = flatten(extract_a), flatten(extract_b)
    diffs = []
    for k in sorted(set(fa) | set(fb)):
        va, vb = fa.get(k, "<missing>"), fb.get(k, "<missing>")
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)) \
                and not isinstance(va, bool) and not isinstance(vb, bool):
            if abs(float(va) - float(vb)) < 1e-9:
                continue
        elif va == vb:
            continue
        root = k.split("[")[0]
        diffs.append({
            "path": k,
            "a": va,
            "b": vb,
            "identity": root in IDENTITY_PATHS,
        })
    return diffs


# --------------------------------------------------------------------------
# 官方判定对照：我们的预检 vs 板厂下单页的 DFM
# --------------------------------------------------------------------------

@dataclass
class OfficialCheck:
    """一次「板厂怎么说」的记录。"""
    checked: bool
    ours_flagged: bool
    theirs_flagged: bool
    verdict: str            # agree_flag / agree_clear / false_positive / false_negative / unknown
    reason: str = ""


def compare_official(extract_doc: dict, official_doc: dict | None) -> OfficialCheck:
    """把我们的预检和板厂 DFM 的结论摆在一起。

    这是 E5 拿不到官方引擎之后**唯一**能做的官方对照：`checkDfm` 在本机构建上
    跑不了，但板厂的下单页会真的跑。四种结果里最要紧的是 `false_negative`
    —— 我们没拦、板厂拦了，那说明预检漏报，比误报严重得多。
    """
    doc = official_doc or {}
    if not doc.get("checked_at"):
        return OfficialCheck(False, bool(_precheck(extract_doc)), False, "unknown",
                             "还没做：把 Gerber 传到下单页，把结论记进 dfm_official.json")

    ours = bool(_precheck(extract_doc))
    theirs = bool(doc.get("flagged"))
    if ours and theirs:
        return OfficialCheck(True, ours, theirs, "agree_flag",
                             "双方都拦了：预检方向对")
    if not ours and not theirs:
        return OfficialCheck(True, ours, theirs, "agree_clear",
                             "双方都没拦：这块板按两边的判据都干净")
    if ours and not theirs:
        return OfficialCheck(True, ours, theirs, "false_positive",
                             "我们拦了、板厂没拦：预检偏保守（或板厂不按这个判）")
    return OfficialCheck(True, ours, theirs, "false_negative",
                         "**板厂拦了我们没拦**：预检漏报，要补规则")


def _precheck(extract_doc: dict) -> list:
    return _get(extract_doc, "dfm", "precheck", default=None) or []


OFFICIAL_LABEL = {
    "agree_flag": "一致（都拦）",
    "agree_clear": "一致（都不拦）",
    "false_positive": "误报（我们拦、板厂不拦）",
    "false_negative": "**漏报（板厂拦、我们没拦）**",
    "unknown": "未做",
}


# --------------------------------------------------------------------------
# 渲染
# --------------------------------------------------------------------------

VERDICT_LABEL = {
    "pass": "通过",
    "fail": "**不一致**",
    "unresolved": "未测",
    "cannot_resolve": "无法判定",
}


def _fmt(v, n=4, dash="—"):
    return dash if v is None else f"{v:.{n}f}"


def to_markdown(results: list[Result], title: str = "打板实测对照") -> str:
    s = summarize(results)
    L = [f"## {title}", ""]
    L.append("| 项 | 设计 | 工具预测 | 实测 | 实测-预测 | 阈值 | TUR | 判定 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for r in results:
        it = r.item
        L.append("| {label} | {d} | {p} | {m} | {dev} | {tol} | {tur} | {v} |".format(
            label=it.label,
            d=_fmt(it.design_mm), p=_fmt(it.predicted_mm), m=_fmt(r.measured_mm),
            dev=("—" if r.dev_from_predicted is None else f"{r.dev_from_predicted:+.4f}"),
            tol=f"{it.tolerance_mm:.3f}",
            tur=("∞" if math.isinf(it.tur) else f"{it.tur:.2f}"),
            v=VERDICT_LABEL.get(r.verdict, r.verdict)))
    L.append("")
    L.append(f"合计 {len(results)} 项：" + "，".join(
        f"{VERDICT_LABEL.get(k, k)} {v} 项" for k, v in sorted(s.counts.items())))
    if not s.conclusive:
        L.append("")
        L.append("> **本表不是放行结论。** 有「未测」或「无法判定」项时，"
                 "它只说明「这些项我们还没给出答案」，不说明板子合格。")
    L.append("")
    reasons = [r for r in results if r.verdict in ("fail", "cannot_resolve")]
    if reasons:
        L.append("### 逐条说明")
        L.append("")
        for r in reasons:
            L.append(f"- **{r.item.label}**（{VERDICT_LABEL.get(r.verdict)}）：{r.reason}")
        L.append("")
    return "\n".join(L)


def load_json(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
