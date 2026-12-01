#!/usr/bin/env python3
"""Decrypt iOS 26 AEA1-encrypted IPSW volumes (rootfs / cryptex) using the
`ipsw` CLI's embedded FCS private-key database.

Background
----------
iOS 26 IPSWs store OS/SystemOS/ExclaveOS/RecoveryOS as Apple Encrypted
Archive v1 (magic `AEA1`, profile 1 = HKDF-SHA256 / AES-CTR / HMAC-SHA256,
symmetric, no compression wrapper). The archive prologue embeds an HPKE
encapsulation (`com.apple.wkms.fcs-response` with `enc-request` and
`wrapped-key`) plus the URL of Apple's public FCS key endpoint.

The symmetric AES key is therefore *publicly recoverable*: anyone can fetch
the P-256 private key (or use the community-maintained `fcs-keys.gz`
embedded in `ipsw`) and unwrap it. Community key pages such as theapplewiki
also publish the resulting base64 keys per build.

This script wraps the two `ipsw` calls needed:

    ipsw fw aea <file> -k                       # derive key from embedded FCS DB
    ipsw fw aea <file> -b base64:<key> -o <out> # decrypt to raw APFS image

Nothing is written to any device. The output `.dmg` files are *raw APFS
container images* (NXSB superblock at offset 0x20), not UDIF/dmg wrappers.

Usage
-----
    decrypt_aea_volumes.py --ipsw-dir xnu26-out/ipsw --out xnu26-out/aea
    decrypt_aea_volumes.py --ipsw-dir xnu26-out/ipsw --out xnu26-out/aea \
        --key-json my_keys.json --ipsw-bin /path/to/ipsw
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys


def find_ipsw_cli(explicit=None):
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        raise SystemExit("ipsw CLI not found: %s" % explicit)
    p = shutil.which("ipsw")
    if p:
        return p
    # Winget install location on this host.
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft",
                        "WinGet", "Packages")
    if os.path.isdir(base):
        for entry in os.listdir(base):
            if entry.lower().startswith("blacktop.ipsw"):
                for name in ("ipsw.exe", "ipsw"):
                    cand = os.path.join(base, entry, name)
                    if os.path.isfile(cand):
                        return cand
    raise SystemExit("ipsw CLI not found; pass --ipsw-bin")


def run(argv):
    p = subprocess.run(argv, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("cmd failed (%d): %s\n%s\n%s" % (
            p.returncode, " ".join(argv), p.stdout, p.stderr))
    return p.stdout.strip()


def derive_key(ipsw_cli, aea_path, pem_db=None):
    cmd = [ipsw_cli, "fw", "aea", aea_path, "-k"]
    if pem_db:
        cmd += ["--pem-db", pem_db]
    out = run(cmd)
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("base64:"):
            return line
    # Some versions print the raw base64 without the prefix.
    for line in out.splitlines():
        line = line.strip()
        if len(line) >= 40 and "=" in line[-2:]:
            return "base64:" + line
    raise RuntimeError("could not parse key from ipsw output: %r" % out[:200])


def is_apfs(path):
    try:
        with open(path, "rb") as f:
            f.seek(0x20)
            return f.read(4) == b"NXSB"
    except OSError:
        return False


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ipsw-dir", required=True,
                    help="directory containing the unpacked .dmg.aea files")
    ap.add_argument("--out", required=True, help="output directory for raw APFS images")
    ap.add_argument("--ipsw-bin", help="path to ipsw CLI (auto-detected if omitted)")
    ap.add_argument("--pem-db", help="optional AEA PEM database JSON for ipsw")
    ap.add_argument("--key-json", help="optional JSON map {filename: base64 key} to override derivation")
    ap.add_argument("--only", nargs="*", help="only decrypt these basenames")
    a = ap.parse_args()

    ipsw = find_ipsw_cli(a.ipsw_bin)
    overrides = {}
    if a.key_json:
        with open(a.key_json) as f:
            overrides = json.load(f)

    os.makedirs(a.out, exist_ok=True)
    aeas = []
    for root, _, files in os.walk(a.ipsw_dir):
        for name in files:
            if not name.endswith(".dmg.aea"):
                continue
            if a.only and name not in a.only:
                continue
            aeas.append(os.path.join(root, name))
    if not aeas:
        raise SystemExit("no .dmg.aea files under %s" % a.ipsw_dir)

    print("ipsw CLI: %s" % ipsw)
    print("volumes:  %d" % len(aeas))
    results = []
    for src in sorted(aeas):
        name = os.path.basename(src)
        key = overrides.get(name) or derive_key(ipsw, src, a.pem_db)
        dst = os.path.join(a.out, name[:-4])  # strip .aea
        print("\n== %s" % name)
        print("   key: %s" % key)
        run([ipsw, "fw", "aea", src, "-b", key, "-o", a.out])
        if not os.path.exists(dst):
            raise RuntimeError("expected output missing: %s" % dst)
        ok = is_apfs(dst)
        size = os.path.getsize(dst)
        print("   out: %s (%d B, %s)" % (dst, size, "APFS/NXSB OK" if ok else "NOT APFS"))
        if not ok:
            raise RuntimeError("decrypted output is not a raw APFS image: %s" % dst)
        results.append({"file": name, "key": key, "out": dst,
                        "size": size, "sha256": sha256(dst)})

    manifest = os.path.join(a.out, "AEA_DECRYPTED.json")
    with open(manifest, "w") as f:
        json.dump(results, f, indent=2)
    print("\nManifest: %s" % manifest)
    print("NOTE: raw APFS images. Mounting needs hdiutil (macOS) or an APFS reader; "
          "decryption alone does NOT make iOS 26 bootable on byron.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
