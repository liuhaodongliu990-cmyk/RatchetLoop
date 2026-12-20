"""End-to-end integration test executing `examples/demo_quickstart.py`."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def test_quickstart_demo_end_to_end(tmp_path: Path) -> None:
    demo_path = Path(__file__).resolve().parent.parent / "examples" / "demo_quickstart.py"
    spec = importlib.util.spec_from_file_location("demo_quickstart", demo_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    res = mod.run_demo(root_dir=tmp_path)
    assert res["milestone_id"] == "MS-0001"
    assert res["merged_tag"] == "ratchet/ms-0001-pass"
    assert res["net_delta_u"] > 0.015
    assert res["vcr_matched_calls"] == 1
    assert res["memory_brief_bytes"] <= 4000
    assert "MS-0001" in res["recalled_ids"]
