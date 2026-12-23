# EdgeFleet local investigation runbook

This runbook is for the simulated indoor environmental sensor fleet. It does
not authorize a deployment or command a sensor. All fixture values, clocks,
model outputs and labels are generated. The service is local-only.

## 1. Establish which data you're actually looking at

- The static presets, replay slider and multiresolution example are
  reproducible exports from the backend. The larger scan and client
  delivery experiment each use separate synthetic scenario sizes.
- In local mode (`?mode=local`), check fixture status before drawing a
  conclusion from a custom report. Record its scenario, expected size,
  observation window, receipt cutoff and verification state.
- A status of `unseeded`, `seeding`, `incomplete` or `modified` does
  not establish completeness. `verified_with_differences` means the
  actual committed identities, bodies or receipts differ from the bound
  deterministic fixture.
- Local runtime metrics concern the running server, not the historical
  receipt cutoff and not synthetic model latency.

Run a clean fixture in a new database:

```sh
python -m edgefleet --db investigation.sqlite seed
python -m edgefleet --db investigation.sqlite status
```

An exact default fixture has 2,870 unique observations with 10 deliberately
missing observations against 2,880 expected. Do not confuse missing expected
source observations with a failed database write. The deterministic receiver
verification knows those ten were intentionally absent from the source.

## 2. Distinguish transport uncertainty from model regression

| What you observe | Investigate | Avoid concluding |
|---|---|---|
| Low as-of coverage, missing and pending observations | Trace expected tick IDs and receipts; inspect the same window at successive cutoffs | All missing rows are permanently lost |
| A backlog arrives late | Compare the same historical window at later cutoffs | Old reports were wrong or the sensor has recovered permanently |
| Poor candidate accuracy or p95 with adequate evidence | Compare candidate and baseline counts, per-class support, observed truth mix and device coverage | An actual ML model or specific hardware is slower |
| Favorable fleet aggregate but local regressions | Run the bounded staggered-window analysis, inspect blocking windows | A high full-period accuracy proves rollout safety |
| Unknown client acknowledgement | Inspect the durable outbox and receiver fixture status separately | The receiver did not commit, or the retry inserted every acknowledged record |

In the default replay, select delayed sensor-001 observations `[30,45)`.
At cutoff 44, 11 are missing and four are pending. At cutoff 69, the 15
observations are visible and delayed. Export both evidence files: each has
its own cutoff and should not include later measurements.

```sh
python -m edgefleet --db investigation.sqlite report --start 30 --end 45 --as-of 44
python -m edgefleet --db investigation.sqlite report --start 30 --end 45 --as-of 69
```

For the model-quality event, use `[100,135)` at cutoff 145. Compare the
supported synthetic candidate and baseline before interpreting BLOCK. The
policy uses fixed thresholds, not significance tests or a real training
dataset. HOLD takes precedence when a single-window evidence gap prevents
a meaningful comparison; regressions are still visible.

## 3. Diagnose a hidden local failure

```sh
python -m edgefleet --db wide.sqlite --devices 12 --ticks 1000 seed
python -m edgefleet --db wide.sqlite --devices 12 --ticks 1000 scan
```

The independent stress example shows a global REVIEW while the staggered
scan is BLOCK. Six of the 99 overlapping windows contain supported
regressions. Select `[105,135)` to inspect an explicit counterexample to
the reassuring average. The union of blocking windows is a region to
investigate, not a precise failure span. Do not sum individual window
sample counts to estimate a unique fleet sample total.

## 4. Recover the synthetic client and verify the receiver

Use the transport command with fresh, dedicated receiver and outbox paths
(see README). The first invocation's exit code 2 means a controlled
post-commit interruption was simulated. Preserve both databases and the
exact same scenario/batch configuration. Run a new process without
`--interrupt`; already acknowledged batches are skipped and unknown
attempt state is retained in the audit.

- An acknowledged-only insert count is not a receiver row count.
- A 409 means an identity conflict; stop and inspect rather than retry
  changed content with the same sample key.
- A malformed success response is terminal and ambiguous.
- A completed client journal with a mismatched receiver must not be treated
  as exact success. Check the receiver verification and restore the
  intended pair of files; do not delete records just to make the count agree.

The controlled run completes with 590 unique receiver observations although
only 392 insertions were acknowledged. A third invocation has no new
attempts. This is not a distributed exactly-once or real network guarantee.

## 5. Local service busy or unavailable

In local mode, the runtime panel shows admitted/in-flight/completed outcomes
and busy rejects by operation, and a histogram of request handling times.
A 503 `local_service_busy` means the app did not admit this request. Wait
briefly and retry a read query, or narrow the window. Never assume that
other 503 responses or interrupted responses imply no database effects:
for a synthetic batch, preserve stable identities and use bounded replay.

Do not treat 422 as a signal to hammer the service. Check the requested
bounds, receipt cutoff, query parameter uniqueness, and scan budget.
Status and ingest have independent admission limits, while analytics has
two slots shared by window, scan and investigate. Metrics exclude busy
rejects from latency, and count only known routes. They reset on app
restart. A stale/unavailable panel explicitly means there is no current
runtime view.

Run `python -m edgefleet.operations_demo` for the reproducible controlled
two-slot saturation check. This exercises ASGI admission, preserves
receiver state and confirms unrelated status and duplicate-ingest requests
can finish. It is not a network load test.

## 6. Prepare evidence for a review

Export the report or trace/scan JSON; for the client failure, export the
audit checkpoint. Include the scenario/receipt cutoff, the policy decision
and its reasons, source vs receiver provenance, and the exact limits of the
experiment. Include measured local software timings only if reproduced
under stated conditions. Never substitute generated labels or latency
values for measured sensor performance, hardware inference or a production
release verdict.

## Incident: accuracy looks too good because labels are late

1. Open the label-arrival study, separate from the original telemetry
   fixture. Select cutoff 63. All 120 candidate predictions arrived, but
   only 96 labels are visible. Compare baseline 95% and candidate 100%
   joined accuracy; don't treat the latter as an improvement.
2. Filter candidate rows to "Awaiting label". There are 24 expected keys
   with prediction but no label/label receipt. The candidate full-expected
   correctness range is 80–100%; the possible baseline-minus-candidate
   drop goes from −5 to +15 percentage points. The gate must HOLD.
3. Select cutoff 85. Half the delayed labels have arrived (108/120
   joined), accuracy is 88.89%, and the lower bound of the drop is exactly
   5 points, not strictly greater; label coverage is still below policy.
4. Select cutoff 91. Filter to joined and inspect the newly available
   incorrect predictions. The exact synthetic cohort accuracies are
   95% vs 80%, and both drop bounds are 15 points; BLOCK. The invented
   high-confidence error count is 24, not an actual model calibration
   measurement.
5. Export the active frame. In local mode, "Query local study" executes
   both independent receipt queries from one SQLite read transaction.
   Its frame agrees with the static export when the deterministic fixture
   was seeded. If a local request fails, the UI explicitly marks the
   displayed view as previous evidence. The report contains only the
   selected frame's visible values; the static browser fixture downloads
   all five frames for educational playback.

Do not invent truth labels for unmatched predictions, use early accuracy
as release approval, or treat uncertain bounds as statistical confidence
intervals. The policy is illustrative and the experiment is not connected
to a model, sensor, or production service.
