# Interview discussion and hands-on reproduction

This project is assistant-authored, AI-assisted, and synthetic. The portfolio
owner should use the questions below for personal study, clearly disclose
the project's provenance and credit only changes and experiments they
personally perform. No hardware or production experience is established
by downloading or displaying the demo.

## Walkthrough

Start with the observed problem rather than listing frameworks. In the
separate 12 × 1,000 stress fixture the global gate is REVIEW although a
thirty-tick local view blocks. Show the evidence for that local interval,
then demonstrate how a delayed observation is initially pending, later
missing-as-of, and eventually received late. Explain why an absent reading
does not prove permanent loss. End with limitations and the test that
would fail if the implementation were wrong.

## Questions to prepare

1. **Why store observation time separately from receipt time?** The former
   describes the phenomenon's logical time; the latter describes what was
   available to the investigator. A late sample must not change an earlier
   historical report. The 32 replay frames test this directly.
2. **What happens if a batch is repeated or interrupted?** Exact sample-key
   and canonical-body matches are no-op duplicates. A conflicting body
   rejects all effects of its batch, but earlier committed batches remain.
   The durable seed marker records incomplete work, and deterministic replay
   can fill remaining observations.
3. **Why not treat a smaller mean or p95 as model success?** A model may
   regress in an underrepresented class or for a short period; the aggregate
   can dilute those differences. Per-class support and truth mix must be
   inspected. A cohort comparison is not randomized causal evidence.
4. **Why not add the counts across all scan windows?** The 30/60-tick
   intervals overlap, so their samples repeat. The global counts use one
   observation window, while the local counts describe each evaluation.
5. **Why the half-width stride?** An anomaly could be split across two
   non-overlapping windows. A staggered window can contain evidence from
   both sides. A hand-constructed 90-tick test places corrupt predictions
   at ticks 29 and 30; both disjoint adjacent windows review, but [15,45)
   blocks. This illustrates one boundary case, not universal detection.
6. **What does a benchmark establish?** Only local seeded software timings,
   exact stored counts and agreement with the independent transport oracle.
   The peak memory is process-level; inference values are generated and
   must not be presented as measured real-device latency.
7. **Why a local database rather than a distributed queue?** It makes atomic
   batch, deduplication and reopen behavior explainable and testable. A
   real fleet would require durable identity, schema evolution, delivery
   semantics, authentication, clock handling and load validation at its
   actual scale.

## Personal reproduction exercise

Use a separate working copy or branch, not the portfolio's existing team
repositories. Run the full tests first and record the unchanged results.

1. Reproduce the 12 × 1,000 scan and record its aggregate and local gate
   states using the CLI. Explain the 30/60-tick window plan on paper.
2. Add a new, **personally designed** fictional late-delivery pattern to a
   small separate test. Write the expected receipt/status table manually
   before running the code. Include at least 12 labeled cases around the
   lateness boundary. Ensure no absent sample exposes future values.
3. Add a test of your own that deliberately removes the staggered window
   step. Demonstrate that a boundary-spanning regression now escapes the
   scan; restore the step and show the test passes.
4. Run a separate benchmark configuration, record the exact command,
   environment and output, and explain a limitation you observed. Report
   both successes and failures without modifying expected results to fit.

A useful verified portfolio contribution is the test, explanation, fix or
measurement personally performed. A résumé line could say, only after
actual reproduction: “Extended an AI-assisted synthetic telemetry
investigation with 12 independently labeled lateness-boundary cases, and
verified a staggered-window regression against a failing baseline.”
Do not list this as independent hardware or production model work.

### Why can 100% observed accuracy be wrong?

Prediction and truth arrive on different clocks. In the separate study
the candidate has 120 predictions but just 96 visible truth labels at cutoff
63, all from correct outcomes. Ask the engineer to explain why 100% over the
joined subset is not a reliable measurement of all expected predictions.
At cutoff 91 the 24 late labels expose the true generated 80% versus 95%.
Explain how stable keys, two stream tables, one read snapshot, and
worst/best-case correctness bounds prevent the misleading early comparison.
No actual model or device is involved.

Personally reproducible exercise: run `python -m edgefleet.labels` twice
against a fresh local database, first at 63 then 91. Verify 240 prediction
and 240 truth events, no new inserts on replay, 96→120 joined candidate
labels and HOLD→BLOCK. Then construct a different, fictional 20-observation
two-stream test yourself, with two wrong labels delayed, and calculate the
bounds by hand before checking code. Explain why label-only events are
not errors and why the bounds are not confidence intervals. Credit your
own implementation only after demonstrating it.
