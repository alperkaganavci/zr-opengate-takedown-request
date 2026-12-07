# Service Dispatcher and 192-Command Classification of the Nikon ZR (Firmware 2.00)

Date: 2026-11-29. Source: offline static analysis of `eg2210_0200i0.b` (`VA = eg_offset + 0x40160000`; `.data RAM_VA = 0xA02808000 + (eg_offset - 0x4F63000)`). No camera command, no USB access, no write payload design. Local detail: `runs/eg-analysis/REPORT-C.md` and `runs/eg-analysis/service-commands-2.00.txt`.

## 1. Key Findings

- **Address note:** `0x4085A3F4` in earlier notes corresponds to old C0 offset `0x7BA3F4`, whose true VA in `eg2210_0200i0.b` is `0x4085A794` (via `+0x400A03A0`).
- **Pre-gate write behavior in `F033`:** On `0x94FE`, `funcA` (`0x4085D074`) runs in State 1 **before** the session check, service-mode hook, length check, and deny-list gate (`0x4085CD74`). For normal RAM (`0xA0_` `< 0xC40000000`), `funcA` returns the safe `2` MiB PTP buffer (`0x4083AF50`). For non-normal addresses (including `0xE_`), `funcA` returns the command address itself (`max_len = 1024`) directly to the USB Bulk-OUT layer.
- **Record `+2` byte:** metadata only (`1` for `53` read commands, `0` for `139` commands). Accessor `0x4085A5B4` has `0` callers.
- **Record `+0x28`:** startup initializer `init_fn(arg, subcmd)` called for all `192` records by `0x4085A53C` (from `0x408399D0`).

## 2. C1: Dispatcher Paths and Order

The 64-byte PTP opcode entries sit in `.data` at `RAM 0xA029DE488..0xA029DE540` inside the 153-entry table at `RAM 0xA029DBFC8`. All three set `+0x18 = 0` (`GetDeviceInfo` hides them).

| Opcode | Entry (RAM) | `data_dir` | `funcA` (`+0x20`) | `check` (`+0x28`) | `response` (`+0x30`) | Path |
|---|---|---|---|---|---|---|
| `0x94FD` | `0xA029DE488` | `0` | `0` | `0x4085A648` (`-> 0x4085A794`) | `0x4085A650` (`-> 0x4085A868`) | State 1 -> `check` -> `response` -> State 3 |
| `0x94FE` | `0xA029DE4C8` | `2` (Host->Cam) | `0x4085A658` (`-> 0x4085A6FC`) | `0x4085A668` (`-> 0x4085A794`) | `0x4085A670` (`-> 0x4085A868`) | State 1 (`funcA`); if `1` -> State 2 (USB RX) -> `check` -> `response` |
| `0x94FF` | `0xA029DE508` | `1` (Cam->Host) | `0` | `0x4085A678` (`-> 0x4085A794`) | `0x4085A680` (`-> 0x4085A868`) | State 1 -> `check` -> `response` (`0x4083B230`) -> State 3 |

Execution order in the PTP state machine (`0x40839CE4`, `0x40839E7C`, `0x40839F78`):

1. **State 1 (`0x40839CE4`):** parses command (`0x4083AC1C`), clears `0x200`-byte scratch buffer (`0x4083AF94`), calls `ptp_get_recv_buf` (`0x4083ACF0` -> `0x4083AA0C`).
2. **Pre-check `funcA` (`0x4083AA0C`, ONLY when `data_dir == 2`):** calls `0x4085A6FC` (`0x4085A740` subcommand lookup -> `0x4085A5BC`). If `funcA` returns `1`, `0x4083B038` (`0x403580C0`) stores `dst_ptr` (`RAM 0xA034A2560`) and `max_len` (`RAM 0xA034A2698`), calls `0x408B1F20` (`0x403592D8`) to start Bulk-OUT RX, and sets `state = 2`. Otherwise it skips State 2.
3. **Check phase (`0x4083AD70` -> `0x4083AA2C`):**
   - Session open check (`0x408393E0`, else `0x2003`).
   - For `data_dir == 2`: calls `funcA` a second time for `max_len` and checks `(received_len - 12) <= max_len` (`0x4083AACC..0x4083AAE0`, else `0x2007` with `flag=2`).
   - Calls `0x4085A794`: checks PTP state (`0x40357D94`, else `0x2006`), looks up record (`0x4085A740`, else `0x201D`), calls service-mode hook `[0xA0569C8A8]` (bypassed only for `0xF001`, else `0xA004`), then calls `record->check` (`0x4085A5D4`).
   - Checks internal status `0x40838FF8 == 0x2001`.
4. **Response phase (`0x4083AE24` -> `0x4083AB24` -> `0x4085A868` -> `0x4085A600`):** calls `record->response(arg, req)`.
5. **Sender `0x4083B040(x0=req, w1=code, w2=count, x3=param_array, w4=flag)`:** clamps `count <= 5`; `flag == 2` calls `0x4083B230(req, NULL, 0, 5000)` to transmit an empty `0`-byte data container before the response; `flag == 1` aborts via `0x408B1F30`; `flag == 0` sends the response container via `0x408B1F28`.

## 3. C2: Data Container Handling and Hang Conditions

- **Receive buffer:** `0x4083AE40` allocates a `0x200100 + 2 * align` byte buffer (`RAM 0xA05690DE8` / `0xA05690DF0`); `0x4083AF50` returns `[0xA05690DF0] + 0xC` and `0x4083AF8C` returns `0x1FFFF8` bytes (`2,097,144` B).
- **State 2 wait:** `0x40839E7C..0x40839F74` sets no timer (unlike State 1, which starts a `200` ms timer at `0x40839E44`). State 2 waits indefinitely until USB data complete (bit `3`), disconnect (bit `6`), cancel (bits `7`/`8`), or reset (bit `16`).
- **Hang condition 1 (unexpected host data):** sending a data container on `0x94FD`, `0x94FF`, or `0x94FE` with `funcA == 0` / returning `0` leaves Bulk-OUT RX unarmed (`0x408B1F20` not called) and stalls Bulk-OUT.
- **Hang condition 2 (missing host data):** sending `0x94FE` with `funcA` returning `1` (`F033`, `F074`, `A0xx`) puts the camera in State 2 with no timeout until USB cancel/reset.
- **On-paper `F033` sequence:** Host sends `0x94FE` command `[0xF033, addr_lo, addr_hi, length, 0]` (`length` `1..1024`, `addr` in `0xA0_` normal RAM) -> `0x4085D074` selects `[0xA05690DF0] + 0xC` -> Host sends `0x94FE` data container -> `0x4085D0C8` checks `1 <= length <= 1024` and gate `0x4085CD74` -> `0x4085D15C` runs `memcpy(addr, recv_buf + 0xC, length)` and returns `0x2001` with `[0x2001, length]`.

## 4. C3: Risky Commands and 192-Command Classes

- **Direct RAM write (`1`):** `F033` (`0x4085D074` / `0x4085D0C8` / `0x4085D15C`).
- **NVM / flash / settings commits (`15`):** `F005`, `F024`, `F028`, `F02C`, `F02F`, `F030`, `F03C`, `F03F`, `F04D`, `F059`, `F05E`, `F075`, `F079`, `F166`, `F2BC` (call `0x4085A980` / `0x4085A9C4` / `0x4085BC3C`).
- **Settings / region writes without commit (`7`) & hash check (`1`):** `F004`, `F022`, `F026`, `F02E`, `F06C`, `F111`, `F112`, plus `F031` (`0x4085CCC0` verify).
- **Other `0x94FE` data writes (`22`):** `F02A`, `F03B`, `F03E`, `F045`, `F047`–`F049`, `F04F`, `F05D`, `F06D`, `F074`, `F1F8`, `F253`, `C163`, and storage writes `A001`–`A006`, `A101`, `A102`.
- **Mode changes, shell, and hardware (`79`):** `F001`/`F002` (service session), `F040`/`F041`/`F1F1`–`F1F5`/`F27A` (camera control), `B006` (`0x4086B5C0`, runs Linux `"sh iperf -c 192.168.99.11  -t 7200 &"` via `0x40E018A8`), `F091`–`F097` (AF/shutter), `F271`–`F27F` (peripheral/HW), `F341`–`F344` (lens/mount), and ISP/device/media controls (`F13x`, `F1Ax`, `F22x`, `F2Bx`, `C151`).
- **Totals across `192` commands:** `read` `66` (incl. `F006`, `F021`, `F025`, `F029`, `F02D`, `F040`, `F050`), `mode change` `55`, `register or peripheral` `24`, `flash or settings` `23`, `write` `23`, `not known` `1` (`F2BA`), `remap` `0`.
- **Why a public 1.11 test reported `F033` absent:** hidden opcode in `GetDeviceInfo`, wrong opcode (`0x94FD`/`0x94FF`), `0x201D` refusal matches unknown subcommand, `flag=2` empty Bulk-IN on gate denial inside `0x94FE`, and `0xE_` addresses skip the response `memcpy`.
