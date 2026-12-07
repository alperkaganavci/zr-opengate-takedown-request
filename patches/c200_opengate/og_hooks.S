/* Freestanding AArch64 open-gate trampoline hooks for Nikon ZR C 2.00.
 *
 * Linked XIP (zero writable sections) into verified zero-filled RX .text cave
 * at VA 0x40AA7D00 (eg 0x947D00). Controlled at runtime via proven L3-mapped
 * Normal WB Cacheable, EL1-RW work RAM inside static MMU pool tail:
 *   OG_CTRL_ADDR = 0xA065CF000 (PA 0xA065CF000, L3 desc 0x60000A065CF74F)
 *     +0x00 u32 magic                (must equal 0x4F473332 "OG32")
 *     +0x04 u32 magic_inv            (must equal ~magic = 0xB0B8CCCD)
 *     +0x08 u32 safe_mode            (0 = active, nonzero forces stock passthrough)
 *     +0x0C u32 hit_counter_t5       (Table 5 6060x3410 <= 30p -> 6060x4040)
 *     +0x10 u32 hit_counter_cc       (Cluster C 6048x3402 / 6064x3432 / 6132x3560)
 *     +0x14 u32 hit_counter_inner    (Cluster inner 6060x3410 -> 6060x4040)
 *     +0x18 u32 hit_counter_plan     (Plan 6064x3432 -> 6064x4040)
 *     +0x1C u32 hit_counter_ce       (Cluster E 6064x3432/6048x3402 -> 6064x4040/6048x4032)
 *     +0x20 u32 hit_counter_cd       (Cluster D 0xA02D26E28 -> 3:2 XIP copy)
 *     +0x24 u32 hit_counter_nrmt     (NRMT margins 6060x3410 -> 6060x4040)
 *     +0x28 u32 hit_counter_crop     (CropArea TIFF 6048x3402 -> 6048x4032)
 *     +0x2C u32 hit_counter_nctg     (MP4/track height 3402 -> 4032)
 *     +0x30 u32 hit_counter_proxy_main (proxy main dims 6048x3402 -> 6048x4032)
 *     +0x34 u32 hit_counter_cap      (engine152c capacity clamp <= 0x8A0000 for 6060x4040)
 *     +0x38..+0x43                  DONE, CALLS, FAILS of the remap stub
 *                                  (patches/c200_opengate/og_remap_stub.S)
 *     +0x44 u32 hook_enable         (bit n = 1: hook site n may act. bit n = 0: hook
 *                                    site n gives the stock result. All bits set is
 *                                    the behavior before this word existed.)
 *     +0x48 u32 hit_counter_mode    (selector: the 6K movie record 0xA029CC448 becomes
 *                                    the record at +0x80, at the 2 exits of 0x41260060)
 *     +0x4C u32 hit_counter_plan_block (Plan front-end block 0xA029CA488 -> 0xA029CA468)
 *     +0x50 u32 hit_counter_af      (the 5 AF geometry sites of design P, 1 hit per site)
 *     +0x80 188 u16                  the sensor-mode record of design N (376 B). The plan
 *                                  writes it after the control block. See .Lmode_body.
 *
 * The bit of a site is its index in HOOK_SPECS of tools/zr_opengate_patch.py:
 *   0 table5_nraw_r3d   1 cluster_c_select   2 cluster_c_374   3 cluster_c_fallback
 *   4 inner_6060x3410   5 plan_6064x3432     6 cluster_e_6064x3432
 *   7 cluster_d_ret     8 nrmt_6060x3410     9 crop_6048x3402  10 nctg_height_3402
 *   11 proxy_main_6048x3402                 12 engine152c_cap_clamp
 *   13 mode_exit_table  14 mode_exit_common  15 plan_block_photo
 *   16 af_crop_fwd  17 af_crop_inv  18 af_family  19 af_plane_fwd  20 af_plane_inv
 *
 * hook_enable turns one site or one group of sites on at a time (the bisect of the
 * stop in video mode of 2026-12-05). A site with a clear bit takes the path of a
 * site that sees safe_mode: it does the stock instruction that it replaced, then it
 * goes to its resume label. The three Cluster C sites have one entry each, so that
 * each one has its own bit.
 *
 * Valid for QEMU. The RAM injector plan (schema 2, phase P0) reserves pool
 * pages 128..191 before it writes this block: the pool limit goes to 128 and
 * the bitmap bits of that range are set, so no allocator can claim a page of
 * the plan (docs/mmu-allocator-proof.md).
 *
 * Note: N-RAW (typ=6) and R3D NE (typ=7) share the VA 0x40F30B4C Table 5 reader,
 * so both formats are gated to <= 30p (`num <= 30 * den`) there. ProRes RAW is
 * intentionally unhooked for now.
 */

.section .text.entry, "ax", %progbits
.align 2

.macro LOAD_OG_CTRL reg
    movz    \reg, #0xf000
    movk    \reg, #0x065c, lsl #16
    movk    \reg, #0x000a, lsl #32
.endm

.macro CHECK_OG_ACTIVE_REGS base_reg, t1, t2, t3, fail_label
    ldr     w\t1, [\base_reg, #0]
    movz    w\t2, #0x3332
    movk    w\t2, #0x4f47, lsl #16
    cmp     w\t1, w\t2
    b.ne    \fail_label
    ldr     w\t2, [\base_reg, #4]
    mvn     w\t3, w\t1
    cmp     w\t2, w\t3
    b.ne    \fail_label
    ldr     w\t1, [\base_reg, #8]
    cbnz    w\t1, \fail_label
.endm

.macro CHECK_OG_ACTIVE base_reg, fail_label
    CHECK_OG_ACTIVE_REGS \base_reg, 13, 14, 15, \fail_label
.endm

.macro INC_COUNTER base_reg, tmp_reg, byte_off
    ldr     \tmp_reg, [\base_reg, #\byte_off]
    add     \tmp_reg, \tmp_reg, #1
    str     \tmp_reg, [\base_reg, #\byte_off]
.endm

/* The site gate. It comes after CHECK_OG_ACTIVE. `tmp_reg` is a dead register of
 * the site (the first temporary of CHECK_OG_ACTIVE there). It changes no flags. */
.macro CHECK_HOOK_ENABLED base_reg, tmp_reg, bit, fail_label
    ldr     w\tmp_reg, [\base_reg, #0x44]    /* hook_enable, see the map above */
    tbz     w\tmp_reg, #\bit, \fail_label
.endm

/* safe_mode gate and site gate in one, for the sites that have x12..x15 dead. */
.macro CHECK_HOOK_ACTIVE base_reg, bit, fail_label
    CHECK_OG_ACTIVE \base_reg, \fail_label
    CHECK_HOOK_ENABLED \base_reg, 13, \bit, \fail_label
.endm

/* The head of one Cluster C site: the stock instruction, then both gates. */
.macro CC_SITE_HEAD bit
    strh    w8, [x1]
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, \bit, .Lcc_done
.endm

.global gate_entry
.global og_table5_nraw_hook
.global og_cluster_c_hook_a
.global og_cluster_c_hook_b
.global og_cluster_c_hook_c
.global og_inner_6060_hook
.global og_plan_hook
.global og_cluster_e_hook
.global og_cluster_d_hook
.global og_nrmt_hook
.global og_crop_hook
.global og_nctg_hook
.global og_proxy_main_hook
.global og_cap_clamp_hook
.global og_mode_table_hook
.global og_mode_common_hook
.global og_plan_block_hook
.global og_af_crop_fwd_hook
.global og_af_crop_inv_hook
.global og_af_family_hook
.global og_af_plane_fwd_hook
.global og_af_plane_inv_hook

gate_entry:
og_table5_nraw_hook:
    str     x8, [x19, #0x10]
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 0, .Lt5_done

    ldrh    w13, [x19, #0]
    movz    w14, #6060
    cmp     w13, w14
    b.ne    .Lt5_done

    ldrh    w13, [x19, #2]
    movz    w14, #3410
    cmp     w13, w14
    b.ne    .Lt5_done

    // Restrict to <= 30p (29.97p, 25p, 23.976p): num <= 30 * den
    ldr     w13, [x19, #4]
    ldr     w14, [x19, #8]
    cbz     w14, .Lt5_done
    movz    x15, #30
    mul     x14, x14, x15
    cmp     x13, x14
    b.hi    .Lt5_done

    movz    w13, #4040
    strh    w13, [x19, #2]

    ldr     x13, [x19, #0x10]
    movz    x14, #4032
    movz    x15, #3402
    mul     x13, x13, x14
    udiv    x13, x13, x15
    str     x13, [x19, #0x10]

    INC_COUNTER x12, w13, 12

.Lt5_done:
    ldp     x19, x30, [sp, #0x10]
    add     sp, sp, #0x20
    ret

/* Three sites, three entries, three bits. The body is the same for all. */
og_cluster_c_hook_a:
    CC_SITE_HEAD 1                   /* 0x4125F36C, cluster_c_select */
    b       .Lcc_body

og_cluster_c_hook_c:
    CC_SITE_HEAD 2                   /* 0x4125F398, cluster_c_374 */
    b       .Lcc_body

og_cluster_c_hook_b:
    CC_SITE_HEAD 3                   /* 0x4125F418, cluster_c_fallback */

.Lcc_body:
    movz    w13, #6048
    cmp     w8, w13
    b.ne    .Lcc_check_6064
    movz    w13, #3402
    cmp     w9, w13
    b.ne    .Lcc_done
    movz    w13, #4032
    b       .Lcc_apply

.Lcc_check_6064:
    movz    w13, #6064
    cmp     w8, w13
    b.ne    .Lcc_check_6132
    movz    w13, #3432
    cmp     w9, w13
    b.ne    .Lcc_done
    movz    w13, #4040
    b       .Lcc_apply

.Lcc_check_6132:
    movz    w13, #6132
    cmp     w8, w13
    b.ne    .Lcc_done
    movz    w13, #3560
    cmp     w9, w13
    b.ne    .Lcc_done
    movz    w13, #4168

.Lcc_apply:
    strh    w13, [x1, #2]
    INC_COUNTER x12, w13, 16

.Lcc_done:
    ret

og_inner_6060_hook:
    strh    w9, [x1, #2]
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 4, .Linner_done

    movz    w13, #6060
    cmp     w8, w13
    b.ne    .Linner_done

    movz    w13, #3410
    cmp     w9, w13
    b.ne    .Linner_done

    movz    w13, #4040
    strh    w13, [x1, #2]
    INC_COUNTER x12, w13, 20

.Linner_done:
    ret

og_plan_hook:
    movz    w9, #3432
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 5, .Lplan_done
    movz    w9, #4040
    INC_COUNTER x12, w13, 24

.Lplan_done:
    b       c200_plan_resume

// At 0x4125E0A8, x0, x4, w8..w15, x19..x21 are live; x16..x18, x1..x3 and NZCV are dead.
og_cluster_e_hook:
    LOAD_OG_CTRL x16
    CHECK_OG_ACTIVE_REGS x16, 17, 18, 1, .Lce_done
    CHECK_HOOK_ENABLED x16, 17, 6, .Lce_done
    adr     x0, .Lce_rect_6064x4040
    adr     x4, .Lce_crop_8_4
    movz    w20, #4040
    movz    w15, #4032
    INC_COUNTER x16, w17, 28

.Lce_done:
    b       c200_cluster_e_resume

og_cluster_d_hook:
    mov     x0, x19
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 7, .Lcd_done
    movz    x13, #0x6e28
    movk    x13, #0x02d2, lsl #16
    movk    x13, #0x000a, lsl #32
    cmp     x19, x13
    b.ne    .Lcd_done
    adr     x0, .Lcd_struct_og
    INC_COUNTER x12, w13, 32

.Lcd_done:
    b       c200_cluster_d_epilogue

og_nrmt_hook:
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 8, .Lnrmt_done
    movz    w1, #4040
    INC_COUNTER x12, w13, 36

.Lnrmt_done:
    b       c200_nrmt_resume

og_crop_hook:
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 9, .Lcrop_done
    movz    w20, #4032
    movz    w1, #4040
    INC_COUNTER x12, w13, 40

.Lcrop_done:
    b       c200_crop_resume

og_nctg_hook:
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 10, .Lnctg_done
    movz    w8, #4032
    INC_COUNTER x12, w13, 44

.Lnctg_done:
    b       c200_nctg_resume

og_proxy_main_hook:
    movz    w9, #3402
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 11, .Lproxy_done
    movz    w9, #4032
    INC_COUNTER x12, w13, 48

.Lproxy_done:
    b       c200_proxy_main_resume

og_cap_clamp_hook:
    csel    w10, w10, w9, eq
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 12, .Lcap_done
    movz    w13, #6060
    cmp     w23, w13
    b.ne    .Lcap_done
    movz    w13, #4040
    cmp     w24, w13
    b.ne    .Lcap_done
    movz    w13, #0x008a, lsl #16
    cmp     w10, w13
    b.ls    .Lcap_done
    mov     w10, w13
    INC_COUNTER x12, w13, 52

.Lcap_done:
    b       c200_cap_clamp_resume

/* The front-end block of the 6K path of the plan function 0x4125D8F0. The stock
 * instruction loads the movie block 0xA029CA488. The photo path of the same function
 * uses the block 0xA029CA468. The site `plan` (4 bytes before) sets the rows and
 * resumes at this site. */
og_plan_block_hook:
    movz    x10, #0xa488
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 15, .Lplan_block_done
    movz    x10, #0xa468
    INC_COUNTER x12, x13, 76

.Lplan_block_done:
    b       c200_plan_block_resume       /* 0x4125D98C, the movk of the stock sequence */

/* The sensor-mode record selector 0x41260060. Its 8 callers build the readout timing
 * from the record. The 6K movie record 0xA029CC448 (6048 x 3402 from row 14, 4126
 * lines, line period 144) becomes the record of design N at OG_CTRL + 0x80: that movie
 * record with the 25 words of the full-height window (6048 x 4032 from row 4). The plan
 * builder makes the record from the firmware image (DESIGN_N_WORDS of
 * tools/zr_opengate_patch.py) and writes it with the control block. The page of the
 * control block is mapped where the hooks read the block, so the callers can read the
 * record. Only 2 exits of the selector can give the 6K movie record. x1..x17 are dead
 * at both (the end of the function).
 *
 * Design M (2026-12-06) gave the record of the photo live view 0xA029CBE68 (5150 lines,
 * line period 200) in place of the movie record. That stopped the video start on the
 * camera in 4 rounds. */
og_mode_table_hook:                         /* 0x41260134: `ret` after the table load */
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 13, .Lmode_table_done
    b       .Lmode_body

.Lmode_table_done:
    ret

og_mode_common_hook:                        /* 0x41260350: `mov x0, x8` of the common exit */
    mov     x0, x8
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 14, .Lmode_done
    b       .Lmode_body

.Lmode_body:
    movz    x16, #0xc448
    movk    x16, #0x29c, lsl #16
    movk    x16, #0x0a, lsl #32
    cmp     x0, x16
    b.ne    .Lmode_done
    LOAD_OG_CTRL x16
    add     x16, x16, #0x80            /* the record of design N */
    mov     x0, x16
    INC_COUNTER x12, x17, 72

.Lmode_done:
    ret

/* ---- Design P (2026-12-06): the AF geometry of the 6K N-RAW movie. -----------------
 * The AF module has 2 transforms: forward 0x4124EB58 and inverse 0x4124F8B0. Each one
 * calls the size function 0x4125DE50 (the site `ce` is in it) and gets a descriptor of
 * 54 words of 16 bits. For a plan of type 10 or 12 (6K N-RAW) the 4 planes of the
 * descriptor are 1920 x 1080. Then the forward transform cuts a 16:9 window from the
 * full frame 6048 x 4032 (315 rows at the top and 315 rows at the bottom). The inverse
 * transform puts the 1080 rows into the middle of a 1280-row frame. With an image of
 * 6048 x 4032 that is the geometry of a 16:9 image.
 *
 * The 5 sites give the 3:2 geometry when the plan has type 10 or 12 and area 4:
 *   af_plane_fwd, af_plane_inv  after the call of the size function: the 4 planes
 *                                1920 x 1080 become 1920 x 1280
 *   af_crop_fwd, af_crop_inv    the `b.hs` of the 16:9 crop: the transform goes to
 *                                the merge with no crop
 *   af_family                   the family function returns 0 in place of 2
 * z63patch reports the same instruction sequence and the same changes for the Z6III.
 * The emulator has no lens data for the AF. So the camera must show the result. */

/* The gate of the 2 crop sites. Only x16, x17 and x18 are dead there, and the flags are
 * live. The macro changes no flags. x16 = OG_CTRL after the gate, else the branch. The
 * magic constant is in x16 for its compare, so the base comes back after it. */
.macro AF_GATE bit, fail_label
    LOAD_OG_CTRL x16
    ldr     w17, [x16, #0x44]
    tbz     w17, #\bit, \fail_label
    ldr     w17, [x16, #8]           /* safe_mode first: the base register is still x16 */
    cbnz    w17, \fail_label
    ldr     w17, [x16, #0]
    movz    w16, #0x3332
    movk    w16, #0x4f47, lsl #16
    cmp     w17, w16
    b.ne    \fail_label
    mvn     w17, w17
    LOAD_OG_CTRL x16
    ldr     w16, [x16, #4]
    cmp     w17, w16
    b.ne    \fail_label
    LOAD_OG_CTRL x16
.endm

/* The plan at \plan is the 6K N-RAW movie in area 4: type 10 or 12 at +0, area 4 at +4.
 * x16 = OG_CTRL before and after. w17 changes. The flags change. */
.macro AF_PLAN_6K plan, fail_label
    ldr     w17, [\plan, #4]
    cmp     w17, #4
    b.ne    \fail_label
    ldr     w17, [\plan]
    sub     w17, w17, #10
    cmp     w17, #2
    b.hi    \fail_label
    movz    w16, #5                    /* bits 0 and 2: the types 10 and 12 */
    lsr     w16, w16, w17              /* bit 0 of the mask is bit (type - 10) before the shift */
    tbz     w16, #0, \fail_label
    LOAD_OG_CTRL x16
.endm

/* The 4 planes of the descriptor at \desc: 1920 x 1080 becomes 1920 x 1280. The
 * descriptor must have the shape of the 6K N-RAW movie: 1920 at +0x00, 1080 at +0x02,
 * +0x12, +0x26 and +0x2A, and the window rows 4032 (with the site `ce` on) or 3402
 * (stock) at +0x0E. Else the branch to fail, with no store. The 2 temporaries change. */
.macro AF_PLANES desc, t1, t2, rows_ok, fail_label
    ldrh    w\t1, [\desc]
    movz    w\t2, #1920
    cmp     w\t1, w\t2
    b.ne    \fail_label
    ldrh    w\t1, [\desc, #0xE]
    movz    w\t2, #4032
    cmp     w\t1, w\t2
    b.eq    \rows_ok
    movz    w\t2, #3402
    cmp     w\t1, w\t2
    b.ne    \fail_label
\rows_ok:
    movz    w\t2, #1080
    ldrh    w\t1, [\desc, #2]
    cmp     w\t1, w\t2
    b.ne    \fail_label
    ldrh    w\t1, [\desc, #0x12]
    cmp     w\t1, w\t2
    b.ne    \fail_label
    ldrh    w\t1, [\desc, #0x26]
    cmp     w\t1, w\t2
    b.ne    \fail_label
    ldrh    w\t1, [\desc, #0x2A]
    cmp     w\t1, w\t2
    b.ne    \fail_label
    movz    w\t2, #1280
    strh    w\t2, [\desc, #2]
    strh    w\t2, [\desc, #0x12]
    strh    w\t2, [\desc, #0x26]
    strh    w\t2, [\desc, #0x2A]
.endm

/* 0x4124EC54: `b.hs 0x4124EC80`. The forward transform, at the 16:9 crop of the areas
 * 4..7. The plan is x21. x12..x18 are dead there and the flags are live. The merge needs
 * w25, w26, w8 and w9, which the site has. */
og_af_crop_fwd_hook:
    mrs     x18, nzcv
    AF_GATE 16, .Laf_fwd_stock
    AF_PLAN_6K x21, .Laf_fwd_stock
    INC_COUNTER x16, w17, 80
    b       c200_af_fwd_skip           /* 0x4124ECD0: the merge, with no crop */

/* A conditional branch reaches 1 MiB. The stock targets are 8 MiB from the cave. So the
 * flags select a local label, and an unconditional branch goes to the target. */
.Laf_fwd_stock:
    msr     nzcv, x18
    b.lo    .Laf_fwd_crop
    b       c200_af_fwd_stock          /* 0x4124EC80: the areas 8 and 2 */

.Laf_fwd_crop:
    b       c200_af_fwd_next           /* 0x4124EC58: the 16:9 crop */

/* 0x4124FA98: `b.hs 0x4124FAD4`. The inverse transform, at the same crop. The plan is
 * x22. x16, x17 and x18 are dead there and the flags are live. The merge needs w8, w9,
 * w10 and w11, which the site has. */
og_af_crop_inv_hook:
    mrs     x18, nzcv
    AF_GATE 17, .Laf_inv_stock
    AF_PLAN_6K x22, .Laf_inv_stock
    INC_COUNTER x16, w17, 80
    b       c200_af_inv_skip           /* 0x4124FB04: the merge, with no crop */

.Laf_inv_stock:
    msr     nzcv, x18
    b.lo    .Laf_inv_crop
    b       c200_af_inv_stock          /* 0x4124FAD4: the areas 8 and 2 */

.Laf_inv_crop:
    b       c200_af_inv_next           /* 0x4124FA9C: the 16:9 crop */

/* 0x4125DC20: `mov w8, w0`, the first instruction of the family function. Its 9 callers
 * get family 0 in place of 2. x9..x18 and the flags are free at the entry of the
 * function (the stock function uses w0, w1, w2, w8 and w9). */
og_af_family_hook:
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 18, .Laf_family_stock
    cmp     w1, #4
    b.ne    .Laf_family_stock
    sub     w13, w0, #10
    cmp     w13, #2
    b.hi    .Laf_family_stock
    movz    w14, #5                    /* bits 0 and 2: the types 10 and 12 */
    lsr     w14, w14, w13              /* bit 0 of the mask is bit (type - 10) before the shift */
    tbz     w14, #0, .Laf_family_stock
    mov     w0, wzr
    INC_COUNTER x12, w13, 80
    ret

.Laf_family_stock:
    mov     w8, w0
    b       c200_af_family_resume      /* 0x4125DC24 */

/* 0x4124EBE0: `ldrh w12, [x23]`, the instruction after the call of the size function in
 * the forward transform. x0..x3 and x13..x18 are dead there, and the flags. x21 is the
 * plan. The descriptor is at sp + 0x100. */
og_af_plane_fwd_hook:
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 19, .Laf_plane_fwd_done
    AF_PLAN_6K x21, .Laf_plane_fwd_done
    add     x13, sp, #0x100
    AF_PLANES x13, 14, 15, .Laf_fwd_rows_ok, .Laf_plane_fwd_done
    INC_COUNTER x12, w14, 80

.Laf_plane_fwd_done:
    ldrh    w12, [x23]
    b       c200_af_plane_fwd_resume   /* 0x4124EBE4 */

/* 0x4124F93C: `ldrsh w8, [sp, #0x15c]`, the instruction after the call of the size
 * function in the inverse transform. x0..x18 are dead there, and the flags. x22 is the
 * plan. The descriptor is at sp + 0x100. */
og_af_plane_inv_hook:
    LOAD_OG_CTRL x12
    CHECK_HOOK_ACTIVE x12, 20, .Laf_plane_inv_done
    AF_PLAN_6K x22, .Laf_plane_inv_done
    add     x13, sp, #0x100
    AF_PLANES x13, 14, 15, .Laf_inv_rows_ok, .Laf_plane_inv_done
    INC_COUNTER x12, w14, 80

.Laf_plane_inv_done:
    ldrsh   w8, [sp, #0x15c]
    b       c200_af_plane_inv_resume   /* 0x4124F940 */

    .balign 8
.Lce_rect_6064x4040:
    .hword  0, 0, 6064, 4040
.Lce_crop_8_4:
    .hword  8, 4, 0, 0
.Lcd_struct_og:
    .hword  6048, 4032, 544, 306, 6064, 4040, 6064, 4040
    .hword  544, 306, 6064, 4040, 5376, 3024, 5376, 3024
