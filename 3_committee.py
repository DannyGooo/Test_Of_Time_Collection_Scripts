#!/usr/bin/env python3
"""Script 3/3 - 10-15 committee members from ICSE/FSE/ASE PCs of the last three years.

Needs the output of 2_candidates.py. Scrapes the research-track PCs (conf.researchr.org),
drops anyone with a conflict with a candidate-paper author (author, recent coauthor,
same institution), keeps mid-career/senior people, and picks the committee plus reserves.

Output: output/pc_members.csv, output/committee_shortlist.csv,
        output/pc_members_assessed.csv, output/report.md

    python3 3_committee.py            # size from config.json (committee_size)
    python3 3_committee.py --size 12
"""
import _runner
import fse_tot

ap = _runner.make_parser(__doc__)
ap.add_argument("--size", type=int, default=0,
                help="committee size, 10-15 (default: committee_size in config.json)")
args = ap.parse_args()
if args.size and not 10 <= args.size <= 15:
    ap.error("--size must be between 10 and 15")
_runner.run(args, [fse_tot.step_pc, fse_tot.step_committee])
