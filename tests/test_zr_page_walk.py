"""Offline page-table walk simulation of the C 2.00 injector plan.

Replays the plan (P1..P3 window, P5 remap pairs) onto the live Step 1 tables and
walks VAs exactly as the MMU would. Proves the geometry the stub relies on:
every hook VA resolves to its staged copy, untouched pages inside the same
2 MiB blocks keep their identity mapping, and the never-mapped 0x80000000
window resolves to the stub and the staging pages.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_page_walk import (
    NEW_L2_PA,
    STUB_PA,
    STUB_RUN_VA,
    apply_plan_files,
)
from tools.zr_ram_injector import (
    STAGING_PA_BASE,
    TRIGGER_SLOT,
    Plan,
    build_plan,
    build_stub,
    plan_to_dict,
    write_payloads,
)

RECEIPT = REPO_ROOT / "runs" / "usb" / "2026-11-30-step1-mmu-verify.json"
BUNDLE = REPO_ROOT / "build" / "og-bundle" / "patch_bundle.json"
EG_PATH = REPO_ROOT / "payloads" / "official-2.00" / "eg2210_0200i0.b"


def _have_inputs() -> bool:
    return RECEIPT.is_file() and BUNDLE.is_file() and EG_PATH.is_file()


@pytest.fixture(scope="module")
def plan(tmp_path_factory: pytest.TempPathFactory) -> "Plan":
    """A plan that the live bundle builds, with the live receipt and the firmware image.

    The plan and the bundle come from one build. A plan folder of an older bundle
    stages other pages than the bundle names (`build/ram-injector` is the plan of the
    13 sites of 2026-12-05).
    """
    stub = tmp_path_factory.mktemp("walk-stub") / "stub.bin"
    stub.write_bytes(build_stub())
    return build_plan(
        receipt_path=RECEIPT,
        bundle_path=BUNDLE,
        firmware_path=EG_PATH,
        stub_path=stub,
        trigger_pointer=TRIGGER_SLOT,
    )


@pytest.fixture(scope="module")
def plan_doc(plan: "Plan") -> dict:
    return plan_to_dict(plan)


@pytest.fixture(scope="module")
def walk(plan: "Plan", tmp_path_factory: pytest.TempPathFactory) -> "object":
    import json

    out_dir = tmp_path_factory.mktemp("walk-plan")
    write_payloads(plan, out_dir)
    (out_dir / "plan.json").write_text(json.dumps(plan_to_dict(plan)), encoding="utf-8")
    return apply_plan_files(RECEIPT, out_dir / "plan.json")


@pytest.mark.skipif(not _have_inputs(), reason="live receipt or emitted plan absent")
def test_stub_window_resolves_to_the_stub_and_staging(walk) -> None:
    # Plan schema 2: entry 0 is invalid (no writable alias of executable code).
    # Entry 1 is the read-only executable alias the guest fetches through.
    assert walk.translate(0x80000000) is None

    r = walk.translate(STUB_RUN_VA)
    assert r is not None and r.via == "new_window"
    assert r.pa == STUB_PA
    assert r.attr_indx == 3
    assert r.ap == 3 and r.pxn == 0 and r.uxn == 1  # read-only and executable

    r = walk.translate(0x80002000)
    assert r is not None and r.via == "new_window"
    assert r.pa == STAGING_PA_BASE  # first staged page
    assert r.attr_indx == 3  # WB staging copy
    assert r.ap == 1 and r.pxn == 1  # data only: the dc civac loop touches it


@pytest.mark.skipif(not _have_inputs(), reason="live receipt or emitted plan absent")
def test_every_hook_page_resolves_to_its_staged_copy(walk) -> None:
    import json

    bundle = json.loads((REPO_ROOT / "build" / "og-bundle" / "patch_bundle.json")
                        .read_text(encoding="utf-8"))
    hook_pages = {int(h["hook_va"], 16) & ~0xFFF for h in bundle["hooks"]}
    cave = int(bundle["cave"]["va"], 16)
    hook_pages |= {cave & ~0xFFF, (cave & ~0xFFF) + 0x1000}

    staged = {page: walk.split_pages[page]["pa"] for page in walk.split_pages}
    assert set(staged) == hook_pages

    for page, pa in sorted(staged.items()):
        r = walk.translate(page)
        assert r is not None and r.via == "split_page"
        assert r.pa == pa, f"hook page {page:#x} must resolve to its staged copy"
        # The split page keeps the block attributes: EL1 RO, executable, WB.
        assert (r.attr_indx, r.ap, r.pxn, r.uxn) == (3, 3, 0, 0)


@pytest.mark.skipif(not _have_inputs(), reason="live receipt or emitted plan absent")
def test_untouched_pages_in_touched_blocks_keep_their_identity(walk, plan_doc: dict) -> None:
    touched = {int(k) for k in plan_doc["layout"]["touched_blocks"]}
    assert touched == {3, 5, 7, 8, 9}

    for index in sorted(touched):
        block_va = 0x40000000 + (index << 21)
        block = walk.l2_code[index]
        # Probe the first and last page of the block; both must stay stock.
        for offset in (0, 0x1FF000):
            va = block_va + offset
            if va in walk.split_pages:
                continue
            r = walk.translate(va)
            assert r is not None and r.via == "block_2m"
            assert r.pa == block["oa"] + offset
            assert (r.attr_indx, r.ap, r.pxn, r.uxn) == (3, 3, 0, 0)


@pytest.mark.skipif(not _have_inputs(), reason="live receipt or emitted plan absent")
def test_copy1_block_outside_the_plan_is_untouched(walk) -> None:
    r = walk.translate(0x40200000)
    assert r is not None and r.via == "block_2m"
    assert r.pa == 0xA16C00000


@pytest.mark.skipif(not _have_inputs(), reason="live receipt or emitted plan absent")
def test_the_new_window_needs_only_one_l2_entry(walk) -> None:
    # P1 wrote a single table entry: L1[2] -> new L2 -> new L3. The walk must
    # not silently fall back to some other table for 0x80000000.
    assert walk.l1.get(2, {}).get("next_table_pa") == NEW_L2_PA
    assert 0 not in walk.new_l3
    assert walk.new_l3[1]["pa"] == STUB_PA


@pytest.mark.skipif(not _have_inputs(), reason="live receipt or emitted plan absent")
def test_emitted_plan_is_schema_2_with_identity_write_targets(plan_doc: dict) -> None:
    from tools.zr_ram_injector import NORMAL_RANGES, span_in_window

    plan = plan_doc
    assert plan["schema"] == "c200-ram-injector-plan/2"
    assert plan["runnable"] is True
    # F033 copies data only to "normal" addresses; the window aliases are not.
    for write in plan["writes"]:
        start = int(write["address"], 16)
        end = start + int(write["length"]) - 1
        assert span_in_window(start, end, list(NORMAL_RANGES)) is not None, write["purpose"]
    purposes = [w["purpose"] for w in plan["writes"]]
    assert purposes.index("mmu-ctx-total-pages") < purposes.index("new-l2-table")
    assert purposes[-2:] == ["trigger-pointer-to-stub", "arming-write"]
    assert purposes.count("cache-padding") == plan["layout"]["padding"]["passes"]
