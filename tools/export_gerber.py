"""把工程里每一块板的制板文件（Gerber）导出来，落成可上传的 zip。

为什么要这个脚本
----------------
`PCB_ManufactureData.getGerberFile()` 能生成 Gerber，但独立脚本**没有写盘权限**
（`sys_FileSystem.saveFileToFileSystem` 一律抛「未启用扩展和独立脚本的外部交互权限」）。
所以走三步：平台生成 File -> 读出字节 -> base64 带回 -> 本地落盘。
落盘后校验 zip 结构与 CRC —— 通道再绕，结论仍要可复核。

用法：
    python tools/export_gerber.py --project <路径.eprj3> --out-dir out/order
    python tools/export_gerber.py --session <uuid> --out-dir out/order
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PAYLOAD = ROOT / "tools" / "e6_export_gerber.js"
sys.path.insert(0, str(ROOT / "tools"))
from extract import _clean_stdout, lceda_bin, open_session   # noqa: E402


def invoke(binary: str, session: str, timeout_ms: int = 180000) -> dict:
    cmd = [binary, "invoke", "--session", session,
           "--code-file", str(PAYLOAD), "--timeout", str(timeout_ms)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    outer = json.loads(_clean_stdout(proc.stdout))
    return outer.get("value") if isinstance(outer.get("value"), dict) else outer


def open_board(binary: str, session: str, name: str) -> dict:
    """按板名切到目标板：导出的是「当前打开的文档」，不切就会导错板。"""
    src = (ROOT / "tools" / "open_board.js").read_text(encoding="utf-8")
    tmp = ROOT / "out" / "order" / f"_open_{name}.js"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(src.replace("const TARGET = 'A_ASIS';", f"const TARGET = '{name}';"),
                   encoding="utf-8")
    cmd = [binary, "invoke", "--session", session, "--code-file", str(tmp), "--timeout", "90000"]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    outer = json.loads(_clean_stdout(proc.stdout))
    tmp.unlink(missing_ok=True)
    return outer.get("value") or outer


def list_boards(binary: str, session: str) -> list[str]:
    src = """const bs = await eda.dmt_Board.getAllBoardsInfo() || [];
return { boards: bs.map(b => b && b.name) };"""
    tmp = ROOT / "out" / "order" / "_list_boards.js"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(src, encoding="utf-8")
    cmd = [binary, "invoke", "--session", session, "--code-file", str(tmp), "--timeout", "60000"]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    outer = json.loads(_clean_stdout(proc.stdout))
    tmp.unlink(missing_ok=True)
    val = outer.get("value") or outer
    return [b for b in (val.get("boards") or []) if b]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="导出工程内每块板的 Gerber zip")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--project", help="本地 .eprj3 路径（自动起无头会话）")
    src.add_argument("--session", help="复用已存在的会话 uuid")
    ap.add_argument("--out-dir", default="out/order")
    ap.add_argument("--boards", help="只导这几块板（逗号分隔）；默认全导")
    args = ap.parse_args(argv)

    binary = lceda_bin()
    session = args.session or open_session(binary, args.project or "")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    names = [s.strip() for s in args.boards.split(",")] if args.boards else list_boards(binary, session)
    if not names:
        print("工程里没有板", file=sys.stderr)
        return 2

    records, bad = [], 0
    for name in names:
        opened = open_board(binary, session, name)
        if not opened.get("ok"):
            print(f"[!] 打开 {name} 失败：{opened.get('error')}", file=sys.stderr)
            bad += 1
            continue
        got = invoke(binary, session)
        if not got.get("ok"):
            print(f"[!] {name} 导出失败：{got.get('error')}", file=sys.stderr)
            bad += 1
            continue

        data = base64.b64decode(got["b64"])
        # 三重自检：长度对得上、zip 结构合法、每个成员 CRC 正确。
        # 少任何一条，坏掉的 gerber 都可能一路传到下单页才被发现。
        if len(data) != got["bytesLen"] or data[:4] != b"PK\x03\x04":
            print(f"[!] {name} 字节不完整（{len(data)} != {got['bytesLen']}）", file=sys.stderr)
            bad += 1
            continue
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            if z.testzip() is not None:
                raise ValueError("CRC 校验失败")
            members = [i.filename for i in z.infolist()]
        except Exception as exc:                      # noqa: BLE001
            print(f"[!] {name} 的 zip 不合法：{exc}", file=sys.stderr)
            bad += 1
            continue

        path = out_dir / f"FabLoop_{name}_gerber.zip"
        path.write_bytes(data)
        records.append({
            "board": name,
            "pcb": got.get("pcbName"),
            "file": path.name,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "entries": len(members),
            "members": members,
        })
        print(f"{name:12s} -> {path.name}  {len(data):>7d} B  {len(members)} 项  CRC OK")

    manifest = {
        "_what": "工程内各板的制板文件。由 PCB_ManufactureData.getGerberFile 生成，"
                 "经 base64 转出后本地落盘（独立脚本无写盘权限）。",
        "_generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "_regenerate": "python tools/export_gerber.py --project <路径.eprj3> --out-dir out/order",
        "boards": records,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"已写入 {out_dir / 'manifest.json'}（{len(records)} 块板，失败 {bad}）")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
