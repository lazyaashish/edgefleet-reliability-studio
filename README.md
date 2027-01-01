# EdgeFleet Reliability Studio

**Fleet telemetry debugging and model-quality investigation, using a fully
synthetic environmental sensor experiment.**

A fleet summary may look healthy while a short model regression or delayed
device stream is hiding in the average. EdgeFleet makes that failure visible:
it reconstructs historical views by receipt cutoff, reconciles expected
observations against delivered data and compares synthetic model cohorts
across fixed, overlapping time windows.

This is an **assistant-authored, AI-assisted engineering portfolio demo**.
All sensors, values, model versions, labels, receipt clocks and failure
conditions are fictional. There is no real hardware connection, model
execution or deployment action. The measured runtimes are local software
benchmarks only. Independent work by the portfolio owner should be credited
only where personally reproduced or contributed.

## Two-minute investigation

1. Open the dashboard and choose **Candidate regression**. The candidate
   cohort is blocked by the simulated quality policy.
2. Choose **Delayed delivery: as it happens** and inspect sensor-001.
   At receipt cutoff 44, 11 expected readings are absent beyond the allowed
   lateness and four are still pending. The trace shows no future receipt or
   label data.
3. Scrub the receipt-time slider to 69. All 15 observations have now arrived
   late; the evidence gap clears. This is not proof of permanent recovery
   or an instruction to roll a model out.
4. Open **What the average missed**. A separate 12-device × 1,000-tick
   synthetic experiment returns REVIEW over the whole range. The finer
   investigation returns BLOCK: six overlapping windows have supported
   regression, six have evidence gaps and 87 meet review criteria.
5. Inspect a blocking window and export the exact synthetic report/trace or
   scan evidence as JSON.
6. Open **When 100% accuracy is misleading**. At cutoff 63 the candidate
   appears to be perfect, but only 96 of 120 labels have arrived. At cutoff
   91 the missing 24 labels are present and the true synthetic cohort result
   is 80%, compared with 95% baseline: HOLD becomes BLOCK.
7. In **When a response disappears**, compare the interrupted and recovered
   client outbox audits. 296 receiver rows exist at interruption although
   only 98 inserts were acknowledged. After restart, all 590 expected
   unique rows are verified; only 392 row inserts were ever acknowledged.

The long-window candidate accuracy in this stress example is 95.88%
(baseline 97.41%, 1.53 percentage-point drop). In the selected [105,135)
window, simulated candidate accuracy is 66.67% versus 93.33%, and p95
latency is 65.51 ms versus 26.77 ms. These are generated model outputs, not
hardware or AI performance measurements.

## Run locally

Requires Python 3.12 and Node.js for the frontend contract tests (tested
with Node 24). The service is intentionally bound to loopback, not a
public or production API.

```sh
python -m venv .venv
# Activate the environment for your operating system.
python -m pip install -r requirements.txt
# On Linux/Python 3.12, the reference CI uses the full tested version snapshot:
# python -m pip install -r requirements-linux-py312.txt
python -m edgefleet --db fleet.sqlite seed
python -m edgefleet --db fleet.sqlite status
python -m edgefleet --db fleet.sqlite serve
```

Open `http://127.0.0.1:8765/?mode=local` in your local browser. Static
presets are precomputed synthetic data; local forms use the local service.
The separate, larger stress example is labeled as a different fixture.

The reproducible static dashboard can also be served without FastAPI:

```sh
python -m edgefleet.demo
python -m http.server 8765 --bind 127.0.0.1 --directory docs
```

Open the local URL without `?mode=local` for the static version. It uses no
external service and does not send telemetry.

### CLI and API

```sh
python -m edgefleet --db fleet.sqlite report --start 100 --end 135 --as-of 145
python -m edgefleet --db fleet.sqlite scan --start 0 --end 240 --as-of 270
# Separate 1,000-tick stress experiment; use a different database.
python -m edgefleet --db stress.sqlite --devices 12 --ticks 1000 seed
python -m edgefleet --db stress.sqlite --devices 12 --ticks 1000 scan
```

| Endpoint | Purpose |
|---|---|
| `GET /api/scenario` | Fixed seed and expected observation manifest |
| `GET /api/fixture-status` | Committed rows and last deterministic fixture verification |
| `GET /api/operations` | Aggregate live local request counters, duration buckets and admission state |
| `GET /api/window?start=100&end=135&as_of=145` | Selected historical report |
| `GET /api/investigate?device=sensor-001&start=30&end=45&as_of=44` | One report and bounded device trace from the same read snapshot |
| `GET /api/scan?start=0&end=240&as_of=270` | Global and staggered 30/60-tick comparison from one snapshot |
| `GET /api/label-study?as_of=63` | Separate fixed delayed-label experiment and receipt-visible join |
| `POST /api/ingest` | Strict fictional sample envelope; atomic batch, stable identity, replay-safe |

`GET /api/investigate` allows at most 240 observation ticks. A scan is
bounded to 128 unique windows, 100,000 snapshot rows, and 600,000 expected
observation-evaluations; a larger request is rejected rather than sampling
silently. The manifest is immutable per database; use another database file
for a different seed, size or fault setting.

### Durable client delivery experiment

Use fresh receiver and journal paths; these are separate SQLite databases.
The following runs the real local ASGI request parser and SQLite ingest
transaction in-process, not a network simulator or actual device client.

```sh
# Controlled interruption exits with code 2; it is intentional.
python -m edgefleet --db delivery.sqlite --devices 4 --ticks 150 transport --journal outbox.sqlite --batch-size 100 --interrupt
# Reopen both databases using a new process and resume the same plan.
python -m edgefleet --db delivery.sqlite --devices 4 --ticks 150 transport --journal outbox.sqlite --batch-size 100
```

The first call simulates a drop before transmission, a lost response after
commit, and interruption after a later commit but before acknowledgement.
The second call uses a new client and receiver process context; it does not
resend already acknowledged batches. The same plan digest and cumulative
attempt budget (four attempts per batch, max 1,024 batches) survive restart.
Observed result from fresh files:

| Check | Interrupted | Resumed |
|---|---:|---:|
| Acknowledged batches | 2/6 | 6/6 |
| Total attempt records | 5 | 9 |
| Ambiguous attempt history | 3 | 3 |
| Acknowledged inserts | 98 | 392 |
| Acknowledged duplicate deliveries | 102 | 206 |
| Actual committed unique observations | 296 | 590 |
| Full fixture verification | Not performed | 590/590 exact |

The final 598 acknowledged deliveries include duplicates from retries.
The receiver regenerates the expected fixture from the persisted scenario
and checks identities, bodies, indexed observation ticks and first accepted
receipts, plus missing and extra records. A row with a matching JSON body but
a different stored observation tick counts as a payload mismatch: the tick
is used to select time windows. Verification records differences without
repairing the data; the marker describes the last explicit check, not ongoing
monitoring of outside database changes. A caller cannot certify an incomplete store by passing its
partial records as the expected fixture. A third invocation returns the same
audit and commits no extra effects. A permanent 409 or malformed success
response stops rather than retrying; a retryable error never proves that no
commit occurred. An acknowledged journal reused against an empty receiver
fails exact verification. Keep the original files together; do not silently
switch receiver databases or change the plan. The run lock prevents two
client runners from reclassifying an active attempt. This is a local
controlled failure exercise, not a distributed exactly-once guarantee.

### Label arrival and misleading early accuracy

The original synthetic telemetry sample includes fictional truth. A **separate**
4-device × 60-tick study instead persists 240 prediction events and 240 truth
label events in different SQLite tables. A prediction body contains no truth;
a label can arrive before or after a prediction. The tables share a fixed
study session and expected device/sequence keys, without changing the original
v1 sample schema. Stable per-stream identities preserve first accepted receipts,
and any conflicting identity aborts a mixed-stream batch.

```sh
python -m edgefleet.labels --db label-study.sqlite --as-of 63
python -m edgefleet.labels --db label-study.sqlite --as-of 91
```

Replaying the deterministic event plan into the same file adds no records.
The normal local service seeds this separate study at startup, and
`GET /api/label-study?as_of=63` uses one SQLite read transaction and a shared
receipt cutoff. The dashboard has five reproducible cutoff views, a
local-query option, explicit join statuses and an evidence export. Static
Pages contains precomputed frames for all cutoffs: it is an educational
replay, not a secrecy or access-control boundary.

| Receipt cutoff | Baseline joined / accuracy | Candidate joined / accuracy | Candidate expected correctness bound | Gate |
|---|---:|---:|---:|---|
| 63 | 120/120 · 95% | 96/120 · 100% | 80–100% | HOLD |
| 85 | 120/120 · 95% | 108/120 · 88.89% | 80–90% | HOLD |
| 91 | 120/120 · 95% | 120/120 · 80% | 80–80% | BLOCK |

In this deliberately biased synthetic example, candidate-label delivery
is delayed precisely for incorrect predictions. At the early cutoff, **all
120 predictions** are visible, but the 24 wrong outcomes have no labels.
For each cohort, joined correctness / expected is the lower bound;
(joined correctness + all unmatched keys) / expected is the upper bound.
These are deterministic worst/best-case bounds, not statistical confidence
intervals. Difference bounds use baseline-low minus candidate-high and
baseline-high minus candidate-low. At cutoff 63 the drop could range from
−5 to +15 percentage points, so the gate holds. At cutoff 91 both bounds
are +15 points, exceeding the strict 5-point threshold with enough joined
evidence. The gate also requires prediction/label and per-device join
coverage, class support and comparable joined truth distributions. It never
authorizes a real deployment. The eventual synthetic error pattern and
confidence scores are invented; the system is not an actual calibration
or fairness evaluation.

### Service overload and runtime observability

The local application admits at most two concurrent analytics operations
(window, investigation, scan and label study combined), one ingestion request, and two
scenario/status requests. These small independent pools protect basic
diagnostics from a saturated analysis pool. It does not queue rejected
requests, and returns HTTP 503 with `Retry-After: 1` when a pool is full.
The request body is not read by the application and expensive database work
is not started for an admission rejection. Exact known query fields,
non-duplicated keys and a 1,024-byte query budget prevent ambiguous windows
from silently resolving to whichever parameter appeared last.

On the local dashboard, **Is the service keeping up?** shows current
process-level admission, route-level outcomes and bounded noncumulative
duration buckets. In-flight and peak counts are collected under one mutex.
Only fixed API route names are recorded; there is no raw payload, URL,
identifier, headers or user data retained by the instrumentation. Busy
responses are counted separately from admitted outcomes. Aborted requests
may have had effects, so a failed or cancelled response is not treated as
proof of zero commits. The observability endpoint itself is not counted.

Run a controlled contention exercise on a separate temporary synthetic
receiver:

```sh
python -m edgefleet.operations_demo
```

Two analysis requests pause at the storage boundary to create reproducible
contention. Ten further analysis requests receive 503, while fixture-status
and one duplicate ingest succeed (200, zero inserts). Both admitted queries
complete once released; a subsequent query succeeds, and a repeated query
parameter is rejected (422). All 590 unique observations remain. The
duration buckets vary by machine; the outcome counts and state invariants
are the acceptance criteria, not a throughput or performance claim. This
is a local ASGI experiment; no actual networking or hardware. The live
runtime dashboard is available only in local mode, not GitHub Pages.

## Verification and benchmark

```sh
python scripts/check.py
# Optional: exercise the actual CLI server over loopback, then restart it.
python scripts/loopback_smoke.py
python -m edgefleet.benchmark --devices 100 --ticks 1000
```

The test suite checks atomic conflict rejection, malformed inputs, duplicate
replay, restart, concurrent access, fixture-state reconciliation, independent
transport counts, as-of trace censorship, class-level regressions, scan
budget, a regression split across window boundaries, API/static equivalence,
and JavaScript contract and handler logic. Twelve seeded, independently
constructed scenarios exercise reordered delivery, exact first receipt, 84
arbitrary windows and traces, and multiresolution decisions. Both the 84
custom-policy results and 84 real ASGI API responses, plus 12 scan results,
are serialized into the actual frontend contract checker. Twenty invalid
trailing wire-field mutations verify that a valid prefix cannot commit.
Strict decision thresholds compare count ratios and decimal-valued policy
limits exactly: a simulated p95 of 0.228 against 0.19 (exactly 1.20×) is not
a regression above 1.20. Before rendering, the frontend validates observed
counts, class metrics, trace values, scan plans, and advisory decision/reason
consistency with exact cross-products; it never invents a new decision when
a supplied report fails validation. The four evidence downloads are checked
using their actual JSON blob payloads. A separate actual CLI loopback smoke
verifies five static assets byte-for-byte, two receipt cuts, five label
cuts, a scan, duplicate ingestion, bad-query rejection and exact receiver
state after closing and reopening the server process. It uses no external
network. The DOM adapter and CLI smoke are not a real browser rendering
or accessibility audit. The separate native Chromium suite checks the four
investigation stories, keyboard navigation, 320–1280 CSS-pixel layout,
actual JSON downloads and delayed or failed local requests. Editable local
query parameters are distinct from the displayed snapshot: editing them
invalidates any in-flight response, and the old evidence is explicitly marked.
Exports pause while a request is pending; on failure, the previous result
and its actual provenance remain intact. A native Chromium run must complete
before claiming its results; see the [release guide](docs/release.md).

The [reference version snapshot](requirements-linux-py312.txt) pins 16 direct
and transitive packages on Linux/Python 3.12. It is not a hash-verified
wheel lock. Run `python scripts/check.py` after installing it; the checker
verifies all versions, Python 3.12, Node 24, tests and static fixture bytes.
A GitHub Actions workflow runs the same checks with a read-only repository
token and pinned action commits; see [release workflow](docs/release.md).
No CI run is claimed until one has actually completed on GitHub.

Read [measured benchmark methodology and results](benchmarks/README.md),
[architecture and failure model](docs/architecture.md),
[local investigation runbook](docs/runbook.md),
[project selection and employer evidence](docs/engineering-notes.md), and
[interview discussion and personal reproduction exercise](docs/interview-guide.md).

## What the gate means

- **BLOCK:** supported configured regression in the selected scope.
- **HOLD:** evidence gaps prevent the selected comparison; visible regression
  warnings are still useful.
- **REVIEW:** no configured violation in the evaluated scope. Never use it as
  proof of model safety, causal superiority, or a deployment authorization.

The multiresolution investigation is BLOCK if any adequately supported local
comparison blocks or the aggregate blocks. It is HOLD if no supported block
exists but any evaluated scope lacks evidence. Overlapping windows are not
independent experiments; the union of blocking windows is an investigation
region, not proof of a failure at every tick. Fixed thresholds are illustrative
and not calibrated to a real population.

The local API checks the exact configured numeric loopback Host and, when
present, the matching HTTP Origin and browser Fetch Metadata. Open the
printed `http://127.0.0.1:<port>` URL, not another hostname or a reverse proxy.
Foreign/ambiguous request headers receive HTTP 403 before API admission;
same-origin browser requests and ordinary local programmatic clients remain
supported. This is defensive browser-request hardening, not authentication
or a general security boundary: another locally running process can still
call the service. Do not put real data in this demo or expose it publicly.

SQLite is local and file-backed. A successful replay does not establish
distributed exactly-once delivery, power-loss durability or authentication
security. No physical sensor, ML model, device actuator or cloud service
is part of this demo.
