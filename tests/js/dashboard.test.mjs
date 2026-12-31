/*
 * Dependency-free DOM adapter test. Exercises actual dashboard handlers and
 * async races; it is not a browser layout or accessibility audit.
 */
import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runtimeSnapshot} from "./operations-fixture.mjs";

let downloads=[];
class FakeNode {
 constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.style={};this.dataset={};this.listeners={};this.value="";this.textContent="";this.hidden=false;this.disabled=false;this.classList={add:()=>{}};}
 append(...kids){this.children.push(...kids);}
 replaceChildren(...kids){this.children=[...kids];}
 setAttribute(k,v){this.attrs[k]=v;}
 addEventListener(k,handler){this.listeners[k]=handler;}
 querySelector(tag){return this.children.find(c=>c.tag===tag);}
 querySelectorAll(tag){return this.children.flatMap(c=>[...(c.tag===tag?[c]:[]),...(c.querySelectorAll?.(tag)??[])]);}
 click(){if(this.tag==="a"&&this.download)downloads.push({href:this.href,name:this.download});return this.listeners.click?.({currentTarget:this,preventDefault(){}});}
 change(){return this.listeners.change?.({currentTarget:this});}
 input(){return this.listeners.input?.({currentTarget:this});}
}
const html=readFileSync(new URL("../../docs/index.html",import.meta.url),"utf8");
const fixture=JSON.parse(readFileSync(new URL("../../docs/data/fixture.json",import.meta.url),"utf8"));
const nodes={};
for(const [,tag,id] of html.matchAll(/<(\w+)\b[^>]*\bid="([^"]+)"[^>]*>/g)){
 const n=nodes[id]=new FakeNode(tag);
 if(tag==="table")n.append(new FakeNode("tbody"));
}
for(const key of ["device-filter","trace-filter"])nodes[key].value="all";
nodes["replay-slider"].value="44";
globalThis.Node=FakeNode;
globalThis.document={getElementById:id=>nodes[id],createElement:tag=>new FakeNode(tag)};
globalThis.location={search:"?mode=local"};
globalThis.FormData=class {constructor(form){this.fields=form===nodes["scan-form"]?{start:"0",end:"1000",asof:"1030"}:{start:"30",end:"45",asof:"44",device:"sensor-001"}}get(k){return this.fields[k]}};
const fetchBlob=globalThis.fetch;
let pending=[];
let opsPending=null;
globalThis.fetch=async url=>{
 if(url==="/api/fixture-status")return {ok:true,json:async()=>({schema:"edgefleet-fixture-status-v1",synthetic:true,state:"verified_exact",committed_rows:2870})};
 if(url==="/api/operations")return opsPending?new Promise(resolve=>opsPending.push(resolve)):{ok:true,json:async()=>runtimeSnapshot()};
 if(url==="./data/fixture.json")return {ok:true,json:async()=>fixture};
 if(url.startsWith("/api/investigate?")||url.startsWith("/api/scan?")||url.startsWith("/api/label-study?"))return new Promise(resolve=>pending.push(resolve));
 throw Error("Unexpected request "+url);
};
const wait=()=>new Promise(r=>setImmediate(r));
const readDownload=async(button,name)=>{
 const previous=downloads.length;nodes[button].click();
 assert.equal(downloads.length,previous+1);
 const d=downloads.at(-1);assert.equal(d.name,name);
 const response=await fetchBlob(d.href);assert.equal(response.headers.get("content-type"),"application/json");
 return response.json();
};
// Native Node URL/Blob support verifies the actual download payload while
// the DOM adapter records the download link; no live browser claimed.


test("dashboard initial preset, device filter, replay scrub and stale local request",async()=>{
 await import("../../docs/app.js");
 await wait();
 assert.equal(nodes["view-title"].textContent,"Candidate regression");
 assert.equal(nodes.walkthrough.hidden,false);
 assert.equal(nodes["ops-routes"].querySelector("tbody").children.length,7);
 assert.equal(nodes["ops-histogram"].querySelector("tbody").children.length,9);
 assert.equal(nodes["ops-groups"].children[0].children[1].textContent,"1 / 2 active");
 assert.match(nodes["local-status"].textContent,/Exact fixture verified · 2870 committed/);
 assert.equal(nodes["decision"].dataset.state,"block");
 assert.equal(nodes["device-table"].querySelector("tbody").children.length,12);
 assert.equal(nodes["trace-table"].querySelector("tbody").children.length,35);
 nodes["device-filter"].value="candidate";nodes["device-filter"].change();
 assert.equal(nodes["device-table"].querySelector("tbody").children.length,6);
 const preset=id=>nodes.presets.children.find(x=>x.dataset.view===id);
 preset("dropout").click();
 assert.equal(nodes["trace-device"].value,"sensor-000");
 assert.equal(nodes["trace-table"].querySelector("tbody").children.length,20);
 nodes["trace-filter"].value="missing";nodes["trace-filter"].change();
 assert.equal(nodes["trace-table"].querySelector("tbody").children.length,10);
 nodes["begin-replay"].click();
 assert.equal(nodes["trace-device"].value,"sensor-001");
 assert.equal(nodes["trace-table"].querySelector("tbody").children.length,11);
 assert.equal(nodes["decision"].dataset.state,"hold");
 nodes["trace-filter"].value="delayed";nodes["trace-filter"].change();
 nodes["replay-slider"].value="60";nodes["replay-slider"].input();
 assert.equal(nodes["trace-table"].querySelector("tbody").children.length,6);
 nodes["replay-slider"].value="69";nodes["replay-slider"].input();
 assert.equal(nodes["trace-table"].querySelector("tbody").children.length,15);
 assert.equal(nodes["decision"].dataset.state,"review");
 let exported=await readDownload("download","edgefleet-synthetic-evidence.json");
 assert.equal(exported.synthetic,true);assert.equal(exported.report.window.as_of,69);
 assert.equal(exported.trace.device,"sensor-001");assert.equal(exported.trace.counts.delayed,15);
 assert.equal(exported.trace.entries.length,15); // export full selected trace, not only the visual filter
 const event={preventDefault(){},currentTarget:nodes["live-form"]};
 const req=nodes["live-form"].listeners.submit(event);
 await wait();assert.equal(pending.length,1);
 preset("degraded").click();
 const frame=fixture.replay_frames[0];
 pending.shift()({ok:true,json:async()=>({schema:"edgefleet-investigation-v1",synthetic:true,...frame})});
 await req;
 assert.equal(nodes["view-title"].textContent,"Candidate regression");
 assert.equal(nodes["decision"].dataset.state,"block");
 const req2=nodes["live-form"].listeners.submit(event);
 await wait();
 pending.shift()({ok:true,json:async()=>({schema:"edgefleet-investigation-v1",synthetic:true,...frame})});
 await req2;
 assert.equal(nodes["view-title"].textContent,"Custom local window");
 assert.equal(nodes["decision"].dataset.state,"hold");
 assert.equal(nodes["live-error"].textContent,"Local synthetic report loaded.");
 const wrongLocal=nodes["live-form"].listeners.submit(event);await wait();
 const wrongFrame=fixture.replay_frames[1];
 pending.shift()({ok:true,json:async()=>({schema:"edgefleet-investigation-v1",synthetic:true,...wrongFrame})});await wrongLocal;
 assert.match(nodes["live-error"].textContent,/Unable to query local API/);
 assert.match(nodes["window"].textContent,/receipt tick 44/);
 // A valid-shaped but false favorable report must not overwrite active state.
 const forged=nodes["live-form"].listeners.submit(event);await wait();
 const corrupt=structuredClone(frame);corrupt.report.decision.state="review";corrupt.report.decision.evidence_gaps=[];
 pending.shift()({ok:true,json:async()=>({schema:"edgefleet-investigation-v1",synthetic:true,...corrupt})});await forged;
 assert.match(nodes["live-error"].textContent,/Unable to query local API/);
 assert.equal(nodes["decision"].dataset.state,"hold");
 assert.match(nodes["window"].textContent,/receipt tick 44/);
 const edited=nodes["live-form"].listeners.submit(event);await wait();
 assert.equal(nodes.download.disabled,true);
 assert.match(nodes["report-request"].textContent,/in progress/);
 const count=downloads.length;nodes.download.click();assert.equal(downloads.length,count);
 nodes["live-form"].input();assert.match(nodes["report-request"].textContent,/Inputs changed/);
 pending.shift()({ok:true,json:async()=>({schema:"edgefleet-investigation-v1",synthetic:true,...frame})});await edited;
 assert.match(nodes["report-request"].textContent,/Inputs changed/);
 assert.equal(nodes.download.disabled,false);
 assert.equal((await readDownload("download","edgefleet-synthetic-evidence.json")).report.window.as_of,44);

 assert.equal(nodes["scan-summary"].children[0].dataset.state,"review");
 assert.equal(nodes["scan-summary"].children[1].dataset.state,"block");
 assert.equal(nodes["scan-table"].querySelector("tbody").children.length,6);
 assert.equal(nodes["scan-detail-title"].textContent,"Block · [105, 135)");
 exported=await readDownload("scan-download","edgefleet-synthetic-scan.json");
 assert.deepEqual(exported.counts,{block:6,hold:6,review:87});
 assert.equal(exported.windows.length,99);
 nodes["scan-filter"].value="hold";nodes["scan-filter"].change();
 assert.equal(nodes["scan-table"].querySelector("tbody").children.length,6);
 const first=nodes["scan-table"].querySelector("tbody").querySelectorAll("button")[0];
 first.click();assert.equal(first.attrs["aria-pressed"],"true");
 assert.match(nodes["scan-detail-title"].textContent,/Hold/);
 nodes["scan-filter"].value="all";nodes["scan-filter"].change();
 assert.equal(nodes["scan-table"].querySelector("tbody").children.length,99);
 const scan=fixture.stress_scan.result;
 const scanEvent={currentTarget:nodes["scan-form"],preventDefault(){}};
 const old=nodes["scan-form"].listeners.submit(scanEvent);await wait();
 nodes["scan-reset"].click();
 pending.shift()({ok:true,json:async()=>scan});await old;
 assert.match(nodes["scan-meta"].textContent,/separate synthetic stress scenario/);
 const fresh=nodes["scan-form"].listeners.submit(scanEvent);await wait();
 pending.shift()({ok:true,json:async()=>scan});await fresh;
 assert.match(nodes["scan-meta"].textContent,/Custom local scan/);
 assert.equal(nodes["scan-error"].textContent,"Local scan loaded.");
 const wrongScan=nodes["scan-form"].listeners.submit(scanEvent);await wait();
 const otherScan=structuredClone(scan);otherScan.window.as_of=1029;otherScan.global.window.as_of=1029;
 for(const w of otherScan.windows)w.window.as_of=1029;
 if(otherScan.worst_local)otherScan.worst_local.as_of=1029;
 pending.shift()({ok:true,json:async()=>otherScan});await wrongScan;
 assert.match(nodes["scan-error"].textContent,/Scan rejected or unavailable/);
 assert.match(nodes["scan-meta"].textContent,/cutoff 1030/);
 const scanEdit=nodes["scan-form"].listeners.submit(scanEvent);await wait();
 assert.equal(nodes["scan-download"].disabled,true);
 nodes["scan-form"].input();assert.match(nodes["scan-request"].textContent,/Inputs changed/);
 pending.shift()({ok:true,json:async()=>scan});await scanEdit;
 assert.match(nodes["scan-request"].textContent,/Inputs changed/);
 assert.equal(nodes["scan-download"].disabled,false);

 assert.equal(nodes["transport-table"].querySelector("tbody").children.length,5);
 assert.match(nodes["transport-result"].textContent,/Interrupted/);
 nodes["transport-resumed"].click();
 assert.equal(nodes["transport-table"].querySelector("tbody").children.length,9);
 assert.match(nodes["transport-result"].textContent,/Recovery verified/);
 assert.equal(nodes["transport-summary"].children[1].children[1].textContent,"590 unique rows");
 exported=await readDownload("transport-export","edgefleet-synthetic-transport-audit.json");
 assert.equal(exported.receiver_committed_rows,590);assert.equal(exported.receiver_exact,true);
 nodes["transport-interrupted"].click();
 assert.equal(nodes["transport-table"].querySelector("tbody").children.length,5);
 // Independent labels: apparently perfect candidate, missing labels, then robust regression.
 assert.equal(nodes["label-summary"].children[0].children[1].textContent,"100.0%");
 assert.equal(nodes["label-summary"].children[1].children[1].textContent,"80.0%");
 assert.equal(nodes["label-summary"].children[2].dataset.state,"hold");
 assert.equal(nodes["label-entries"].querySelector("tbody").children.length,24);
 exported=await readDownload("label-export","edgefleet-synthetic-label-study.json");
 assert.equal(exported.study.as_of,63);
 assert.equal(exported.entries.filter(e=>e.model==="candidate"&&e.status==="prediction_only").length,24);
 assert.ok(exported.entries.filter(e=>e.status==="prediction_only").every(e=>e.truth===null&&e.label_receipt===null));
 nodes["label-cutoff"].value="91";nodes["label-cutoff"].change();
 assert.equal(nodes["label-summary"].children[0].children[1].textContent,"80.0%");
 assert.equal(nodes["label-summary"].children[2].dataset.state,"block");
 assert.equal(nodes["label-entries"].querySelector("tbody").children.length,0);
 nodes["label-filter"].value="joined";nodes["label-filter"].change();
 assert.equal(nodes["label-entries"].querySelector("tbody").children.length,120);
 nodes["label-cohort"].value="all";nodes["label-cohort"].change();
 assert.equal(nodes["label-entries"].querySelector("tbody").children.length,240);
 nodes["label-cutoff"].value="63";nodes["label-cutoff"].change();
 const labelOld=nodes["label-local-load"].click();await wait();
 assert.equal(nodes["label-export"].disabled,true);
 assert.match(nodes["label-origin"].textContent,/Precomputed.*63/);
 nodes["label-cutoff"].value="91";nodes["label-cutoff"].change();
 pending.shift()({ok:true,json:async()=>fixture.label_study.frames[0]});await labelOld;
 assert.match(nodes["label-origin"].textContent,/Precomputed.*91/);
 assert.equal(nodes["label-summary"].children[2].dataset.state,"block");
 const labelFresh=nodes["label-local-load"].click();await wait();
 pending.shift()({ok:true,json:async()=>fixture.label_study.frames.at(-1)});await labelFresh;
 assert.match(nodes["label-origin"].textContent,/Local persisted.*91/);
 const labelMismatch=nodes["label-local-load"].click();await wait();
 pending.shift()({ok:true,json:async()=>fixture.label_study.frames[0]});await labelMismatch;
 assert.match(nodes["label-origin"].textContent,/Local persisted.*91/);
 assert.match(nodes["label-request"].textContent,/unavailable/);
 assert.equal(nodes["label-summary"].children[2].dataset.state,"block");
 nodes["ops-route-select"].value="ingest";nodes["ops-route-select"].change();
 assert.equal(nodes["ops-histogram"].querySelector("tbody").children[0].children[1].textContent,"0");
 // Keep the latest snapshot if refresh responses arrive out of order.
 opsPending=[];
 const slow=nodes["ops-refresh"].click();await wait();
 const fast=nodes["ops-refresh"].click();await wait();
 assert.equal(opsPending.length,2);
 const freshOps=runtimeSnapshot();freshOps.routes.scan.busy=9;
 opsPending[1]({ok:true,json:async()=>freshOps});await fast;
 opsPending[0]({ok:true,json:async()=>runtimeSnapshot()});await slow;
 let scanRow=nodes["ops-routes"].querySelector("tbody").children[2];
 assert.equal(scanRow.children[8].textContent,"9");
 const unavailable=nodes["ops-refresh"].click();await wait();
 opsPending[2]({ok:false});await unavailable;
 assert.match(nodes["ops-message"].textContent,/Any displayed snapshot is older/);
});
