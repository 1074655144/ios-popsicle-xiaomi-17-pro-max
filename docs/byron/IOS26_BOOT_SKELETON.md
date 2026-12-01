# iOS 26 boot skeleton (xnu-12377 / VMAPPLE)

**This is a structural skeleton, NOT a bootable iOS 26.** It proves the packing
chain can carry the iOS 26 kernel. It will not reach iOS. Read the limits first.

## Why a skeleton

The project-native flow boots iOS 16.7.16 (20H392) with a PANDORA/DEVELOPMENT
xnu-8796 kernel. iOS 26 is a different kernel (xnu-12377, arm64e) with a
different rootfs (AEA-encrypted cryptexes). Three hard gaps remain:

1. **Kernel**: the only iOS 26 kernel available is the upstream blacktop
   `v26.5` `kernel.release.vmapple` (VMAPPLE/RELEASE). byron needs a
   PANDORA/DEVELOPMENT xnu-12377 with ~88 driver/board patches. The iOS 16
   `mkprelink.py` step cannot help: `native_prelink` accepts plain arm64 only,
   not arm64e, so the original AMFI/AppleImage4 kexts cannot be prelinked.
2. **Rootfs**: OS/SystemOS cryptexes in 23G90 are `094-xxx.dmg.aea`
   (AEA-encrypted). Only the three trust caches are available; the volumes
   cannot be mounted without AEA keys.
3. **Boot-args / ADT**: the ADT carries PANDORA patch properties
   (`pandora-*`, `xiaomi,pandora`, dram extents) that a stock kernel ignores.
   Expect an early panic, at best a serial trace.

Building the skeleton is still useful: it validates kernel fixup rebasing,
TrustCache packing, the loader's data-driven segment copy, and the boot image
format for iOS 26 inputs — so the plumbing is ready when a real byron xnu-12377
kernel and AEA keys exist.

## What works (verified)

The shim/loader is data-driven: it reads `virt_base / entry / kernel_end / seg
table` from the payload header and hardcodes no kernel VA. So the loader code
from a known boot image can be reused verbatim; only the embedded payload is
swapped. No clang/ld.lld needed on this Windows host.

Verified on 2026-12-01:

| Stage | Result |
|---|---|
| `discover_ipsw_assets.py` on 23G90 | 3 dmg + 3 trustcache (after `.dmg.aea` fix) |
| `unpack_ipsw_assets.py --verify` | 10 files; plain items sha384 OK, AEA skipped |
| `convert_ipsw_assets.sh` | ADT 351 KiB, thin macho 70 MiB (`MH_MAGIC_64`) |
| `mkpayload.py` on VMAPPLE kernel | 64561 chained fixups rebased, 11 segments |
| `addtrustcache.py` | 3 modules, 89088 B (3577+115+16 entries) |
| `ios26_boot_skeleton.py` | `loader-boot-ios26.img` 14.5 MiB, sha256 `ab9a1c4f…` |
| boot image / payload re-parse | header sizes, seg table, ADT TrustCache all consistent |

## Reproduce

Prereqs: the iOS 26 IPSW `iPhone18,3_26.6.2_23G90_Restore.ipsw` in
`F:\i4Tools9\Firmware\`, the verified `kernel.release.vmapple` in
`xnu26-out/`, and a host boot image with a reusable loader prefix
(`shim/loader/out/loader-boot.img`).

```bash
cd E:/AI工作目录/ios-popsicle
IPSW="F:/i4Tools9/Firmware/iPhone18,3_26.6.2_23G90_Restore.ipsw"

# 1. asset names + extract (AEA containers are copied but not decrypted)
python3 tools/port/discover_ipsw_assets.py "$IPSW" -o xnu26-out/ipsw26_assets.env
python3 tools/port/unpack_ipsw_assets.py "$IPSW" -o xnu26-out/ipsw --verify
IPSW_BIN="C:/.../ipsw.exe" IPSW_DIR=xnu26-out/ipsw OUT=xnu26-out/ipsw/ext \
  bash tools/port/convert_ipsw_assets.sh

# 2. byron board ADT (product info from the iOS 26 v57ap tree)
D22AP_ADT=xnu26-out/ipsw/ext/d22ap.adt \
  python3 tools/mkadt_pandora.py xnu26-out/boot/phone26.adt

# 3. build the skeleton image
python3 tools/ios26_boot_skeleton.py \
  --kernel xnu26-out/kernel.release.vmapple \
  --ipsw-dir xnu26-out/ipsw \
  --adt xnu26-out/boot/phone26.adt \
  --host-boot-img shim/loader/out/loader-boot.img \
  --out xnu26-out/boot/loader-boot-ios26.img

python3 tools/bootimg_info.py xnu26-out/boot/loader-boot-ios26.img
```

All outputs land in `xnu26-out/` (gitignored). Nothing here touches the phone.

## What would make it real

- A byron-ported xnu-12377 kernel: PANDORA-equivalent machine config, the ~88
  K90-style patches, DEVELOPMENT build, with byron board/DT/touch/GPU/Wi-Fi
  drivers. Then `mkpayload.py` accepts it directly (arm64e fixups already
  supported).
- AEA keys / decryption for the `094-xxx.dmg.aea` volumes, to obtain a real
  iOS 26 rootfs and dyld shared cache.
- A loader recompile with the iOS 26 logo and any new boot-arg convention once
  clang/ld.lld are available (the current image reuses the iOS 16 logo prefix).

Only after all three exist does `fastboot boot <image>` have a chance of
reaching iOS 26. Until then this image is a plumbing test fixture.
