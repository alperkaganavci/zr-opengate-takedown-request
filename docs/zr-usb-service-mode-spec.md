# Nikon ZR USB Service-Mode Wire Specification and Firmware C 2.00 Risk Dossier

**Document status:** Offline zero-contact specification (`LAB-03`, Phase 1).
**Reference implementation:** `tools/usb_service_protocol.py` (pure Python 3.12 standard library, zero hardware imports).
**Firmware C 2.00 status:** **UNVERIFIED**.

---

## 1. Safety Boundary and Approval Rule

Every agent and developer in this repository must obey `AGENTS.md` Rules 1 through 3 without exception:

1. Do not flash anything on the Nikon ZR.
2. Do not decrypt, repack or patch a firmware package without the approval of the owner for that action.
3. Do not send a command to the camera without the approval of the owner for that command. A memory read in service mode is also a command.

Apply these operational boundaries at all times:

- Phase 1 and Phase 2 make **zero physical camera contact**.
- `tools/usb_service_protocol.py` imports zero USB libraries (`usb` and `pyusb` are absent) and never enumerates USB Vendor ID `0x04B0`.
- An owner approval for offline protocol modeling does not approve a live USB connection or a live memory read.
- If the owner approves a read command in a later phase, keep all captured bytes in gitignored local folders (`captures/`). Never commit, push, or upload captured camera memory.

---

## 2. USB Still Image Transport and 12-Byte PTP Container Wire Layout

Nikon Z bodies expose standard Picture Transfer Protocol (PTP, ISO 15740) over USB Still Image transport. No custom kernel driver replacement is needed when the host OS releases the interface cleanly.

### USB Interface Parameters

| Field | Value | Notes |
|---|---|---|
| USB Vendor ID (`idVendor`) | `0x04B0` | Nikon Corporation |
| USB Interface Class | `6` (`0x06`) | Still Image Capture |
| USB Interface Subclass | `1` (`0x01`) | Still Image Capture |
| USB Interface Protocol | `1` (`0x01`) | Picture Transfer Protocol (`6/1/1`) |
| Endpoints | `Bulk-OUT`, `Bulk-IN`, `Interrupt-IN` | Command and Data phases use Bulk pipes |

### 12-Byte Little-Endian PTP Container Header (`<IHHI`)

Every Command, Data, and Response container starts with a 12-byte little-endian header:

| Byte Offset | Width | `struct` Field | Name | Allowed Values |
|---|---|---|---|---|
| `0x00..0x03` | `u32` | `<I` | `length` | Total container byte count (`12 <= length <= 1048576`) |
| `0x04..0x05` | `u16` | `<H` | `kind` | `1` = Command, `2` = Data, `3` = Response |
| `0x06..0x07` | `u16` | `<H` | `code` | PTP operation code or response status code |
| `0x08..0x0B` | `u32` | `<I` | `transaction_id` | `0` pre-session, `1..0xFFFFFFFE` inside an owned session |
| `0x0C..end` | `0..20 B` or data | `<0..5I` or raw | `payload` | Up to five `u32` parameters for `kind` `1` or `3`, or raw bytes for `kind` `2` |

### Reference Wire Vector (`GetDeviceInfo`, `0x1001`)

Before `OpenSession`, `GetDeviceInfo` (`0x1001`) carries zero parameters and `transaction_id = 0`. Its exact 12-byte wire representation is:

```text
0c 00 00 00 01 00 01 10 00 00 00 00
```

- Bytes `0x00..0x03`: `0x0000000C` (`12` bytes)
- Bytes `0x04..0x05`: `0x0001` (`CONTAINER_COMMAND`)
- Bytes `0x06..0x07`: `0x1001` (`GET_DEVICE_INFO`)
- Bytes `0x08..0x0B`: `0x00000000` (`transaction_id = 0`)

The `DeviceInfo` Data container (`kind = 2`) encodes UTF-16LE strings with a 1-byte code-unit count prefix (`num_chars`). When `num_chars > 0`, the final `u16` unit must equal `0x0000`, and no interior `u16` unit (`0..num_chars - 2`) may equal `0x0000`. `parse_device_info_strings` rejects interior NUL units, missing terminators, truncated fields, and trailing bytes with `ProtocolFramingError`.

---

## 3. Read-Only Opcode Allowlist and Hard-Banned Commands

`encode_command` enforces a default-deny gate before `struct.pack` emits any bytes. Every parameter must satisfy `type(p) is int` (`bool` values `True` and `False` raise `PermissionError`) and fit in unsigned 32-bit range `0..0xFFFFFFFF`.

### Allowlisted Read-Only Command Shapes

| Operation | Opcode | Parameters (`u32`) | Wire Size | Purpose |
|---|---|---|---|---|
| `GetDeviceInfo` | `0x1001` | `()` | `12 B` | Read camera model and firmware version string (`tid = 0`) |
| `OpenSession` | `0x1002` | `(1,)` | `16 B` | Open standard PTP session `1` (`tid = 0`) |
| `CloseSession` | `0x1003` | `()` | `12 B` | Close an owned standard PTP session |
| `OpenInternal` | `0x94FD` | `(0xF001, 0, 0, 0, 0)` | `32 B` | Enter vendor maintenance read session |
| `CloseInternal` | `0x94FD` | `(0xF002, 0, 0, 0, 0)` | `32 B` | Exit an owned vendor maintenance session |
| `ReadMemory` | `0x94FF` | `(0xF032, addr_lo, addr_hi, length, 0)` | `32 B` | Read `1..1024` bytes at 64-bit address `(addr_hi << 32) \| addr_lo` |

### Survey-Noted C 1.11 Read Subcommands Disabled by Default

Public survey notes (`Fenestra` issue #16) list six other read subcommands on stock ZR firmware C 1.11:

- `0xF021` and `0xF025`: persistent settings images.
- `0xF029`: sensor block.
- `0xF02D`: configuration block (`131,068` bytes).
- `0xF040`: variable offset and length reader.
- `0xF050`: small version record.

`encode_command` blocks all six subcommands (`PermissionError`) so the memory collector surface stays restricted to `0xF032` bounded reads.

### Hard-Banned Opcodes and Subcommands

`encode_command` raises `PermissionError` before byte serialization on every command below:

| Banned Opcode / Subcommand | Classification | Hazard Reason |
|---|---|---|
| Opcode `0x94FE` | Vendor write channel | Writes host data into vendor maintenance handlers |
| Subcommand `0xF033` | Memory write | Mutates live camera RAM or MMIO state |
| Subcommands `0xF100..0xFFFF` (`0xF1` / `0xF1xx`, `0xF2` / `0xF2xx`) | Hardware actuation | Drives physical body hardware and can leave the camera body in a bad state requiring a battery pull (`Fenestra` issue #5) |
| Opcodes `0x95E0..0x95E3` | `FXP2` loader extension | Custom third-party RAM execution channel outside stock firmware |
| Opcode `0x92F0` | Legacy vendor service | Unverified legacy service command outside EXPEED 7 read allowlist |
| `0xF032` with `length < 1` or `length > 1024` or `param4 != 0` | Out-of-bounds read | Exceeds verified 1 KiB transfer ceiling or sets reserved flags |

---

## 4. Session State Machine, Double-Read Consistency, and Taint-on-Error Rules

`ServiceModeCollector` tracks session state with `SessionOwnership` (`NOT_OPENED`, `OWNED`, `ALREADY_OPEN`, `UNKNOWN`, `CLOSE_ACKNOWLEDGED`) and enforces five invariants:

1. **Transaction ID Sequencing.**
   - While `standard_session != OWNED`, commands (`0x1001` and `0x1002`) transmit `transaction_id = 0`.
   - Once `0x1002(1)` returns `0x2001` (`PTP_OK`) with zero data and zero response parameters, `standard_session` becomes `OWNED` and `next_transaction_id` increments `1, 2, 3, ...` up to `0xFFFFFFFE`.
2. **Standard `0x201E` (`Session_Already_Open`) Non-Close Rule.**
   - If `0x1002(1)` returns `0x201E`, another host client (such as macOS `ptpcamerad`) already owns the PTP session.
   - The collector sets `standard_session = ALREADY_OPEN`, aborts immediately with `ProtocolStateError`, and sends **zero** `0x1003` (`CloseSession`) commands during cleanup.
3. **Internal Maintenance Reply Validation and `0x201E` Non-Close Rule.**
   - Every `0x94FD` and `0x94FF` Response container must return outer `code == 0x2001` **and** five response parameters `[0x2001, 0, 0, 0, 0]`.
   - If `0x94FD(0xF001, 0, 0, 0, 0)` returns outer `0x2001` with parameters `[0x201E, 0, 0, 0, 0]`, the collector sets `maintenance_session = ALREADY_OPEN`, aborts `0xF032` reads, skips `0xF002` so it never closes a foreign maintenance session, and still closes its own `OWNED` standard session via `0x1003`.
4. **Consecutive Double-Read SHA-256 Verification (Zero Retries).**
   - Before touching the transport, `assert_span_allowed` verifies that `[address, address + length)` lies completely inside one sorted, non-overlapping `AddressRange` window.
   - Each chunk (`1..1024` bytes) runs two back-to-back `0x94FF(0xF032)` reads (`first` and `repeated`) with distinct transaction IDs.
   - Both reads must return exact `chunk_len` bytes and identical SHA-256 digests (`sha256(first) == sha256(repeated)`). Any byte change raises `ProtocolConsistencyError` with zero automatic retries.
5. **Taint-on-Error Cleanup Suppression.**
   - Any `TransportError`, timeout, `ProtocolFramingError`, or unexpected response code sets `transport_usable = False`.
   - Once `transport_usable` is `False`, cleanup transmits **zero** further PTP containers (suppressing both `0xF002` and `0x1003`) and calls only `release_interface()`.

---

## 5. Known ZR C 1.11 Memory Apertures and Non-Atomic Capture Limits

On stock Nikon ZR firmware C 1.11 (`Fenestra` issue #16 and `zr-qemu` input documentation), two 64-bit read apertures are reported:

| Aperture Label | C 1.11 Address Span | Observed Contents |
|---|---|---|
| `0xa0_` work RAM | `0xa00000000..0xa16bff000` | Live RTOS work RAM and copied runtime state |
| `0xe_` / `0xe16c_` window | `0xe16c00000..0xe2a874400` | Executable AArch64 image and UI resource tables |

Every engineer working with service-mode specifications must account for four hard limitations:

- **Unmapped reads hang the USB link.** Reading an unmapped address inside or near an aperture stalls the camera USB stack. The camera recovers only after a physical power cycle.
- **Chunked reads are non-atomic (`atomic_snapshot = False`).** The camera RTOS continues running across consecutive `1024`-byte USB transactions. Double-read SHA-256 checks catch intra-chunk mutation, but cross-chunk pointers in `0xa0_` RAM can still reflect different ticks.
- **Service mode is not a recovery or unbrick mechanism.** No public document shows a firmware reflash, version downgrade, or boot recovery command in service mode. During the Nikon Zf cold-boot restart loop (`FEN-CASE-0001`), the camera did not answer on USB at all.
- **An `0xe_` memory dump cannot replace a `.bin` firmware container repack.** Building an installable firmware update still requires the outer `ZR__0200.bin` AES-256-CTR + SHA-1 container workflow verified in Phase 6.

---

## 6. Host OS Transport Constraints (macOS ptpcamerad and Lima Apple vz)

Two host platform constraints govern this Apple Silicon lab:

- **macOS `ptpcamerad` interface contention.** When a Nikon camera connects over USB in MTP/PTP mode on macOS, `ImageCaptureCore` launches `ptpcamerad` (`PTPCamera.app`). `ptpcamerad` claims exclusive `IOUSBHostInterface` ownership on `0x04B0`, causing `libusb` (`pyusb` or `rusb`) to fail with `LIBUSB_ERROR_ACCESS`, or opens a background PTP session so `OpenSession(0x1002)` returns `0x201E` (`Session_Already_Open`). `Fenestra` contains no macOS rule and no macOS transport code. Correction on 2026-11-28: an earlier revision of this document stated that `Fenestra` refuses macOS with a `RuntimeError`. A search of the reference clone for `darwin` and `ptpcamera` found no such statement, thus that attribution was wrong. The macOS behavior above is general operating-system behavior. `tools/zr_usb_live.py` is the live cable link of this lab. Its `list` mode shows the photo-import processes, and its `--stop-ptp-agent` flag stops them.
- **Lima and Docker Desktop Apple `vz` lack USB bulk passthrough.** The Ubuntu 24.04 `arm64` guest VM used for `zr-qemu` runs on Apple `Virtualization.framework` (`vz`). Apple `vz` does not pass raw USB Still Image (`6/1/1`) bulk endpoints to Linux guests.
- **Prerequisite for any future owner-approved live read.** All Milestone v1 protocol tests run 100% offline against `MockPtpTransport`. If the owner ever approves a live read in a future phase, prefer a bare-metal Linux or Windows host, or verify complete `ptpcamerad` quiescence before opening `0x04B0` and abort immediately on `0x201E`.

---

## 7. Firmware C 2.00 Risk Dossier and Phase 3 Gate Sequence

The owner's Nikon ZR runs firmware **C 2.00**.

**Literal status statement:** The state of service mode on ZR C 2.00 is unknown. Service mode on Nikon ZR firmware C 2.00 is classified as **UNVERIFIED**.

### Concrete Unverified Points on Firmware C 2.00

- Whether Nikon kept `0x94FD` (`0xF001` / `0xF002`) enabled on retail firmware C 2.00 is unknown.
- Whether `0x94FF` (`0xF032`) accepts the same 64-bit `(addr_lo, addr_hi)` parameter layout on C 2.00 is unknown.
- Whether the `0xa0_` and `0xe16c_` mapped aperture start and end addresses shifted in C 2.00 is unknown.
- Whether an out-of-range `0xF032` read on C 2.00 returns an error code, hangs USB until power cycle, or triggers a persistent fault is unknown.

### Mandatory Phase 3 Gate Sequence

Do not probe C 2.00 over USB to discover these answers. Follow this strict sequence instead:

1. Complete Phase 1 and Phase 2 with zero camera contact and zero firmware decryption.
2. At Phase 3 entry, request explicit owner approval under `AGENTS.md` Rule 2 to inspect plaintext C 2.00 `MAIN` offline from `ZR__0200.bin` (Container Path A/B) inside gitignored local storage.
3. Import C 2.00 `MAIN` into headless Ghidra `12.2` (`MAXMEM=8G`, base `0x40160000`) and disassemble the C 2.00 PTP vendor command dispatch table (`0x94FD`, `0x94FE`, `0x94FF`) and the `0xF032` address-validation routine statically.
4. Only if static C 2.00 disassembly proves `0xF001`, `0xF032`, and exact mapped aperture bounds — and only if a supplementary read is still needed and separately approved by the owner under `AGENTS.md` Rule 3 — may a read-only C 2.00 command ever be considered.
