"""下单包是交付物：manifest 与 zip 必须逐项对得上。

这些包被 docs/ORDER_CHECKLIST.md 直接引用，评审会拿 manifest 里的
bytes / sha256 核对。只要有人换了包却没更新 manifest，这份测试就会红——
这比事后人工比对可靠。
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORDER = ROOT / "out" / "order"


def _manifest() -> dict:
    return json.loads((ORDER / "manifest.json").read_text(encoding="utf-8"))


def test_manifest_is_present() -> None:
    assert (ORDER / "manifest.json").is_file(), "下单包清单缺失，交付物不完整"


def test_each_board_matches_manifest() -> None:
    m = _manifest()
    assert len(m["boards"]) == 2, "A/B 两块板缺一不可"

    for b in m["boards"]:
        p = ORDER / b["file"]
        assert p.is_file(), f"{b['file']} 不在 out/order 下"
        raw = p.read_bytes()
        assert len(raw) == b["bytes"], f"{b['file']} 字节数与 manifest 不符"
        assert hashlib.sha256(raw).hexdigest() == b["sha256"], f"{b['file']} sha256 不符"

        with zipfile.ZipFile(p) as z:
            assert z.testzip() is None, f"{b['file']} CRC 校验失败"
            names = z.namelist()
            assert len(names) == b["entries"], f"{b['file']} 成员数与 manifest 不符"
            assert set(names) == set(b["members"]), f"{b['file']} 成员清单不符"


def test_board_outline_layer_present() -> None:
    """两块板都必须带板框层；没有 GKO 的包不能下单。"""
    for b in _manifest()["boards"]:
        with zipfile.ZipFile(ORDER / b["file"]) as z:
            assert any(n.endswith(".GKO") for n in z.namelist()), f"{b['file']} 缺板框层"
