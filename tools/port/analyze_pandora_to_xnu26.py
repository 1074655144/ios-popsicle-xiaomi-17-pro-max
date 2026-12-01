#!/usr/bin/env python3
"""Analyze how far the iOS16 PANDORA patch series can be ported to xnu-12377.

Read-only analysis: it does NOT modify the phone, the repository patches, or
any boot image. It answers one question: of the 366 PANDORA patches, which
ones can land on xnu-12377.121.6 as-is, and what is actually missing?

Three layers of checking:

1. Target-file existence: for every file a patch touches, ask the public
   apple-oss-distributions/xnu tree at the xnu-12377.121.6 tag whether it
   exists. Files that don't exist are either (a) byron/SWEET/FUXI additions
   the patches themselves create, or (b) upstream files Apple removed.

2. Context apply: download the upstream files that DO exist into a scratch
   git tree and run `git apply --check` on every patch touching them. This
   distinguishes patches whose hunk context still matches from those where
   xnu-8796 -> xnu-12377 drift broke the context.

3. Infrastructure gaps: count which missing files are depended on by many
   patches (the skeleton that must be rebuilt before a port is meaningful).

Usage:
    python3 tools/port/analyze_pandora_to_xnu26.py --out xnu26-out/analysis
    python3 tools/port/analyze_pandora_to_xnu26.py --out ... --skip-network  # reuse cache
"""

import argparse
import collections
import glob
import json
import os
import re
import subprocess
import sys
import urllib.request

XNU_TAG = "xnu-12377.121.6"
RAW = "https://raw.githubusercontent.com/apple-oss-distributions/xnu/%s/" % XNU_TAG


def patch_targets(path):
    txt = open(path, errors="replace").read()
    targets = set()
    for b in re.findall(r"^diff --git a/\S+ b/(\S+)", txt, re.M):
        targets.add(b)
    for b in re.findall(r"^\+\+\+ b/(\S+)", txt, re.M):
        targets.add(b)
    new = set(re.findall(r"^--- /dev/null\s*\r?\n\+\+\+ b/(\S+)", txt, re.M))
    return sorted(targets), sorted(new)


def curl_get(url, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    r = subprocess.run(["curl", "-sL", "--http1.1", "--max-time", "40",
                        "-o", dst, "-w", "%{http_code}", url],
                       capture_output=True, text=True)
    return r.stdout.strip()


def exists_remote(f):
    r = subprocess.run(["curl", "-sL", "--http1.1", "--max-time", "25",
                        "-o", os.devnull, "-w", "%{http_code}", RAW + f],
                       capture_output=True, text=True)
    return r.stdout.strip() == "200"


def series(name):
    try:
        n = int(name[:4])
    except ValueError:
        return "other"
    if n <= 81:
        return "sweet (0001-0081)"
    if n <= 101:
        return "fuxi (0082-0101)"
    if n <= 150:
        return "unixnu/pandora-core (0102-0150)"
    if n <= 332:
        return "pandora-drivers (0151-0332)"
    return "popsicle (0333-0367)"


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--patches", default="xnu/patches")
    ap.add_argument("--out", default="xnu26-out/analysis")
    ap.add_argument("--skip-network", action="store_true",
                    help="reuse cached existence JSON / downloaded files")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    tree = os.path.join(a.out, "tree")
    patch_dir = os.path.abspath(a.patches)

    info = {}
    for p in sorted(glob.glob(os.path.join(patch_dir, "*.patch"))):
        t, n = patch_targets(p)
        info[os.path.basename(p)] = {"path": p, "targets": t, "new": n}
    allfiles = sorted({f for v in info.values() for f in v["targets"]})
    print("patches: %d, unique target files: %d" % (len(info), len(allfiles)))

    # Layer 1: existence
    ex_path = os.path.join(a.out, "file_existence.json")
    if a.skip_network and os.path.exists(ex_path):
        existence = json.load(open(ex_path))
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=12) as ex:
            codes = list(ex.map(exists_remote, allfiles))
        existence = dict(zip(allfiles, codes))
        json.dump(existence, open(ex_path, "w"), indent=1)
    present = [f for f in allfiles if existence.get(f) == "200"]
    missing = [f for f in allfiles if existence.get(f) != "200"]
    print("upstream files present in %s: %d; absent: %d" % (XNU_TAG, len(present), len(missing)))

    # Layer 2: context apply on the files that exist
    if not a.skip_network:
        os.makedirs(tree, exist_ok=True)
        from concurrent.futures import ThreadPoolExecutor
        def dl(f):
            dst = os.path.join(tree, f)
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                return f
            curl_get(RAW + f, dst)
            return f
        with ThreadPoolExecutor(max_workers=10) as ex:
            list(ex.map(dl, present))
        # Must be a git repo for `git apply --check` to actually evaluate hunks.
        if not os.path.isdir(os.path.join(tree, ".git")):
            subprocess.run(["git", "init", "-q"], cwd=tree)
            subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=tree)
            subprocess.run(["git", "add", "-A"], cwd=tree, capture_output=True)
            subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a",
                            "commit", "-qm", "base"], cwd=tree, capture_output=True)

    touching = [n for n, v in info.items()
                if any(existence.get(t) == "200" for t in v["targets"])]
    dry = {}
    for name in touching:
        p = info[name]["path"]
        r = subprocess.run(["git", "apply", "--check", p],
                           cwd=tree, capture_output=True, text=True)
        msg = (r.stderr or r.stdout).strip().splitlines()[:2]
        dry[name] = {"rc": r.returncode, "msg": msg}
    json.dump(dry, open(os.path.join(a.out, "dryrun.json"), "w"), indent=1)

    clean = [n for n, v in dry.items() if v["rc"] == 0]
    ctx_conf = [n for n, v in dry.items() if v["rc"] != 0 and
                any("patch failed:" in m for m in v["msg"])]
    dep = [n for n, v in dry.items() if v["rc"] != 0 and
           any("No such file" in m for m in v["msg"])]
    other = [n for n, v in dry.items() if n not in clean and n not in ctx_conf and n not in dep]

    # Layer 3: infrastructure skeleton
    refs = collections.Counter()
    for v in info.values():
        for t in v["targets"]:
            if existence.get(t) != "200":
                refs[t] += 1
    skeleton = [(f, c) for f, c in refs.most_common() if c >= 3]

    report = {
        "xnu_tag": XNU_TAG,
        "patches_total": len(info),
        "target_files_total": len(allfiles),
        "upstream_files_present": len(present),
        "upstream_files_absent": len(missing),
        "patches_touching_upstream": len(touching),
        "clean_apply": clean,
        "context_conflict_count": len(ctx_conf),
        "context_conflicts": ctx_conf,
        "missing_prerequisite_count": len(dep),
        "missing_prerequisites": dep,
        "other_failures": other,
        "skeleton_files": [{"file": f, "patches": c} for f, c in skeleton],
        "by_series": {"%s|%s" % k: v for k, v in collections.Counter(
            (series(n), "clean" if v["rc"] == 0 else "conflict")
            for n, v in dry.items()).items()},
    }
    rp = os.path.join(a.out, "PORT_ANALYSIS.json")
    json.dump(report, open(rp, "w"), indent=1)

    print("\n=== RESULT ===")
    print("clean apply:            %d" % len(clean))
    print("real context conflicts: %d" % len(ctx_conf))
    print("missing prerequisites:  %d" % len(dep))
    print("skeleton files to rebuild (>=3 patches): %d" % len(skeleton))
    print("report: %s" % rp)
    print("\nNOTE: xnu-12377 removed SWEET/FUXI machine configs and SWEET.h entirely,")
    print("and forces arm64e. PANDORA's 4 KiB-page base patch has no file to modify.")
    print("A source-level reimplementation is required, not a context rebase.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
