// Contract helpers used by the dashboard and exercised directly with Node.
export const STATES=["on_time","delayed","missing","pending"];
export const statusLabel={on_time:"On time",delayed:"Delayed",missing:"Missing",pending:"Pending"};
export function matchingWindow(a,b){
 return ["start","end_exclusive","as_of"].every(k=>Number.isSafeInteger(a?.[k])&&a[k]===b?.[k]);
}
// Validate the displayed contract before changing any active view. This is
// consistency checking, not authentication or a second rollout policy engine.
const CLASSES=["normal","warm","humid"],MODELS=["baseline","candidate"];
const count=x=>Number.isSafeInteger(x)&&x>=0;
const number=(x,min,max)=>typeof x==="number"&&Number.isFinite(x)&&x>=min&&x<=max;
const near=(a,b)=>b===null?a===null:typeof a==="number"&&Number.isFinite(a)&&Math.abs(a-b)<=1e-10*Math.max(1,Math.abs(b));
const tally=(xs,fn)=>xs.reduce((sum,x)=>sum+fn(x),0);
const exactKeys=(o,keys)=>o&&typeof o==="object"&&!Array.isArray(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));
const validWindow=w=>exactKeys(w,["start","end_exclusive","as_of"])&&Object.values(w).every(count)&&w.start<w.end_exclusive&&w.end_exclusive<=20000&&w.as_of>=w.end_exclusive-1;
const validPolicy=p=>p&&["late_after","min_samples","min_per_class"].every(k=>count(p[k]))&&p.late_after<=20000&&p.min_samples>=1&&p.min_samples<=1000000&&p.min_per_class>=1&&p.min_per_class<=1000000&&
 ["min_coverage","max_class_shift","max_accuracy_drop","max_class_accuracy_drop"].every(k=>number(p[k],0,1))&&number(p.max_p95_ratio,1,100);
const stringList=a=>Array.isArray(a)&&a.length<=32&&a.every(s=>typeof s==="string"&&s.length>0&&s.length<=100)&&new Set(a).size===a.length;
function checkDecision(d){
 if(!d||d.advisory_only!==true||!stringList(d.evidence_gaps)||!stringList(d.regressions)||
    d.state!==(d.evidence_gaps.length?"hold":d.regressions.length?"block":"review"))throw Error("Contradictory decision reasons");
}
function checkTotals(c){
 if(!c||!["expected","received","missing","pending","delayed"].every(k=>count(c[k]))||c.expected<1||c.expected>100000||
    c.received+c.missing+c.pending!==c.expected||c.delayed>c.received)throw Error("Contradictory observation totals");
}
function checkQuality(m,n){
 if(!m||!exactKeys(m.class_counts,CLASSES)||!exactKeys(m.class_accuracy,CLASSES)||
    !Object.values(m.class_counts).every(count)||tally(CLASSES,k=>m.class_counts[k])!==n||
    (n?(!number(m.accuracy,0,1)||!number(m.p95_ms,0,10000)):m.accuracy!==null||m.p95_ms!==null))throw Error("Invalid quality metrics");
 const hits=tally(CLASSES,k=>{
  const s=m.class_counts[k],a=m.class_accuracy[k];
  if(s?(!number(a,0,1)||!near(a*s,Math.round(a*s))):a!==null)throw Error("Invalid class accuracy");
  return s?Math.round(a*s):0;
 });
 if(!near(m.accuracy,n?hits/n:null))throw Error("Accuracy and class metrics disagree");
 return hits;
}
function checkFullMetrics(m,n){
 const hits=checkQuality(m,n);
 if(m.count!==n||m.correct!==hits||(n?!number(m.mean_confidence,0,1):m.mean_confidence!==null))throw Error("Invalid full metrics");
}
function checkComparison(c,a,b,an,bn){
 if(c?.method!=="unpaired synthetic cohorts"||!exactKeys(c.class_accuracy_drops,CLASSES))throw Error("Invalid comparison");
 const diff=(x,y)=>x===null||y===null?null:x-y;
 const mix=an&&bn?tally(CLASSES,k=>Math.abs(a.class_counts[k]/an-b.class_counts[k]/bn))/2:null;
 if(!near(c.accuracy_drop,diff(a.accuracy,b.accuracy))||!near(c.p95_ratio,a.p95_ms&&b.p95_ms!==null?b.p95_ms/a.p95_ms:null)||
    !near(c.truth_mix_total_variation,mix)||CLASSES.some(k=>!near(c.class_accuracy_drops[k],diff(a.class_accuracy[k],b.class_accuracy[k]))))throw Error("Comparison metrics disagree");
}
// Validate strict backend policy boundaries using integer cross products and
// decimal ratios (the backend uses Fraction(str(value))), not display floats.
function decimal(x){
 const [mantissa,exponent="0"]=String(x).split("e"),[whole,frac=""]=mantissa.split(".");
 const power=Number(exponent)-frac.length;
 const n=BigInt(whole+frac);return power>=0?[n*10n**BigInt(power),1n]:[n,10n**BigInt(-power)];
}
const fraction=(n,d)=>[BigInt(n),BigInt(d)];
const minus=([a,b],[c,d])=>[a*d-c*b,b*d];
const greater=([a,b],[c,d])=>a*d>c*b;
const times=([a,b],[c,d])=>[a*c,b*d];
function checkPolicyDecision(d,p,a,b,w,unexpected){
 const gaps=[],regressions=[];
 if(unexpected)gaps.push("unexpected_manifest_rows");
 for(const [model,c] of [["baseline",a],["candidate",b]]){
  if(c.received<p.min_samples)gaps.push(model+"_sample_count");
  if(CLASSES.some(k=>c.class_counts[k]<p.min_per_class))gaps.push(model+"_class_support");
  const width=w.end_exclusive-w.start,lowest=Math.round(c.minimum_device_coverage*width);
  if(!near(c.minimum_device_coverage,lowest/width))throw Error("Invalid minimum-device fraction");
  if(greater(decimal(p.min_coverage),fraction(lowest,width)))gaps.push(model+"_device_coverage");
  if(c.pending)gaps.push(model+"_pending");
 }
 const an=a.received,bn=b.received;
 if(!an||!bn||greater(fraction(tally(CLASSES,k=>Math.abs(a.class_counts[k]*bn-b.class_counts[k]*an)),2*an*bn),decimal(p.max_class_shift)))gaps.push("class_mix_incomparable");
 if(an&&bn&&greater(minus(fraction(Math.round(a.accuracy*an),an),fraction(Math.round(b.accuracy*bn),bn)),decimal(p.max_accuracy_drop)))regressions.push("accuracy_drop");
 if(a.p95_ms!==null&&b.p95_ms!==null&&greater(decimal(b.p95_ms),times(decimal(a.p95_ms),decimal(p.max_p95_ratio))))regressions.push("latency_regression");
 for(const k of CLASSES){
  const x=a.class_counts[k],y=b.class_counts[k];
  if(Math.min(x,y)>=p.min_per_class&&greater(minus(fraction(Math.round(a.class_accuracy[k]*x),x),fraction(Math.round(b.class_accuracy[k]*y),y)),decimal(p.max_class_accuracy_drop)))regressions.push("class_accuracy_drop_"+k);
 }
 if(gaps.length!==d.evidence_gaps.length||gaps.some(k=>!d.evidence_gaps.includes(k))||
    regressions.length!==d.regressions.length||regressions.some(k=>!d.regressions.includes(k)))throw Error("Decision disagrees with evidence and policy");
}
export function checkedReport(r){
 if(r?.schema!=="edgefleet-window-v1"||r.synthetic!==true||!validWindow(r.window)||!validPolicy(r.policy)||!count(r.unexpected)||
    !Array.isArray(r.devices)||r.devices.length<2||r.devices.length>128||!exactKeys(r.cohorts,MODELS)||
    !Array.isArray(r.incidents)||r.incidents.length>2*100000+5)throw Error("Unsupported report");
 const w=r.window,width=w.end_exclusive-w.start,seen=new Set(),groups={baseline:[],candidate:[]};
 if(width*r.devices.length>100000)throw Error("Report exceeds work budget");
 checkDecision(r.decision);
 for(const d of r.devices){
  if(typeof d.device!=="string"||!/^sensor-\d{3}$/.test(d.device)||seen.has(d.device)||
     !MODELS.includes(d.model)||d.model!==MODELS[Number(d.device.slice(-3))%2]||Number(d.device.slice(-3))>=r.devices.length||d.expected!==width)throw Error("Invalid device identity");
  seen.add(d.device);groups[d.model].push(d);
  checkTotals(d);checkFullMetrics(d.metrics,d.received);
  if(!near(d.coverage,d.received/width)||(d.received?( !count(d.observed_through)||d.observed_through<w.start||d.observed_through>=w.end_exclusive):d.observed_through!==null))
   throw Error("Invalid device coverage");
 }
 for(const model of MODELS){
  const ds=groups[model],c=r.cohorts[model];
  checkTotals(c);checkFullMetrics(c.metrics,c.received);
  if(!ds.length||c.device_count!==ds.length||!near(c.coverage,c.received/c.expected)||
     !near(c.minimum_device_coverage,Math.min(...ds.map(d=>d.coverage)))||
     ["expected","received","missing","pending","delayed"].some(k=>c[k]!==tally(ds,d=>d[k]))||
     c.metrics.correct!==tally(ds,d=>d.metrics.correct)||
     CLASSES.some(k=>c.metrics.class_counts[k]!==tally(ds,d=>d.metrics.class_counts[k])||
       !near(c.metrics.class_accuracy[k],c.metrics.class_counts[k]?tally(ds,d=>d.metrics.class_counts[k]?(d.metrics.class_accuracy[k]*d.metrics.class_counts[k]):0)/c.metrics.class_counts[k]:null))||
     !near(c.metrics.mean_confidence,c.received?tally(ds,d=>d.received*d.metrics.mean_confidence)/c.received:null))throw Error("Cohort totals disagree with device evidence");
 }
 const a=r.cohorts.baseline,b=r.cohorts.candidate;
 checkComparison(r.comparison,a.metrics,b.metrics,a.received,b.received);
 checkPolicyDecision(r.decision,r.policy,{...a.metrics,...a},{...b.metrics,...b},r.window,r.unexpected);
 const incidentCounts=new Map(),lastTicks=new Map(),signals=new Set();
 for(const e of r.incidents){
  if(typeof e.detail!=="string"||e.detail.length>200||!count(e.first_tick)||!count(e.last_tick)||e.first_tick<w.start||e.last_tick>=w.end_exclusive||e.first_tick>e.last_tick)throw Error("Invalid incident range");
  if(e.device===null){
   if(e.model!=="candidate"||!r.decision.regressions.includes(e.kind)||signals.has(e.kind)||e.first_tick!==w.start||e.last_tick!==w.end_exclusive-1||e.count!==null)throw Error("Invalid regression incident");
   signals.add(e.kind);
  }else{
   const d=r.devices.find(d=>d.device===e.device),key=e.device+":"+e.kind;
   if(!d||d.model!==e.model||!["missing","delayed"].includes(e.kind)||e.count!==e.last_tick-e.first_tick+1||e.first_tick<=(lastTicks.get(key)??-2)+1)throw Error("Invalid anomaly incident");
   lastTicks.set(key,e.last_tick);incidentCounts.set(key,(incidentCounts.get(key)??0)+e.count);
  }
 }
 if(signals.size!==r.decision.regressions.length||r.devices.some(d=>["missing","delayed"].some(k=>(incidentCounts.get(d.device+":"+k)??0)!==d[k])))throw Error("Incident totals disagree");
 return r;
}
function checkedScanSummary(s,policy){
 if(!validWindow(s?.window)||!count(s.unexpected)||!exactKeys(s.cohorts,MODELS))throw Error("Invalid scan summary");
 checkDecision(s.decision);
 for(const model of MODELS){
  const c=s.cohorts[model];checkTotals(c);checkQuality(c,c.received);
  if(!number(c.minimum_device_coverage,0,1)||c.minimum_device_coverage>c.received/c.expected+1e-10)throw Error("Invalid scan coverage");
 }
 const a=s.cohorts.baseline,b=s.cohorts.candidate;
 checkComparison(s.comparison,a,b,a.received,b.received);
 checkPolicyDecision(s.decision,policy,a,b,s.window,s.unexpected);
 return s;
}
export function checkedTrace(report,t){
 if(t?.schema!=="edgefleet-device-trace-v1"||t.synthetic!==true||t.session!=="boot-a"||!matchingWindow(report.window,t.window)||!Array.isArray(t.entries)||t.entries.length>240)throw Error("Trace does not match report");
 const d=report.devices.find(x=>x.device===t.device);
 if(!d||d.model!==t.model||t.entries.length!==d.expected||t.late_after!==report.policy.late_after)throw Error("Trace device mismatch");
 const counts=Object.fromEntries(STATES.map(k=>[k,0])),samples=[];
 const w=t.window;
 for(const [i,e] of t.entries.entries()){
  if(e.observed_tick!==w.start+i||!STATES.includes(e.status))throw Error("Invalid observation");
  counts[e.status]++;
  if(e.sample===null){
   if(e.receipt_tick!==null||e.status!==(w.as_of-e.observed_tick>t.late_after?"missing":"pending"))throw Error("Invalid absent observation");
  }else{
   if(!e.sample||!Number.isSafeInteger(e.receipt_tick)||e.receipt_tick<e.observed_tick||e.receipt_tick>w.as_of||
      e.status!==(e.receipt_tick-e.observed_tick>t.late_after?"delayed":"on_time"))throw Error("Receipt outside evidence cutoff");
   const a=e.sample;if(!exactKeys(a,["temperature_c","humidity_pct","inference_ms","confidence","prediction","truth"])||
    !number(a.temperature_c,-40,85)||!number(a.humidity_pct,0,100)||!number(a.inference_ms,0,10000)||!number(a.confidence,0,1)||
    !CLASSES.includes(a.prediction)||!CLASSES.includes(a.truth))throw Error("Invalid trace sample");
   samples.push(a);
  }
 }
 if(STATES.some(k=>counts[k]!==t.counts?.[k])||counts.missing!==d.missing||counts.pending!==d.pending||counts.delayed!==d.delayed||counts.on_time+counts.delayed!==d.received)throw Error("Trace count mismatch");
 const sorted=samples.map(a=>a.inference_ms).sort((a,b)=>a-b),m=d.metrics,n=samples.length;
 if(m.correct!==samples.filter(a=>a.prediction===a.truth).length||
    !near(m.p95_ms,n?sorted[Math.ceil(n*.95)-1]:null)||
    !near(m.mean_confidence,n?tally(samples,a=>a.confidence)/n:null)||
    d.observed_through!==(n?t.entries.filter(e=>e.sample!==null).at(-1).observed_tick:null)||
    CLASSES.some(k=>{const rows=samples.filter(a=>a.truth===k);return m.class_counts[k]!==rows.length||
      !near(m.class_accuracy[k],rows.length?rows.filter(a=>a.prediction===k).length/rows.length:null)}))throw Error("Trace quality disagrees with device report");
 return t;
}
export function traceRows(trace,filter){
 return trace.entries.filter(e=>filter==="all"||(filter==="anomaly"?e.status!=="on_time":e.status===filter));
}
export function evidencePayload(title,report,trace){
 return {schema:"edgefleet-evidence-v1",synthetic:true,title,report,trace:trace?checkedTrace(report,trace):null};
}

export function checkedScan(scan){
 const states=["block","hold","review"];
 const bounds=scan?.window;
 if(!validWindow(bounds)||!validPolicy(scan?.policy)||scan?.schema!=="edgefleet-scan-v1"||scan.synthetic!==true||!matchingWindow(bounds,scan.global?.window)
    ||!Array.isArray(scan.windows)||!scan.windows.length||scan.windows.length>128||
    !states.includes(scan.global?.decision?.state)||!states.includes(scan.decision?.state)||
    scan.decision.advisory_only!==true)throw Error("Unsupported scan");
 checkedScanSummary(scan.global,scan.policy);
 const width=bounds.end_exclusive-bounds.start;
 const members=MODELS.map(v=>scan.global.cohorts[v].expected/width);
 if(!members.every(n=>count(n)&&n>0)||members[0]+members[1]>128||members[0]+members[1]<2||Math.abs(members[0]-members[1])>1||
    scan.global.cohorts.baseline.expected+scan.global.cohorts.candidate.expected>100000)throw Error("Scan manifest mismatch");
 const planned=new Set();
 for(const size of [30,60]){
  if(width<=size)planned.add(bounds.start+":"+bounds.end_exclusive);
  else{
   for(let left=bounds.start;left+size<=bounds.end_exclusive;left+=size/2){
    planned.add(left+":"+(left+size));if(planned.size>128)throw Error("Scan exceeds window budget");
   }
   planned.add((bounds.end_exclusive-size)+":"+bounds.end_exclusive);
  }
 }
 const work=(members[0]+members[1])*(width+tally([...planned],key=>{const [l,r]=key.split(":").map(Number);return r-l;}));
 if(planned.size!==scan.windows.length||work>600000||scan.method?.expected_evaluations!==work||
    scan.method?.max_expected_work!==600000||scan.method?.max_windows!==128||
    scan.method?.stride!=="half_width"||scan.method?.boundary!=="back_align_final"||
    !Array.isArray(scan.method.widths)||scan.method.widths.join(",")!=="30,60")throw Error("Scan plan mismatch");
 const counts={block:0,hold:0,review:0},keys=new Set();
 for(const w of scan.windows){
  checkedScanSummary(w,scan.policy);
  const s=w.window,d=w.decision;
  if(!s||!Number.isSafeInteger(s.start)||!Number.isSafeInteger(s.end_exclusive)||s.start<bounds.start||
     s.start>=s.end_exclusive||s.end_exclusive>bounds.end_exclusive||s.as_of!==bounds.as_of||
     !states.includes(d?.state)||d.advisory_only!==true||!w.cohorts?.baseline||!w.cohorts?.candidate)throw Error("Invalid scan window");
  const key=s.start+":"+s.end_exclusive;
  if(keys.has(key)||!planned.has(key)||MODELS.some((v,i)=>w.cohorts[v].expected!==members[i]*(s.end_exclusive-s.start)))throw Error("Invalid scan slice");
  keys.add(key);counts[d.state]++;
 }
 const reasons=[];if(scan.global.decision.state==="block")reasons.push("global_regression");if(counts.block)reasons.push("supported_local_regression");
 if(scan.global.decision.state==="hold")reasons.push("global_evidence_gap");if(counts.hold)reasons.push("local_evidence_gap");
 if(!Array.isArray(scan.decision.reasons)||scan.decision.reasons.join(",")!==reasons.join(","))throw Error("Scan reasons mismatch");
 if(states.some(k=>scan.counts?.[k]!==counts[k]))throw Error("Scan count mismatch");
 const expected=counts.block||scan.global.decision.state==="block"?"block":counts.hold||scan.global.decision.state==="hold"?"hold":"review";
 if(scan.decision.state!==expected)throw Error("Scan result mismatch");
 if((counts.block>0)!=(scan.worst_local!==null)||
    (scan.worst_local&&!scan.windows.some(w=>w.decision.state==="block"&&matchingWindow(w.window,scan.worst_local))))throw Error("Invalid selected regression");
 // Check highlighted union of supported windows without interpreting thresholds.
 const union=[];
 const blocked=scan.windows.filter(w=>w.decision.state==="block").map(w=>w.window).sort((a,b)=>a.start-b.start||a.end_exclusive-b.end_exclusive);
 for(const w of blocked){
  const last=union.at(-1);
  if(last&&w.start<=last.end_exclusive)last.end_exclusive=Math.max(last.end_exclusive,w.end_exclusive);
  else union.push({start:w.start,end_exclusive:w.end_exclusive});
 }
 if(!Array.isArray(scan.blocking_spans)||scan.blocking_spans.length!==union.length||
    union.some((v,i)=>v.start!==scan.blocking_spans[i]?.start||v.end_exclusive!==scan.blocking_spans[i]?.end_exclusive))throw Error("Invalid blocking span union");
 return scan;
}
export function scanRows(scan,filter){
 return scan.windows.filter(w=>filter==="all"||w.decision.state===filter);
}

// Acknowledgements and actual receiver state are deliberately independent.
export function checkedTransport(a){
 const count=x=>Number.isSafeInteger(x)&&x>=0;
 const uncertain=new Set(["sending","uncertain_loss","unknown_after_restart","invalid_response","retryable_response"]);
 const accepted=new Set([...uncertain,"acknowledged","rejected"]);
 if(a?.schema!=="edgefleet-transport-audit-v1"||a.synthetic!==true||
    !/^[0-9a-f]{64}$/.test(a.plan_sha256)||
    !["batch_count","planned_deliveries","acknowledged_batches","attempt_count","uncertain_attempts","acknowledged_inserted","acknowledged_duplicates","receiver_committed_rows"].every(k=>count(a[k]))||
    a.batch_count<1||a.batch_count>1024||!Array.isArray(a.attempts)||
    a.attempt_count!==a.attempts.length||a.attempt_count>4*a.batch_count||
    typeof a.receiver_exact!=="boolean")throw Error("Invalid transport audit");
 let ack=0,unknown=0,insert=0,duplicate=0,previousBatch=-1,previousAttempt=0,previousState;
 for(const e of a.attempts){
  if(!count(e.batch)||e.batch>=a.batch_count||!count(e.attempt)||e.attempt<1||e.attempt>4||
     !accepted.has(e.state)||(e.status!==null&&(!count(e.status)||e.status<100||e.status>599)))throw Error("Invalid attempt");
  if(e.batch===previousBatch){
   if(e.attempt!==previousAttempt+1||!uncertain.has(previousState)||["sending","invalid_response"].includes(previousState))throw Error("Invalid retry sequence");
  }else if(e.batch!==previousBatch+1||e.attempt!==1||(previousBatch>=0&&previousState!=="acknowledged"))throw Error("Invalid batch sequence");
  if(e.state==="acknowledged"){
   if(e.status!==200||!count(e.inserted)||!count(e.duplicates)||e.inserted+e.duplicates>1000)throw Error("Invalid acknowledgement");
   ack++;insert+=e.inserted;duplicate+=e.duplicates;
  }else{
   if(e.inserted!==null||e.duplicates!==null)throw Error("Unacknowledged counts");
   if(uncertain.has(e.state))unknown++;
  }
  previousBatch=e.batch;previousAttempt=e.attempt;previousState=e.state;
 }
 if(ack!==a.acknowledged_batches||unknown!==a.uncertain_attempts||insert!==a.acknowledged_inserted||duplicate!==a.acknowledged_duplicates||
    insert+duplicate>a.planned_deliveries)throw Error("Audit totals mismatch");
 if(a.result==="all_acknowledged"){
  if(ack!==a.batch_count||insert+duplicate!==a.planned_deliveries)throw Error("Incomplete acknowledgements");
  const v=a.receiver_verification;
  if(!v||!["expected_rows","exact_rows","missing_rows","extra_rows","payload_mismatches","receipt_mismatches"].every(k=>count(v[k]))||
     v.expected_rows+v.extra_rows-v.missing_rows!==a.receiver_committed_rows||
     v.exact_rows>v.expected_rows-v.missing_rows)throw Error("Invalid receiver verification");
  const exact=v.exact_rows===v.expected_rows&&v.extra_rows===0&&v.missing_rows===0&&v.payload_mismatches===0&&v.receipt_mismatches===0;
  if(a.receiver_exact!==exact)throw Error("Receiver result mismatch");
 }else if(a.result==="interrupted"){
  if(a.receiver_exact||a.receiver_verification!==null||previousState!=="sending")throw Error("Invalid interrupted audit");
 }else throw Error("Unsupported demo checkpoint");
 return a;
}

const OPS_GROUPS={analysis:["window","investigate","scan","label_study"],ingest:["ingest"],status:["scenario","fixture_status"]};
const OPS_OUTCOMES=["2xx","3xx","4xx","5xx","aborted"];
export const OPS_BUCKETS=["le_1","gt_1_le_10","gt_10_le_50","gt_50_le_100","gt_100_le_500",
 "gt_500_le_1000","gt_1000_le_5000","gt_5000_le_10000","gt_10000"];
export const OPS_LABELS=["≤ 1","1 < x ≤ 10","10 < x ≤ 50","50 < x ≤ 100","100 < x ≤ 500",
 "500 < x ≤ 1,000","1,000 < x ≤ 5,000","5,000 < x ≤ 10,000","> 10,000"];
export function checkedOperations(data){
 const count=x=>Number.isSafeInteger(x)&&x>=0;
 const exact=(obj,keys)=>obj&&typeof obj==="object"&&!Array.isArray(obj)&&Object.keys(obj).length===keys.length&&keys.every(k=>Object.hasOwn(obj,k));
 if(data?.schema!=="edgefleet-operations-v1"||data.local_runtime!==true||data.synthetic_service!==true||data.duration_units!=="ms"||
    !exact(data.groups,Object.keys(OPS_GROUPS))||!exact(data.routes,Object.values(OPS_GROUPS).flat())||
    !Array.isArray(data.duration_bucket_labels)||data.duration_bucket_labels.join(",")!==OPS_BUCKETS.join(","))throw Error("Invalid runtime metrics");
 for(const [group,names] of Object.entries(OPS_GROUPS)){
  const g=data.groups[group];
  if(!exact(g,["active","limit","peak"])||!Object.values(g).every(count)||g.limit<1||g.limit>16||g.active>g.peak||g.peak>g.limit)throw Error("Invalid admission metrics");
  let inFlight=0;
  for(const name of names){
   const r=data.routes[name];
   if(!exact(r,["started","busy","completed","in_flight","outcomes","duration_buckets"])||
      !["started","busy","completed","in_flight"].every(k=>count(r[k]))||
      !exact(r.outcomes,OPS_OUTCOMES)||!exact(r.duration_buckets,OPS_BUCKETS)||
      !Object.values(r.outcomes).every(count)||!Object.values(r.duration_buckets).every(count))throw Error("Invalid route metrics");
   if(r.started!==r.completed+r.in_flight||r.completed!==Object.values(r.outcomes).reduce((a,b)=>a+b,0)||
      r.completed!==Object.values(r.duration_buckets).reduce((a,b)=>a+b,0))throw Error("Inconsistent request counts");
   inFlight+=r.in_flight;
  }
  if(g.active!==inFlight)throw Error("Group count mismatch");
 }
 return data;
}

// Delayed label study is a second fixed synthetic experiment. Check both
// independent receipt streams and reconcile every displayed aggregate;
// policy decisions remain backend-produced; contradictory decisions are rejected.
export function checkedLabelStudy(data){
 const classes=["normal","warm","humid"],models=["baseline","candidate"],statuses=["joined","prediction_only","label_only","neither"];
 const count=x=>Number.isSafeInteger(x)&&x>=0;
 const ratio=x=>typeof x==="number"&&Number.isFinite(x)&&x>=0&&x<=1;
 const close=(a,b)=>a===null||b===null?a===b:typeof a==="number"&&Number.isFinite(a)&&Math.abs(a-b)<1e-12;
 const cutoff=data?.study?.as_of;
 const fail=()=>{throw Error("Contradictory delayed-label study evidence");};
 if(data?.schema!=="edgefleet-label-study-v1"||data.synthetic!==true||data.study?.session!=="label-study-a"||
    data.study?.devices!==4||data.study?.ticks!==60||data.study?.start!==0||data.study?.end_exclusive!==60||
    !count(cutoff)||cutoff<59||!Array.isArray(data.entries)||data.entries.length!==240||
    !Array.isArray(data.devices)||data.devices.length!==4||!data.cohorts||
    !["hold","block","review"].includes(data.decision?.state)||data.decision?.advisory_only!==true||
    !Array.isArray(data.decision.evidence_gaps)||data.decision.evidence_gaps.some(s=>typeof s!=="string")||
    !["robust_regression","possible_regression","no_threshold_violation_within_bounds"].includes(data.comparison?.signal))fail();
 const policy=data.policy;
 if(policy?.min_join_coverage!==.95||policy?.min_joined_count!==60||policy?.min_per_class!==10||policy?.max_class_mix_shift!==.15||
    policy?.max_accuracy_drop!==.05||policy?.high_confidence_threshold!==.9)fail();
 const blank=()=>({...Object.fromEntries(statuses.map(s=>[s,0])),correct:0,wrong:0,high_confidence_wrong:0,
    class_support:Object.fromEntries(classes.map(k=>[k,0])),
    confusion:Object.fromEntries(classes.map(y=>[y,Object.fromEntries(classes.map(p=>[p,0]))]))});
 const groups=Object.fromEntries(models.map(v=>[v,blank()]));
 const devices=Object.fromEntries(Array.from({length:4},(_,i)=>["sensor-00"+i,blank()]));
 const seen=new Set();
 for(const e of data.entries){
  const d=e?.device,t=e?.sequence;
  if(!Object.hasOwn(devices,d)||!count(t)||t>=60||e.model!==models[Number(d.slice(-1))%2])fail();
  const key=d+":"+t;if(seen.has(key))fail();seen.add(key);
  const p=e.prediction_receipt!==null,y=e.label_receipt!==null;
  if(p?(!count(e.prediction_receipt)||e.prediction_receipt<t||e.prediction_receipt>cutoff||!classes.includes(e.prediction)||!ratio(e.confidence)):
       (e.prediction!==null||e.confidence!==null))fail();
  if(y?(!count(e.label_receipt)||e.label_receipt<t||e.label_receipt>cutoff||!classes.includes(e.truth)):e.truth!==null)fail();
  const status=p&&y?"joined":p?"prediction_only":y?"label_only":"neither";
  if(e.status!==status)fail();
  for(const c of [groups[e.model],devices[d]]){
   c[status]++;
   if(status==="joined"){
    const correct=e.prediction===e.truth;c[correct?"correct":"wrong"]++;c.class_support[e.truth]++;
    c.confusion[e.truth][e.prediction]++;
    if(!correct&&e.confidence>=.9)c.high_confidence_wrong++;
   }
  }
 }
 const checkedDevices=new Set();
 for(const d of data.devices){
  const stat=devices[d.device];if(!stat||checkedDevices.has(d.device)||d.expected!==60||d.model!==models[Number(d.device.slice(-1))%2])fail();
  checkedDevices.add(d.device);
  if(statuses.some(k=>d[k]!==stat[k]))fail();
 }
 for(const model of models){
  const c=data.cohorts[model],g=groups[model];
  if(!c||c.expected!==120||statuses.some(k=>c[k]!==g[k])||c.correct!==g.correct||c.wrong!==g.wrong||
     c.high_confidence_wrong!==g.high_confidence_wrong||c.unknown_expected!==120-g.joined||
     c.visible_predictions!==g.joined+g.prediction_only||c.visible_labels!==g.joined+g.label_only||
     !close(c.observed_accuracy,g.joined?g.correct/g.joined:null)||
     !close(c.expected_correctness_bounds?.lower,g.correct/120)||
     !close(c.expected_correctness_bounds?.upper,(g.correct+120-g.joined)/120)||
     !close(c.join_coverage,g.joined/120)||!close(c.label_coverage,(g.joined+g.label_only)/120)||
     !close(c.prediction_coverage,(g.joined+g.prediction_only)/120)||
     !close(c.min_device_join_coverage,Math.min(...data.devices.filter(d=>d.model===model).map(d=>d.joined/60))))fail();
  for(const truth of classes){
   const n=g.class_support[truth];
   if(c.class_support?.[truth]!==n||!close(c.class_accuracy?.[truth],n?g.confusion[truth][truth]/n:null)||
      classes.some(p=>c.confusion?.[truth]?.[p]!==g.confusion[truth][p]))fail();
  }
 }
 const a=data.cohorts.baseline,b=data.cohorts.candidate;
 const mix=a.joined&&b.joined?classes.reduce((sum,k)=>sum+Math.abs(a.class_support[k]/a.joined-b.class_support[k]/b.joined),0)/2:null;
 if(!close(data.comparison.joined_class_mix_total_variation,mix)||
    !close(data.comparison.observed_accuracy_drop,a.joined&&b.joined?a.observed_accuracy-b.observed_accuracy:null)||
    !close(data.comparison.expected_correctness_drop_bounds?.lower,a.expected_correctness_bounds.lower-b.expected_correctness_bounds.upper)||
    !close(data.comparison.expected_correctness_drop_bounds?.upper,a.expected_correctness_bounds.upper-b.expected_correctness_bounds.lower))fail();
 const low=a.correct-(b.correct+120-b.joined),high=(a.correct+120-a.joined)-b.correct;
 const signal=low>6?"robust_regression":high>6?"possible_regression":"no_threshold_violation_within_bounds";
 const gaps=[];
 for(const [model,c] of [["baseline",a],["candidate",b]]){
  if(c.visible_predictions<114)gaps.push(model+"_prediction_coverage");
  if(c.visible_labels<114)gaps.push(model+"_label_coverage");
  if(data.devices.some(d=>d.model===model&&d.joined<57))gaps.push(model+"_device_join_coverage");
  if(c.joined<60)gaps.push(model+"_joined_count");
  if(CLASSES.some(k=>c.class_support[k]<10))gaps.push(model+"_class_support");
 }
 if(!a.joined||!b.joined||tally(CLASSES,k=>Math.abs(a.class_support[k]*b.joined-b.class_support[k]*a.joined))*10>3*a.joined*b.joined)gaps.push("joined_class_mix_incomparable");
 if(signal==="possible_regression")gaps.push("accuracy_bounds_cross_threshold");
 if(data.comparison.signal!==signal||data.decision.state!==(gaps.length?"hold":signal==="robust_regression"?"block":"review")||
    !stringList(data.decision.evidence_gaps)||gaps.length!==data.decision.evidence_gaps.length||gaps.some(x=>!data.decision.evidence_gaps.includes(x)))fail();
 return data;
}
export function labelStudyRows(data,cohort="candidate",status="prediction_only"){
 return checkedLabelStudy(data).entries.filter(e=>(cohort==="all"||e.model===cohort)&&(status==="all"||e.status===status));
}
