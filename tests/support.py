"""测试用的公共件：样本抓包、引擎表、临时库。

样本在 `tests/fixtures/probe/messages/*.jsonl`，是一份**结构照 PLAN §3.1 造的**抓包
（本机没有原始 dump，字段名/下标/分隔符与真实抓包一致，数值用来锁解析口径）。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from stzb_auto import bridge, paths, profiles, store
from stzb_auto.vendor import reports as vendor_reports

FIXTURES = Path(__file__).resolve().with_name("fixtures")
PROBE = FIXTURES / "probe"

_TABLES: profiles.Tables | None = None


def tables() -> profiles.Tables:
    """引擎表：优先用 `state/catalog.json`，没有就问桥要一次并落盘。"""
    global _TABLES
    if _TABLES is not None:
        return _TABLES
    cache = paths.STATE_DIR / "catalog.json"
    if not cache.is_file():
        try:
            data = bridge.shared().catalog()
        except bridge.BridgeError as exc:  # 没引擎就没法跑这些测试
            raise unittest.SkipTest(f"引擎桥不可用：{exc}") from None
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        _TABLES = profiles.Tables.from_dict(data)
        return _TABLES
    _TABLES = profiles.Tables.load(cache)
    return _TABLES


def raw_reports() -> dict[int, dict]:
    """样本抓包里的原始战报（用 warroom 的读取器读，顺便当作参照实现）。"""
    return vendor_reports.read(PROBE)


def report(battle_id: int) -> dict:
    found = raw_reports().get(battle_id)
    if found is None:
        raise KeyError(battle_id)
    return found


def temp_store(tmpdir: str) -> store.Store:
    return store.Store(Path(tmpdir) / "stzb.sqlite")
