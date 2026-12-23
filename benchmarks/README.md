# Local synthetic scale experiment

Each command starts a clean temporary SQLite file, generates the designated
fictional data, writes bounded batches, reopens the file and replays the
same delivery sequence. Seed timing includes regenerating the expected fixture from the persisted experiment and verifying it.
The benchmark asserts expected unique and duplicate counts, exact replay effects,
exact fixture-state verification and SQLite's quick check. For each query, an
independent schedule oracle computes **expected, received, pending, missing,
and delayed** counts separately for both cohorts. All such comparisons must
pass; the timed interval includes SQL, JSON decoding and analytics. The
oracle is outside the timed section.

```sh
python -m edgefleet.benchmark --devices 12 --ticks 240 > benchmarks/12x240.json
python -m edgefleet.benchmark --devices 48 --ticks 500 > benchmarks/48x500.json
python -m edgefleet.benchmark --devices 100 --ticks 1000 > benchmarks/100x1000.json
```

Measured once per scale on a Linux x86-64 development environment. Python and
SQLite versions, all measurements, fixture counts, exact decision reasons
and query windows are in the JSON files. Narrow windows use five warm runs;
full-window reports use three. The database is reopened before replay, not
between each query. No network, hardware or real model inference is involved.

| Expected observations | Unique stored | Duplicate delivery | New on replay | Seed + verification | Full report median | Full scan (one run) | Process peak RSS |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 2,880 | 2,870 | 12 | 0 | 435 ms | 67 ms | 135 ms (22 windows) | 18.3 MiB |
| 24,000 | 23,990 | 25 | 0 | 2.86 s | 671 ms | 984 ms (49 windows) | 42.4 MiB |
| 100,000 | 99,990 | 50 | 0 | 11.22 s | 3.42 s | 6.31 s (99 windows) | 119.6 MiB |

The 100,000-observation scenario is the deliberately bounded maximum, not
a system capacity claim. Peak RSS is process-wide (including simulator
generation and report allocation), not an operation-level allocation
profile. Measurements are sensitive to host load.

## Why a global average is dangerous

In all three sizes the [100,135) synthetic candidate-regression interval is
BLOCK. In the largest experiment the whole 1,000-tick summary is REVIEW:
a brief injected effect is diluted by the long experiment. Similarly, the
15-tick backlog is HOLD while observations are missing or pending, then
REVIEW after receipt of all 15 delayed observations. A REVIEW means only
that no configured violation was found in the selected window, not a safe
candidate, a permanent resolution, or permission to roll out. The multiresolution investigation now handles that scope explicitly: at
100,000 expected observations the whole-period gate is REVIEW, while the
99-window scan is BLOCK (6 supported blocks, 6 holds, 87 reviews). The scan
uses the identical policy across fixed, staggered 30/60-tick windows, with a
bounded work budget. All window transport counts were checked against the
independent oracle, without summing overlapping counts. Do not use a
fleet-wide aggregate alone as a release criterion.

No hardware throughput, power, latency or inference accuracy was measured.
