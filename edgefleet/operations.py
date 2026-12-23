"""Bounded local admission and aggregate runtime metrics.

This is process-local software instrumentation, not simulated sensor
latency, a production rate limiter, authentication, or a security boundary.
Only fixed, known API routes and outcome categories appear in the report.
"""
from dataclasses import dataclass
from threading import Lock
from time import perf_counter_ns
from urllib.parse import parse_qsl
import re
from starlette.responses import JSONResponse
from .model import integer

# No arbitrary route names, paths, query strings, payloads or headers retained.
ROUTES={
    ("GET","/api/window"):("window","analysis"),
    ("GET","/api/investigate"):("investigate","analysis"),
    ("GET","/api/scan"):("scan","analysis"),
    ("GET","/api/label-study"):("label_study","analysis"),
    ("POST","/api/ingest"):("ingest","ingest"),
    ("GET","/api/scenario"):("scenario","status"),
    ("GET","/api/fixture-status"):("fixture_status","status"),
}
QUERY_FIELDS={
    "window":{"start","end","as_of"},
    "investigate":{"device","start","end","as_of"},
    "scan":{"start","end","as_of"},
    "label_study":{"as_of"},
    "scenario":set(),"fixture_status":set(),"ingest":set()
}
MAX_QUERY_BYTES=1024

def valid_query(route,raw):
    """Resolve one unambiguous bounded query. Never retain request strings."""
    if len(raw)>MAX_QUERY_BYTES:
        return False
    try:
        s=raw.decode("ascii")
        if re.search(r"%(?![0-9a-fA-F]{2})",s):
            return False
        pairs=parse_qsl(s,keep_blank_values=True,strict_parsing=True,
                        errors="strict",max_num_fields=4)
        keys=[key for key,_ in pairs]
        return len(keys)==len(set(keys)) and set(keys)<=QUERY_FIELDS[route]
    except (UnicodeError,ValueError):
        return False

GROUPS=("analysis","ingest","status")
OUTCOMES=("2xx","3xx","4xx","5xx","aborted")
# Non-cumulative buckets: <=1, (1,10], ..., >10000 ms.
BUCKETS_MS=(1,10,50,100,500,1000,5000,10000)
BUCKET_LABELS=tuple(f"le_{v}" if i==0 else f"gt_{BUCKETS_MS[i-1]}_le_{v}"
                    for i,v in enumerate(BUCKETS_MS))+("gt_10000",)


@dataclass(frozen=True)
class Limits:
    analysis: int=2
    ingest: int=1
    status: int=2

    def __post_init__(self):
        for group in GROUPS:
            integer(getattr(self,group),group,1,16)


class Operations:
    """Admission and completion update under one short mutex.

    Counters are fixed-cardinality and reset when the app restarts.
    Runtime histogram includes admitted completed or aborted calls only;
    busy rejects are counted separately and don't inflate work duration.
    """
    def __init__(self,limits=Limits()):
        self.limits=limits
        self._lock=Lock()
        self._active={k:0 for k in GROUPS}
        self._peak={k:0 for k in GROUPS}
        self._routes={name:{"started":0,"busy":0,"completed":0,"in_flight":0,
                            "outcomes":dict.fromkeys(OUTCOMES,0),
                            "duration_buckets":dict.fromkeys(BUCKET_LABELS,0)}
                      for name,_ in ROUTES.values()}

    def acquire(self,route,group):
        with self._lock:
            stats=self._routes[route]
            if self._active[group]>=getattr(self.limits,group):
                stats["busy"]+=1
                return False
            self._active[group]+=1
            self._peak[group]=max(self._peak[group],self._active[group])
            stats["started"]+=1
            stats["in_flight"]+=1
            return True

    def finish(self,route,group,status,elapsed_ns):
        # Aborted includes downstream exception, cancellation or response not
        # reaching its terminal body. It is not evidence of zero DB effects.
        outcome=f"{status//100}xx" if type(status) is int and 200<=status<=599 else "aborted"
        duration=max(0,elapsed_ns)/1_000_000
        bucket=next((i for i,limit in enumerate(BUCKETS_MS) if duration<=limit),len(BUCKETS_MS))
        with self._lock:
            stats=self._routes[route]
            self._active[group]-=1
            stats["in_flight"]-=1
            stats["completed"]+=1
            stats["outcomes"][outcome]+=1
            stats["duration_buckets"][BUCKET_LABELS[bucket]]+=1

    def snapshot(self):
        with self._lock:
            return {"schema":"edgefleet-operations-v1","local_runtime":True,
                    "synthetic_service":True,
                    "groups":{k:{"limit":getattr(self.limits,k),"active":self._active[k],
                                 "peak":self._peak[k]} for k in GROUPS},
                    "routes":{k:{**s,"outcomes":dict(s["outcomes"]),
                                 "duration_buckets":dict(s["duration_buckets"])}
                              for k,s in self._routes.items()},
                    "duration_bucket_labels":list(BUCKET_LABELS),
                    "duration_units":"ms"}


class AdmissionMiddleware:
    """Reject excess expensive work before handlers/body reads, no queue.

    Status/manifest use a reserved small pool so a busy analysis cannot
    starve basic diagnostics. The metrics snapshot itself uses only the
    short mutex and is excluded from metrics to avoid observer feedback.
    """
    def __init__(self,app,operations):
        self.app=app
        self.operations=operations

    async def __call__(self,scope,receive,send):
        key=ROUTES.get((scope.get("method"),scope.get("path"))) if scope.get("type")=="http" else None
        if key is None:
            await self.app(scope,receive,send)
            return
        route,group=key
        if not self.operations.acquire(route,group):
            response=JSONResponse({"error":"local_service_busy","synthetic":True},
                                  status_code=503,headers={"Retry-After":"1"})
            await response(scope,receive,send)
            return
        start=perf_counter_ns()
        status=None
        body_complete=False

        async def observed_send(message):
            nonlocal status,body_complete
            await send(message)
            if message["type"]=="http.response.start":
                status=message["status"]
            elif message["type"]=="http.response.body" and not message.get("more_body",False):
                body_complete=True
        success=False
        try:
            if not valid_query(route,scope.get("query_string",b"")):
                response=JSONResponse({"error":"invalid_or_ambiguous_query","synthetic":True},status_code=422)
                await response(scope,receive,observed_send)
            else:
                await self.app(scope,receive,observed_send)
            success=True
        finally:
            self.operations.finish(route,group,status if success and body_complete else None,
                                   perf_counter_ns()-start)
