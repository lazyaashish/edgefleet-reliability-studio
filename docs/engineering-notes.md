# Engineering design rationale

EdgeFleet Reliability Studio is an assistant-authored simulation of a civilian
environmental sensor fleet. It is not affiliated with or derived from the
code of the organisations referenced below. No real hardware or ML model was
used to produce the sample dataset. The problem is real; the experiment is
deliberately fictional.

## Why this problem

- [WRI India, Air Quality intern, requisition 2026-JR100652](https://wri.wd501.myworkdayjobs.com/en-US/WRI_India/job/Pune-India/Intern---Air-Quality_2026-JR100652):
  the December 2026 role description calls for checking sensor data,
  connectivity, timestamp handling, aggregation, dashboard usability and
  regression tests. This is unusually direct evidence of the problem in
  environmental sensing.
- [Bytebeam, Backend Engineering Intern](https://jobs.bytebeam.io/jobs/backend-engineering-intern):
  describes ingestion services for connected devices. [Infrastructure intern](https://jobs.bytebeam.io/jobs/infrastructure-engineer-intern)
  describes operational metrics and diagnostics. These are skill signals, not
  a claim about current vacancy or applicant suitability.
- [Banyan Intelligence, Applied AI/ML Intern](https://banyanintelligence.com/careers/applied-ai-ml-intern):
  combines evaluation harnesses, monitoring dashboards and backend integration.
- [AWS Well-Architected IoT Lens](https://docs.aws.amazon.com/wellarchitected/latest/iot-lens/prepare.html)
  describes edge performance and connectivity monitoring. [AWS model quality
  monitoring](https://docs.aws.amazon.com/sagemaker/latest/dg/model-monitor-model-quality.html)
  explains why predictions must be checked against ground-truth labels.
  EdgeFleet does not use AWS services.

We considered a standalone AI workflow evaluation gateway and a durable event
replay service. Both are useful, but individual portfolio labs already cover
retrieval evaluation, tool permissions and event delivery. The fleet project
combines reliability, data integrity, applied AI assessment and a usable
investigation workflow. It also provides a distinctive interactive story:
a fleet aggregate hides a failing subgroup or a data-coverage issue; an
engineer finds the cause using event-time and receipt-time evidence.

## Initial analytical contract

The manifest specifies exactly one observation per device per tick, stable
session and model membership. A sample is identified by
(device, session, sequence); receipt times do not replace observation times.
Queries use [start, end) observation-time windows evaluated at a receipt-time
cutoff. Data from later receipts are invisible. A missing observation within
the policy lateness allowance is pending, not lost. Delivered observations
beyond the allowance are counted as delayed. Unknown manifest rows are
excluded and counted; any such row prevents a favourable decision.

Per-version p95 uses nearest rank; accuracy is exact synthetic class match.
Absolute per-class accuracy changes and class support are tracked, and
total variation distance compares the *observed* label distributions.
Cohorts are unpaired, not randomised experiments and not causal inference.
A coverage or comparability gap results in HOLD even when a regression
signal is visible. Sufficient evidence and a threshold violation result in
BLOCK. Otherwise REVIEW invites human inspection; it is not approval to
deploy. These fixed fictional thresholds are demonstration policy, not
universal operational safety requirements.

SQLite preserves the first accepted receipt time and canonical sample body.
An exact repeat changes no rows; changed content under the same key rejects
the whole batch. Concurrent initial ingestion can choose a different first
receipt if callers submit inconsistent receipt order; it is not a global
deduplication or distributed durability guarantee. The experiment identity
is bound to the local database and different manifest/seed configurations
are not silently combined.

The local HTTP service binds to loopback. The published Pages demo is a
static export of the same backend analytics, not an externally reachable
ingestion endpoint. It contains only generated data.

## Receipt-time replay and audit evidence

The investigation API produces the aggregate report and one bounded
per-device observation trace (up to 240 ticks) from the same SQL snapshot.
Every expected observation is represented exactly once. Receipt and sample
fields are null if the historical cutoff precedes receipt; no future
simulator information is shown in a historical frame. The browser checks
the trace window, model, cutoff and reconciliation counts before rendering.
The downloadable evidence includes the exact selected trace and report.

In the delayed-delivery scenario the slider moves through 32 backend-generated
receipt cutoffs (44 through 75). At 44, device sensor-001 has 11 observations
absent beyond the allowance, four still pending, and no receipts. By 55 one
has arrived; at 69 all 15 have arrived late. The status transitions are
intentional: absent beyond an allowance is not a declaration of permanent
loss. The static fixture includes every precomputed view, its per-device
traces, and these frames; the backend supplies the gate. The browser
cross-checks the supplied decision against the reported counts and declared
thresholds before display (using exact cross-products where the contract
provides sufficient figures). A contradictory report is rejected rather
than silently repaired or used as an alternative policy result.
The 100,000-observation scale benchmark shows the importance of time-window
selection: the degraded 35-tick slice blocks, while the whole experiment
dilutes it enough to return review. The multiresolution scan now examines fixed, staggered 30/60-tick slices and
returns BLOCK for the supported local regression without summing overlapping
counts. A hand-constructed fixture proves a failure spanning adjacent
windows can escape their disjoint comparison but be detected by a staggered
window. A fixed scan can still miss other event durations, and is not a
production safety guarantee. See [benchmark methodology
and recorded results](../benchmarks/README.md).
