# The service command table of the Nikon ZR (firmware 1.10, 1.11 and 2.00)

Date: 2026-11-29. Source: the decrypted application `eg` of the three official packages ([[zr-package-key]] of the memory cards). Offline static analysis only. The agent sent no camera command for this document.

## 1. Result

- The application registers **192 service commands**. The set is the same in 1.10, 1.11 and 2.00.
- **Subcommand `F033` is a memory write.** It is present in all three versions. Its data function copies the bytes of the data container to the address of the command (`memcpy`, up to 1024 bytes).
- `F032` (the memory read) and `F033` (the memory write) use the **same deny-list gate**.
- The write works only for an address in "normal memory" in the `0xa0_` form. For other addresses the command answers OK and writes nothing.
- A public note says that `F033` is absent on the ZR with firmware 1.11. The code shows that the command is in the table of 1.11 and 1.10 too.

## 2. Where the table is

- The application image is linear: virtual address = offset in `eg` + `0x40160000`.
- The table is at virtual `0x44443F50`. In `eg2210_0200i0.b` that is offset `0x42E3F50`. In 1.11 it is at `0x42D86A0`, in 1.10 at `0x42D86B0`.
- The function at virtual `0x4085A57C` returns the table address.
- The old notes of this project call the image at bus `0xE16C00000` "C0". That image is `eg` from offset `0xA0000`. An old "C0 offset" X is `eg` offset X − `0xBFC60`, thus virtual address X + `0x400A03A0`.

## 3. Format of one record (48 bytes)

The accessor functions at `0x4085A57C` to `0x4085A644` show the format.

| Offset | Size | Content |
|---|---|---|
| `+0x00` | 2 | Subcommand (u16). A zero ends the table. |
| `+0x02` | 1 | Attribute byte. Role not known. |
| `+0x08` | 8 | Argument for the three functions. |
| `+0x10` | 8 | Function A, or 0. Receives the argument. |
| `+0x18` | 8 | Function B, or 0. The check. Returns bit 0 = permitted. |
| `+0x20` | 8 | Function C. Produces the response. |
| `+0x28` | 8 | A value. In many records it is function B − 4. Role not known. |

## 4. The commands

| Group | Subcommands | Count |
|---|---|---|
| `F0xx` | `F001`–`F007`, `F021`, `F022`, `F024`–`F02A`, `F02C`–`F033`, `F038`–`F041`, `F044`–`F052`, `F059`, `F05C`–`F05E`, `F061`, `F063`–`F069`, `F06B`–`F06E`, `F070`–`F077`, `F079`, `F091`–`F097` | 80 |
| `F1xx` | `F100`, `F111`–`F114`, `F131`–`F142`, `F162`–`F166`, `F1A1`–`F1B3`, `F1F1`–`F1F5`, `F1F8`, `F1F9` | 54 |
| `F2xx` | `F221`, `F22A`, `F251`, `F253`–`F255`, `F271`–`F27F`, `F2B1`, `F2B3`–`F2BE` (without `F277` and `F2B7`) | 32 |
| `A0xx`, `B0xx` | `A001`–`A006`, `A101`, `A102`, `B002`–`B004`, `B006` | 12 |
| `C0xx` | `C001`, `C002`, `C151`, `C152`, `C160`–`C165` | 10 |
| `F3xx` | `F341`–`F344` | 4 |

The complete list with the function addresses of 2.00 is in the local file `runs/eg-analysis/service-table-2.00.txt` (not in Git). `runs/eg-analysis/service_table.py PACKAGE_PART` prints it.

## 5. The read `F032` and the write `F033` (2.00)

| Record | Function A (`+0x10`) | Check (`+0x18`) | Response (`+0x20`) |
|---|---|---|---|
| `F032` | 0 | `0x4085CD00` | `0x4085CE64` |
| `F033` | `0x4085D074` | `0x4085D0C8` | `0x4085D15C` |

- The request holds the address at `+0x10` (low 32 bits) and `+0x14` (high 32 bits), and the length at `+0x18`.
- Both check functions need a length from 1 to 1024. A longer or empty length gives the refusal `0x2001` with code `0x201D`.
- Both check functions call the same gate at `0x4085CD74` with the first and the last address of the range.
- Function A of `F033` returns the place for the bytes of the data container. For a normal address that is the receive buffer of the service. For another address it is the address itself with a limit of 1024 bytes.
- The response function of `F033` calls `memcpy(address, receive buffer, length)` at `0x414888C0` only when the selector at `0x413852C4` says "normal memory". Then it answers `0x2001` with the length.

## 6. The two guards of the write

**The gate (`0x4085CD74`) denies a range that meets:**

1. `0xA02D49000` to `0xA02D4C000` (12 KiB).
2. `0xA16C00000` to `0xA1822B000` (the image at bus `0xE16C00000` in the `0xa0_` form: the service code and more).
3. `0x40000000` to `0x47FFFFFF` (start below `0x48000000`, end `0x40000000` or higher: the 128 MiB flash window). Rule 4 additionally denies `start <= 0x4649FFFF` and `(end >> 19) > 0x8C8` (`end >= 0x46480000`, the `0x46480000..0x4649FFFF` flash sub-window). Together Rules 3 and 4 deny the flash window `0x40000000..0x47FFFFFF` (the conservative offline Python tool guard still keeps an upper bound above the `0x400000000` alias).
4. The run-time region 9 (the settings block, base `0xA037A0C00`, size `0x1FFFC` on 2026-11-28).

**The selector (`0x413852C4`) permits an address only when two conditions hold.**

- The range table at `0xA058EBBE0` has the address in a record with flags 0 ("normal memory": `0xA01800000` to `0xA19B2B000`, and from `0xA2A874400`).
- The address is below `0xC40000000`.

Thus a write must use the `0xa0_` form. With an `0xe_` address the response function makes no copy.

## 7. What is not known

- The dispatcher in the service handler: the order of the calls, and how it uses the result of function A. It is possible that the dispatcher receives the data container directly into the address that function A returns. Then an `0xe_` address would write memory too. Analyze the dispatcher before any test.
- The public note for the Z 7 II: a data container sent with `0x94FD` is never used and the camera hangs until a power cycle. The data container of `F033` goes with `0x94FE`.
- Nobody tested `F033` on the ZR. The table proves that the command exists. It does not prove that the camera accepts it in each state.

## 8. Rules

- A write to the memory of the camera is a RAM write. It needs a new, explicit approval of the owner for that step (memory card `safety-rules`, rule 8). Nothing in this document is an approval.
- Until then: never send `0x94FE` and never send a data container.

## 9. Method

- `runs/eg-analysis/egdis.py` (local): disassembly of `eg` with Capstone.
- `runs/eg-analysis/service_table.py` (local): reads the table from a decrypted part.
- The three function addresses of each record come from the file. Their meaning comes from the accessor functions and from the disassembly of the functions of `F032` and `F033`.
