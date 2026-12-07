/* Freestanding AArch64 one-shot remap stub for Nikon ZR C 2.00 (Step 2, option B).
 *
 * Purpose: turn a staged RAM copy of a code page into the live page, one time,
 * then continue the service command as if nothing happened.
 *
 * Why a stub at all: the service write command F033 can never write the hook
 * pages. The gate (VA 0x4085CD74) denies 0x40000000..0x47FFFFFF and the copy1
 * RAM window by address value. The host therefore writes patched pages to free
 * work RAM. The live hook VAs are 2 MiB blocks in the TLB; a data write alone
 * changes nothing. The stub calls the firmware remap routine, which splits the
 * 2 MiB block into an L3 table, installs the 4 KiB page descriptor, then does
 * the TLB and I-cache maintenance.
 *
 * Remap call: 0x413867D8(va, pa, size)
 *   0x4016EB68  PTE update through mmu_ctx 0xA05AD53A0, flags 0xF
 *   0x4016F178  dsb; tlbi vae1is; dsb; isb for every 4 KiB page
 *   0x4016F27C  ic ialluis / ic ivau; dsb; isb
 *
 * One gap in that path: it does not clean the D-cache. The F033 handler copies
 * with memcpy (0x4085D15C -> 0x414888C0), so the staged bytes can sit dirty in
 * the D-cache of the core that runs the service command. The stub runs on that
 * same core (the trigger is the response handler of the same command), so it
 * cleans the staging VAs to PoC before the remap. The firmware then broadcasts
 * the TLB and I-cache maintenance to the inner shareable domain.
 *
 * Start conditions (the host guarantees them, see docs/ram-injector-c200-plan.md):
 *   - the host writes this code and the request table through the identity pool VA
 *     of the page (a "normal" address, so F033 copies the data). The page is fetched
 *     through the read-only alias at VA 0x80001000, AttrIndx = 3 (Write-Back),
 *     AP = 3, PXN = 0, UXN = 1, from an L1 entry that was zero before the plan ran,
 *     so no stale TLB entry exists.
 *   - the pool pages are Write-Back memory. The host sends padding passes after
 *     the last plan write, so the tables and these bytes have left the L1 data
 *     cache before the trigger. No writable alias of this page exists.
 *   - the request table sits in the same page at +0x400:
 *         +0x400 u32 count
 *         +0x404 u32 magic  (must equal 0x524D5031 "RMP1")
 *         +0x408 count pairs of u64 hook_va, u64 staging_pa
 *         +0x500 u64 original_target  (the response handler to chain to)
 *         +0x508 u64 trigger_slot     (record + 0x30, holds STUB_RUN_VA)
 *         +0x510 u64 staging_va_base  (WB alias of the staging pages)
 *
 * The stub does nothing unless the control block magic and the table magic are
 * valid. It restores the trigger slot and tail-calls the original handler, so
 * the service command completes normally and later commands take the stock path.
 * After the remap it reads the live tables back (L1[1] -> L2 -> L3) and counts
 * every hook page that does not map its staging page at OG_CTRL + 0x40. The
 * firmware remap routine has no status return, so this is the only failure
 * signal. Nothing here is written to Flash, NVM or region 9.
 */

.section .text.entry, "ax", %progbits
.align 2

.equ    OG_CTRL_ADDR,   0xA065CF000
.equ    OG_CTRL_MAGIC,  0x4F473332
.equ    REMAP_FN,       0x413867D8
.equ    L1_TABLE_ADDR,  0xA0650C000   /* TTBR0: L1[1] covers 0x40000000..0x7FFFFFFF */
.equ    TABLE_OFF,      0x400
.equ    TABLE_MAGIC,    0x524D5031
.equ    DONE_OFF,       0x38
.equ    CALLS_OFF,      0x3C
.equ    FAILS_OFF,      0x40
.equ    ORIG_OFF,       0x500
.equ    SLOT_OFF,       0x508
.equ    SVABASE_OFF,    0x510
.equ    PAGE_SIZE,      0x1000

.macro LOAD_U32 reg, value
    movz    \reg, #(\value & 0xffff)
    movk    \reg, #((\value >> 16) & 0xffff), lsl #16
.endm

.macro LOAD_U64 reg, value
    movz    \reg, #(\value & 0xffff)
    movk    \reg, #((\value >> 16) & 0xffff), lsl #16
    movk    \reg, #((\value >> 32) & 0xffff), lsl #32
    movk    \reg, #((\value >> 48) & 0xffff), lsl #48
.endm

.globl  gate_entry
.type   gate_entry, %function

gate_entry:
.Lstub_base:
    /* The dispatcher enters with x0 = x1 = the 0x94FE record. Save the argument
     * registers and the callee-saved set: the tail call must see the same state
     * as a direct call to the original handler. */
    stp     x0, x1, [sp, #-0xB0]!
    stp     x2, x3, [sp, #0x10]
    stp     x4, x5, [sp, #0x20]
    stp     x6, x7, [sp, #0x30]
    stp     x19, x20, [sp, #0x40]
    stp     x21, x22, [sp, #0x50]
    stp     x23, x24, [sp, #0x60]
    stp     x25, x26, [sp, #0x70]
    stp     x27, x28, [sp, #0x80]
    str     x30, [sp, #0x90]

    /* Mask IRQs for the whole remap sequence. A preempted remap would leave
     * mmu_ctx and the pool bitmap inconsistent; the firmware's own maintenance
     * helpers save and restore DAIF around their critical sections, so the
     * masked state survives every call. */
    mrs     x23, daif
    msr     daifset, #2
    str     x23, [sp, #0x98]
    str     x29, [sp, #0xA0]

    adr     x19, .Lstub_base
    add     x19, x19, #TABLE_OFF      /* x19 = count slot, never moves */

    /* The table holds the chain target. Without it, return to the caller. */
    ldr     w23, [x19, #4]
    LOAD_U32 w24, TABLE_MAGIC
    cmp     w23, w24
    b.ne    .Lret

    ldr     w25, [x19, #0]            /* count */
    cbz     w25, .Lchain

    /* The plan is armed only when the control block magic is valid. */
    LOAD_U64 x22, OG_CTRL_ADDR
    ldr     w23, [x22, #0]
    LOAD_U32 w24, OG_CTRL_MAGIC
    cmp     w23, w24
    b.ne    .Lchain

    /* One shot: a second dispatch chains without doing the work again. */
    ldr     w23, [x22, #DONE_OFF]
    LOAD_U32 w24, TABLE_MAGIC
    cmp     w23, w24
    b.eq    .Lchain

    /* Clean+invalidate the staging pages to PoC, so the instruction fetch that
     * follows the remap reads the new bytes. Stride comes from CTR_EL0.DminLine
     * (log2 of the line size in words), so the loop is correct for any core. */
    ldr     x26, [x19, #(SVABASE_OFF - TABLE_OFF)]
    mrs     x27, ctr_el0
    ubfx    x27, x27, #16, #4
    mov     x23, #4
    lsl     x27, x23, x27
    mov     x23, x25
.Lclean_page:
    mov     x28, x26
    add     x26, x26, #PAGE_SIZE
.Lclean_line:
    dc      civac, x28
    add     x28, x28, x27
    cmp     x28, x26
    b.lo    .Lclean_line
    subs    x23, x23, #1
    b.ne    .Lclean_page
    dsb     sy

    /* Remap each staged page: 0x413867D8(hook_va, staging_pa, 0x1000). */
    LOAD_U64 x24, REMAP_FN
    add     x29, x19, #8              /* pairs start at table + 8 */
    mov     x28, x25
.Lremap:
    ldp     x0, x1, [x29], #16
    mov     x2, #PAGE_SIZE
    blr     x24
    subs    x28, x28, #1
    b.ne    .Lremap

    /* Read the live tables back: L1[1] -> L2 entry -> L3 entry must give the
     * staging PA of every pair. The remap routine returns no status. */
    LOAD_U64 x24, L1_TABLE_ADDR
    mov     x28, x25
    add     x29, x19, #8
.Lverify:
    ldp     x0, x1, [x29], #16
    ldr     x26, [x24, #8]            /* L1[1] */
    ubfx    x26, x26, #12, #36        /* L2 table page number */
    lsl     x26, x26, #12             /* L2 table PA */
    ubfx    x27, x0, #21, #9          /* L2 index */
    ldr     x26, [x26, x27, lsl #3]
    tbz     x26, #1, .Lvfail          /* not a table: the block was not split */
    ubfx    x26, x26, #12, #36        /* L3 table page number */
    lsl     x26, x26, #12             /* L3 table PA */
    ubfx    x27, x0, #12, #9          /* L3 index */
    ldr     x26, [x26, x27, lsl #3]
    tbz     x26, #1, .Lvfail
    ubfx    x26, x26, #12, #36        /* page number in the descriptor */
    lsr     x27, x1, #12              /* page number of the staging PA */
    cmp     x26, x27
    b.eq    .Lvnext
.Lvfail:
    ldr     w27, [x22, #FAILS_OFF]
    add     w27, w27, #1
    str     w27, [x22, #FAILS_OFF]
.Lvnext:
    subs    x28, x28, #1
    b.ne    .Lverify

    /* Put the stock response handler back, then mark the plan as done. */
    ldr     x20, [x19, #(ORIG_OFF - TABLE_OFF)]
    ldr     x21, [x19, #(SLOT_OFF - TABLE_OFF)]
    str     x20, [x21]
    LOAD_U32 w23, TABLE_MAGIC
    str     w23, [x22, #DONE_OFF]
    ldr     w23, [x22, #CALLS_OFF]
    add     w23, w23, #1
    str     w23, [x22, #CALLS_OFF]

.Lchain:
    /* Continue the service command exactly as the stock handler would. */
    ldr     x23, [sp, #0x98]
    msr     daif, x23
    ldr     x16, [x19, #(ORIG_OFF - TABLE_OFF)]
    ldr     x30, [sp, #0x90]
    ldp     x27, x28, [sp, #0x80]
    ldp     x25, x26, [sp, #0x70]
    ldp     x23, x24, [sp, #0x60]
    ldp     x21, x22, [sp, #0x50]
    ldp     x19, x20, [sp, #0x40]
    ldp     x6, x7, [sp, #0x30]
    ldp     x4, x5, [sp, #0x20]
    ldp     x2, x3, [sp, #0x10]
    ldr     x29, [sp, #0xA0]
    ldp     x0, x1, [sp], #0xB0
    br      x16

.Lret:
    /* No valid table: return to the dispatcher caller without a branch. */
    ldr     x23, [sp, #0x98]
    msr     daif, x23
    ldr     x30, [sp, #0x90]
    ldp     x27, x28, [sp, #0x80]
    ldp     x25, x26, [sp, #0x70]
    ldp     x23, x24, [sp, #0x60]
    ldp     x21, x22, [sp, #0x50]
    ldp     x19, x20, [sp, #0x40]
    ldp     x6, x7, [sp, #0x30]
    ldp     x4, x5, [sp, #0x20]
    ldp     x2, x3, [sp, #0x10]
    ldr     x29, [sp, #0xA0]
    ldp     x0, x1, [sp], #0xB0
    ret
.size   gate_entry, . - gate_entry
