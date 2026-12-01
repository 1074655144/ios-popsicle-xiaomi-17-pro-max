#!/usr/bin/env python3
"""Build an iOS 26 (xnu-12377 / VMAPPLE) *boot skeleton* image.

This is a STRUCTURAL skeleton, not a bootable iOS 26. It proves the packing
chain (kernel -> payload -> trust caches -> loader -> Android boot image) can
carry the iOS 26 kernel. It will NOT boot into iOS 26 because:

  * the kernel is stock VMAPPLE/RELEASE (xnu-12377), not a PANDORA/DEVELOPMENT
    xnu with byron's ~88 driver/board patches. native_prelink only accepts
    plain arm64, so the iOS 16 AMFI/AppleImage4 prelink step is skipped too.
  * the OS/SystemOS cryptexes are AEA-encrypted (.dmg.aea); only the trust
    caches (not the volumes) are available, and AEA decryption needs keys.
  * the shim/loader's boot-args and ADT carry PANDORA patch properties that a
    stock kernel ignores. The kernel will very likely panic early.

    python3 tools/ios26_boot_skeleton.py \\
        --kernel xnu26-out/kernel.release.vmapple \\
        --ipsw-dir xnu26-out/ipsw \\
        --adt xnu26-out/boot/phone26.adt \\
        --host-boot-img shim/loader/out/loader-boot.img \\
        --out xnu26-out/boot/loader-boot-ios26.img

How it works: the shim/loader is data-driven (it reads virt_base/entry/seg
table from the payload header and does not hardcode any kernel VA). So instead
of recompiling the loader (no clang here), we reuse the loader code prefix of a
known boot image: everything before its embedded SWEETXNU payload (loader text,
stack, logo, 4096-aligned .payload boundary) and splice in the new payload.
The arm64 Image header's image_size is recomputed, then wrapped as boot img v4.

Nothing is written to the phone; run `fastboot boot <out>` only if you accept
the kernel will not reach iOS.
"""
import argparse
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import adt  # noqa: E402
import mkpayload  # noqa: E402
import addtrustcache  # noqa: E402
import mkbootimg_v4  # noqa: E402  (module has main(); we reuse its constants/layout)

BOOT_ARGS = "debug=0x8 serial=3 cpus=8 keepsyms=1 -v pandora_reboot_after=120"
PAYLOAD_MAGIC = b"SWEETXNU"


def find_host_payload(img):
    """Locate the embedded SWEETXNU payload in a boot image's arm64 Image.

    Returns (prefix, payload_len) where prefix = img[:payload_offset] is the
    loader code + stack + logo, ending at the 4096-aligned .payload boundary.
    """
    i, hits = 0, []
    while True:
        i = img.find(PAYLOAD_MAGIC, i)
        if i < 0:
            break
        if i + 0x30 <= len(img):
            ver, nseg = struct.unpack_from('<II', img, i + 8)
            if ver == 1 and 1 <= nseg <= 64:
                vb, entry, adt_off, adt_sz, kend, pb, ms = struct.unpack_from('<7Q', img, i + 0x10)
                if pb and adt_off and 0 < adt_sz < len(img) and i % 4096 == 0:
                    hits.append(i)
        i += 1
    if not hits:
        raise SystemExit("host boot image: no embedded SWEETXNU payload found")
    off = hits[-1]
    return img[:off], off


def image_header_size(buf):
    """Recompute the arm64 Image header's image_size field (offset 0x10) to len(buf)."""
    d = bytearray(buf)
    assert d[0x38:0x3c] == b'ARM\x64', 'not an arm64 Image'
    struct.pack_into('<Q', d, 0x10, len(d))
    return bytes(d)


def boot_image_from_kernel_image(img, out_path):
    """Wrap an arm64 Image as an Android boot image v4 (kernel only)."""
    PAGE = 4096
    hdr = struct.pack('<8sIIII4II1536sI', b'ANDROID!', len(img), 0, 0, 1584,
                      0, 0, 0, 0, 4, b'', 0)
    assert len(hdr) == 1584
    pad = lambda b: b + b'\0' * (-len(b) % PAGE)
    with open(out_path, 'wb') as f:
        f.write(pad(hdr) + pad(img))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--kernel', required=True, help='VMAPPLE xnu-12377 macho')
    ap.add_argument('--ipsw-dir', required=True, help='unpack_ipsw_assets.py output dir')
    ap.add_argument('--adt', required=True, help='byron board ADT with dram-base/size')
    ap.add_argument('--host-boot-img', required=True, help='a known boot image whose loader prefix is reused')
    ap.add_argument('--assets', default=None,
                    help='ipsw26_assets.env for TRUSTCACHE_FILES (default: <ipsw-dir>/../ipsw26_assets.env)')
    ap.add_argument('--out', required=True, help='output boot image path')
    ap.add_argument('--cmdline', default=BOOT_ARGS)
    a = ap.parse_args()

    import tempfile
    work = tempfile.mkdtemp(prefix='ios26-skeleton-')
    # 1. Build the raw payload from the kernel + ADT.
    blob, info = mkpayload.build(a.kernel, a.adt, a.cmdline)
    tmp0 = os.path.join(work, 'payload0.bin')
    open(tmp0, 'wb').write(blob)
    print('payload: %d B, %d kernel segments, virt_base=%s entry=%s' %
          (len(blob), info['segs'].__len__(), info['virt_base'], info['entry']))

    # 2. Merge the three iOS 26 trust caches (static module first).
    assets = a.assets or os.path.join(os.path.dirname(os.path.abspath(a.ipsw_dir)), 'ipsw26_assets.env')
    tcs = []
    if os.path.exists(assets):
        txt = open(assets, encoding='utf-8').read()
        import re
        m = re.search(r"TRUSTCACHE_FILES='([^']*)'", txt)
        if m:
            tcs = [os.path.join(a.ipsw_dir, 'Firmware', t) for t in m.group(1).split()]
    else:
        print('WARN: %s missing, building payload without trust caches' % assets, file=sys.stderr)
    final_payload = os.path.join(work, 'payload.bin')
    if tcs:
        missing = [t for t in tcs if not os.path.exists(t)]
        if missing:
            raise SystemExit('trust caches missing: ' + ', '.join(missing))
        # addtrustcache.py is a script with a main(); call it via argv to reuse it exactly.
        old_argv = sys.argv
        try:
            sys.argv = ['addtrustcache.py', tmp0, final_payload] + tcs
            addtrustcache.main()
        finally:
            sys.argv = old_argv
    else:
        os.replace(tmp0, final_payload)
    payload = open(final_payload, 'rb').read()

    # 3. Reuse the loader prefix from the host boot image and splice the new payload.
    host = open(a.host_boot_img, 'rb').read()
    magic = host[:8]
    if magic != b'ANDROID!':
        raise SystemExit('host is not an Android boot image')
    klen, = struct.unpack_from('<I', host, 8)
    host_img = host[0x1000:0x1000 + klen]
    prefix, _ = find_host_payload(host_img)
    print('loader prefix: %d B from %s' % (len(prefix), a.host_boot_img))

    new_img = image_header_size(prefix + payload)

    # 4. Wrap as boot image v4.
    os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
    boot_image_from_kernel_image(new_img, a.out)

    digest = hashlib.sha256(open(a.out, 'rb').read()).hexdigest()
    print('out: %s (%d B) sha256=%s' % (a.out, len(open(a.out, 'rb').read()), digest))
    print('NOTE: STRUCTURAL SKELETON ONLY — stock VMAPPLE kernel + AEA volumes unresolved; '
          'this image is expected to panic early, not boot into iOS 26.')

    import shutil
    shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
