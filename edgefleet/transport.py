"""Durable synthetic client outbox exercised through the local ASGI application.

The attempt journal is separate from the receiver database. A client may lose
an acknowledgement after the receiver commits. An unacknowledged attempt is
therefore NOT evidence of zero or one committed effects. Only the stable
sample identities and the receiver's atomic transaction make replay safe.
No sockets, real devices, external endpoints or timing claims are involved.
"""
import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from .model import integer
from .scenario import Scenario
from .simulator import generate
from .wire import encode, MAX_BYTES, MAX_ROWS

MAX_ATTEMPTS = 4
MAX_BATCHES = 1024
RETRYABLE = {429, 502, 503, 504}


@dataclass(frozen=True)
class Batch:
    index: int
    count: int
    payload: bytes

    @property
    def digest(self):
        return hashlib.sha256(self.payload).hexdigest()


def plan(scenario: Scenario, batch_size=128):
    integer(batch_size, "batch_size", 1, MAX_ROWS)
    rows = [(x.sample,x.received_tick) for x in generate(
        seed=scenario.seed, devices=scenario.devices, ticks=scenario.ticks,
        fault=scenario.faults)]
    if (len(rows)+batch_size-1)//batch_size>MAX_BATCHES:
        raise ValueError("transport plan exceeds 1024 batches; enlarge batch size")
    batches = []
    for offset in range(0,len(rows),batch_size):
        block=rows[offset:offset+batch_size]
        body=encode(block)
        if len(body)>MAX_BYTES:
            raise ValueError("encoded batch exceeds wire budget")
        batches.append(Batch(len(batches),len(block),body))
    return rows, batches


class RetryableLoss(Exception):
    """Controlled fault in the test adapter, not a diagnosis of a real network."""


class Journal:
    """One local runner per journal; persist before calling the receiver.

    A new runner opens the exact same plan. Unfinished attempts are ambiguous
    rather than silently treated as not sent. A bounded attempt budget is
    cumulative across restarts. No automatic retry of a permanent rejection.
    """
    def __init__(self, path, batches):
        self.path=str(path)
        self.batches=batches
        plan_id=hashlib.sha256(json.dumps(
            [(b.index,b.count,b.digest) for b in batches],
            separators=(",",":")).encode()).hexdigest()
        with closing(self.connect()) as c, c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("BEGIN IMMEDIATE")
            c.execute("CREATE TABLE IF NOT EXISTS plan(singleton INTEGER PRIMARY KEY CHECK(singleton=1), digest TEXT NOT NULL)")
            c.execute("""CREATE TABLE IF NOT EXISTS attempts(
                batch INTEGER NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL,
                status INTEGER, inserted INTEGER, duplicates INTEGER,
                PRIMARY KEY(batch,attempt)) WITHOUT ROWID""")
            prior=c.execute("SELECT digest FROM plan").fetchone()
            if prior and prior[0]!=plan_id:
                raise ValueError("journal belongs to a different transport plan")
            c.execute("INSERT OR IGNORE INTO plan VALUES(1,?)",(plan_id,))
            self.plan_id=plan_id

    def connect(self):
        return sqlite3.connect(self.path,timeout=5)

    @contextmanager
    def runner(self):
        """SQLite writer lock in a separate file, released on process exit."""
        with closing(sqlite3.connect(self.path+".runner.sqlite",timeout=0)) as lock:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                raise ValueError("transport journal already in use or unavailable") from exc
            try:
                yield
            finally:
                lock.rollback()

    def begin(self,index):
        """Return the next attempt, or a terminal disposition."""
        with closing(self.connect()) as c,c:
            c.execute("BEGIN IMMEDIATE")
            last=c.execute("""SELECT attempt,state FROM attempts
                WHERE batch=? ORDER BY attempt DESC LIMIT 1""",(index,)).fetchone()
            n,state=last if last else (0,None)
            if state in ("acknowledged","rejected","invalid_response"):
                return state,n
            if state=="sending":
                c.execute("""UPDATE attempts SET state='unknown_after_restart'
                    WHERE batch=? AND attempt=?""",(index,n))
            if n>=MAX_ATTEMPTS:
                return "exhausted",n
            c.execute("INSERT INTO attempts VALUES(?,?,'sending',NULL,NULL,NULL)",(index,n+1))
            return "sending",n+1

    def finish(self,index,n,state,status=None,inserted=None,duplicates=None):
        with closing(self.connect()) as c,c:
            changed=c.execute("""UPDATE attempts SET state=?,status=?,inserted=?,duplicates=?
                WHERE batch=? AND attempt=? AND state='sending'""",
                (state,status,inserted,duplicates,index,n)).rowcount
            if changed!=1:
                raise ValueError("attempt is no longer active")

    def report(self):
        with closing(self.connect()) as c:
            c.execute("BEGIN")
            raw=c.execute("""SELECT batch,attempt,state,status,inserted,duplicates
                FROM attempts ORDER BY batch,attempt""").fetchall()
        keys=("batch","attempt","state","status","inserted","duplicates")
        entries=[dict(zip(keys,x)) for x in raw]
        acks=[x for x in entries if x["state"]=="acknowledged"]
        return {"schema":"edgefleet-transport-audit-v1","synthetic":True,
                "plan_sha256":self.plan_id,"batch_count":len(self.batches),
                "planned_deliveries":sum(x.count for x in self.batches),
                "acknowledged_batches":len(acks),"attempt_count":len(entries),
                "uncertain_attempts":sum(x["state"] in (
                    "sending","uncertain_loss","unknown_after_restart","invalid_response",
                    "retryable_response") for x in entries),
                "acknowledged_inserted":sum(x["inserted"] for x in acks),
                "acknowledged_duplicates":sum(x["duplicates"] for x in acks),
                "attempts":entries}


def acknowledgement(response,batch):
    """Reject a malformed success reply; don't misclassify it as an ack."""
    if response.status_code!=200:
        raise ValueError("not a success reply")
    obj=response.json()
    if (type(obj) is not dict or set(obj)!={"schema","synthetic","inserted","duplicates"}
        or obj["schema"]!="edgefleet-ingest-result-v1" or obj["synthetic"] is not True):
        raise ValueError("wrong response envelope")
    a=integer(obj["inserted"],"inserted",0,batch.count)
    b=integer(obj["duplicates"],"duplicates",0,batch.count)
    if a+b!=batch.count:
        raise ValueError("inconsistent acknowledgement counts")
    return a,b


def deliver(journal,send):
    """Send immutable batches in order; stop on terminal/ambiguous exhaustion.

    send(batch,attempt) returns an HTTP-style response from the ASGI adapter.
    Other exceptions (including a deliberate process-stop simulation) leave
    the current attempt in 'sending' for recovery on the next invocation.
    """
    with journal.runner():
        return _deliver_locked(journal,send)


def _deliver_locked(journal,send):
    for batch in journal.batches:
        while True:
            state,n=journal.begin(batch.index)
            if state=="acknowledged":
                break
            if state!="sending":
                return state
            try:
                response=send(batch,n)
            except RetryableLoss:
                journal.finish(batch.index,n,"uncertain_loss")
                continue
            status=response.status_code
            if status in RETRYABLE:
                journal.finish(batch.index,n,"retryable_response",status)
                continue
            if status!=200:
                journal.finish(batch.index,n,"rejected",status)
                return "rejected"
            try:
                a,b=acknowledgement(response,batch)
            except (ValueError,TypeError,KeyError):
                journal.finish(batch.index,n,"invalid_response",status)
                return "invalid_response"
            journal.finish(batch.index,n,"acknowledged",status,a,b)
            break
    return "all_acknowledged"


class SimulatedInterruption(Exception):
    """Deliberate stop between commit and client acknowledgement."""


def local_experiment(store,scenario,journal_path,batch_size=128,interrupt=False):
    """Run real ASGI request parsing, app handler and SQLite transaction.

    Inject one drop before send and one dropped response after commit on the
    first two batches. When requested, stop the third batch after commit but
    before acknowledgement. The same journal resumes deterministically.
    """
    from fastapi.testclient import TestClient
    from .api import create_app
    if Path(store.path).resolve() in (Path(journal_path).resolve(),Path(str(journal_path)+".runner.sqlite").resolve()):
        raise ValueError("client journal must be separate from receiver store")
    rows,batches=plan(scenario,batch_size)
    del rows  # receiver regenerates the independent bound fixture
    if len(batches)<3:
        raise ValueError("fault demonstration requires at least three batches")
    journal=Journal(journal_path,batches)
    with TestClient(create_app(store,scenario),base_url="http://127.0.0.1:8765") as client:
        def send(batch,n):
            if batch.index==0 and n==1:
                raise RetryableLoss("simulated drop before send")
            response=client.post("/api/ingest",content=batch.payload,
                                 headers={"Content-Type":"application/json"})
            if response.status_code==200 and batch.index==1 and n==1:
                raise RetryableLoss("simulated lost response after commit")
            if response.status_code==200 and batch.index==2 and n==1 and interrupt:
                raise SimulatedInterruption()
            return response
        try:
            result=deliver(journal,send)
        except SimulatedInterruption:
            result="interrupted"
        fixture=store.verify_fixture() if result=="all_acknowledged" else None
        exact=(fixture is not None and fixture["exact_rows"]==fixture["expected_rows"]
               and not fixture["extra_rows"])
        return {**journal.report(),"result":result,
                "receiver_committed_rows":store.fixture_status()["committed_rows"],
                "receiver_verification":fixture,"receiver_exact":exact}
