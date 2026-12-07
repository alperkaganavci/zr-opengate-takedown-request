# Android-style and embedded-Linux recovery/update architecture patterns for R0/R1

Scope: public architecture patterns only. R0 means an immutable first boot stage and R1 means an independent protected recovery stage for this brief. These are proposed design labels, not statements about a Nikon implementation. All URLs below were accessed on **2026-11-30**.

## What invariants make Android A/B and Android Verified Boot recoverable, and which guarantees do they not provide?

### Takeaway

Recoverability comes from the composition of an untouched known-good boot path, authenticated images, a trial-boot state machine, persistent retry state, and a late success/anti-rollback commit. A/B and Verified Boot are independent mechanisms: A/B preserves a fallback, while Verified Boot decides whether a candidate is trusted and intact; neither alone supplies the other's guarantee.

### Cited Findings

#### The guarantees come from different layers

- **BootROM / immutable root stage:** Android Verified Boot starts a chain of trust at a hardware-protected root of trust. Each stage verifies the integrity and authenticity of the next stage before transferring execution. TF-A's corresponding trust anchors are a Root of Trust Public Key (or its hash) and BL1 on the assumption that BL1 resides in tamper-proof ROM. — [Android Verified Boot overview](https://source.android.com/docs/security/features/verifiedboot); [TF-A Trusted Board Boot, Chain of Trust](https://tf-a.docs.trustedfirmware.org/en/latest/design/trusted-board-boot.html#chain-of-trust)
- **Protected recovery:** TF-A TBBR Firmware Update is explicitly designed to accept authenticated firmware from external interfaces even when current firmware is corrupt or missing. BL1 detects and initiates this path and authenticates FWU images. TF-A presents it as a last-resort mechanism after banked updates and fallback have failed. — [TF-A Firmware Update, TBBR FWU](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#tbbr-firmware-update-tbbr-fwu)
- **A/B slots:** Android runs from the current slot and writes only the unused slot. During normal operation the running system does not access the unused slot. Android says no partition used by the current slot should be changed by OTA, including a singleton partition. This leaves a bootable old system if the target write is interrupted. — [Android A/B system updates, slots](https://source.android.com/docs/core/ota/ab#slots)
- **Verified boot:** AVB uses signed verification metadata. Small images can be hashed in full before use; large filesystems can use a hash tree and dm-verity during reads. Expected hashes must be signed directly or indirectly by the root of trust. — [Android Verified Boot verification](https://source.android.com/docs/security/features/verifiedboot/verified-boot); [AVB overview](https://source.android.com/docs/security/features/verifiedboot/avb)
- **Atomic metadata is a separate requirement:** AOSP's example `bootloader_control` is a 32-byte structure with magic, format version, active suffix, per-slot priority/tries/success/verity-corruption fields, and a CRC32 over the preceding 28 bytes. AOSP explicitly says use of this structure is encouraged, **not mandatory**. The CRC supplies corruption detection; this definition does not itself promise a power-fail-atomic write. — [AOSP `boot_control_definition.h`](https://android.googlesource.com/platform/hardware/interfaces/+/main/boot/1.1/default/boot_control/include/private/boot_control_definition.h)
- **Watchdog/bootcount fallback:** Android's A/B state machine gives a newly active slot a bounded number of boot attempts. If user space does not mark it successful after those attempts, the bootloader marks it unbootable and selects another bootable slot. TF-A's PSA FWU design similarly permits watchdog resets during a trial state and then selection of `previous_active_index`. — [Android A/B system updates, slots](https://source.android.com/docs/core/ota/ab#slots); [TF-A PSA FWU overview](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#overview)
- **Update verification:** Android `update_engine` applies operations to the target slot, re-reads whole target partitions, and verifies them against expected hashes. A defined post-install program must return zero or the update fails. Activation is not equivalent to a successful boot. — [Android A/B system updates, life of an update](https://source.android.com/docs/core/ota/ab#life-of-an-ab-update); [post-installation](https://source.android.com/docs/core/ota/ab#post-installation)

#### The A/B state machine is the central interrupted-update invariant

- Android's documented stable state is: current slot = active, bootable, and successful. At update start, the current slot is marked successful and the target is marked **unbootable before its contents are changed**. A reboot during writing therefore selects the old successful slot, not the partially written target. — [Android A/B system updates, life of an update, steps 1–2](https://source.android.com/docs/core/ota/ab#life-of-an-ab-update)
- After a candidate is made active, it remains **not successful** and has a retry allowance. The previous slot remains bootable and successful. User space runs post-reboot checks before calling `markBootSuccessful()`. — [Android A/B system updates, bootloader interactions](https://source.android.com/docs/core/ota/ab#bootloader-interactions)
- Android's `update_verifier` starts a dm-verity integrity check before zygote. The stated reason is to run before Java services can make irreversible changes that would prevent safe rollback. — [Android A/B system updates, after reboot](https://source.android.com/docs/core/ota/ab#after-reboot)
- Anti-rollback has a necessary ordering rule: on A/B, mark the new slot `SUCCESSFUL` **before** updating rollback-protection metadata. If the counters were advanced first and the update failed, the previous slot could no longer pass rollback protection. TF-A likewise delays the platform NV-counter upgrade until normal-world boot and further checks have accepted the update. — [Android Verified Boot flow for A/B](https://source.android.com/docs/security/features/verifiedboot/boot-flow#flow-for-ab-devices); [TF-A PSA FWU overview](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#overview)
- AVB stores rollback indices in tamper-evident storage and rejects an image whose index is below the stored index. Rollback indices can differ between slots. — [AVB README, Rollback Protection and A/B Support](https://android.googlesource.com/platform/external/avb/+/android17-release/README.md#Rollback-Protection)
- Modern Virtual A/B uses snapshots for dynamic partitions rather than a second physical copy of every partition. It merges into the base partition after a confirmed successful boot; an interrupted merge resumes after reboot. This is a storage optimization of the same fallback policy, not a replacement for verified boot or boot metadata. — [Android Virtual A/B overview](https://source.android.com/docs/core/ota/virtual_ab)

#### A/B is not the same as one system slot plus independent recovery

- Legacy non-A/B Android has a dedicated recovery partition containing a second complete Linux system. Recovery verifies the update package and writes the normal `boot`, `system`, and/or `vendor` partitions. It does not preserve a second normal-system slot for immediate fallback. — [Android non-A/B system updates](https://source.android.com/docs/core/ota/nonab)
- In that legacy flow, recovery itself is refreshed only after the newly updated normal system boots: normal startup compares the desired recovery contents and reflashes the recovery partition if needed. Thus this particular recovery-update sequence depends on the new normal system working. — [Android non-A/B system updates, life of an OTA update, step 7](https://source.android.com/docs/core/ota/nonab#life-of-an-ota-update)
- A/B Android normally keeps the recovery RAM disk in the slotted boot image and applies updates from the running system. Recovery mode remains available for factory reset and sideloading, but a separate recovery partition is not needed. — [Implement Android A/B updates, partitions and recovery](https://source.android.com/docs/core/ota/ab/ab_implement#set-partitions-slots)
- The useful distinction is therefore **automatic continuation from an old runnable system** versus **repair through an independent environment**. A/B supplies the first. A protected recovery supplies the second. A single-slot design needs the second to survive a torn normal-system update, but it still loses normal operation until repair completes. This distinction follows directly from the two documented update flows above. — [Android A/B system updates](https://source.android.com/docs/core/ota/ab); [Android non-A/B system updates](https://source.android.com/docs/core/ota/nonab)

#### What these systems do not guarantee

- **No surviving boot path, no software fallback.** Android documents a RED “No valid OS found” state when no valid Android version exists. TF-A allows recovery after both banks fail, for example because of non-volatile-storage ageing. A/B reduces risk; it does not make both copies or the shared boot chain indestructible. — [Android Verified Boot boot flow](https://source.android.com/docs/security/features/verifiedboot/boot-flow); [TF-A PSA FWU overview](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#overview)
- **Authentication is not functional correctness.** AVB establishes code origin/integrity, while A/B's post-boot success depends on the checks chosen by the product. Android even marks the current slot successful at update start when other major components, such as the UI, are in a crash loop, because that system can still receive a fix. A success marker therefore proves only the defined health contract. — [Android Verified Boot overview](https://source.android.com/docs/security/features/verifiedboot); [Android A/B update step 2](https://source.android.com/docs/core/ota/ab#life-of-an-ab-update)
- **A/B does not require Verified Boot, and Verified Boot does not require A/B.** Android states this explicitly. A design that copies partitions but omits authentication lacks the Verified Boot guarantee; a design that authenticates one slot but omits fallback lacks the A/B guarantee. — [Android A/B system updates](https://source.android.com/docs/core/ota/ab)
- **Runtime verification need not trigger fallback.** Android's documented dm-verity `restart` behavior can switch to `eio` after corruption. `eio` returns I/O errors and shows a warning so update or data retrieval can occur; it is not an automatic restoration of the old slot. — [Android Verified Boot, handle verification errors](https://source.android.com/docs/security/features/verifiedboot/verified-boot#handle-verification-errors)
- **An unlocked bootloader changes the security guarantee.** Android's UNLOCKED boot state warns that software integrity cannot be guaranteed. Verified-boot claims must therefore state the lock state and trusted key policy. — [Android Verified Boot boot flow, UNLOCKED](https://source.android.com/docs/security/features/verifiedboot/boot-flow#unlocked-devices)
- **CRC alone is not atomic persistence.** The AOSP control structure has one CRC and no documented pair/generation protocol in its definition. U-Boot's redundant environment instead checks two CRC-protected copies and uses per-copy flags as serial values to select the newer valid copy. littlefs likewise states that atomicity needs both redundancy and error detection. — [AOSP `boot_control_definition.h`](https://android.googlesource.com/platform/hardware/interfaces/+/main/boot/1.1/default/boot_control/include/private/boot_control_definition.h); [U-Boot `env/common.c`](https://raw.githubusercontent.com/u-boot/u-boot/master/env/common.c); [littlefs DESIGN, metadata pairs](https://github.com/littlefs-project/littlefs/blob/master/DESIGN.md#metadata-pairs)
- **Shared mutable state can defeat rollback.** Android deliberately performs `update_verifier` checks before higher-level services make irreversible changes. This documents the rollback boundary but does not make arbitrary user-data or settings migrations reversible. — [Android A/B system updates, after reboot](https://source.android.com/docs/core/ota/ab#after-reboot)
- **A root stage does not inherently supply recovery.** TF-A Trusted Board Boot says the system panics when a chain-of-trust verification step fails. Recovery and bank fallback are separate FWU mechanisms. — [TF-A Trusted Board Boot sequence](https://tf-a.docs.trustedfirmware.org/en/latest/design/trusted-board-boot.html#trusted-board-boot-sequence); [TF-A Firmware Update](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html)

### Inferences

- **DESIGN RECOMMENDATION — guarantee matrix:** Treat the following as independent acceptance criteria for R0/R1 rather than as synonyms:
  1. R0 authenticates the next mutable stage from an immutable trust anchor.
  2. R1 remains enterable with zero valid application slots and authenticates every recovery payload.
  3. An interrupted candidate write cannot alter the active known-good set.
  4. An authenticated but nonfunctional candidate gets only bounded trials.
  5. Boot metadata always resolves to an old valid state or R1 after any torn write.
  6. Anti-rollback state advances only after candidate acceptance.
  7. Shared settings cannot make the fallback set unusable.
- **DESIGN RECOMMENDATION — health definition:** Define “successful boot” as more than reaching a UI. Include the update service, real-time/Linux communication, required resource compatibility, watchdog servicing, storage health, and the ability to enter recovery. Do not include unrelated user applications if that would strand a device that can still be repaired.
- **DESIGN RECOMMENDATION — architecture choice:** Prefer full-set A/B when uninterrupted availability and automatic fallback justify the storage. Prefer one application set plus a genuinely independent R1 when capacity dominates and user-assisted repair is acceptable. Do not describe the second choice as equivalent to A/B.
- **DESIGN RECOMMENDATION — last-resort boundary:** If R1 is mutable and updated by the same transaction as the application, it is a convenience recovery environment, not an independent last-resort path. Keep a minimal authenticated recovery path outside normal candidate writes, or document the weaker guarantee.

### Gaps

- AOSP's high-level A/B documentation does not specify a universal torn-write-safe persistence algorithm for every bootloader's slot metadata. A product-specific storage design and power-cut tests remain necessary.
- The sources do not establish that any particular SoC implements ROM-mediated authenticated recovery. TF-A supplies patterns and platform hooks, not proof of a product's boot hardware.
- No public source reviewed here defines the exact functional checks a camera should require before “boot successful.” That health contract is a product decision.

## Which U-Boot and TF-A mechanisms are relevant, and how should metadata, component sets, and settings be handled?

### Takeaway

U-Boot supplies bootcount/alternate-boot policy, redundant environment primitives, and FIT authentication; TF-A supplies authenticated boot stages, trial-bank fallback, delayed anti-rollback commit, and ROM-mediated recovery patterns. Safe integration needs an explicit transaction protocol and one authenticated compatibility manifest for the complete real-time/Linux/resource set, plus a separately transactional settings design.

### Cited Findings

#### U-Boot fallback and verification mechanisms

- With `CONFIG_BOOTCOUNT_LIMIT`, U-Boot increments `bootcount` after reboot when `upgrade_available` is nonzero. If the value exceeds `bootlimit`, it executes `altbootcmd` instead of `bootcmd`. Linux application code must reset the count after a successful boot. Without `bootlimit`, the feature is disabled; without `altbootcmd`, U-Boot enters interactive mode. — [U-Boot Boot Count Limit](https://docs.u-boot.org/en/latest/api/bootcount.html)
- U-Boot's filesystem bootcount record is only four bytes: magic, version, bootcount, and `upgrade_available`. `upgrade_available == 0` avoids saving the count on every reboot. This is a policy record, not evidence that every storage backend gives atomic writes. — [U-Boot Boot Count Limit, `CONFIG_BOOTCOUNT_FS`](https://docs.u-boot.org/en/latest/api/bootcount.html#config-bootcount-fs)
- U-Boot's redundant environment implementation validates CRCs on two copies. If both are valid it compares per-copy flags as serial numbers; if only one is valid it selects that copy. Environment export increments the serial and computes the CRC. Invalid stored environments lead to a compiled default environment. — [U-Boot `env/common.c`, redundant selection and export](https://raw.githubusercontent.com/u-boot/u-boot/master/env/common.c); [U-Boot Environment Variables](https://docs.u-boot.org/en/latest/usage/environment.html)
- FIT image hashes detect corruption but do not prevent image substitution. FIT signatures authenticate a hash with a public key held in non-volatile storage. U-Boot warns that required configuration signatures are not enabled by default and recommends `CONFIG_FIT_REQUIRE_CONFIG_SIGS` to avoid fail-open behavior. — [U-Boot FIT Signature Verification](https://docs.u-boot.org/en/latest/usage/fit/signature.html)
- Independently signed FIT images still permit a “mix and match” configuration containing individually valid images that were not intended to run together. Signed configurations cover the selected configuration, referenced images and their hashes, and the root structure. This directly supports binding a kernel, device tree, ramdisk, firmware, and other loadables into one authenticated selection. — [U-Boot FIT Signature Verification, Signed Configurations](https://docs.u-boot.org/en/latest/usage/fit/signature.html#signed-configurations)
- U-Boot FIT documentation lists rollback protection through TPM scripting as future work, not a universal automatic property of FIT signatures. A signed old-but-valid image is not rejected merely because it is old. — [U-Boot FIT Signature Verification, Future Work](https://docs.u-boot.org/en/latest/usage/fit/signature.html#future-work)

#### TF-A protected stages, trial banks, and recovery

- In TF-A TBBR, BL1 verifies BL2 using certificates anchored in the ROTPK. BL2 then verifies the key/content certificates and hashes for subsequent secure and normal-world boot images. The default chain can cover BL2, optional SCP_BL2, BL31, optional BL32, BL33, and associated configuration files. — [TF-A Trusted Board Boot sequence](https://tf-a.docs.trustedfirmware.org/en/latest/design/trusted-board-boot.html#trusted-board-boot-sequence)
- TF-A PSA FWU defines active and update banks. After an update, the new active bank boots in a **trial state**. BL2 avoids advancing the platform NV-counter until normal-world software accepts the update. Authentication failure or nonfunctional normal-world software can cause watchdog-reset trials followed by selection of `previous_active_index`. — [TF-A PSA FWU overview](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#overview)
- TF-A explicitly says PSA FWU assumes backup or recovery after a failed update and that TBBR FWU can fulfill it. TBBR FWU's BL1 state machine authenticates each supplied image and returns an authentication error/reset state on failure. — [TF-A Firmware Update introduction and FWU state machine](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html)
- These are reference designs with platform-specific duties. TF-A states that the exact chain of trust depends on platform images, key provisioning, and key ownership. — [TF-A Trusted Board Boot, Chain of Trust](https://tf-a.docs.trustedfirmware.org/en/latest/design/trusted-board-boot.html#chain-of-trust)

#### Power-failure metadata patterns

- littlefs metadata pairs are two-block logs with revision counts and CRC32. Appending does not overwrite the previous entries. During compaction, littlefs writes the other block while preserving the original; the new entries and revision become committed only when the commit checksum is written. — [littlefs DESIGN, metadata pairs](https://github.com/littlefs-project/littlefs/blob/master/DESIGN.md#metadata-pairs)
- littlefs groups multiple metadata changes into one commit with one checksum, giving an atomic multi-field commit within one metadata pair. It preserves the original block during compaction and prepares a new pair before linking it during a split. — [littlefs DESIGN, metadata pairs](https://github.com/littlefs-project/littlefs/blob/master/DESIGN.md#metadata-pairs)
- littlefs also identifies flash erase/program behavior and wear as design constraints. Its design reads back writes to detect bad blocks and uses copy-on-write structures to replace them. A metadata protocol therefore needs storage-specific write verification and wear handling, not just a CRC. — [littlefs DESIGN, problem and wear leveling](https://github.com/littlefs-project/littlefs/blob/master/DESIGN.md)

#### Multi-component and settings boundaries visible in the sources

- Android A/B can update multiple slotted partitions, including `boot`, `system`, `vendor`, and optionally components such as radio and bootloader. Android warns against modifying singleton/non-A/B partitions that cannot be reset as part of the normal robust update path. — [Implement Android A/B updates](https://source.android.com/docs/core/ota/ab/ab_implement); [Android A/B system updates](https://source.android.com/docs/core/ota/ab)
- AVB `vbmeta` can hold hash/hash-tree descriptors for several partitions and can delegate verification to chained partitions. The build-system documentation gives an example in which `system`, `system_ext`, `product`, and `vbmeta_system` are updated independently of other partitions **but as a group**. — [AVB README, VBMeta and Build System Integration](https://android.googlesource.com/platform/external/avb/+/android17-release/README.md#The-VBMeta-struct)
- Non-A/B Android stores application/user data in `userdata`, which the OTA process normally does not touch. That is evidence of a deliberate boundary between update images and mutable data, not a guarantee that every settings schema is rollback-safe. — [Android non-A/B system updates, partitions](https://source.android.com/docs/core/ota/nonab)

### Inferences

#### DESIGN RECOMMENDATION — torn-write-safe slot metadata protocol

Use two independent control records in different erase units. Each record should contain a fixed magic, format version, total length, monotonically increasing generation, active/pending slot, per-slot state, trials remaining, accepted compatibility-manifest ID/digest, settings schema range, and a CRC or stronger integrity check. A MAC/signature is needed if malicious metadata modification is in scope; a CRC addresses accidental tears/corruption, not forgery.

Use this state sequence:

1. **Select at reset:** Read both records. Reject bad magic, unsupported version, impossible lengths/ranges, invalid state combinations, and bad checksum. Select the highest valid generation using wrap-aware sequence comparison. If neither is valid, enter R1; never guess a candidate slot from erased bytes.
2. **Start update:** Keep the old set active and successful. Commit a new record that marks the target `UPDATING/UNBOOTABLE`. The old active/successful state remains valid throughout target writes.
3. **Write candidate data:** Write the complete component set and its manifest only to target locations. Never erase the last valid control record or the last known-good component set.
4. **Verify candidate:** Flush storage as required by the medium, read back every component, and verify length, digest, signature, device/revision compatibility, required-set completeness, and anti-rollback eligibility. Any failure leaves the target unbootable and the old set active.
5. **Arm trial as one commit:** In a fresh inactive metadata record, set target = `PENDING`, active = target, trials = a small bounded value, and old set = `SUCCESSFUL/BOOTABLE`. Write record body and generation first and the final commit checksum/marker last. Read it back before reboot.
6. **Account before each attempt:** Persist decremented trials before transferring control to a pending candidate. A power cut may consume one extra trial, but must not create unlimited retries.
7. **Fallback:** Authentication failure, explicit health failure, watchdog reset, or trials exhausted makes the candidate unbootable and selects the old successful set. If no old set is valid, select R1.
8. **Accept late:** Only after all product health checks pass, commit candidate = `SUCCESSFUL`, clear pending state, and stop trial counting. Advance anti-rollback counters after this acceptance commit. Keep the old set until the product's retention policy explicitly retires it.

The commit marker should be the last write because a tear before it leaves the old generation authoritative. A tear after a fully durable commit selects the new generation. Storage drivers must expose enough flush/readback semantics to make that boundary real; two records without correct erase/write ordering are insufficient.

#### DESIGN RECOMMENDATION — one compatible camera firmware set

Treat real-time firmware, Linux boot/kernel/userland, resource blobs, and their configuration as one **compatibility set** unless a documented compatibility matrix proves independent combinations safe.

- Give the set a signed manifest containing: target device and hardware revision; release/generation ID; component IDs; versions; sizes; destinations; hashes; required/optional status; boot-stage dependencies; ABI/protocol versions; settings read/write schema range; and per-component rollback indices.
- Authenticate the manifest and the exact component list together. Follow the U-Boot signed-configuration and AVB grouped-vbmeta pattern so individually valid images cannot be mixed into an untested combination.
- Reject missing, duplicate, unexpected, oversized, wrong-device, wrong-slot, or dependency-mismatched components before activation. Resource blobs need the same binding when firmware behavior depends on them.
- Stage the complete new set while retaining the complete old set. Use the manifest ID/digest in boot metadata so the bootloader and both operating environments can prove that they loaded the same set.
- Run cross-component health checks before acceptance: boot-chain completion, real-time/Linux handshake and protocol version, resource registration and digest, updater availability, and settings compatibility. A valid signature on every component does not replace these checks.
- If storage cannot hold two complete sets, use a single set plus independent R1 and a staged package. Document that an interrupted final write requires recovery and does not have A/B availability.

#### DESIGN RECOMMENDATION — settings/NVRAM failure handling

Keep three classes separate: boot-control metadata; immutable/factory identity and calibration; and mutable user settings. Do not store frequently changing user settings in the boot-control records.

- Version the settings schema. Until the old firmware set is retired, require both old and new sets to read the shared schema, or keep independent per-generation settings snapshots.
- Make migrations transactional: validate old data, write a complete new generation to another erase unit, read it back, and commit its checksum last. Preserve the old generation until candidate firmware is accepted and rollback compatibility is no longer required.
- Avoid irreversible migration during the trial boot. Android's pre-zygote verification boundary supports the broader principle: prove the candidate before higher-level services make rollback-impossible changes.
- Validate every settings record for magic, version, length, checksum, and field ranges. A syntactically valid but semantically impossible record must not reach hardware-control code.
- On one invalid copy, use the other valid copy and record diagnostics. On two invalid copies, preserve the damaged data for diagnosis and enter a bounded safe-settings mode or R1. Do not erase factory identity/calibration as part of user-settings recovery.
- Provide a recovery action that resets only mutable user settings and another that boots without applying them. This separates a bad settings generation from a bad firmware image.
- Test power loss at every data write, metadata write, migration commit, and compaction step. Test stale/old firmware against every settings generation it may encounter after fallback.

### Gaps

- U-Boot documents the bootcount policy and redundant-environment selection, but a particular board's storage driver determines actual flush, erase, readback, and power-cut behavior. Those semantics cannot be inferred from the generic feature names.
- FIT signed configurations prevent unintended combinations, but the reviewed U-Boot documentation does not provide a complete anti-rollback or A/B metadata transaction. Those need additional platform logic.
- TF-A's exact bank-selection, metadata, watchdog, and recovery integration is platform-specific. The reference flow is not a drop-in guarantee.
- The reviewed sources do not define camera-specific settings fields, calibration boundaries, or real-time/Linux/resource ABI requirements.

## Which patterns are design recommendations only, and what must remain emulator-only until Nikon hardware evidence exists?

### Takeaway

The generic state machines are usable as design requirements now. Any assertion that the Nikon ZR has immutable R0 recovery, authenticated R1, A/B storage, reliable watchdog fallback, atomic boot metadata, or transactional settings must remain unproven until Nikon-specific hardware/software evidence establishes it. Emulator success can validate a model, not create those hardware guarantees.

### Cited Findings

- TF-A's immutable trust anchor depends on BL1 actually residing in ROM and the ROTPK/hash being held in trusted root-key storage. TF-A also notes platform-specific key matching may be unimplemented on development platforms. The existence of a TF-A-like boot stage is therefore not enough to claim a hardware root of trust. — [TF-A Trusted Board Boot](https://tf-a.docs.trustedfirmware.org/en/latest/design/trusted-board-boot.html)
- TF-A TBBR FWU depends on BL1 detecting/initiating recovery, platform image descriptors, memory validation, and platform-specific update completion. It supports several possible external interfaces, but that list is not evidence that a given SoC implements any one of them. — [TF-A TBBR FWU overview and image identification](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#tbbr-firmware-update-tbbr-fwu)
- Android A/B requires the OEM/SoC bootloader to implement the boot-control state machine and pass the selected slot to the kernel. A/B is an integration contract, not a property obtained just by creating two partitions. — [Implement Android A/B updates](https://source.android.com/docs/core/ota/ab/ab_implement)
- AVB's library requires the platform bootloader to provide I/O, the root of trust, and rollback-protection metadata operations. Verification guarantees therefore depend on those platform operations being correct and protected. — [Android Verified Boot overview](https://source.android.com/docs/security/features/verifiedboot/avb)
- U-Boot's bootcount feature depends on a configured `bootlimit`, `altbootcmd`, persistent backend, and successful-system reset. Missing `altbootcmd` produces an interactive stop rather than automatic recovery. — [U-Boot Boot Count Limit](https://docs.u-boot.org/en/latest/api/bootcount.html)
- TF-A's recovery after bank failure depends on the platform choosing `previous_active_index` and then optionally entering TBBR FWU. Watchdog, trial count, bank metadata, and recovery are integration choices. — [TF-A PSA FWU overview](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html#overview)
- littlefs's atomicity argument assumes its two-block logging, commit ordering, checksums, and block-device behavior. It is a useful storage pattern, not evidence about an unknown NVRAM format. — [littlefs DESIGN](https://github.com/littlefs-project/littlefs/blob/master/DESIGN.md)

### Inferences

#### DESIGN RECOMMENDATION — proposed R0/R1 responsibilities

- **R0, immutable minimal root:** select normal versus recovery entry from hardware-protected policy; authenticate R1 and the next mutable stage; fail closed on authentication errors; expose only the smallest required recovery interface. R0 must not depend on mutable application metadata to locate an authenticated recovery path.
- **R1, protected independent recovery:** remain bootable with all application sets invalid; authenticate a complete recovery/update manifest before any write; verify target media and post-write hashes; provide bounded settings-safe mode/reset; never execute an unauthenticated payload from removable media.
- **Mutable boot manager:** implement slot/bank metadata, trial accounting, image verification, fallback, and acceptance. Keep it outside the application candidate write set or provide a separately authenticated redundant copy.
- **Application/update agent:** stage and verify the complete real-time/Linux/resource set, but never unilaterally advance anti-rollback state or erase the last known-good set.

These responsibilities are recommendations derived from Android, U-Boot, and TF-A. They are not findings about the Nikon ZR.

#### EMULATOR-ONLY UNTIL HARDWARE EVIDENCE

Keep all of the following at model level:

1. Existence of an immutable BootROM recovery entry, a physical recovery trigger, or authenticated USB/card/UART download.
2. Existence and protection of a hardware root key/hash, locked debug state, write-protected R1, or immutable boot policy.
3. Flash layout/capacity for A/B, singleton boot stages, independent recovery partitions, and whether one update can overwrite every fallback.
4. Watchdog presence, timeout range, reset reason, early-boot arming, and whether the boot manager can reliably distinguish a trial failure.
5. Bootcount/reset-state persistence across power-on reset, watchdog reset, and complete power removal.
6. Flash erase size, program granularity, partial-program behavior, flush/readback semantics, and tolerance of the proposed two-record commit protocol.
7. Component discovery, exact real-time/Linux/resource dependency rules, and which combinations Nikon supports.
8. Settings/NVRAM locations, checksums, schema versions, calibration boundaries, migration behavior, and stock-safe defaults.
9. Recovery behavior when both application slots, both metadata records, or shared settings are invalid.
10. Any claim that an emulated recovery menu proves physical recovery, reflashing, or unbricking.

An emulator can be used later to test the proposed state machine with injected reset/torn-write points, invalid signatures, mixed component manifests, exhausted retries, and stale settings. Its results should be reported as **model conformance only** unless independent hardware evidence confirms the modeled primitive.

#### DESIGN RECOMMENDATION — evidence gates before a hardware-oriented recovery claim

Require direct Nikon/SoC documentation or read-only hardware/software evidence for each primitive that the design uses. At minimum:

- **R0 evidence:** reset vector and immutable image chain; authentication root; recovery trigger and behavior with no valid OS.
- **R1 evidence:** independent image location, authentication, write protection, external-package verification, and reachability after application/boot-manager corruption.
- **Fallback evidence:** slot/bank selector, trial counter, watchdog/reset path, and retention of a complete old set.
- **Persistence evidence:** erase-unit map and power-cut-safe metadata/settings commits.
- **Compatibility evidence:** signed or otherwise authenticated full-set manifest and actual cross-component health checks.
- **Settings evidence:** old/new schema interoperability and a recovery route for invalid NVRAM that preserves calibration and identity.

Until those gates are met, describe the architecture as “candidate recovery model,” not “Nikon ZR recovery capability.” No emulator result should relax the repository's flash/camera-command safety gates.

### Gaps

- This research intentionally used no Nikon hardware evidence and therefore cannot choose between full A/B and single-system-plus-R1 for the Nikon ZR.
- The public references do not show whether the ZR's BootROM or boot chain exposes authenticated recovery, anti-rollback storage, watchdog bootcount, or protected metadata.
- The public references do not establish the ZR's settings/NVRAM failure semantics or its multi-component compatibility manifest. Those remain Nikon-specific investigation items.
- No source can guarantee recovery from physical boot-storage failure, a destroyed immutable root, loss of all valid signing/recovery material, or an unavailable external recovery interface. The final design must state these residual failures rather than promise “unbrickable” behavior.
