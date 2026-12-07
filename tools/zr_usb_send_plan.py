#!/usr/bin/env python3
"""Camera-side sender for the C 2.00 RAM-only injector plan (service write ``F033``).

Dry-run by default. The tool loads a plan, checks it, and prints every command
that it would send. It prints no memory content.

A live run needs all of these on the command line:

  --live                            open the USB cable (pyusb loads only here)
  --approve-plan-sha256 SHA         the plan hash the owner approved
  --stage STAGE                     preconditions | inert | trigger | post | recover
  --approve-ram-write "approve ram write STAGE SHA"
                                    for every stage that writes

Stages. Each CLI call opens and closes its own service session.

  preconditions   Reads only. The camera must be a ZR with V2.00. Then every
                  read in ``plan["preconditions"]`` must match.
  probe           The first F033 on a ZR, to one span of 4 bytes. It reads the
                  preconditions first. Then it reads the original bytes, writes
                  a pattern, reads it back, writes the original bytes back, and
                  reads them back. When the pattern does not land, the stage
                  stops and sends no restore.
  inert           Reads the preconditions first. Then it writes P0..P6 and the
                  padding passes. Each write is read back with F032. Then the
                  post-padding reads of the plan run.
  trigger         Reads first: the inert state must still be complete. Then it
                  writes P7 (the trigger slot), reads it back, and sends the
                  arming write P8.
  post            Reads only: ``plan["post_trigger_checks"]``.
  recover         Zeros the control block, then writes the stock handler back
                  to the trigger slot. Use it only when ``post`` showed DONE set
                  and a failed pair. In every other failure: power the camera
                  off, send no more commands.

Nobody tested ``F033`` on the ZR. One refused or unexpected reply stops the
stage. The tool then sends no more writes and closes the session.

``tools/usb_service_protocol.py`` stays default-deny. This module holds the
only code that builds an ``F033`` write, and it builds one only for a packet of
the approved plan. The read tool ``tools/zr_usb_live.py`` never imports it.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import time
from typing import Any, Protocol

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import usb_service_protocol as proto
from tools.zr_ram_injector import (
    CTRL_BLOCK_LEN,
    CTRL_HOOK_ENABLE_OFF,
    F033_ADDR_LIMIT,
    F033_MAX,
    INERT_PHASES,
    L1_TABLE_PA,
    NORMAL_RANGES,
    OG_CTRL_ADDR,
    ORIGINAL_TARGET,
    PA_MASK_4K,
    PADDING_PURPOSE,
    TRIGGER_SLOT,
    chunk_span,
    span_is_denied,
    span_in_window,
)

PLAN_SCHEMA = "c200-ram-injector-plan/2"
EXPECT_MODEL = "ZR"
EXPECT_VERSION = "V2.00"
STAGES = ("preconditions", "probe", "inert", "trigger", "post", "recover", "counters")
WRITE_STAGES = ("probe", "inert", "trigger", "recover")
APPROVAL_TEMPLATE = "approve ram write {stage} {sha}"
# The probe writes one span of 4 bytes of pool page 191, the page of the control
# block. Step 1 (2026-11-30, camera) showed this page as EL1 read-write, not
# allocated, and the firmware allocates pool pages from page 0 up (17 in use at
# boot). The plan writes only the first 72 bytes of the page. The offset sits
# above that block and on its own 64-byte cache lines.
PROBE_OFFSET = 0xF00
PROBE_ADDRESS = OG_CTRL_ADDR + PROBE_OFFSET
PROBE_LENGTH = 4
PROBE_PATTERN = b"PROB"
_PROBE_RULES = ("probe-original", "probe-written", "probe-restore", "probe-restored")
# The control block of the cave (patches/c200_opengate/og_hooks.S), for the read-only
# stage `counters`: magic, magic inverse, safe_mode, 11 hit counters, DONE, CALLS,
# FAILS, hook_enable, 3 hit counters. `OG_COUNTER_WORDS[name]` is the word of one hit
# counter: the first 11 are one array from word 3. The 3 counters of 2026-12-06 come
# after the mask word. The test file checks them against tools/zr_opengate_patch.py.
OG_CTRL_MAGIC = 0x4F473332
OG_CTRL_MAGIC_INV = 0xB0B8CCCD
OG_COUNTER_WORDS: dict[str, int] = {
    "t5": 3, "cc": 4, "inner": 5, "plan": 6, "ce": 7, "cd": 8, "nrmt": 9, "crop": 10,
    "nctg": 11, "proxy_main": 12, "cap": 13, "mode": 18, "plan_block": 19, "af": 20,
}
OG_COUNTER_NAMES = tuple(OG_COUNTER_WORDS)
# The padding passes push the plan bytes out of the L1 data cache of the core that
# runs the service task. A wait before the first pass gives the other cores time
# to evict dirty lines, in case the service task changed cores between commands.
PRE_PADDING_WAIT_S = 2.0
# Pause between two attempts to claim the camera interface (see open_transport_with_wait).
CLAIM_RETRY_S = 0.2
GATE_REFUSAL = 0x201D
_DESC_TYPE_MASK = 0b11
_DESC_TABLE = 0b11
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_L1_CODE_ENTRY = 1  # L1[1] covers 0x40000000..0x7FFFFFFF, the code blocks


class PlanError(ValueError):
    """The plan files are missing, damaged, or outside the rules of the builder."""


class SenderRefused(PermissionError):
    """No approval covers this request."""


class CheckFailed(RuntimeError):
    """A read did not return what the plan requires."""


class WriteRefused(RuntimeError):
    """The camera refused an F033 write or answered in an unknown way."""


class WriteTransport(Protocol):
    """Byte-level transport with one write form for F033."""

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        """Transmit one Command container and return optional Data + Response bytes."""

    def exchange_write(
        self, command_bytes: bytes, data_bytes: bytes
    ) -> tuple[bytes | None, bytes]:
        """Transmit one Command container and its Data container, return the Response."""

    def release_interface(self) -> None:
        """Release the host transport handle without transmitting PTP commands."""


@dataclass(frozen=True)
class Step:
    stage: str
    kind: str  # "read" or "write"
    name: str
    address: int  # 0 when a rule resolves the address at run time
    length: int
    payload: bytes = b""  # write: the bytes to send; read: the expected bytes
    compare: bool = False  # read: the bytes must equal payload
    forbidden: bytes = b""  # read: the bytes must not equal this
    rule: str = ""  # read: "code-l2-table", "l2-split", "l3-maps-staging"
    rule_arg: str = ""
    write_index: int = -1


@dataclass(frozen=True)
class Approval:
    """What the owner approved: one plan hash and one stage."""

    plan_sha256: str
    stage: str
    live: bool = False

    def covers(self, step: Step) -> bool:
        return (
            self.live
            and step.kind == "write"
            and step.stage == self.stage
            and step.stage in WRITE_STAGES
        )

    @classmethod
    def from_flags(
        cls,
        *,
        plan_sha256: str,
        approve_plan_sha256: str | None,
        stage: str,
        phrase: str | None,
    ) -> "Approval":
        if stage not in STAGES:
            raise SenderRefused(f"unknown stage {stage!r}")
        if approve_plan_sha256 != plan_sha256:
            raise SenderRefused(
                "the approved plan hash does not match the loaded plan: "
                f"approved {approve_plan_sha256!r}, plan {plan_sha256}"
            )
        if stage in WRITE_STAGES:
            wanted = APPROVAL_TEMPLATE.format(stage=stage, sha=plan_sha256)
            if phrase != wanted:
                raise SenderRefused(
                    f"stage {stage!r} writes camera RAM. It needs "
                    f'--approve-ram-write "{wanted}"'
                )
        return cls(plan_sha256=plan_sha256, stage=stage, live=True)


@dataclass(frozen=True)
class LoadedPlan:
    doc: dict[str, Any]
    payloads: tuple[bytes, ...]
    plan_sha256: str

    def write(self, index: int) -> dict[str, Any]:
        return self.doc["writes"][index]


def bound_hash(doc: dict[str, Any]) -> str:
    """The plan hash of the builder: packets and checks, canonical JSON."""
    bound = {k: doc[k] for k in ("packets", "preconditions", "post_trigger_checks")}
    return hashlib.sha256(
        json.dumps(bound, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def payload_name(index: int, write: dict[str, Any]) -> str:
    return "%03d-%s-%s-%s.bin" % (index, write["phase"], write["address"], write["purpose"])


def _check_packet(address: int, length: int, purpose: str) -> None:
    """The builder's gate rules again, on the final packet list."""
    end = address + length - 1
    if not 1 <= length <= F033_MAX:
        raise PlanError(f"{purpose}: packet length {length} is not in 1..{F033_MAX}")
    if end >= F033_ADDR_LIMIT:
        raise PlanError(f"{purpose}: packet at {address:#x} is above the address limit")
    denied = span_is_denied(address, end)
    if denied:
        raise PlanError(f"{purpose}: packet at {address:#x} hits deny rule {denied}")
    if span_in_window(address, end, list(NORMAL_RANGES)) is None:
        raise PlanError(
            f"{purpose}: packet at {address:#x} is not in a normal range of the "
            "F033 range selector"
        )


def load_plan(plan_dir: Path) -> LoadedPlan:
    """Load and check a plan directory: schema, hash, payload files, packet rules."""
    plan_path = plan_dir / "plan.json"
    if not plan_path.is_file():
        raise PlanError(f"no plan.json in {plan_dir}")
    doc = json.loads(plan_path.read_text(encoding="utf-8"))
    if doc.get("schema") != PLAN_SCHEMA:
        raise PlanError(f"plan schema {doc.get('schema')!r} is not {PLAN_SCHEMA!r}")
    if not doc.get("runnable") or doc.get("blockers"):
        raise PlanError(f"plan is not runnable: {doc.get('blockers')}")
    plan_sha256 = str(doc.get("plan_sha256", ""))
    if not _SHA256_RE.fullmatch(plan_sha256) or bound_hash(doc) != plan_sha256:
        raise PlanError("plan hash is missing or does not match the packets and checks")
    for key in ("writes", "packets", "preconditions", "post_trigger_checks",
                "post_padding_verify", "layout"):
        if not doc.get(key):
            raise PlanError(f"plan has no {key}")
    payloads: list[bytes] = []
    for index, write in enumerate(doc["writes"]):
        path = plan_dir / payload_name(index, write)
        if not path.is_file():
            raise PlanError(f"missing plan payload: {path.name}")
        body = path.read_bytes()
        if len(body) != int(write["length"]) or hashlib.sha256(body).hexdigest() != write["sha256"]:
            raise PlanError(f"plan payload {path.name} differs from plan.json")
        payloads.append(body)
    covered: set[tuple[int, int]] = set()
    for packet in doc["packets"]:
        body = payloads[int(packet["write_index"])]
        address = int(packet["address"], 16)
        length = int(packet["length"])
        base = int(doc["writes"][int(packet["write_index"])]["address"], 16)
        offset = address - base
        if offset < 0 or offset + length > len(body):
            raise PlanError(f"packet at {address:#x} is outside its write")
        if hashlib.sha256(body[offset : offset + length]).hexdigest() != packet["sha256"]:
            raise PlanError(f"packet at {address:#x} differs from its payload")
        _check_packet(address, length, str(packet["purpose"]))
        covered.add((int(packet["write_index"]), offset))
    for index, write in enumerate(doc["writes"]):
        base = int(write["address"], 16)
        for at, _length in chunk_span(base, int(write["length"])):
            if (index, at - base) not in covered:
                raise PlanError(f"write {index} has no packet for offset {at - base:#x}")
    return LoadedPlan(doc=doc, payloads=tuple(payloads), plan_sha256=plan_sha256)


def _chunks(data: bytes, *, limit: int) -> list[tuple[int, bytes]]:
    return [(off, data[off : off + limit]) for off in range(0, len(data), limit)]


def _read_steps(
    stage: str, name: str, address: int, expected: bytes, *, compare: bool = True
) -> list[Step]:
    return [
        Step(stage, "read", f"{name}@{address + off:#x}", address + off, len(piece),
             payload=piece, compare=compare)
        for off, piece in _chunks(expected, limit=proto.MAX_READ_CHUNK)
    ]


def _write_steps(stage: str, index: int, purpose: str, address: int, payload: bytes) -> list[Step]:
    return [
        Step(stage, "write", f"{purpose}@{off:#x}", off, length,
             payload=payload[off - address : off - address + length], write_index=index)
        for off, length in chunk_span(address, len(payload), limit=F033_MAX)
    ]


def _inert_verify_steps(plan: LoadedPlan, stage: str) -> list[Step]:
    """Read every inert span once and compare it with the plan payload."""
    steps: list[Step] = []
    seen: set[tuple[int, str]] = set()
    for index in plan.doc["post_padding_verify"]:
        write = plan.write(index)
        key = (int(write["address"], 16), str(write["sha256"]))
        if key in seen:
            continue
        seen.add(key)
        steps += _read_steps(stage, f"verify:{write['purpose']}",
                             int(write["address"], 16), plan.payloads[index])
    return steps


def _precondition_steps(stage: str, plan: LoadedPlan) -> list[Step]:
    """The reads of ``plan["preconditions"]``: the stock state before any write."""
    steps: list[Step] = []
    for item in plan.doc["preconditions"]:
        address = int(item["address"], 16)
        if item.get("equals_hex") is not None:
            steps += _read_steps(stage, str(item["name"]), address,
                                 bytes.fromhex(item["equals_hex"]))
        elif item.get("not_equals_hex") is not None:
            length = int(item["length"])
            if not 1 <= length <= proto.MAX_READ_CHUNK:
                raise PlanError(f"{item['name']}: a not-equals read must fit one chunk")
            steps.append(Step(stage, "read", f"{item['name']}@{address:#x}", address, length,
                              forbidden=bytes.fromhex(str(item["not_equals_hex"]))))
        else:
            raise PlanError(f"precondition {item.get('name')!r} has no compare rule")
    return steps


def build_steps(plan: LoadedPlan, stage: str) -> list[Step]:
    """The ordered commands of one stage. Pure data: nothing is sent here."""
    if stage not in STAGES:
        raise SenderRefused(f"unknown stage {stage!r}")
    steps: list[Step] = []
    if stage == "preconditions":
        return _precondition_steps(stage, plan)

    if stage == "probe":
        # The camera must be in the stock state. An armed slot (trigger P7 done)
        # would fire the plan on the first write below.
        steps += _precondition_steps(stage, plan)
        steps.append(Step(stage, "read", f"probe-original@{PROBE_ADDRESS:#x}", PROBE_ADDRESS,
                          PROBE_LENGTH, rule="probe-original"))
        steps += _write_steps(stage, -3, "probe-pattern", PROBE_ADDRESS, PROBE_PATTERN)
        steps.append(Step(stage, "read", f"readback:probe-pattern@{PROBE_ADDRESS:#x}", PROBE_ADDRESS,
                          PROBE_LENGTH, rule="probe-written"))
        steps.append(Step(stage, "write", f"probe-restore@{PROBE_ADDRESS:#x}", PROBE_ADDRESS,
                          PROBE_LENGTH, rule="probe-restore", write_index=-4))
        steps.append(Step(stage, "read", f"readback:probe-restore@{PROBE_ADDRESS:#x}", PROBE_ADDRESS,
                          PROBE_LENGTH, rule="probe-restored"))
        return steps

    if stage == "inert":
        # The stock state again, right before the first big write. The stage
        # "preconditions" ran minutes before. The reserved pool bits show that
        # pages 128 to 191 are free. The slot shows that the camera is not armed.
        steps += _precondition_steps(stage, plan)
        padding_seen = False
        for index, write in enumerate(plan.doc["writes"]):
            if write["phase"] not in INERT_PHASES:
                continue
            address, payload = int(write["address"], 16), plan.payloads[index]
            steps += _write_steps(stage, index, str(write["purpose"]), address, payload)
            if write["purpose"] == "cache-padding" and padding_seen:
                continue  # the passes repeat the same bytes; verify the first pass only
            padding_seen = padding_seen or write["purpose"] == "cache-padding"
            steps += _read_steps(stage, f"readback:{write['purpose']}", address, payload)
        steps += _inert_verify_steps(plan, stage)
        return steps

    if stage == "trigger":
        # The inert state must still be complete: a camera restart between the
        # two stages clears RAM, and a trigger without the window would crash.
        for item in plan.doc["preconditions"]:
            if item["name"] == "trigger-slot-is-stock":
                steps += _read_steps(stage, str(item["name"]), int(item["address"], 16),
                                     bytes.fromhex(item["equals_hex"]))
        steps += _inert_verify_steps(plan, stage)
        for index, write in enumerate(plan.doc["writes"]):
            if write["phase"] not in ("P7", "P8"):
                continue
            address, payload = int(write["address"], 16), plan.payloads[index]
            steps += _write_steps(stage, index, str(write["purpose"]), address, payload)
            if write["phase"] == "P7":
                steps += _read_steps(stage, "readback:trigger-pointer-to-stub", address, payload)
        return steps

    if stage == "post":
        steps.append(Step(stage, "read", "code-l2-table", L1_TABLE_PA + _L1_CODE_ENTRY * 8, 8,
                          rule="code-l2-table"))
        for item in plan.doc["post_trigger_checks"]:
            name = str(item["name"])
            if item.get("equals_hex") is not None:
                steps += _read_steps(stage, name, int(item["address"], 16),
                                     bytes.fromhex(item["equals_hex"]))
            elif item.get("descriptor_type") == "table":
                index = int(name.split("-")[2], 10)
                steps.append(Step(stage, "read", name, 0, 8, rule="l2-split",
                                  rule_arg=f"{index}:{item['table_pa_below']}"))
            elif item.get("equals_pa") is not None:
                hook_va = int(item["hook_va"], 16)
                block = (hook_va >> 21) & 0x1FF
                steps.append(Step(stage, "read", name, 0, 8,
                                  payload=struct.pack("<Q", int(item["equals_pa"], 16)),
                                  rule="l3-maps-staging", rule_arg=f"{block}:{hook_va:#x}"))
            else:
                raise PlanError(f"unknown post trigger check {name}")
        return steps

    if stage == "counters":
        # One read of the control block. The report holds values and counts only.
        return [Step(stage, "read", "og-ctrl-block", OG_CTRL_ADDR, CTRL_BLOCK_LEN, rule="og-ctrl")]

    # stage == "recover". The control block goes first: from that write on, every
    # hook takes its stock path, so a session that ends before the second write
    # leaves an inert plan. The slot goes second.
    steps += _write_steps(stage, -2, "recover-ctrl-zero", OG_CTRL_ADDR, bytes(CTRL_BLOCK_LEN))
    steps += _read_steps(stage, "readback:recover-ctrl-zero", OG_CTRL_ADDR, bytes(CTRL_BLOCK_LEN))
    steps += _write_steps(stage, -1, "recover-trigger-slot", TRIGGER_SLOT,
                          struct.pack("<Q", ORIGINAL_TARGET))
    steps += _read_steps(stage, "readback:recover-trigger-slot", TRIGGER_SLOT,
                         struct.pack("<Q", ORIGINAL_TARGET))
    return steps


def encode_write_command(transaction_id: int, address: int, length: int) -> bytes:
    """Serialize the F033 Command container: 0x94FE, F033, address, length, 0."""
    if not proto._is_strict_u32(transaction_id):
        raise SenderRefused("transaction_id must be a strict u32")
    if not 1 <= length <= F033_MAX:
        raise SenderRefused(f"F033 length {length} is not in 1..{F033_MAX}")
    if not 0 <= address <= 0xFFFFFFFFFFFFFFFF:
        raise SenderRefused(f"address {address:#x} overflows 64 bits")
    try:
        _check_packet(address, length, "encode")
    except PlanError as exc:
        raise SenderRefused(str(exc)) from exc
    return proto.PTP_HEADER.pack(
        proto.PTP_HEADER.size + 20, proto.CONTAINER_COMMAND, proto.VENDOR_WRITE_FORBIDDEN,
        transaction_id,
    ) + struct.pack("<5I", proto.SUB_WRITE_FORBIDDEN, address & 0xFFFFFFFF,
                    (address >> 32) & 0xFFFFFFFF, length, 0)


def encode_data_container(transaction_id: int, payload: bytes) -> bytes:
    """Serialize the Data container of an F033 write: the bytes for the camera."""
    if not proto._is_strict_u32(transaction_id) or not 1 <= len(payload) <= F033_MAX:
        raise SenderRefused("bad data container")
    return proto.PTP_HEADER.pack(
        proto.PTP_HEADER.size + len(payload), proto.CONTAINER_DATA,
        proto.VENDOR_WRITE_FORBIDDEN, transaction_id,
    ) + bytes(payload)


class PlanSession(proto.ServiceModeCollector):
    """One stage against one transport. Reads follow the read-only collector."""

    def __init__(
        self,
        transport: WriteTransport,
        *,
        steps: list[Step],
        approval: Approval,
        expect_model: str = EXPECT_MODEL,
        expect_version: str = EXPECT_VERSION,
        pre_padding_wait_s: float = PRE_PADDING_WAIT_S,
    ) -> None:
        super().__init__(
            transport,  # type: ignore[arg-type]
            windows=tuple(proto.AddressRange(lo, hi, label) for lo, hi, label in NORMAL_RANGES),
        )
        self.steps = steps
        self.approval = approval
        self.expect_model = expect_model
        self.expect_version = expect_version
        self.pre_padding_wait_s = pre_padding_wait_s
        self.expected_command: bytes | None = None
        self.expected_data: bytes | None = None
        self.code_l2_pa = 0
        self.l3_pa: dict[int, int] = {}
        self.report: dict[str, Any] = {
            "stage": approval.stage,
            "plan_sha256": approval.plan_sha256,
            "write_packets_sent": 0,
            "write_bytes_sent": 0,
            "read_commands_sent": 0,
            "steps_done": 0,
            "pre_padding_wait_done": False,
            "result": "not-run",
            "error": "",
        }
        self.probe_original: bytes | None = None
        if approval.stage == "counters":
            self.report["og_ctrl"] = {
                "address": hex(OG_CTRL_ADDR),
                "length": CTRL_BLOCK_LEN,
                "magic_ok": None,
                "safe_mode": None,
                "hit_counters": {},
                "hit_counters_total": None,
                "stub_done": None,
                "stub_calls": None,
                "stub_fails": None,
                "hook_enable": None,
            }
        if approval.stage == "probe":
            # Hash values and comparison results only. No memory content.
            self.report["probe"] = {
                "address": hex(PROBE_ADDRESS),
                "length": PROBE_LENGTH,
                "pattern_hex": PROBE_PATTERN.hex(),
                "original_sha256": "",
                "original_is_ff_fill": None,
                "original_is_pattern": None,
                "after_write_matches_pattern": None,
                "after_write_matches_original": None,
                "after_write_sha256": "",
                "after_restore_matches_original": None,
                "pattern_may_be_in_ram": None,
            }

    def current_write(self) -> tuple[bytes, bytes] | None:
        """The one write the transport may transmit now, or None."""
        if self.expected_command is None or self.expected_data is None:
            return None
        return self.expected_command, self.expected_data

    def read(self, address: int, length: int) -> bytes:
        out = bytearray()
        offset = 0
        while offset < length:
            step = min(proto.MAX_READ_CHUNK, length - offset)
            _tid, chunk = self._read_chunk_once(address + offset, step)
            self.report["read_commands_sent"] += 1
            out += chunk
            offset += step
        return bytes(out)

    def _resolve(self, step: Step) -> int:
        if not step.rule or step.rule in _PROBE_RULES or step.rule == "og-ctrl":
            return step.address
        if step.rule == "code-l2-table":
            return L1_TABLE_PA + _L1_CODE_ENTRY * 8
        if step.rule == "l2-split":
            index = int(step.rule_arg.split(":", 1)[0], 10)
            if not self.code_l2_pa:
                raise CheckFailed(f"{step.name}: no code L2 table was resolved")
            return self.code_l2_pa + index * 8
        if step.rule == "l3-maps-staging":
            block, hook_text = step.rule_arg.split(":", 1)
            l3 = self.l3_pa.get(int(block, 10))
            if not l3:
                raise CheckFailed(f"{step.name}: block {block} is not a split table")
            hook_va = int(hook_text, 16)
            return l3 + ((hook_va >> 12) & 0x1FF) * 8
        raise PlanError(f"unknown rule {step.rule!r}")

    def _apply_rule(self, step: Step, data: bytes) -> None:
        if step.rule == "code-l2-table":
            desc = struct.unpack("<Q", data[:8])[0]
            if desc & _DESC_TYPE_MASK != _DESC_TABLE or not desc & PA_MASK_4K:
                raise CheckFailed("L1[1] is not a table descriptor: the layout is not C 2.00")
            self.code_l2_pa = desc & PA_MASK_4K
        elif step.rule == "l2-split":
            index, below_text = step.rule_arg.split(":", 1)
            desc = struct.unpack("<Q", data[:8])[0]
            table_pa = desc & PA_MASK_4K
            if desc & _DESC_TYPE_MASK != _DESC_TABLE or not table_pa:
                raise CheckFailed(f"L2 block {index} was not split into a table")
            if table_pa >= int(below_text, 16):
                raise CheckFailed(f"L2 block {index} table sits above the plan limit")
            self.l3_pa[int(index, 10)] = table_pa
        elif step.rule == "l3-maps-staging":
            desc = struct.unpack("<Q", data[:8])[0]
            if desc & _DESC_TYPE_MASK != _DESC_TABLE:
                raise CheckFailed(f"{step.name}: the page entry is not valid")
            if desc & PA_MASK_4K != struct.unpack("<Q", step.payload)[0]:
                raise CheckFailed(f"{step.name}: the hook page does not map its staging page")
        elif step.rule == "og-ctrl":
            self._apply_og_ctrl_rule(data)
        elif step.rule in _PROBE_RULES:
            self._apply_probe_rule(step, data)
        else:
            raise PlanError(f"unknown rule {step.rule!r}")

    def _apply_probe_rule(self, step: Step, data: bytes) -> None:
        probe = self.report["probe"]
        if step.rule == "probe-original":
            probe["original_is_pattern"] = data == PROBE_PATTERN
            if data == PROBE_PATTERN:
                raise CheckFailed(
                    f"{step.name}: the bytes already equal the pattern. A probe run before "
                    "put them there. Power the camera off and on"
                )
            self.probe_original = bytes(data)
            probe["original_sha256"] = hashlib.sha256(data).hexdigest()
            probe["original_is_ff_fill"] = data == b"\xff" * PROBE_LENGTH
        elif step.rule == "probe-written":
            probe["after_write_sha256"] = hashlib.sha256(data).hexdigest()
            probe["after_write_matches_pattern"] = data == PROBE_PATTERN
            probe["after_write_matches_original"] = data == self.probe_original
            if data != PROBE_PATTERN:
                raise CheckFailed(
                    f"{step.name}: the pattern did not land (expected sha256 "
                    f"{hashlib.sha256(PROBE_PATTERN).hexdigest()[:16]}, got "
                    f"{probe['after_write_sha256'][:16]}). No restore was sent"
                )
        elif step.rule == "probe-restored":
            probe["after_restore_matches_original"] = data == self.probe_original
            if data != self.probe_original:
                raise CheckFailed(f"{step.name}: the original bytes are not back")
        else:
            raise PlanError(f"rule {step.rule!r} is not a read rule")

    def _apply_og_ctrl_rule(self, data: bytes) -> None:
        """Decode the control block. Values and counts only, no memory content."""
        ctrl = self.report["og_ctrl"]
        count = len(data) // 4
        words = struct.unpack(f"<{count}I", data[: count * 4])
        ctrl["magic_ok"] = words[0] == OG_CTRL_MAGIC and words[1] == OG_CTRL_MAGIC_INV
        ctrl["safe_mode"] = words[2]
        # A block that ends before a counter (a plan of the layout before 2026-12-06)
        # gives None for that counter.
        ctrl["hit_counters"] = {
            name: words[word] if word < count else None
            for name, word in OG_COUNTER_WORDS.items()
        }
        counters = [value for value in ctrl["hit_counters"].values() if value is not None]
        ctrl["hit_counters_total"] = sum(counters)
        # A block of the layout before the mask word (68 B) has no such word.
        ctrl["stub_done"], ctrl["stub_calls"], ctrl["stub_fails"] = words[14:17]
        ctrl["hook_enable"] = hex(words[17]) if count > 17 else None

    def _write_payload(self, step: Step) -> bytes:
        """The bytes of one write: the payload of the step, or a value read in this session."""
        if not step.rule:
            return step.payload
        if step.rule == "probe-restore":
            if self.probe_original is None:
                raise CheckFailed(f"{step.name}: the original bytes were not read")
            return self.probe_original
        raise PlanError(f"rule {step.rule!r} is not a write rule")

    def _run_step(self, step: Step) -> None:
        address = self._resolve(step)
        if step.kind == "read":
            data = self.read(address, step.length)
            if step.rule:
                self._apply_rule(step, data)
            if step.compare and data != step.payload:
                raise CheckFailed(
                    f"{step.name}: read-back differs (expected sha256 "
                    f"{hashlib.sha256(step.payload).hexdigest()[:16]}, got "
                    f"{hashlib.sha256(data).hexdigest()[:16]})"
                )
            if step.forbidden and data == step.forbidden:
                raise CheckFailed(f"{step.name}: the read returned the forbidden value")
            return
        if not self.approval.covers(step):
            raise SenderRefused(f"{step.name}: no approval covers this write")
        payload = self._write_payload(step)
        tid = self._allocate_tid()
        command = encode_write_command(tid, address, len(payload))
        data = encode_data_container(tid, payload)
        self.expected_command, self.expected_data = command, data
        try:
            raw_data, raw_resp = self.transport.exchange_write(command, data)  # type: ignore[attr-defined]
        except Exception:
            self.transport_usable = False
            raise
        finally:
            self.expected_command = self.expected_data = None
        try:
            if raw_data is not None:
                raise proto.ProtocolFramingError("the F033 reply held a Data container")
            resp = proto.decode_container(raw_resp, expected_tid=tid)
        except Exception:
            self.transport_usable = False
            raise
        if resp.kind != proto.CONTAINER_RESPONSE or resp.code != proto.PTP_OK:
            self.transport_usable = False
            raise WriteRefused(
                f"{step.name}: reply code 0x{resp.code:04x} kind {resp.kind}"
            )
        if not resp.params or resp.params[0] == GATE_REFUSAL:
            self.transport_usable = False
            raise WriteRefused(f"{step.name}: the camera refused the write (0x201D)")
        if resp.params[0] != proto.PTP_OK or len(resp.params) < 2 or resp.params[1] != step.length:
            self.transport_usable = False
            raise WriteRefused(f"{step.name}: unknown reply params {resp.params!r}")
        self.report["write_packets_sent"] += 1
        self.report["write_bytes_sent"] += len(payload)

    def run(self) -> dict[str, Any]:
        """Open the sessions, run the steps in order, always close the sessions."""
        try:
            device = self._open_sessions()
            self.report["model"] = device.get("model", "")
            self.report["device_version"] = device.get("device_version", "")
            if (
                device.get("model") != self.expect_model
                or device.get("device_version") != self.expect_version
            ):
                raise SenderRefused(
                    f"the camera is {device.get('model')!r} {device.get('device_version')!r}, "
                    f"not {self.expect_model!r} {self.expect_version!r}"
                )
            waited = False
            for step in self.steps:
                if (
                    step.kind == "write"
                    and step.name.startswith(f"{PADDING_PURPOSE}@")
                    and not waited
                ):
                    waited = True
                    time.sleep(self.pre_padding_wait_s)
                    self.report["pre_padding_wait_done"] = True
                self._run_step(step)
                self.report["steps_done"] += 1
            self.report["result"] = "pass"
        except Exception as exc:  # noqa: BLE001 - the report must carry the failure
            self.report["result"] = "fail"
            self.report["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            self._cleanup()
            self.report["maintenance_session"] = self.maintenance_session.value
            self.report["standard_session"] = self.standard_session.value
            probe = self.report.get("probe")
            if probe is not None:
                # True when the read-back showed the pattern and no later read showed
                # the original bytes again, or when a run before left the pattern in
                # the span. The span is then different until power off.
                probe["pattern_may_be_in_ram"] = (
                    probe["after_write_matches_pattern"] is True
                    and probe["after_restore_matches_original"] is not True
                ) or probe["original_is_pattern"] is True
        return self.report


def hook_mask_of_plan(plan: LoadedPlan) -> dict[str, Any] | None:
    """The hook sites that the plan lets act after the trigger.

    The word comes from the P6 payload itself, next to the description of the
    layout. So a dry run shows the mask that the bytes carry, not only the one that
    the builder wrote down.
    """
    for index, write in enumerate(plan.doc["writes"]):
        if write["purpose"] == "og-ctrl-block":
            payload = plan.payloads[index]
            # A block of the layout before the mask word (68 B) has no such word.
            value = None
            if len(payload) >= CTRL_HOOK_ENABLE_OFF + 4:
                value = hex(struct.unpack_from("<I", payload, CTRL_HOOK_ENABLE_OFF)[0])
            return {
                "hook_enable_in_p6": value,
                **(plan.doc["layout"].get("hook_enable") or {}),
            }
    return None


def dry_run_report(plan: LoadedPlan, stage: str) -> dict[str, Any]:
    """What one stage would send. No transport, no USB module, no memory content."""
    steps = build_steps(plan, stage)
    writes = [s for s in steps if s.kind == "write"]
    reads = [s for s in steps if s.kind == "read"]
    spans: dict[int, dict[str, Any]] = {}
    for step in writes:
        span = spans.setdefault(step.write_index, {
            "write_index": step.write_index,
            "purpose": step.name.split("@", 1)[0],
            "address": hex(int(plan.write(step.write_index)["address"], 16))
            if step.write_index >= 0 else hex(step.address),
            "length": 0,
            "packets": 0,
        })
        span["packets"] += 1
        span["length"] += step.length
    report = {
        "stage": stage,
        "plan_sha256": plan.plan_sha256,
        "writes_camera_ram": stage in WRITE_STAGES,
        "write_packets": len(writes),
        "write_bytes": sum(s.length for s in writes),
        "write_spans": list(spans.values()),  # in the order the stage sends them
        "read_commands": sum(max(1, -(-s.length // proto.MAX_READ_CHUNK)) for s in reads),
        "steps": len(steps),
        "approval_needed": APPROVAL_TEMPLATE.format(stage=stage, sha=plan.plan_sha256)
        if stage in WRITE_STAGES else "",
    }
    if stage in ("inert", "trigger"):
        # The hook sites that the trigger of this plan lets act.
        report["hooks_after_trigger"] = hook_mask_of_plan(plan)
    if stage == "counters":
        report["og_ctrl"] = {
            "address": hex(OG_CTRL_ADDR),
            "length": CTRL_BLOCK_LEN,
            "fields": ["magic_ok", "safe_mode", "hit_counters", "stub_done", "stub_calls",
                       "stub_fails", "hook_enable"],
        }
    if stage == "probe":
        report["probe_target"] = {
            "address": hex(PROBE_ADDRESS),
            "length": PROBE_LENGTH,
            "pattern_hex": PROBE_PATTERN.hex(),
        }
    return report


def live_transport_class(read_transport: type) -> type:
    """Compose the read transport with the approved write form.

    ``read_transport`` is ``tools.zr_usb_live.UsbPtpTransport``. The composition
    keeps its read guard: every command that is not an allowlisted read must be
    byte-identical to the one write the session built for its current step.
    """
    import struct as _struct

    class Composed(read_transport):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, current_write: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._current_write = current_write

        def _guard(self, command_bytes: bytes) -> None:  # type: ignore[override]
            try:
                read_transport._guard(command_bytes)
                return
            except proto.TransportError:
                pass
            current = self._current_write()
            if current is None or bytes(command_bytes) != current[0]:
                raise proto.TransportError(
                    "refused: not an allowlisted read command or the approved F033 packet"
                )

        def exchange_write(
            self, command_bytes: bytes, data_bytes: bytes
        ) -> tuple[bytes | None, bytes]:
            try:
                self._guard(command_bytes)
                current = self._current_write()
                if current is None or bytes(data_bytes) != current[1]:
                    raise proto.TransportError(
                        "refused: the data container is not the approved F033 payload"
                    )
            except Exception:
                self.usable = False
                raise
            if not self.usable:
                raise proto.TransportError("the link is tainted: refusing to transmit")
            try:
                self._transmit(bytes(command_bytes))
                self._transmit(bytes(data_bytes))
                first = self._read_container()
                first_kind = _struct.unpack_from("<H", first, 4)[0]
                if first_kind != proto.CONTAINER_RESPONSE:
                    raise proto.ProtocolFramingError(
                        f"expected Response container (3), got kind={first_kind}"
                    )
                return None, first
            except Exception:
                self.usable = False
                raise

    return Composed


def open_transport_with_wait(open_transport: Any, usb: Any, *, wait_s: float, **kwargs: Any) -> Any:
    """Claim the camera, and retry for ``wait_s`` seconds. Nothing is sent here.

    macOS starts its photo-import agent when a camera appears on USB. The agent
    needs one to two seconds. A caller that waits here claims the camera first
    after a cable replug. Each attempt enumerates and claims the interface only.
    """
    deadline = time.monotonic() + max(0.0, wait_s)
    while True:
        try:
            return open_transport(usb, **kwargs)
        except proto.TransportError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(CLAIM_RETRY_S)


def wait_for_replug(
    find_devices: Any, usb: Any, *, wait_s: float, product_id: int | None = None
) -> bool:
    """Wait until the camera is absent from USB. Nothing is sent and nothing is claimed.

    macOS starts its photo-import agent again and again. After a stage of this tool,
    a new instance of the agent got the camera and left a PTP session open
    (measured 2026-12-05: 169 s after a clean session close, the camera answered
    ``0x201E``). Only a cable replug clears that session. A caller that waits here
    sees the camera leave first. ``open_transport_with_wait`` then claims it when
    it appears again. Return False when the camera stays for ``wait_s`` seconds.
    """
    deadline = time.monotonic() + max(0.0, wait_s)
    while True:
        present = any(
            product_id is None or int(item["product_id"]) == product_id
            for item in find_devices(usb)
        )
        if not present:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(CLAIM_RETRY_S)


def _emit(report: dict[str, object]) -> None:
    print(json.dumps(report, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Send the C 2.00 RAM-only injector plan to a ZR. Dry-run by default."
    )
    ap.add_argument("--plan-dir", type=Path, required=True)
    ap.add_argument(
        "--stage",
        choices=STAGES + ("all",),
        default="all",
        help="one stage for a live run; 'all' prints every stage in a dry-run",
    )
    ap.add_argument("--live", action="store_true", help="open the USB cable and send")
    ap.add_argument("--approve-plan-sha256", default=None)
    ap.add_argument("--approve-ram-write", default=None)
    ap.add_argument("--product-id", type=lambda v: int(v, 0), default=None)
    ap.add_argument("--timeout-ms", type=int, default=5000)
    ap.add_argument(
        "--wait-for-camera",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="live run: retry the interface claim for this many seconds while the camera"
             " is absent or held (use after a cable replug). Nothing is sent while it waits",
    )
    ap.add_argument(
        "--wait-for-replug",
        action="store_true",
        help="live run: with --wait-for-camera SECONDS, first wait until the camera is absent"
             " from USB, then claim it when it appears again. Use before each stage on macOS."
             " Nothing is sent and nothing is claimed while it waits",
    )
    return ap


def main(argv: list[str] | None = None, *, usb: Any = None, transport: Any = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        plan = load_plan(args.plan_dir)
    except (PlanError, OSError, ValueError) as exc:
        _emit({"result": "refused", "error": f"{type(exc).__name__}: {exc}"})
        return 2
    stages = list(STAGES) if args.stage == "all" else [args.stage]
    if not args.live:
        _emit({"mode": "dry-run", "camera_commands_sent": 0, "stages": [
            dry_run_report(plan, stage) for stage in stages
        ]})
        return 0
    if args.stage == "all":
        _emit({"result": "refused", "error": "a live run takes exactly one --stage"})
        return 2
    try:
        approval = Approval.from_flags(
            plan_sha256=plan.plan_sha256,
            approve_plan_sha256=args.approve_plan_sha256,
            stage=args.stage,
            phrase=args.approve_ram_write,
        )
    except SenderRefused as exc:
        _emit({"result": "refused", "error": str(exc)})
        return 2

    from tools import zr_usb_live as live

    holder: dict[str, Any] = {}

    def current_write() -> tuple[bytes, bytes] | None:
        session = holder.get("session")
        return session.current_write() if session is not None else None

    def refuse_before_cable(error: str) -> int:
        # Nothing was claimed, so no container went out.
        _emit({
            "result": "refused",
            "stage": args.stage,
            "plan_sha256": plan.plan_sha256,
            "camera_commands_sent": 0,
            "error": error,
        })
        return 2

    if transport is None:
        if usb is None:
            usb = live._load_usb()
        if args.wait_for_replug:
            try:
                gone = wait_for_replug(
                    live.find_nikon_devices, usb,
                    wait_s=args.wait_for_camera, product_id=args.product_id,
                )
            except proto.TransportError as exc:
                return refuse_before_cable(f"{type(exc).__name__}: {exc}")
            if not gone:
                return refuse_before_cable(
                    "no cable replug: the camera stayed on USB for "
                    f"{args.wait_for_camera:g} seconds. Pull the cable out and put it in again"
                )
        try:
            transport = open_transport_with_wait(
                live.open_nikon_transport,
                usb,
                wait_s=args.wait_for_camera,
                product_id=args.product_id,
                timeout_ms=args.timeout_ms,
                transport_cls=live_transport_class(live.UsbPtpTransport),
                transport_kwargs={"current_write": current_write},
            )
        except proto.TransportError as exc:
            # The claim failed, so no container went out.
            return refuse_before_cable(f"{type(exc).__name__}: {exc}")
    session = PlanSession(transport, steps=build_steps(plan, args.stage), approval=approval)
    holder["session"] = session
    report = session.run()
    _emit(report)
    return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
