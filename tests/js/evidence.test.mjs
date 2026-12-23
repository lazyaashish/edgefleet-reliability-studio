import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {checkedTrace,traceRows,evidencePayload} from "../../docs/evidence.mjs";
const demo=JSON.parse(readFileSync(new URL("../../docs/data/fixture.json",import.meta.url),"utf8"));
test("all static traces and replay frames reconcile with fleet reports",()=>{
 let count=0;
 for(const v of demo.views)for(const t of Object.values(v.traces)){assert.equal(checkedTrace(v.report,t),t);count++}
 for(const f of demo.replay_frames){assert.equal(checkedTrace(f.report,f.trace),f.trace);count++}
 assert.equal(count,116);
});
test("backlog scrub changes exact receipt-visible counts and exports trace",()=>{
 const f=demo.replay_frames[0],last=demo.replay_frames.at(-1);
 assert.deepEqual(f.trace.counts,{on_time:0,pending:4,missing:11,delayed:0});
 assert.deepEqual(last.trace.counts,{on_time:0,pending:0,missing:0,delayed:15});
 assert.equal(traceRows(f.trace,"missing").length,11);
 assert.equal(traceRows(f.trace,"pending").length,4);
 assert.equal(traceRows(last.trace,"delayed").length,15);
 assert.equal(traceRows(last.trace,"anomaly").length,15);
 const e=evidencePayload("replay",f.report,f.trace);
 assert.equal(e.trace.entries[0].sample,null);
 assert.equal(e.trace.entries[0].receipt_tick,null);
 assert.equal(e.report.window.as_of,44);
});
test("reject stale frame, future receipt, wrong count, wrong device and contradictory absence",()=>{
 const first=demo.replay_frames[0],last=demo.replay_frames.at(-1);
 assert.throws(()=>checkedTrace(first.report,last.trace));
 const variants=[
  t=>t.entries[0].receipt_tick=55,
  t=>t.entries[0].status="on_time",
  t=>t.counts.missing++,
  t=>t.device="sensor-999",
  t=>{t.entries[0].sample={truth:"normal"};t.entries[0].receipt_tick=55;t.entries[0].status="delayed";},
  t=>t.entries[1].observed_tick=999,
 ];
 for(const mutate of variants){const t=structuredClone(first.trace);mutate(t);assert.throws(()=>checkedTrace(first.report,t));}
});

import {checkedScan,scanRows} from "../../docs/evidence.mjs";
test("multiresolution stress example rejects favorable whole-period summary",()=>{
 const scan=demo.stress_scan.result;
 assert.equal(checkedScan(scan),scan);
 assert.equal(scan.global.decision.state,"review");
 assert.equal(scan.decision.state,"block");
 assert.deepEqual(scan.counts,{block:6,hold:6,review:87});
 assert.equal(scanRows(scan,"block").length,6);
 assert.equal(scanRows(scan,"hold").length,6);
 assert.equal(scanRows(scan,"all").length,99);
 assert.deepEqual(scan.worst_local,{start:105,end_exclusive:135,as_of:1030});
 const mutations=[
  s=>s.counts.block++,
  s=>s.windows[0].window.as_of++,
  s=>s.windows.push(s.windows[0]),
  s=>s.decision.state="review",
  s=>s.worst_local=s.global.window,
  s=>s.blocking_spans[0].end_exclusive++,
 ];
 for(const change of mutations){const modified=structuredClone(scan);change(modified);assert.throws(()=>checkedScan(modified));}
});

import {checkedTransport} from "../../docs/evidence.mjs";
test("transport audit distinguishes acknowledged counts from actual committed rows",()=>{
 const [first,resumed]=[demo.transport.interrupted,demo.transport.resumed];
 assert.equal(checkedTransport(first),first);
 assert.equal(checkedTransport(resumed),resumed);
 assert.equal(first.receiver_committed_rows,296);
 assert.equal(first.acknowledged_inserted,98);
 assert.equal(resumed.receiver_committed_rows,590);
 assert.equal(resumed.acknowledged_inserted,392);
 assert.equal(resumed.receiver_exact,true);
 const variants=[
  a=>a.acknowledged_inserted++,
  a=>a.uncertain_attempts--,
  a=>a.attempts[0].inserted=0,
  a=>a.attempts[1].attempt=3,
  a=>a.attempts[4].state="acknowledged",
  a=>a.receiver_verification.missing_rows++,
  a=>a.receiver_exact=false,
  a=>a.receiver_committed_rows=392,
  a=>a.attempts.push(a.attempts[0])
 ];
 for(const mutate of variants){const a=structuredClone(resumed);mutate(a);assert.throws(()=>checkedTransport(a));}
});

import {checkedOperations} from "../../docs/evidence.mjs";
import {runtimeSnapshot} from "./operations-fixture.mjs";
test("fixed route and latency bucket contract rejects contradictory runtime samples",()=>{
 const valid=runtimeSnapshot();assert.equal(checkedOperations(valid),valid);
 const mutations=[
  d=>d.groups.analysis.active=0,
  d=>d.groups.analysis.peak=3,
  d=>d.routes.scan.busy=-1,
  d=>d.routes.scan.completed++,
  d=>d.routes.scan.duration_buckets.gt_1000_le_5000++,
  d=>d.routes.scan.outcomes["4xx"]=1,
  d=>d.routes["/api/private"]=d.routes.scan,
  d=>d.duration_bucket_labels.reverse(),
  d=>d.local_runtime=false,
 ];
 for(const mutate of mutations){const d=structuredClone(valid);mutate(d);assert.throws(()=>checkedOperations(d));}
});

import {checkedLabelStudy,labelStudyRows} from "../../docs/evidence.mjs";
test("independent delayed-label frames reconcile and censor future truth",()=>{
 const frames=demo.label_study.frames;
 assert.equal(frames.length,5);
 assert.deepEqual(demo.label_study.initial,{prediction_inserted:240,prediction_duplicates:0,label_inserted:240,label_duplicates:0});
 assert.deepEqual(demo.label_study.replay,{prediction_inserted:0,prediction_duplicates:240,label_inserted:0,label_duplicates:240});
 for(const f of frames)assert.equal(checkedLabelStudy(f),f);
 assert.equal(frames[0].cohorts.candidate.observed_accuracy,1);
 assert.equal(frames[0].cohorts.candidate.join_coverage,.8);
 assert.equal(frames[0].decision.state,"hold");
 const waiting=labelStudyRows(frames[0],"candidate","prediction_only");
 assert.equal(waiting.length,24);
 assert.ok(waiting.every(x=>x.truth===null&&x.label_receipt===null));
 assert.equal(frames.at(-1).cohorts.candidate.observed_accuracy,.8);
 assert.equal(frames.at(-1).decision.state,"block");
 assert.equal(labelStudyRows(frames.at(-1),"candidate","prediction_only").length,0);
});
test("reject future receipt, duplicated key, bad accuracy, class and denominator",()=>{
 const early=demo.label_study.frames[0];
 const mutate=(fn)=>{const x=structuredClone(early);fn(x);assert.throws(()=>checkedLabelStudy(x));};
 mutate(x=>{const e=x.entries.find(e=>e.status==="prediction_only");e.truth="normal";});
 mutate(x=>{const e=x.entries.find(e=>e.status==="prediction_only");e.label_receipt=91;e.truth="normal";});
 mutate(x=>{x.entries[0]=structuredClone(x.entries[1]);});
 mutate(x=>{x.cohorts.candidate.observed_accuracy=.95;});
 mutate(x=>{x.cohorts.candidate.expected_correctness_bounds.lower=.99;});
 mutate(x=>{x.cohorts.candidate.class_support.normal++;});
 mutate(x=>{x.cohorts.baseline.expected=119;});
 mutate(x=>{x.devices[0].joined--;});
});

import {checkedReport} from "../../docs/evidence.mjs";
test("report contract rejects contradictory counts, class quality, incident ranges and misleading gates",()=>{
 for(const v of demo.views)assert.equal(checkedReport(v.report),v.report);
 for(const f of demo.replay_frames)assert.equal(checkedReport(f.report),f.report);
 const degraded=demo.views.find(v=>v.id==="degraded");
 const cases=[
  r=>r.devices[0].expected++,
  r=>r.devices[1].device=r.devices[0].device,
  r=>r.devices[0].metrics.correct--,
  r=>r.cohorts.candidate.received--,
  r=>r.cohorts.candidate.metrics.class_counts.normal++,
  r=>r.cohorts.candidate.metrics.mean_confidence=.111,
  r=>r.comparison.p95_ratio=.5,
  r=>r.incidents[0].first_tick=-1,
  r=>r.incidents.pop(),
  r=>{r.decision.state="review";r.decision.regressions=[];r.incidents=r.incidents.filter(x=>x.device!==null)},
  r=>r.decision.advisory_only=false
 ];
 for(const mutate of cases){const r=structuredClone(degraded.report);mutate(r);assert.throws(()=>checkedReport(r));}
 const t=Object.values(degraded.traces)[0];
 for(const mutate of [x=>x.entries[0].sample.confidence=1.1,x=>x.entries[0].sample.inference_ms=10001,x=>x.entries[0].sample.truth="other",x=>x.entries[0].sample.confidence=0]){
  const changed=structuredClone(t);mutate(changed);assert.throws(()=>checkedTrace(degraded.report,changed));
 }
});
test("reconcile scan plan and exact label decision rather than trusting gate strings",()=>{
 for(const mutate of [
  s=>s.method.expected_evaluations++,
  s=>s.windows[0].cohorts.baseline.received--,
  s=>s.windows[0].comparison.accuracy_drop=99,
  s=>s.decision.reasons=[],
  s=>{s.global.decision.state="block";s.global.decision.regressions=["accuracy_drop"]}
 ]){
  const s=structuredClone(demo.stress_scan.result);mutate(s);assert.throws(()=>checkedScan(s));
 }
 for(const mutate of [
  f=>{f.decision.state="review";f.decision.evidence_gaps=[]},
  f=>f.comparison.signal="robust_regression",
  f=>f.decision.evidence_gaps.pop()
 ]){
  const f=structuredClone(demo.label_study.frames[0]);mutate(f);assert.throws(()=>checkedLabelStudy(f));
 }
});
