// Handwritten local counters, used only for DOM/contract tests, not static demo.
export function runtimeSnapshot(){
 const routes={};
 const duration_bucket_labels=["le_1","gt_1_le_10","gt_10_le_50","gt_50_le_100","gt_100_le_500",
  "gt_500_le_1000","gt_1000_le_5000","gt_5000_le_10000","gt_10000"];
 for(const name of ["window","investigate","scan","label_study","ingest","scenario","fixture_status"]){
  routes[name]={started:0,busy:0,completed:0,in_flight:0,
   outcomes:{"2xx":0,"3xx":0,"4xx":0,"5xx":0,aborted:0},
   duration_buckets:Object.fromEntries(duration_bucket_labels.map(k=>[k,0]))};
 }
 Object.assign(routes.scan,{started:3,completed:2,in_flight:1,busy:4});
 routes.scan.outcomes["2xx"]=1;routes.scan.outcomes.aborted=1;
 routes.scan.duration_buckets.gt_50_le_100=1;routes.scan.duration_buckets.gt_100_le_500=1;
 return {schema:"edgefleet-operations-v1",local_runtime:true,synthetic_service:true,
  groups:{analysis:{active:1,peak:2,limit:2},ingest:{active:0,peak:0,limit:1},status:{active:0,peak:0,limit:2}},
  routes,duration_bucket_labels,duration_units:"ms"};
}
