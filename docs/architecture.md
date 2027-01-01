# Architecture and failure model

```mermaid
flowchart LR
    S[Seeded fictional simulator] --> B[Bounded sample batches]
    B --> V[Strict schema + manifest validation]
    V --> T[(SQLite WAL / stable sample keys)]
    T --> Q[Indexed observation + receipt cutoff]
    Q --> A[Window assessment]
    Q --> E[Bounded device trace]
    Q --> W[Fixed multiresolution scan]
    W --> A
    A --> API[Local HTTP API]
    E --> API
    W --> API
    A --> F[Deterministic fixture exporter]
    E --> F
    W --> F
    F --> J[Static synthetic JSON]
    API --> UI[Investigation dashboard]
    J --> UI
```

## Data path

The experiment identity is the tuple of seed, device count, observation ticks
and fault flag. The manifest assigns each device one stable model cohort,
one boot session and one expected observation per logical tick. Ingested
records are parsed into immutable typed values. Explicit experiment binding
is validated and the SQLite write transaction also checks the persisted
manifest, not merely the HTTP parser. The accepted identity is
`(device, session, sequence)`; observation time and receipt time are separate.

An exact repeated body under the same key is counted as a duplicate, even
if delivery time differs. A conflicting body under an existing key aborts
the entire batch. The stored receipt is the first accepted receipt, not
necessarily the chronologically earliest proposed receipt in a concurrent
initial import. There are no updates or deletes through the public API.

Ingestion uses a file-backed SQLite store in WAL mode with an
observation-time index. A read selects its observation range and receipt
cutoff in one statement. Reports and traces derived from one investigation
use the same rows. There is no claim about multi-node consistency.

## Fixture lifecycle

```mermaid
stateDiagram-v2
    [*] --> unseeded
    unseeded --> seeding: begin deterministic import
    seeding --> incomplete: handled failure
    seeding --> verified_exact: all expected bodies/receipts match
    seeding --> verified_with_differences: extra rows or receipt/body mismatch
    incomplete --> seeding: resume by deterministic replay
    verified_exact --> modified: new accepted record
    verified_with_differences --> modified: new accepted record
    modified --> seeding: verify by replay
    verified_exact --> seeding: replay
    verified_with_differences --> seeding: replay
```

A process interruption before verification may leave `seeding`; that is not
a successfully verified fixture. Each batch commits atomically, but the
whole seed is deliberately resumable across batches. Rerunning it replays the
same fictional dataset. After completion, the receiver regenerates the deterministic expected
fixture from its own persisted experiment binding, never from a caller-
supplied partial list. Exact verification checks expected identity and
body, the first stored receipt, missing and extra rows. The
marker and verification result are committed together. New accepted rows
invalidate the previous verification in the same transaction; duplicate
deliveries do not. An externally edited SQLite file is outside the model.

## Client delivery and acknowledgement ambiguity

```mermaid
sequenceDiagram
    participant C as Synthetic client journal
    participant A as Local ASGI ingest
    participant R as Receiver SQLite
    C->>C: Persist attempt 1 as sending
    C->>A: Immutable batch
    A->>R: Atomically validate/commit
    R-->>A: Insert and duplicate counts
    Note over A,C: Simulated reply loss
    C->>C: Mark uncertain or recover sending on restart
    C->>A: Same batch, attempt 2
    A->>R: Exact stable-key replay
    R-->>A: Duplicate count, no new rows
    A-->>C: Validated acknowledgement
    C->>C: Commit acknowledged state
```

The independent client journal persists each attempt before calling the
receiver. It records the immutable plan SHA-256 digest, not a claim about
server-side proof. A retry after a lost response may return only duplicate
counts. Unfinished attempts are reclassified as unknown after restart;
per-batch retry limits are cumulative, not reset by reopening. A separate
local SQLite writer lock ensures only one runner uses a journal at a time.
Responses must have the exact v1 envelope, integer counts and a sum equal
to the batch size. Permanent errors or malformed acknowledgements stop the
workflow, while known retryable response statuses or deliberate transport
loss use the existing bounded attempt budget. An invalid response might
have followed a commit, so it is never counted as proof of no effect.

All acknowledged batches is a client observation; it is not the same as
exact receiver completeness. The controlled run checks receiver state
against the deterministic fixture on completion. Using the same completed
journal against an empty store does not claim receiver success. There is no
real network, time-based backoff, device clock synchronization, external
server identity, multi-node outbox or distributed atomic commit here.
The experiment explicitly models controlled interruption, not a power-loss
crash or guarantees about durable storage on a different machine.

## Time and evidence

The query window is inclusive start and exclusive end in observation ticks.
The receipt cutoff is inclusive, and at least end minus one. The view never
uses a later receipt to fill an earlier observation. Missing means an expected
reading is not visible after the lateness allowance, not necessarily lost
forever. The device trace returns null for missing/pending receipt and payload;
the simulator's future truth is not exposed in a historical report.

Nearest-rank p95, exact label accuracy, class support and truth-mix total
variation are computed from visible observations. An insufficient cohort,
class support gap, low per-device coverage or incompatible observed truth mix
produces HOLD. The device trace is limited to 240 ticks, while a separate
wider report is available without row-level output.

## Why use staggered windows?

The whole-window statistic can dilute a short failure. Fixed 30- and 60-tick
windows start every half-width, with the final window back-aligned to avoid
tiny unsupported edge slices. Duplicate intervals are removed. Each slice
has the identical policy and receipt cutoff; the scan indexes observations
by tick once, then evaluates each bounded subset. Each local report stands
alone. The scan never adds overlapping counts to obtain fleet totals, never
assigns a significance level, and never silently relaxes support requirements.

The union of blocking windows is a region to investigate. It can include
healthy observations and must not be read as a precisely identified failure
onset/end. If all individual windows are REVIEW, the result is still not
permission to deploy. The fixed scales can miss events shorter than their
effective evidence requirements.

## Service admission and operational evidence

```mermaid
flowchart LR
    HTTP[Known local API request] --> A{Admission pool available?}
    A -- No --> B[503 busy / no handler]
    A -- Yes --> P{Unambiguous bounded query?}
    P -- No --> V[422 invalid]
    P -- Yes --> H[Handler / validation / SQLite]
    H --> R[Response or abort]
    B --> M[Fixed-cardinality runtime metrics]
    R --> M
    V --> M
    M --> O[Local runtime dashboard]
```

There are independently bounded analytics (2 slots), ingestion (1 slot)
and status (2 slots) pools. The ASGI gate runs before handler execution
and before body parsing; a busy request receives a 503 without entering
an application queue. Status can be observed while analysis is saturated.
The receiver's existing transactional idempotency remains necessary:
a request admitted before cancellation may have committed. The admission
gate tracks ASGI lifetimes, not a global guarantee about the web server,
threads, upstream socket buffers, outstanding work in other processes,
or external callers. The app is not exposed to a network and has no
authentication/tenant isolation/rate-limit guarantees.

The metrics contain only a fixed set of route identifiers, counters for
admitted/finalized/in-flight requests and status families/aborts, busy
rejects, group limits/active/peak, and bounded noncumulative local runtime
histogram buckets. Counts reconcile in one short lock-held snapshot;
duration measures from admission to completion or abort, not simulated
inference latency. The snapshot endpoint and unknown paths/static assets
are excluded; it is not a complete HTTP access log. Counters restart with
the app process. The static demo never presents these metrics as live data.

## Tradeoffs and production gaps

- Local SQLite is simple, reproducible and permits concrete restart and
  atomicity tests. Production ingestion would require authentication,
  tenant isolation, rate limiting, schema evolution, durability and operational
  backpressure appropriate to the actual workload.
- The seeded ground truth allows exact correctness checks, but actual model
  quality requires trustworthy labels and suitable experimental design.
- The dashboard is static-first: GitHub Pages can run offline from the
  checked-in export, but cannot accept or process data. Local API is opt-in.
- The fictional manifest expects a fixed sample cadence. Real sensors can
  reconnect, change cadence or operate on unsynchronized clocks; these need
  a versioned manifest and clock-quality model, not assumptions.
- The bound on scan evaluation work limits resource use but not all
  transport-level denial-of-service risks. No security audit or real
  hardware/ML calibration is claimed.

## Exact threshold boundaries

The current report displays conventional floating-point ratios. Decisions
use the exact integer correctness/coverage counts and rationalized decimal
policy limits instead of the resulting rounded display values. The p95
nearest-rank index is calculated with integer arithmetic. For example,
0.228 / 0.19 is exactly 1.20 for the decimal-valued readings; a strict
"greater than 1.20" condition must not flag that equality because of binary
floating-point representation. An independently generated test also checks
a 15 percentage-point class mix boundary and a five-point accuracy boundary,
then moves a single observation past each limit to confirm the gate changes.
This fixes a real false alarm at an exact configured boundary; the fictional
policy remains illustrative, not calibrated to a real sensor or model.

## Dashboard boundary: corrupted evidence must not change the active view

The JSON contract is validated before rendering or changing the active
report. The client checks manifest identity and observation counts,
per-device and per-cohort class support and correct counts, quality
comparison arithmetic, intervals, and known reason codes. Exact count
cross-products and decimal arithmetic confirm strict threshold decisions,
including the separate delayed-label bounds. A selected trace is also
checked against the device's actual receipt-visible rows, class support,
accuracy, p95 and confidence. For scan output the complete bounded window
plan and evidence-work count are reconciled. A malformed or contradictory
local API response cannot replace the currently displayed valid result.
No client-side check authenticates a producer or proves the input is real:
this is integrity-by-consistency for a local educational demo, not a
security boundary. Independent seeded Python oracle and actual ASGI outputs
are exercised by the JavaScript checker, not only a prebuilt fixture.

## Independently arriving ground truth

The original v1 observation contains a generated truth label. The independent
label study models a common production evaluation problem without changing
that original contract. It uses two named SQLite tables scoped to a fixed
four-device, sixty-tick synthetic experiment; prediction and label variants
have distinct typed payloads and no cross-stream foreign key requirement.
Receiving a label before a prediction is legitimate. Both streams have
stable device/sequence identity in the fixed study session. Same-body replay
preserves first accepted receipt; conflicting bodies abort the entire mixed
batch, including inserts made earlier in that transaction.

```mermaid
flowchart LR
    P[Prediction event / no truth] --> PDB[(Prediction stream)]
    L[Label event / no prediction] --> LDB[(Truth stream)]
    PDB --> J[One SQLite read snapshot / receipt cutoff]
    LDB --> J
    J --> B[Expected-key join + unknown evidence bounds]
    B --> A[Advisory label study report]
    A --> API[Local label study API]
    A --> UI[Precomputed frame and local view]
```

Each stream is independently censored in SQL. Fixed expected keys are
classified as joined, prediction only, label only, or neither, and only
joined rows contribute to observed accuracy and confusion counts. The full
expected denominator bounds possible correctness without assuming missing
labels are random. Even a robust observed difference is not eligible for a
BLOCK until enough joint evidence exists; an interval crossing the policy
threshold is HOLD. This guards against the selection bias deliberately
created by the fictional late-candidate-error schedule. Confidence is a
synthetic scalar, not a probability calibration claim.

Static replay includes all five frame snapshots, so future frames are in the
downloaded fixture. Only selected-frame entries and exports are as-of views;
this is not an information-security boundary. Local API rows are selected
from an independent persisted study at the requested cutoff.

Design inspiration: [AWS ground truth/prediction association](https://docs.aws.amazon.com/sagemaker/latest/dg/model-monitor-model-quality-merge.html)
and [Google Cloud predictive ML quality guidance](https://docs.cloud.google.com/architecture/guidelines-for-developing-high-quality-ml-solutions).
Both describe comparing prediction and label records; the exact bounds,
schema and fault simulation here are original and local only.


### Local origin boundary

The CLI binds Uvicorn only on numeric loopback and passes its explicit port
to the application. The outer HTTP guard compares the single Host header
against that configured authority; duplicate Host/Origin fields, foreign
Origin, and cross-site or other-port Fetch Metadata are rejected before
admission. No authority is derived from caller-controlled forwarding
headers. Requests without an Origin remain valid for local programmatic
clients, which are trusted by the demo's threat model. This is not a
security sandbox, credential system, protection from malicious local
software, or a production-deployment recommendation. The static Pages
demonstration is unchanged. Verification includes real ASGI and actual
loopback requests with exact expected 403s and no admitted foreign writes.
