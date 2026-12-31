import {STATES,statusLabel,checkedReport,checkedTrace,traceRows,evidencePayload,checkedScan,scanRows,checkedTransport,checkedOperations,OPS_BUCKETS,OPS_LABELS,checkedLabelStudy,labelStudyRows} from "./evidence.mjs";
/* Static fixture and local API share the backend report schema. No external calls. */
const byId=id=>document.getElementById(id);
const element=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
const fmt=(n,dec=1)=>n==null?"—":Number(n).toFixed(dec);
const pct=n=>n==null?"—":fmt(n*100)+"%";
const ms=n=>n==null?"—":fmt(n)+" ms";
let demo,activeReport,activeTitle,activeTraces={},activeTrace,requestSerial=0;
let activeScan,activeScanWindow,scanSerial=0;
const localMode=new URLSearchParams(location.search).get("mode")==="local";
function row(values){const tr=element("tr");for(const v of values){const td=element("td");if(v instanceof Node)td.append(v);else td.textContent=String(v);tr.append(td);}return tr;}
function matchesRequestedWindow(w,query){
 return w?.start===Number(query.get("start"))&&w?.end_exclusive===Number(query.get("end"))&&w?.as_of===Number(query.get("as_of"));
}
const reasonText=code=>{
 const labels={accuracy_bounds_cross_threshold:"Possible accuracy drop crosses the policy limit",joined_class_mix_incomparable:"Joined class mix is not sufficiently comparable",unexpected_manifest_rows:"Rows inconsistent with the expected fleet manifest",class_mix_incomparable:"Truth-label distribution differs too much between cohorts",accuracy_drop:"Candidate accuracy declined beyond the policy limit",latency_regression:"Candidate p95 latency exceeded the limit"};
 if(labels[code])return labels[code];
 if(code.startsWith("class_accuracy_drop_"))return "Candidate class accuracy regressed: "+code.slice("class_accuracy_drop_".length);
 for(const model of ["baseline","candidate"]){
  const prefix=model+"_";
  if(code.startsWith(prefix)){
   const suffix={sample_count:"insufficient total observations",class_support:"insufficient observations for one or more classes",device_coverage:"at least one device below coverage threshold",prediction_coverage:"insufficient prediction coverage",label_coverage:"insufficient independently arrived labels",device_join_coverage:"at least one device below joined evidence coverage",joined_count:"too few joined observations",pending:"expected observations still pending"}[code.slice(prefix.length)];
   if(suffix)return model+": "+suffix;
  }
 }
 return String(code).replaceAll("_"," ");
};
function renderDecision(report){
 const d=report.decision;
 const title={hold:"Hold for evidence",block:"Block candidate",review:"Ready for human review"}[d.state];
 const detail={hold:"Evidence is incomplete or incomparable. Observed warnings remain visible; do not treat this as model approval.",block:"Sufficient synthetic observations reveal regressions against the selected policy.",review:"No configured threshold violation among available synthetic evidence. This is not a deployment approval."}[d.state];
 const box=byId("decision");box.dataset.state=d.state;byId("decision-title").textContent=title;byId("decision-detail").textContent=detail;
 const reasons=byId("decision-reasons");reasons.replaceChildren();
 for(const code of d.evidence_gaps)reasons.append(element("li","",reasonText(code)));
 for(const code of d.regressions)reasons.append(element("li","",reasonText(code)));
 if(!reasons.children.length)reasons.append(element("li","","No configured threshold violations in this window."));
}
function renderKPIs(r){
 const a=r.cohorts.baseline,b=r.cohorts.candidate;
 const received=a.received+b.received,expected=a.expected+b.expected;
 const data=[
 ["Fleet coverage",pct(received/expected),received+" of "+expected+" expected samples"],
 ["Candidate accuracy",pct(b.metrics.accuracy),"Baseline "+pct(a.metrics.accuracy)],
 ["Candidate p95 latency",ms(b.metrics.p95_ms),"Baseline "+ms(a.metrics.p95_ms)],
 ["Transport anomalies",String(a.missing+b.missing+a.delayed+b.delayed),a.missing+b.missing+" missing • "+(a.delayed+b.delayed)+" delayed • "+(a.pending+b.pending)+" pending"]
 ];
 const target=byId("kpis");target.replaceChildren();
 for(const [label,value,detail] of data){const k=element("div","kpi");k.append(element("span","kpi-label",label),element("strong","",value),element("p","",detail));target.append(k);}
}
function renderModels(r){
 const a=r.cohorts.baseline,b=r.cohorts.candidate;
 const mix=r.comparison.truth_mix_total_variation;
 byId("mix-note").textContent="Unpaired cohorts • truth-mix distance "+pct(mix)+" • max allowed "+pct(r.policy.max_class_shift)+". Synthetic labels only.";
 const bars=byId("class-bars");bars.replaceChildren();
 for(const label of ["normal","warm","humid"]){
  const c=element("div","class-row"),heading=element("strong","",label),double=element("div","double-bar");
  for(const [name,m,cls] of [["Baseline",a.metrics,"base-fill"],["Candidate",b.metrics,"cand-fill"]]){
   const v=m.class_accuracy[label],line=element("div","bar-line"),track=element("div","bar-track");
   const fill=element("div","bar-fill "+cls);fill.style.width=(v==null?0:Math.max(0,Math.min(100,v*100)))+"%";track.append(fill);track.setAttribute("aria-hidden","true");
   line.append(track,element("span","",pct(v)));line.setAttribute("aria-label",name+" "+label+" accuracy "+pct(v)+", "+m.class_counts[label]+" samples");double.append(line);
  }
  c.append(heading,double);bars.append(c);
 }
 const table=byId("model-table").querySelector("tbody");table.replaceChildren(
 row(["Accuracy",pct(a.metrics.accuracy),pct(b.metrics.accuracy)]),
 row(["p95 latency",ms(a.metrics.p95_ms),ms(b.metrics.p95_ms)]),
 row(["Samples / expected",a.received+" / "+a.expected,b.received+" / "+b.expected]),
 row(["Lowest device coverage",pct(a.minimum_device_coverage),pct(b.minimum_device_coverage)]),
 row(["Mean confidence",pct(a.metrics.mean_confidence),pct(b.metrics.mean_confidence)]),
 row(["Class support (N / W / H)",Object.values(a.metrics.class_counts).length===3?["normal","warm","humid"].map(k=>a.metrics.class_counts[k]).join(" / "):"—",["normal","warm","humid"].map(k=>b.metrics.class_counts[k]).join(" / ")])
 );
}
function renderIncidents(r){
 const list=byId("incidents");list.replaceChildren();byId("incident-count").textContent=r.incidents.length+" intervals/signals";
 if(!r.incidents.length){list.append(element("li","incident","No incident signals in this window. Pending or insufficient evidence may still prevent release."));return;}
 for(const item of r.incidents){
  const kind=item.kind==="missing"?"Missing samples":item.kind==="delayed"?"Delayed arrivals":reasonText(item.kind);
  const li=element("li","incident"+(item.device==null?" regression":""));
  li.append(element("h3","",kind+" · "+(item.device??"candidate cohort")),element("p","",item.detail+" · ticks "+item.first_tick+"–"+item.last_tick+(item.count!=null?" · "+item.count+" samples":"")));
  list.append(li);
 }
}
function renderDevices(r){
 const filter=byId("device-filter").value;
 const visible=r.devices.filter(x=>filter==="all"||(filter==="anomaly"?(x.missing+x.delayed+x.pending>0):x.model===filter));
 const body=byId("device-table").querySelector("tbody");body.replaceChildren();
 for(const d of visible){
  const name=element("span","",d.device);name.append(element("small","device-tag",d.model));
  const tr=row([name,pct(d.coverage),d.received+" / "+d.expected,d.missing,d.pending,d.delayed,pct(d.metrics.accuracy),ms(d.metrics.p95_ms)]);
  [d.missing,d.pending,d.delayed].forEach((n,i)=>{if(n)tr.children[i+3].classList.add("anomaly-value");});body.append(tr);
 }
 if(!visible.length){const tr=element("tr"),td=element("td","","No devices match the filter.");td.colSpan=8;tr.append(td);body.append(tr);}
 byId("filter-count").textContent=visible.length+" of "+r.devices.length+" devices";
}
function renderTimeline(items){
 const chart=byId("chart"),table=byId("timeline-table").querySelector("tbody");chart.replaceChildren();table.replaceChildren();
 const max=Math.max(1,...items.flatMap(t=>[t.cohorts.baseline.p95_ms??0,t.cohorts.candidate.p95_ms??0]));
 for(const point of items){
  const a=point.cohorts.baseline,b=point.cohorts.candidate,pair=element("div","chart-pair");
  pair.title="Ticks "+point.start+"–"+point.end_exclusive+" | B "+ms(a.p95_ms)+" | C "+ms(b.p95_ms);
  for(const [m,cls] of [[a,"base-fill"],[b,"cand-fill"]]){
   const col=element("div","chart-col "+cls);col.style.height=((m.p95_ms??0)/max*100)+"%";pair.append(col);
  }
  chart.append(pair);
  table.append(row([point.start+"–"+point.end_exclusive,ms(a.p95_ms),ms(b.p95_ms),pct(a.accuracy),pct(b.accuracy),(a.missing+b.missing)+" / "+(a.delayed+b.delayed)]));
 }
}
function renderTrace(){
 const device=byId("trace-device").value;
 activeTrace=checkedTrace(activeReport,activeTraces[device]);
 const t=activeTrace,w=t.window;
 byId("trace-meta").textContent=t.device+" · "+t.model+" · session "+t.session+" · receipt cutoff "+w.as_of+" · late after "+t.late_after+" ticks";
 const counts=byId("trace-counts");counts.replaceChildren();
 for(const stat of STATES){
  const box=element("div","trace-count");box.dataset.status=stat;
  box.append(element("span","",statusLabel[stat]),element("strong","",String(t.counts[stat])));counts.append(box);
 }
 const entries=traceRows(t,byId("trace-filter").value),body=byId("trace-table").querySelector("tbody");body.replaceChildren();
 for(const e of entries){
  const stat=element("span","trace-status",statusLabel[e.status]);stat.dataset.status=e.status;const a=e.sample;
  body.append(row([e.observed_tick,stat,e.receipt_tick??"—",e.receipt_tick==null?"—":e.receipt_tick-e.observed_tick,
   fmt(a?.temperature_c),fmt(a?.humidity_pct),ms(a?.inference_ms),pct(a?.confidence),
   a?a.prediction+" / "+a.truth:"—"]));
 }
 if(!entries.length){const tr=element("tr"),td=element("td","","No observations match the filter.");td.colSpan=9;tr.append(td);body.append(tr);}
 byId("trace-visible").textContent=entries.length+" of "+t.entries.length+" expected observations";
}
function setTraces(traces,preferred){
 activeTraces=traces;
 const select=byId("trace-device"),previous=select.value;select.replaceChildren();
 for(const d of Object.keys(traces)){const option=element("option","",d);option.value=d;select.append(option);}
 select.value=(preferred&&traces[preferred])?preferred:traces[previous]?previous:Object.keys(traces)[0];
 renderTrace();
}
function render(report,title,traces,preferred){
 checkedReport(report);
 if(!traces||!Object.keys(traces).length||Object.entries(traces).some(([key,t])=>key!==checkedTrace(report,t).device))throw Error("Invalid device traces");
 activeReport=report;activeTitle=title;
 byId("view-title").textContent=title;
 const w=report.window;byId("window").textContent="Observation ticks ["+w.start+", "+w.end_exclusive+") · as-of receipt tick "+w.as_of+" · "+report.devices.length+" virtual devices";
 renderDecision(report);renderKPIs(report);renderModels(report);renderIncidents(report);renderDevices(report);
 setTraces(traces,preferred);byId("report").hidden=false;
}
// The displayed result and the editable request are distinct. An input edit
// invalidates even an in-flight response, without hiding inspected evidence.
function reportRequest(message,pending=false){
 byId("report-request").textContent=message;byId("report-request").hidden=!message;
 byId("download").disabled=pending;
}
function scanRequest(message,pending=false){
 byId("scan-request").textContent=message;byId("scan-request").hidden=!message;
 byId("scan-download").disabled=pending;
}
function labelRequest(message,pending=false){
 byId("label-request").textContent=message;byId("label-request").hidden=!message;
 byId("label-export").disabled=pending;
}
function editReportRequest(){
 requestSerial++;
 const message="Inputs changed. The displayed evidence is the previous result; submit to investigate these inputs.";
 byId("live-error").textContent=message;reportRequest(message);
}
function editScanRequest(){
 scanSerial++;
 const message="Inputs changed. The displayed scan is the previous result; submit to analyze these inputs.";
 byId("scan-error").textContent=message;scanRequest(message);
}
function setReplay(active){
 byId("replay-slider-wrap").hidden=!active;
 byId("begin-replay").setAttribute("aria-pressed",String(active));
}
function showReplay(){
 requestSerial++;
 const tick=Number(byId("replay-slider").value);
 const frame=demo.replay_frames.find(x=>x.report.window.as_of===tick);
 if(!frame)return;
 byId("replay-tick").textContent=String(tick);
 for(const b of byId("presets").querySelectorAll("button"))b.setAttribute("aria-pressed","false");
 setReplay(true);
 render(frame.report,"Time-travel: delayed delivery",{"sensor-001":frame.trace},"sensor-001");
 byId("live-error").textContent="";reportRequest("");
}
function select(id){
 requestSerial++; // discard a pending custom response if the reader switches preset
 const selected=demo.views.find(v=>v.id===id);
 if(!selected)return;
 for(const b of byId("presets").querySelectorAll("button"))b.setAttribute("aria-pressed",String(b.dataset.view===id));
 setReplay(false);
 const preferred=id==="backlog"||id==="recovered"?"sensor-001":id==="dropout"?"sensor-000":null;
 render(selected.report,selected.title,selected.traces,preferred);byId("live-error").textContent="";reportRequest("");
}
function exportReport(){
 if(!activeReport||byId("download").disabled)return;
 const blob=new Blob([JSON.stringify(evidencePayload(activeTitle,activeReport,activeTrace),null,2)+"\n"],{type:"application/json"});
 const url=URL.createObjectURL(blob),a=element("a");a.href=url;a.download="edgefleet-synthetic-evidence.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function liveSubmit(event){
 event.preventDefault();const serial=++requestSerial,form=new FormData(event.currentTarget),query=new URLSearchParams({start:form.get("start"),end:form.get("end"),as_of:form.get("asof"),device:form.get("device")});
 byId("live-error").textContent="Querying local simulation…";
 reportRequest("Query in progress. The previous evidence remains visible; export is paused until the request resolves.",true);
 try{
  const response=await fetch("/api/investigate?"+query);
  if(!response.ok)throw Error("Window rejected by API");
  const data=await response.json();
  if(data.schema!=="edgefleet-investigation-v1"||data.synthetic!==true)throw Error("Invalid investigation");
  const report=checkedReport(data.report),trace=checkedTrace(report,data.trace);
  if(serial!==requestSerial)return;
  if(!matchesRequestedWindow(report.window,query)||trace.device!==query.get("device"))throw Error("Mismatched local response");
  for(const b of byId("presets").querySelectorAll("button"))b.setAttribute("aria-pressed","false");
  setReplay(false);render(report,"Custom local window",{[trace.device]:trace},trace.device);byId("live-error").textContent="Local synthetic report loaded.";reportRequest("");refreshLocalStatus();refreshOperations();
 }catch(err){if(serial===requestSerial){byId("live-error").textContent="Unable to query local API. Check the window and server; the existing result is unchanged.";reportRequest("Query failed. The displayed and exportable evidence is the previous successful result.");}}
}
const windowLabel=w=>"["+w.start+", "+w.end_exclusive+")";
const gateLabel={block:"Block",hold:"Hold",review:"Review"};
const scanReason={global_regression:"Whole-window regression",supported_local_regression:"At least one local window has supported regression",global_evidence_gap:"Whole-window evidence gap",local_evidence_gap:"At least one local window lacks comparable evidence"};
function renderScanDetail(window){
 activeScanWindow=window;
 const d=window.decision,cohorts=window.cohorts;
 byId("scan-detail-title").textContent=gateLabel[d.state]+" · "+windowLabel(window.window);
 byId("scan-detail-meta").textContent="Receipt cutoff "+window.window.as_of+" · "+(window.window.end_exclusive-window.window.start)+" observation ticks";
 const reasons=byId("scan-detail-reasons");reasons.replaceChildren();
 for(const code of [...d.evidence_gaps,...d.regressions])reasons.append(element("li","",reasonText(code)));
 if(!reasons.children.length)reasons.append(element("li","","No configured violation in this window."));
 const a=cohorts.baseline,b=cohorts.candidate;
 byId("scan-detail-table").querySelector("tbody").replaceChildren(
 row(["Accuracy",pct(a.accuracy),pct(b.accuracy)]),
 row(["p95 latency",ms(a.p95_ms),ms(b.p95_ms)]),
 row(["Samples",a.received+" / "+a.expected,b.received+" / "+b.expected]),
 row(["Lowest device coverage",pct(a.minimum_device_coverage),pct(b.minimum_device_coverage)]),
 ...["normal","warm","humid"].map(k=>row([k+" accuracy",pct(a.class_accuracy[k]),pct(b.class_accuracy[k])])));
}
function renderScanRows(){
 const visible=scanRows(activeScan,byId("scan-filter").value);
 const body=byId("scan-table").querySelector("tbody");body.replaceChildren();
 if(visible.length&&!visible.includes(activeScanWindow))renderScanDetail(visible[0]);
 byId("scan-inspector").hidden=!visible.length;
 for(const w of visible){
  const b=element("button","scan-window-button",windowLabel(w.window));b.type="button";
  b.setAttribute("aria-pressed",String(w===activeScanWindow));
  b.addEventListener("click",()=>{
   renderScanDetail(w);
   for(const button of body.querySelectorAll("button"))button.setAttribute("aria-pressed",String(button===b));
  });
  const stat=element("span","scan-state",gateLabel[w.decision.state]);stat.dataset.state=w.decision.state;
  body.append(row([b,stat,w.comparison.accuracy_drop==null?"—":fmt(w.comparison.accuracy_drop*100)+" pp",w.comparison.p95_ratio==null?"—":fmt(w.comparison.p95_ratio,2)+"×"]));
 }
 if(!visible.length){const tr=element("tr"),td=element("td","","No windows match this status.");td.colSpan=4;tr.append(td);body.append(tr);}
 byId("scan-visible").textContent=visible.length+" of "+activeScan.windows.length+" overlapping windows";
}
function renderScan(scan,label){
 activeScan=checkedScan(scan);
 const w=scan.window;
 byId("scan-meta").textContent=label+" · "+windowLabel(w)+" · cutoff "+w.as_of;
 const box=byId("scan-summary");box.replaceChildren();
 for(const [title,state,value,detail] of [
  ["Whole-period gate",scan.global.decision.state,gateLabel[scan.global.decision.state],"Aggregate only · "+windowLabel(w)],
  ["Multiresolution gate",scan.decision.state,gateLabel[scan.decision.state],scan.decision.reasons.map(r=>scanReason[r]??r).join(" · ")||"No configured violations"],
  ["Local window states",null,scan.counts.block+" block / "+scan.counts.hold+" hold",scan.counts.review+" review · "+scan.windows.length+" overlapping windows"]
 ]){
  const card=element("div","scan-card");if(state)card.dataset.state=state;
  card.append(element("span","kpi-label",title),element("strong","",value),element("p","muted",detail));box.append(card);
 }
 byId("scan-spans").textContent=scan.blocking_spans.length?"Union of supported regression windows: "+scan.blocking_spans.map(windowLabel).join(", ")+". These are investigation spans, not proof that every tick failed.":"No supported regression windows in this scan. Evidence gaps remain separate.";
 const selected=scan.worst_local?scan.windows.find(x=>x.decision.state==="block"&&x.window.start===scan.worst_local.start&&x.window.end_exclusive===scan.worst_local.end_exclusive):scan.windows.find(x=>x.decision.state==="hold")??scan.windows[0];
 byId("scan-filter").value=selected.decision.state;renderScanDetail(selected);renderScanRows();byId("scan-panel").hidden=false;
}
function exportScan(){
 if(!activeScan||byId("scan-download").disabled)return;
 const blob=new Blob([JSON.stringify(activeScan,null,2)+"\n"],{type:"application/json"}),url=URL.createObjectURL(blob),a=element("a");
 a.href=url;a.download="edgefleet-synthetic-scan.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function queryScan(event){
 event.preventDefault();const serial=++scanSerial,form=new FormData(event.currentTarget);
 const query=new URLSearchParams({start:form.get("start"),end:form.get("end"),as_of:form.get("asof")});
 byId("scan-error").textContent="Scanning local snapshot…";scanRequest("Scan in progress. Previous evidence remains visible; export is paused until the request resolves.",true);
 try{
  const response=await fetch("/api/scan?"+query);
  if(!response.ok)throw Error("Scan rejected");
  const result=checkedScan(await response.json());if(serial!==scanSerial)return;
  if(!matchesRequestedWindow(result.window,query))throw Error("Mismatched scan response");
  renderScan(result,"Custom local scan");byId("scan-error").textContent="Local scan loaded.";scanRequest("");refreshLocalStatus();refreshOperations();
 }catch(err){if(serial===scanSerial){byId("scan-error").textContent="Scan rejected or unavailable. Check bounds and receipt cutoff; narrow the range if the work budget was exceeded. Existing result unchanged.";scanRequest("Scan failed. The displayed and exportable evidence is the previous successful scan.");}}
}
function resetScan(){
 scanSerial++;const st=demo.stress_scan;
 renderScan(st.result,st.scenario.devices+" virtual devices × "+st.scenario.ticks+" ticks · separate synthetic stress scenario");
 byId("scan-error").textContent="";scanRequest("");
}
let localStatusSerial=0;
async function refreshLocalStatus(){
 const serial=++localStatusSerial;
 try{
  const r=await fetch("/api/fixture-status");if(!r.ok)throw Error("Status unavailable");
  const s=await r.json();
  if(s.schema!=="edgefleet-fixture-status-v1"||s.synthetic!==true||!Number.isSafeInteger(s.committed_rows))throw Error("Invalid status");
  const label={unseeded:"Fixture not seeded",seeding:"Fixture seed started, not yet verified",incomplete:"Fixture seed interrupted or failed",verified_exact:"Exact fixture verified",verified_with_differences:"Fixture differs from deterministic source",modified:"Fixture changed after verification"}[s.state];
  if(!label)throw Error("Unknown status");
  if(serial!==localStatusSerial)return;
  byId("local-status").textContent=label+" · "+s.committed_rows+" committed synthetic rows (latest status check, separate from historical report cutoff).";
 }catch(error){if(serial===localStatusSerial)byId("local-status").textContent="Local fixture verification unavailable; do not assume the seed is complete.";}
}
let activeTransport;
function renderTransport(phase){
 const a=checkedTransport(demo.transport[phase]);
 activeTransport=a;
 for(const key of ["interrupted","resumed"])byId("transport-"+key).setAttribute("aria-pressed",String(key===phase));
 const summary=byId("transport-summary");summary.replaceChildren();
 for(const [label,value,detail] of [
 ["Client acknowledged",a.acknowledged_batches+" / "+a.batch_count+" batches",a.acknowledged_inserted+" inserts + "+a.acknowledged_duplicates+" duplicates reported in acks"],
 ["Receiver committed",String(a.receiver_committed_rows)+" unique rows",a.receiver_exact?"Exact fixture independently verified":"Receiver is not yet verified against full fixture"],
 ["Ambiguous attempts",String(a.uncertain_attempts)+" / "+a.attempt_count,a.result==="interrupted"?"One attempt still marked sending":"History retained after restart"]
 ]){
  const card=element("div","scan-card");card.append(element("span","kpi-label",label),element("strong","",value),element("p","muted",detail));summary.append(card);
 }
 byId("transport-result").textContent=a.receiver_exact?
 "Recovery verified against all expected sample identities, bodies and first receipts. Acknowledgement totals do not equal receiver inserts.":
 "Interrupted before the third batch acknowledgement. The client cannot infer whether this attempt committed.";
 const labels={sending:"Sending / unknown",uncertain_loss:"Simulated delivery or response loss",unknown_after_restart:"Unknown on restart",acknowledged:"Acknowledged",rejected:"Rejected",invalid_response:"Invalid response",retryable_response:"Retryable response"};
 const body=byId("transport-table").querySelector("tbody");body.replaceChildren();
 for(const e of a.attempts)body.append(row([e.batch+1,e.attempt,labels[e.state]??e.state,e.status??"—",e.inserted??"—",e.duplicates??"—"]));
 byId("transport-panel").hidden=false;
}
function exportTransport(){
 if(!activeTransport)return;
 const blob=new Blob([JSON.stringify(activeTransport,null,2)+"\n"],{type:"application/json"});
 const url=URL.createObjectURL(blob),a=element("a");a.href=url;a.download="edgefleet-synthetic-transport-audit.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
let activeLabelStudy,labelSerial=0;
const labelStatus={joined:"Joined",prediction_only:"Awaiting label",label_only:"Only label arrived",neither:"Neither arrived"};
function renderLabelRows(){
 if(!activeLabelStudy)return;
 const cohort=byId("label-cohort").value||"candidate",status=byId("label-filter").value||"prediction_only";
 const rows=labelStudyRows(activeLabelStudy,cohort,status);
 const body=byId("label-entries").querySelector("tbody");body.replaceChildren();
 for(const e of rows){
  const badge=element("span","trace-status",labelStatus[e.status]);badge.dataset.status=e.status==="joined"?"on_time":e.status==="prediction_only"?"pending":"missing";
  body.append(row([e.device+" / "+e.sequence,badge,e.prediction??"—",e.prediction_receipt??"—",e.truth??"—",e.label_receipt??"—",e.confidence==null?"—":pct(e.confidence)]));
 }
 byId("label-visible").textContent=rows.length+" of "+activeLabelStudy.entries.length+" expected keys shown"+(rows.length?"":" · No matching observations. Try another join status.");
}
function renderLabelStudy(report,origin){
 activeLabelStudy=checkedLabelStudy(report);
 const {cohorts,comparison,decision,study}=activeLabelStudy,a=cohorts.baseline,b=cohorts.candidate;
 const bounds=c=>pct(c.expected_correctness_bounds.lower)+" – "+pct(c.expected_correctness_bounds.upper);
 const pp=n=>fmt(n*100)+" pp";
 const cards=byId("label-summary");cards.replaceChildren();
 for(const [label,value,detail,state] of [
 ["Candidate joined accuracy",pct(b.observed_accuracy),b.correct+" correct / "+b.joined+" joined; baseline "+pct(a.observed_accuracy),""],
 ["Candidate label coverage",pct(b.label_coverage),b.visible_labels+" of "+b.expected+" labels; "+b.visible_predictions+" predictions", ""],
 ["Evidence decision",decision.state.toUpperCase(), "Expected correctness drop range "+pp(comparison.expected_correctness_drop_bounds.lower)+" to "+pp(comparison.expected_correctness_drop_bounds.upper),decision.state]
 ]){
  const card=element("div","scan-card");if(state)card.dataset.state=state;
  card.append(element("span","kpi-label",label),element("strong","",value),element("p","muted",detail));cards.append(card);
 }
 byId("label-origin").textContent=origin+" · receipt cutoff "+study.as_of;
 byId("label-decision").textContent=decision.state==="block"?"Supported regression after sufficient label coverage. The conservative accuracy-drop bound exceeds the configured 5-point limit.":decision.state==="hold"?"Hold: "+decision.evidence_gaps.map(reasonText).join("; ")+". The joined subset alone cannot justify a decision.":"No configured violation within the observed bounds; human review only.";
 const body=byId("label-table").querySelector("tbody");body.replaceChildren(...[
 ["Expected observations",a.expected,b.expected],
 ["Visible predictions",a.visible_predictions,b.visible_predictions],
 ["Visible labels",a.visible_labels,b.visible_labels],
 ["Joined / awaiting label",a.joined+" / "+a.prediction_only,b.joined+" / "+b.prediction_only],
 ["Joined accuracy",pct(a.observed_accuracy),pct(b.observed_accuracy)],
 ["Expected correctness bounds",bounds(a),bounds(b)],
 ["High-confidence errors (≥ 90%)",a.high_confidence_wrong,b.high_confidence_wrong]
 ].map(row));
 renderLabelRows();byId("label-panel").hidden=false;
}
function showLabelFrame(){
 labelSerial++;
 const cutoff=Number(byId("label-cutoff").value||63);
 const frame=demo.label_study.frames.find(f=>f.study.as_of===cutoff);
 if(frame){renderLabelStudy(frame,"Precomputed synthetic replay");labelRequest("");}
}
async function queryLabelStudy(){
 const serial=++labelSerial,asof=Number(byId("label-cutoff").value||63);
 labelRequest("Query in progress. Previous evidence remains visible; export is paused until the request resolves.",true);
 try{
  const response=await fetch("/api/label-study?as_of="+encodeURIComponent(asof));
  if(!response.ok)throw Error("Local study unavailable");
  const report=checkedLabelStudy(await response.json());
  if(serial!==labelSerial)return;
  if(report.study.as_of!==asof)throw Error("Mismatched cutoff");
  renderLabelStudy(report,"Local persisted synthetic study");labelRequest("");
  refreshOperations();
 }catch(err){
  if(serial===labelSerial)labelRequest("Local study unavailable. The displayed and exportable evidence is the previous successful view.");
 }
}
function exportLabelStudy(){
 if(!activeLabelStudy||byId("label-export").disabled)return;
 const blob=new Blob([JSON.stringify(activeLabelStudy,null,2)+"\n"],{type:"application/json"});
 const url=URL.createObjectURL(blob),a=element("a");a.href=url;a.download="edgefleet-synthetic-label-study.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
let activeOps,opsSerial=0;
function renderOpsHistogram(){
 const route=byId("ops-route-select").value;
 if(!activeOps?.routes[route])return;
 const body=byId("ops-histogram").querySelector("tbody");
 body.replaceChildren(...OPS_BUCKETS.map((key,i)=>row([OPS_LABELS[i],activeOps.routes[route].duration_buckets[key]])));
}
function renderOperations(data){
 activeOps=checkedOperations(data);
 const cards=byId("ops-groups");cards.replaceChildren();
 for(const [name,g] of Object.entries(activeOps.groups)){
  const c=element("div","scan-card");c.append(element("span","kpi-label",name+" capacity"),
   element("strong","",g.active+" / "+g.limit+" active"),element("p","muted","Peak simultaneous admitted: "+g.peak));cards.append(c);
 }
 const body=byId("ops-routes").querySelector("tbody"),select=byId("ops-route-select"),previous=select.value;
 body.replaceChildren();select.replaceChildren();
 for(const [route,r] of Object.entries(activeOps.routes)){
  const name=route.replaceAll("_"," ");
  body.append(row([name,r.started,r.in_flight,r.outcomes["2xx"],r.outcomes["3xx"],r.outcomes["4xx"],r.outcomes["5xx"],r.outcomes.aborted,r.busy]));
  const option=element("option","",name);option.value=route;select.append(option);
 }
 select.value=activeOps.routes[previous]?previous:"scan";renderOpsHistogram();
}
async function refreshOperations(){
 const serial=++opsSerial;
 byId("ops-message").textContent="Checking local process counters…";
 try{
  const r=await fetch("/api/operations");
  if(!r.ok)throw Error("Runtime metrics unavailable");
  const data=checkedOperations(await r.json());if(serial!==opsSerial)return;
  renderOperations(data);byId("ops-message").textContent="Latest process snapshot loaded; refresh for a new observation.";
 }catch(err){
  if(serial!==opsSerial)return;
  byId("ops-message").textContent="Runtime metrics unavailable. Any displayed snapshot is older; do not infer the server's current state.";
 }
}
async function start(){
 try{
  const res=await fetch("./data/fixture.json");
  if(!res.ok)throw Error("Fixture failed");
  demo=await res.json();
  if(demo.schema!=="edgefleet-demo-v1"||demo.synthetic!==true||!Array.isArray(demo.views)||!Array.isArray(demo.timeline)||!Array.isArray(demo.replay_frames))throw Error("Invalid fixture");
  // Validate every preset and replay frame before making links or controls available.
  for(const v of demo.views){checkedReport(v.report);for(const [key,t] of Object.entries(v.traces)){if(key!==checkedTrace(v.report,t).device)throw Error("Trace key mismatch");}}
  for(const f of demo.replay_frames){checkedReport(f.report);checkedTrace(f.report,f.trace);}
  for(const f of demo.label_study.frames)checkedLabelStudy(f);
  checkedScan(demo.stress_scan.result);checkedTransport(demo.transport.interrupted);checkedTransport(demo.transport.resumed);
  for(const v of demo.views){const b=element("button","",v.title);b.type="button";b.dataset.view=v.id;b.setAttribute("aria-pressed","false");b.addEventListener("click",()=>select(v.id));byId("presets").append(b);}
  byId("fixture-meta").textContent=demo.seed_result.inserted+" unique synthetic observations · "+demo.seed_result.duplicates+" duplicate deliveries · "+demo.replay_result.inserted+" new on replay";
  renderTimeline(demo.timeline);
  select("degraded");
  resetScan();
  renderTransport("interrupted");
  showLabelFrame();
  byId("label-cutoff").addEventListener("change",showLabelFrame);
  byId("label-cohort").addEventListener("change",renderLabelRows);
  byId("label-filter").addEventListener("change",renderLabelRows);
  byId("label-export").addEventListener("click",exportLabelStudy);
  if(localMode){byId("label-local-load").hidden=false;byId("label-local-load").addEventListener("click",queryLabelStudy);}
  byId("transport-interrupted").addEventListener("click",()=>renderTransport("interrupted"));
  byId("transport-resumed").addEventListener("click",()=>renderTransport("resumed"));
  byId("transport-export").addEventListener("click",exportTransport);
  byId("scan-filter").addEventListener("change",renderScanRows);
  byId("scan-download").addEventListener("click",exportScan);
  byId("device-filter").addEventListener("change",()=>renderDevices(activeReport));
  byId("download").addEventListener("click",exportReport);
  byId("trace-device").addEventListener("change",renderTrace);
  byId("trace-filter").addEventListener("change",renderTrace);
  byId("begin-replay").addEventListener("click",()=>{byId("replay-slider").value="44";showReplay();});
  byId("replay-slider").addEventListener("input",showReplay);
  byId("walkthrough").hidden=false;
  if(localMode){byId("mode-label").textContent="Local simulation + static replay";byId("live-form").hidden=false;byId("live-form").addEventListener("submit",liveSubmit);byId("live-form").addEventListener("input",editReportRequest);byId("scan-form").hidden=false;byId("scan-form").addEventListener("submit",queryScan);byId("scan-form").addEventListener("input",editScanRequest);byId("scan-reset").addEventListener("click",resetScan);byId("operations-panel").hidden=false;byId("ops-refresh").addEventListener("click",refreshOperations);byId("ops-route-select").addEventListener("change",renderOpsHistogram);refreshLocalStatus();refreshOperations();}
 }catch(err){byId("load-error").hidden=false;}
}
start();
