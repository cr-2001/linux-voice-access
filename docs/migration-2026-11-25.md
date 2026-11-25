# STT board migration — 2026-11-25

60 cards recreated here from probe (ids `HS-N`) via the backlog CLI. Plan and owner
rulings: probe card HS-176; host record: its decision-335; this repo's record:
decision-1. Mechanism: `task view --json` (host) → `task create` + post-edit (here), parents
first; every card carries a `from-HS-<id>` label and a footer with its original id, creation
and update dates. Accepted losses: per-card creation dates reset; comment/revision history
stays in probe git (all original files under `backlog/` through commit `204a8f5` and
the deletion commit of 2026-11-25).

Verification run at migration time: 60 tasks; status×priority distribution identical to the
host board; VS-3 carries all 22 children; VS-3.11 keeps its 8 ACs + plan; 24 final summaries
and 4 comments at parity with the source; `backlog doctor` clean in both repos.

Milestones: host m-1 HIGH-stt → m-0 HIGH-stt (HS-144 publish card assigned here too);
host m-23 PARKED-fuzzy-commands → m-1. HS-90's dependency on the v0 card was dropped per
owner ruling. Host-side originals were archived and deleted (`task restore` unavailable after
delete; git history is the rollback).

## Id map (host → VS)

| probe | VS board |
|---|---|
| HS-7 | VS-1 |
| HS-61 | VS-2 |
| HS-61.1 | VS-2.1 |
| HS-76 | VS-3 |
| HS-76.1 | VS-3.1 |
| HS-76.10 | VS-3.10 |
| HS-76.11 | VS-3.11 |
| HS-76.12 | VS-3.12 |
| HS-76.13 | VS-3.13 |
| HS-76.14 | VS-3.14 |
| HS-76.15 | VS-3.15 |
| HS-76.16 | VS-3.16 |
| HS-76.17 | VS-3.17 |
| HS-76.18 | VS-3.18 |
| HS-76.19 | VS-3.19 |
| HS-76.2 | VS-3.2 |
| HS-76.20 | VS-3.22 |
| HS-76.21 | VS-3.20 |
| HS-76.22 | VS-3.21 |
| HS-76.3 | VS-3.3 |
| HS-76.4 | VS-3.4 |
| HS-76.5 | VS-3.5 |
| HS-76.6 | VS-3.6 |
| HS-76.7 | VS-3.7 |
| HS-76.8 | VS-3.8 |
| HS-76.9 | VS-3.9 |
| HS-77 | VS-4 |
| HS-77.1 | VS-4.1 |
| HS-77.2 | VS-4.2 |
| HS-77.3 | VS-4.3 |
| HS-77.4 | VS-4.4 |
| HS-77.5 | VS-4.5 |
| HS-77.6 | VS-4.6 |
| HS-78 | VS-5 |
| HS-79 | VS-6 |
| HS-144 | VS-28 |
| HS-153 | VS-7 |
| HS-154 | VS-8 |
| HS-154.1 | VS-8.1 |
| HS-154.2 | VS-8.2 |
| HS-155 | VS-29 |
| HS-156 | VS-9 |
| HS-157 | VS-10 |
| HS-158 | VS-11 |
| HS-160 | VS-12 |
| HS-161 | VS-13 |
| HS-162 | VS-14 |
| HS-163 | VS-15 |
| HS-164 | VS-16 |
| HS-165 | VS-17 |
| HS-166 | VS-18 |
| HS-167 | VS-19 |
| HS-168 | VS-20 |
| HS-169 | VS-21 |
| HS-170 | VS-22 |
| HS-171 | VS-23 |
| HS-172 | VS-24 |
| HS-173 | VS-25 |
| HS-174 | VS-26 |
| HS-175 | VS-27 |
