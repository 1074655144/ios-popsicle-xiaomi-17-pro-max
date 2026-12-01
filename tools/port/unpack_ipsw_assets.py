#!/usr/bin/env python3
"""Extract the boot assets from an iOS IPSW into the work directory.

    unpack_ipsw_assets.py IPSW [-o /opt/work/ipsw] [--verify]

Works for both the project-native iPhone X iOS 16 IPSW (20H392) and the iOS 26
iPhone18,3 IPSW (23G90). Paths for DeviceTree / kernelcache / AppleLogo / cryptex
volumes are resolved from BuildManifest.plist, never guessed. Nothing is written
to the phone; the IPSW is opened read-only.

SHA384 verification (--verify) checks each entry against Apple's Digest field,
EXCEPT AEA-encrypted containers (*.dmg.aea): their Digest is of the decrypted
volume, so the encrypted container cannot be verified here (explicitly skipped).

Layout produced (matching mac/build_boot.sh, wsl/make_phone_payload.sh, mkadt_pandora.py):

    <out>/BuildManifest.plist
    <out>/kernelcache.<soc>                    (raw IM4P: iphone10b on iOS16, v57 on iOS26)
    <out>/d22ap.adt                            (only if `ipsw` CLI present: im4p extract)
    <out>/Firmware/all_flash/DeviceTree.<soc>.im4p   (d22ap on iOS16, v57ap on iOS26)
    <out>/Firmware/all_flash/applelogo@3x*.im4p
    <out>/<cryptex dmg files>                  (.dmg on iOS16; .dmg.aea on iOS26 OS/SystemOS)
    <out>/Firmware/<cryptex>.dmg.trustcache
    <out>/logo/applelogo@3x~iphone.im4p        (stable alias; make_phone_payload.sh default)

The im4p -> ADT and im4p -> thin-macho conversions are Apple-artifact transformations
handled by the `ipsw` CLI on macOS/Linux/Windows. When it is unavailable the raw im4p
files are still extracted and the script prints the exact commands to finish them.
"""
import argparse
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from discover_ipsw_assets import discover  # noqa: E402


def path_of(manifest, key):
    e = manifest.get(key)
    return (e.get("Info") or {}).get("Path", "") if isinstance(e, dict) else ""


def device_tree_path(manifest, zip_names):
    """DeviceTree im4p the build chain consumes.

    iOS 16: manifest points at d221ap.im4p, but mkadt_pandora.py needs the
    D22AP tree -- both exist in the IPSW, so prefer d22ap.im4p.
    iOS 26: manifest points at v57ap.im4p and that is the only tree present.
    """
    p = path_of(manifest, "DeviceTree")
    base = os.path.basename(p).lower()
    if "d221ap" in base:
        alt = "Firmware/all_flash/DeviceTree.d22ap.im4p"
        if alt in zip_names:
            return alt
    return p


def wanted_files(manifest, zip_names):
    """Relative paths inside the IPSW that the build chain consumes."""
    out = set()
    out.add("BuildManifest.plist")

    for key in ["OS", "Cryptex1,SystemOS", "Cryptex1,AppOS"]:
        p = path_of(manifest, key)
        if p:
            out.add(p)
    for key in ["StaticTrustCache", "Cryptex1,SystemTrustCache", "Cryptex1,AppTrustCache"]:
        p = path_of(manifest, key)
        if p:
            out.add(p)
    for key in ["KernelCache", "AppleLogo"]:
        p = path_of(manifest, key)
        if p:
            out.add(p)
    dt = device_tree_path(manifest, zip_names)
    if dt:
        out.add(dt)
    return out


def digest_of(entry):
    d = entry.get("Digest") if isinstance(entry, dict) else None
    return d if isinstance(d, bytes) else None


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ipsw")
    ap.add_argument("-o", "--out", default="/opt/work/ipsw")
    ap.add_argument("--verify", action="store_true",
                    help="verify SHA384 of each entry against BuildManifest Digest")
    args = ap.parse_args()

    ipsw = os.path.abspath(args.ipsw)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)

    with zipfile.ZipFile(ipsw) as z:
        names = set(z.namelist())
        bm = plistlib.loads(z.read("BuildManifest.plist"))
        manifest = bm["BuildIdentities"][0]["Manifest"]
        want = wanted_files(manifest, names)

        missing = sorted(p for p in want if p not in names)
        if missing:
            print("ERROR: expected files missing from IPSW:", file=sys.stderr)
            for m in missing:
                print("  " + m, file=sys.stderr)
            return 2

        # path -> Digest bytes, for verification
        digests = {}
        for _k, e in manifest.items():
            if not isinstance(e, dict):
                continue
            p = (e.get("Info") or {}).get("Path", "")
            if p:
                d = digest_of(e)
                if d:
                    # Some paths are shared by two entries (e.g. AppleLogo and RestoreLogo
                    # both use applelogo@3x~iphone.im4p, with DIFFERENT digests). Keep the
                    # first one (AppleLogo/customer variant), which is what we consume.
                    digests.setdefault(p, d)

        mismatches = []
        for rel in sorted(want):
            dest = os.path.join(out, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            data = z.read(rel)
            with open(dest, "wb") as f:
                f.write(data)
            note = ""
            if args.verify and rel in digests:
                if rel.lower().endswith(".dmg.aea"):
                    # AEA-encrypted container: the manifest Digest is the SHA384 of the
                    # DECRYPTED volume, not of the container. Cannot verify here.
                    note = "  [sha384 SKIP: AEA-encrypted container]"
                else:
                    got = hashlib.sha384(data).digest()
                    ok = got == digests[rel]
                    note = "  [sha384 %s]" % ("OK" if ok else "MISMATCH")
                    if not ok:
                        mismatches.append(rel)
            print("%s (%d bytes)%s" % (rel, len(data), note))
        if mismatches:
            print("ERROR: sha384 mismatch for: " + ", ".join(mismatches), file=sys.stderr)
            return 3

    # make_phone_payload.sh expects the logo under <out>/logo/. Keep the
    # iOS 16 filename as a stable alias; also copy under the real basename so
    # iOS 26's applelogo@3x-style0~iphone.im4p is available by its manifest name.
    logo_rel = path_of(manifest, "AppleLogo")
    logo_dir = os.path.join(out, "logo")
    os.makedirs(logo_dir, exist_ok=True)
    if logo_rel:
        logo_src = os.path.join(out, logo_rel)
        if os.path.exists(logo_src):
            real = os.path.basename(logo_rel)
            shutil.copyfile(logo_src, os.path.join(logo_dir, real))
            print("logo/%s  (copy)" % real)
            alias = "applelogo@3x~iphone.im4p"
            if real != alias:
                shutil.copyfile(logo_src, os.path.join(logo_dir, alias))
                print("logo/%s  (stable alias)" % alias)

    # version/build summary from the discovered assets
    version, build, _dmgs, _tcs = discover(ipsw)
    print("\nExtracted iOS %s (%s) assets to %s" % (version, build, out))

    # Optional im4p conversions
    # Recompute the DT path from a fresh manifest read (the first zip handle is closed).
    with zipfile.ZipFile(ipsw) as z2:
        _bm2 = plistlib.loads(z2.read("BuildManifest.plist"))
        _m2 = _bm2["BuildIdentities"][0]["Manifest"]
        dt_rel = device_tree_path(_m2, set(z2.namelist()))
    kc_rel = path_of(_m2, "KernelCache")
    ipsw_cli = shutil.which("ipsw")
    if ipsw_cli:
        dt = os.path.join(out, dt_rel) if dt_rel else ""
        adt = os.path.join(out, "d22ap.adt")
        if dt and os.path.exists(dt):
            print("ipsw CLI found: extracting d22ap.adt from %s ..." % dt_rel)
            r = subprocess.run([ipsw_cli, "img4", "im4p", "extract", dt, "-o", adt],
                               capture_output=True, text=True)
            print(r.stdout.strip() or r.stderr.strip())
            if r.returncode != 0:
                print("WARN: ipsw im4p extract failed; run it manually.", file=sys.stderr)
        else:
            print("WARN: DeviceTree im4p not found at %s" % dt, file=sys.stderr)
    else:
        print("\nNOTE: `ipsw` CLI not found. Remaining conversions (do on macOS/WSL with ipsw installed):")
        print("  ipsw img4 im4p extract %s/%s -o %s/d22ap.adt" % (out, dt_rel, out))
        print("  # kernelcache.thin.macho: extract the bare macho from %s/%s" % (out, kc_rel))
        print("  #   (e.g. `ipsw extract --kernel` or img4tool -e; the IM4P payload is a compressed macho)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
