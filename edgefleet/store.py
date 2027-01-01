"""Transactional SQLite ingestion, exact idempotency and conflicting-key rejection."""
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import json
from itertools import islice
import sqlite3
from .model import Sample, integer, MAX_TICK

class Conflict(ValueError):
    """A stable sample identity was reused with different content."""

@dataclass(frozen=True)
class BatchResult:
    inserted: int
    duplicates: int

def canonical(s: Sample) -> str:
    return json.dumps(s.to_dict(),sort_keys=True,separators=(",",":"),allow_nan=False)

class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path==":memory:" or not self.path:
            raise ValueError("a file-backed database is required")
        with closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""CREATE TABLE IF NOT EXISTS samples(
                device TEXT NOT NULL, session TEXT NOT NULL, sequence INTEGER NOT NULL,
                observed_tick INTEGER NOT NULL, received_tick INTEGER NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY(device,session,sequence)
            ) WITHOUT ROWID""")
            conn.execute("CREATE INDEX IF NOT EXISTS observed ON samples(observed_tick,device)")
            conn.execute("CREATE TABLE IF NOT EXISTS experiment(singleton INTEGER PRIMARY KEY CHECK(singleton=1), config TEXT NOT NULL)")
            conn.execute("""CREATE TABLE IF NOT EXISTS fixture_state(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                state TEXT NOT NULL CHECK(state IN ('unseeded','seeding','incomplete','verified_exact','verified_with_differences','modified')),
                verification TEXT
            )""")
            conn.execute("INSERT OR IGNORE INTO fixture_state VALUES(1,'unseeded',NULL)")

    def _connect(self):
        return sqlite3.connect(self.path,timeout=5)

    def bind_experiment(self, config):
        """Pin a validated experiment identity; do not blend synthetic runs."""
        from .scenario import Scenario
        if (type(config) is not dict or set(config)!={"schema","synthetic","seed","devices","ticks","faults"}
                or config["schema"]!="edgefleet-scenario-v1" or config["synthetic"] is not True):
            raise ValueError("invalid experiment manifest")
        scenario=Scenario(seed=config["seed"],devices=config["devices"],ticks=config["ticks"],faults=config["faults"])
        payload=json.dumps(scenario.to_dict(),sort_keys=True,separators=(",",":"),allow_nan=False)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            old=conn.execute("SELECT config FROM experiment WHERE singleton=1").fetchone()
            if old is not None:
                if old[0]!=payload:
                    raise Conflict("database belongs to a different experiment")
                return
            if conn.execute("SELECT 1 FROM samples LIMIT 1").fetchone():
                raise Conflict("cannot bind an experiment to a populated unbound database")
            conn.execute("INSERT INTO experiment VALUES(1,?)",(payload,))

    def ingest(self, rows) -> BatchResult:
        batch = list(islice(rows, 1001))
        if len(batch) > 1000:
            raise ValueError("batch exceeds 1000 samples")
        validated = []
        for obj, received in batch:
            s=Sample.parse(obj.to_dict() if isinstance(obj,Sample) else obj)
            arrival=integer(received,"received_tick",s.observed_tick,MAX_TICK)
            validated.append((s,arrival,canonical(s)))
        inserted=duplicates=0
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            # API checks the manifest before calling Store, but the persisted
            # binding is also authoritative at the transaction boundary. An
            # unbound Store is allowed for standalone low-level unit tests;
            # it cannot subsequently be bound once populated.
            bound=conn.execute("SELECT config FROM experiment WHERE singleton=1").fetchone()
            if bound is not None:
                from .analytics import Manifest
                cfg=json.loads(bound[0])
                manifest=Manifest(cfg["devices"],cfg["ticks"])
                members=manifest.members()
                if any(not manifest.matches(s,members=members) for s,_,_ in validated):
                    raise ValueError("sample inconsistent with bound experiment")
            for s,arrival,payload in validated:
                old=conn.execute("SELECT payload FROM samples WHERE device=? AND session=? AND sequence=?",s.key).fetchone()
                if old is not None:
                    if old[0] != payload:
                        raise Conflict("sample identity reused with different payload")
                    duplicates+=1
                    continue
                conn.execute("INSERT INTO samples VALUES(?,?,?,?,?,?)",(*s.key,s.observed_tick,arrival,payload))
                inserted+=1
            if inserted:
                # A new accepted record after an exact verification makes
                # that verification stale. Update in the same transaction.
                conn.execute("""UPDATE fixture_state SET state='modified',verification=NULL
                    WHERE singleton=1 AND state IN ('verified_exact','verified_with_differences')""")
        return BatchResult(inserted,duplicates)

    def begin_seed(self):
        """Durably record intent before any of the fixture batches are written."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE fixture_state SET state='seeding',verification=NULL WHERE singleton=1")

    def mark_seed_failed(self):
        """Do not clobber a successful concurrent verification."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE fixture_state SET state='incomplete',verification=NULL WHERE singleton=1 AND state='seeding'")

    def verify_fixture(self):
        """Compare actual identities, bodies, indexed ticks and first receipts.

        This is an exact check against the deterministic current fixture, not
        a claim that the underlying database has never been edited externally.
        The verification and marker commit are one SQLite writer transaction.
        """
        # The oracle comes from the bound deterministic scenario, never an
        # arbitrary caller-supplied list that could mislabel a partial store
        # as "verified exact". Build outside the writer transaction to keep
        # the read/compare marker transaction as short as practical.
        from .scenario import Scenario
        from .simulator import generate
        with closing(self._connect()) as conn:
            binding=conn.execute("SELECT config FROM experiment WHERE singleton=1").fetchone()
        if binding is None:
            raise ValueError("cannot verify an unbound experiment")
        cfg=json.loads(binding[0])
        scenario=Scenario(seed=cfg["seed"],devices=cfg["devices"],ticks=cfg["ticks"],faults=cfg["faults"])
        expected={}
        for entry in generate(seed=scenario.seed,devices=scenario.devices,ticks=scenario.ticks,fault=scenario.faults):
            expected.setdefault(entry.sample.key,(entry.sample,entry.received_tick))
        expected_rows=len(expected)
        extra=payload_diff=receipt_diff=matching=0
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT config FROM experiment WHERE singleton=1").fetchone()!=binding:
                raise Conflict("experiment changed during fixture verification")
            for device,session,sequence,observed,receipt,payload in conn.execute(
                    "SELECT device,session,sequence,observed_tick,received_tick,payload FROM samples"):
                entry=expected.pop((device,session,sequence),None)
                if entry is None:
                    extra+=1
                    continue
                sample,first=entry
                # The denormalized observation tick drives window_snapshot's
                # SQL filter. Matching the JSON alone would falsely certify
                # a row moved out of its true observation window.
                body_ok=payload==canonical(sample) and observed==sample.observed_tick
                receipt_ok=receipt==first
                payload_diff+=not body_ok
                receipt_diff+=not receipt_ok
                matching+=body_ok and receipt_ok
            result={"expected_rows":expected_rows,"exact_rows":matching,
                    "missing_rows":len(expected),"extra_rows":extra,
                    "payload_mismatches":payload_diff,"receipt_mismatches":receipt_diff}
            state="verified_exact" if matching==expected_rows and not extra else "verified_with_differences"
            conn.execute("UPDATE fixture_state SET state=?,verification=? WHERE singleton=1",
                         (state,json.dumps(result,sort_keys=True,separators=(",",":"))))
        return result

    def fixture_status(self):
        """Marker and committed row count from one read transaction."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN")
            state,verification=conn.execute("SELECT state,verification FROM fixture_state WHERE singleton=1").fetchone()
            rows=conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        return {"schema":"edgefleet-fixture-status-v1","synthetic":True,"state":state,
                "committed_rows":rows,"verification":json.loads(verification) if verification else None}

    @staticmethod
    def _decode_rows(rows):
        return [(Sample.parse(json.loads(payload)),received) for payload,received in rows]

    def snapshot(self):
        with closing(self._connect()) as conn:
            rows=conn.execute("SELECT payload, received_tick FROM samples ORDER BY observed_tick,device,session,sequence").fetchall()
        return self._decode_rows(rows)

    def window_snapshot(self,start,end,as_of):
        """Use one indexed, consistent read with the observation and receipt bounds."""
        integer(start,"start",0,MAX_TICK-1)
        integer(end,"end",start+1,MAX_TICK)
        integer(as_of,"as_of",end-1,MAX_TICK)
        with closing(self._connect()) as conn:
            rows=conn.execute("""SELECT payload, received_tick FROM samples
                WHERE observed_tick>=? AND observed_tick<? AND received_tick<=?
                ORDER BY observed_tick,device,session,sequence""",(start,end,as_of)).fetchall()
        return self._decode_rows(rows)
