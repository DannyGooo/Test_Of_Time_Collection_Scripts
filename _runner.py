"""Shared plumbing for the three step scripts (1_citations.py, 2_candidates.py, 3_committee.py).
All real logic lives in fse_tot.py; this only parses common flags and runs the chosen steps."""
import argparse
import os

import fse_tot


def make_parser(description):
    ap = argparse.ArgumentParser(description=description,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="use cached downloads only")
    ap.add_argument("--refresh", action="store_true", help="refresh saved data; keep existing counts if a lookup fails")
    return ap


def run(args, steps):
    # defaults for flags that only some scripts expose
    for k, v in (("gs_top", 0), ("no_gs", False), ("size", 0)):
        if not hasattr(args, k):
            setattr(args, k, v)
    fse_tot.OFFLINE, fse_tot.REFRESH = args.offline, args.refresh
    for d in (fse_tot.CACHE_DIR, fse_tot.OUT_DIR, fse_tot.MANUAL_DIR):
        os.makedirs(d, exist_ok=True)
    for step in steps:
        step(args)
    fse_tot.log("Done. Results are in", fse_tot.OUT_DIR)
