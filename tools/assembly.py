"""二维器件干涉检查 / 2D placement collision

读 `tools/components.py export` 产出的 `components.json`（器件 + 焊盘原始载荷），
算每个器件的焊盘包络，找出三类二维问题：

    overlap  两个器件的焊盘包络相交（同面）
    hole     器件压住安装孔（孔心落在包络内）
    outside  器件焊盘包络超出板框（需给 --case 或 --outline）

**不做的**：三维高度干涉、器件本体（丝印外框）干涉、外壳配合。载荷里只有焊盘
几何，没有高度与本体外框 —— 所以这里的结论只能是「疑似，需人工确认」。

用法：
    python tools/assembly.py --case cases/demo_3ph_motor      # 用该案例自己的 components.json
    python tools/assembly.py --payload out/board/components.json            # 只查器件互压
    python tools/assembly.py --payload out/board/components.json \
        --outline 0,0,60,40 --holes out/board/holes.json                   # 加查压孔与出界

**几何必须同源**：载荷来自 A 板、板框来自 B 板，坐标原点不同，会把所有器件
判成「出界」。所以 `--case` 只认该案例目录下的 `components.json`，不接受
「案例 A 的板框 + 案例 B 的载荷」。

退出码：
    0  检查完成（conflicts 不影响退出码，避免把「疑似」当「不合格」）
    1  --gate 且存在 conflict
    2  用法/输入错误
    3  载荷不足以计算（没有器件或焊盘），不写产物
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model import assembly as asm  # noqa: E402

EXIT_OK, EXIT_GATE, EXIT_USAGE, EXIT_NO_DATA = 0, 1, 2, 3


def _case_geometry(case_dir: Path) -> tuple[list[dict], tuple[float, float, float, float] | None, str]:
    """从案例的 extract.json 取孔位与板框；读取失败就返回空，不猜。

    板框的起算点交给 ``model.assembly.outline_from_mech``：没有 bbox 时它会给
    「按 (0,0) 起算」的假设说明，由调用方打进产物 —— 悄悄假设比不查更糟。
    """
    try:
        ext = json.loads((case_dir / "extract.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], None, "案例缺 extract.json，压孔与出界检查未做"
    mech = ext.get("mech") or {}
    holes = [h for h in (mech.get("holes") or []) if isinstance(h, dict)]
    outline, note = asm.outline_from_mech(mech)
    return holes, outline, note


def main() -> int:
    ap = argparse.ArgumentParser(description="二维器件干涉检查（焊盘包络，不含 3D）")
    ap.add_argument("--case", help="案例目录/名字；用它自己的 components.json 与几何")
    ap.add_argument("--payload", help="components.json（不给 --case 时必填）")
    ap.add_argument("--outline", help="板框 x0,y0,x1,y1（mm）；给 --case 时自动取")
    ap.add_argument("--holes", help="孔位 JSON（列表，含 x/y/drill）；给 --case 时自动取")
    ap.add_argument("--out", help="输出目录（默认与 payload 同目录）")
    ap.add_argument("--gate", action="store_true", help="有疑似干涉时返回退出码 1")
    ap.add_argument("--json", action="store_true", help="把结果打到 stdout")
    args = ap.parse_args()

    holes: list[dict] = []
    outline: tuple[float, float, float, float] | None = None
    payload_path: Path | None = None
    out_dir: Path | None = None
    geom_note = ""

    if args.case:
        case_dir = Path(args.case)
        if not case_dir.exists():
            case_dir = ROOT / "cases" / args.case
        if not case_dir.exists():
            print(f"错误：找不到案例 {args.case}", file=sys.stderr)
            return EXIT_USAGE
        # 几何只从这一块板取：同一案例的载荷 + 同一案例的孔位与板框
        payload_path = case_dir / "components.json"
        if args.payload:
            print("错误：--case 与 --payload 不能同时给 —— 混用两块板的坐标会把所有器件"
                  "判成出界。请只用其中一个。", file=sys.stderr)
            return EXIT_USAGE
        if not payload_path.exists():
            print(f"错误：{case_dir.name} 没有 components.json。"
                  f"先跑 python tools/components.py export --project <*.eprj3> "
                  f"--out {case_dir}", file=sys.stderr)
            return EXIT_USAGE
        holes, outline, geom_note = _case_geometry(case_dir)
        out_dir = case_dir
    else:
        if not args.payload:
            print("错误：需要 --case 或 --payload", file=sys.stderr)
            return EXIT_USAGE
        payload_path = Path(args.payload)
        out_dir = Path(args.out) if args.out else payload_path.parent

    if args.outline:
        try:
            ox = [float(x) for x in args.outline.replace("，", ",").split(",")]
            if len(ox) != 4:
                raise ValueError
            outline = (ox[0], ox[1], ox[2], ox[3])
        except ValueError:
            print("错误：--outline 需要四个数 x0,y0,x1,y1（mm）", file=sys.stderr)
            return EXIT_USAGE

    if args.holes:
        try:
            raw = json.loads(Path(args.holes).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"错误：读不了孔位文件 {args.holes}：{exc}", file=sys.stderr)
            return EXIT_USAGE
        holes = [h for h in raw if isinstance(h, dict)] if isinstance(raw, list) else []

    try:
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"错误：读不了载荷 {payload_path}：{exc}", file=sys.stderr)
        return EXIT_USAGE

    doc = asm.analyze(payload, holes=holes, outline=outline)
    if not doc["available"]:
        print(f"无法检查：{doc['reason']}", file=sys.stderr)
        print("（不写产物：空结果看起来像「没有干涉」，其实是没读到数据）", file=sys.stderr)
        return EXIT_NO_DATA

    # 板框起算点是假设时，必须写进产物，而不是只打在终端上
    if geom_note:
        doc["warnings"].append(geom_note)

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "assembly.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(f"二维器件干涉（焊盘包络）· {len(doc['boxes'])} 个器件 · "
              f"{len(doc['conflicts'])} 处疑似")
        for c in doc["conflicts"]:
            print(f"  ! {c['kind']}  {c['detail']}")
        # 边界必须打在终端上：只看这一屏的人不该以为三维也查过了
        print("  边界：只算焊盘包络，不含三维高度/外壳干涉")
        for w in doc["warnings"]:
            print(f"  [提醒] {w}")
        print(f"[ok] {path}")

    if args.gate and doc["conflicts"]:
        return EXIT_GATE
    return EXIT_OK


if __name__ == "__main__":
    try:
        from tools.console import ensure_utf8
    except ImportError:                       # python tools/assembly.py
        from console import ensure_utf8
    ensure_utf8()
    raise SystemExit(main())
