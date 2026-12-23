"""Independent, persisted synthetic prediction and delayed-label event study.

This is separate from the v1 telemetry fixture (which includes fictional
truth in each sample). No real model or labeler, no external services.
"""
from contextlib import closing
from dataclasses import dataclass
from fractions import Fraction
from itertools import islice
from collections import Counter
import sqlite3
from pathlib import Path
from .model import LABELS,VERSIONS,MAX_TICK,integer,number
from .store import Conflict

DEVICES=4
TICKS=60
SESSION="label-study-a"
STUDY_SCHEMA="edgefleet-label-study-v1"
MAX_EVENTS=1000
MEMBERS={f"sensor-{i:03}":VERSIONS[i%2] for i in range(DEVICES)}
MIN_PAIRS=60
MIN_PER_CLASS=10
MIN_JOIN_COVERAGE=Fraction(95,100)
MAX_MIX_SHIFT=Fraction(15,100)
MAX_DROP=Fraction(5,100)

@dataclass(frozen=True,slots=True)
class Prediction:
    device: str
    sequence: int
    prediction: str
    confidence: float
    received_tick: int

@dataclass(frozen=True,slots=True)
class Label:
    device: str
    sequence: int
    truth: str
    received_tick: int

def validated(event):
    # Exact typed event variants. Prediction has no truth, label has no
    # prediction. Both carry independently accepted receipt times.
    if type(event) not in (Prediction,Label):raise ValueError("unexpected event type")
    if type(event.device) is not str or event.device not in MEMBERS:raise ValueError("unknown device")
    tick=integer(event.sequence,"sequence",0,TICKS-1)
    receipt=integer(event.received_tick,"receipt",tick,MAX_TICK)
    if type(event) is Prediction:
        if type(event.prediction) is not str or event.prediction not in LABELS:raise ValueError("invalid prediction")
        return Prediction(event.device,tick,event.prediction,number(event.confidence,"confidence",0,1),receipt)
    if type(event.truth) is not str or event.truth not in LABELS:raise ValueError("invalid truth")
    return Label(event.device,tick,event.truth,receipt)

class LabelStore:
    """Dedicated named tables in the same local SQLite database, v1 untouched.

    One expected identity per device and sequence in fixed study session.
    Neither stream requires the other to be present first. A single SQLite
    write transaction handles mixed batches; replays preserve first receipt.
    """
    def __init__(self,path):
        if str(path)==":memory:" or not str(path):raise ValueError("a file-backed database is required")
        self.path=str(Path(path))
        with closing(self.connect()) as c,c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("""CREATE TABLE IF NOT EXISTS label_study_predictions(
                device TEXT NOT NULL,sequence INTEGER NOT NULL,prediction TEXT NOT NULL,
                confidence REAL NOT NULL,receipt INTEGER NOT NULL,
                PRIMARY KEY(device,sequence)) WITHOUT ROWID""")
            c.execute("""CREATE TABLE IF NOT EXISTS label_study_truth(
                device TEXT NOT NULL,sequence INTEGER NOT NULL,truth TEXT NOT NULL,
                receipt INTEGER NOT NULL,PRIMARY KEY(device,sequence)) WITHOUT ROWID""")
    def connect(self):
        return sqlite3.connect(self.path,timeout=5)
    def ingest(self,events):
        pending=list(islice(events,MAX_EVENTS+1))
        if len(pending)>MAX_EVENTS:raise ValueError("label-study batch exceeds budget")
        events=[validated(e) for e in pending]
        result={k:0 for k in ("prediction_inserted","prediction_duplicates","label_inserted","label_duplicates")}
        with closing(self.connect()) as c,c:
            c.execute("BEGIN IMMEDIATE")
            for e in events:
                key=(e.device,e.sequence)
                if type(e) is Prediction:
                    kind="prediction";body=(e.prediction,e.confidence)
                    old=c.execute("SELECT prediction,confidence FROM label_study_predictions WHERE device=? AND sequence=?",key).fetchone()
                    if old is None:c.execute("INSERT INTO label_study_predictions VALUES(?,?,?,?,?)",(*key,*body,e.received_tick))
                else:
                    kind="label";body=(e.truth,)
                    old=c.execute("SELECT truth FROM label_study_truth WHERE device=? AND sequence=?",key).fetchone()
                    if old is None:c.execute("INSERT INTO label_study_truth VALUES(?,?,?,?)",(*key,*body,e.received_tick))
                if old is not None and old!=body:
                    raise Conflict(f"conflicting {kind} identity")
                result[kind+("_duplicates" if old is not None else "_inserted")]+=1
        return result
    def visible(self,as_of):
        integer(as_of,"as_of",TICKS-1,MAX_TICK)
        # Two selects in one read transaction; both streams have one cutoff.
        # Unlike a post-hoc filter of eventual labels, the SQL rows do not
        # contain future truth/receipt data at all.
        with closing(self.connect()) as c,c:
            c.execute("BEGIN")
            p=c.execute("SELECT device,sequence,prediction,confidence,receipt FROM label_study_predictions WHERE receipt<=? ORDER BY device,sequence LIMIT ?",(as_of,DEVICES*TICKS+1)).fetchall()
            y=c.execute("SELECT device,sequence,truth,receipt FROM label_study_truth WHERE receipt<=? ORDER BY device,sequence LIMIT ?",(as_of,DEVICES*TICKS+1)).fetchall()
        if len(p)>DEVICES*TICKS or len(y)>DEVICES*TICKS:raise ValueError("label-study snapshot exceeds fixed key budget")
        return [validated(Prediction(*x)) for x in p],[validated(Label(*x)) for x in y]
    def counts(self):
        with closing(self.connect()) as c,c:
            c.execute("BEGIN")
            return {"predictions":c.execute("SELECT COUNT(*) FROM label_study_predictions").fetchone()[0],
                    "labels":c.execute("SELECT COUNT(*) FROM label_study_truth").fetchone()[0]}

def generate_study():
    """Deliberate informative label delay: candidate errors arrive last.

    The fault is injected by the simulator; it does not imply that an
    operational label service knows whether predictions are correct early.
    """
    events=[]
    for d,device in enumerate(MEMBERS):
        for t in range(TICKS):
            truth=LABELS[(t+d)%3]
            wrong=(t%5==0 if d%2 else t%20==0)
            prediction=LABELS[(LABELS.index(truth)+1)%3] if wrong else truth
            # Confidence is invented, not a calibrated probability.
            confidence=.95 if wrong and d%2 else .85
            events.append(Prediction(device,t,prediction,confidence,t+(t%4==0)))
            # Candidate errors arrive in 12 later groups, two per group.
            label_receipt=80+t//5 if wrong and d%2 else t+2
            events.append(Label(device,t,truth,label_receipt))
    return sorted(events,key=lambda e:(e.received_tick,e.device,e.sequence,type(e).__name__))

def seed_study(store):
    return store.ingest(generate_study())

def report(store,as_of):
    """Join only visible records and conservatively bound unknown correctness.

    The denominator is expected observations, not just the labelled subset.
    Bounds assume every unmatched expected key could be correct or incorrect;
    they are deterministic worst/best-case bounds, not confidence intervals.
    """
    integer(as_of,"as_of",TICKS-1,MAX_TICK)
    predictions,labels=store.visible(as_of)
    p={(e.device,e.sequence):e for e in predictions}
    y={(e.device,e.sequence):e for e in labels}
    if len(p)!=len(predictions) or len(y)!=len(labels):raise ValueError("duplicate event identity")
    devices=[]
    grouped={v:[] for v in VERSIONS}
    entries=[]
    for device,model in MEMBERS.items():
        counts=Counter()
        for t in range(TICKS):
            pair=(device,t);prediction=p.get(pair);label=y.get(pair)
            status="joined" if prediction and label else "prediction_only" if prediction else "label_only" if label else "neither"
            counts[status]+=1
            if status=="joined":
                grouped[model].append((prediction,label))
            # Never expose not-yet-arrived values or future receipt times.
            entries.append({"device":device,"model":model,"sequence":t,
                            "status":status,
                            "prediction":prediction.prediction if prediction else None,
                            "confidence":prediction.confidence if prediction else None,
                            "prediction_receipt":prediction.received_tick if prediction else None,
                            "truth":label.truth if label else None,
                            "label_receipt":label.received_tick if label else None})
        devices.append({"device":device,"model":model,"expected":TICKS,
                        **{k:counts[k] for k in ("joined","prediction_only","label_only","neither")}})
    cohorts={}
    bounds={}
    for model,joined in grouped.items():
        devs=[d for d in devices if d["model"]==model]
        sums={k:sum(d[k] for d in devs) for k in ("expected","joined","prediction_only","label_only","neither")}
        expected=sums["expected"];n=sums["joined"]
        correct=sum(p.prediction==y.truth for p,y in joined)
        support=Counter(y.truth for _,y in joined)
        hits=Counter(y.truth for p,y in joined if p.prediction==y.truth)
        unknown=expected-n
        lower=Fraction(correct,expected);upper=Fraction(correct+unknown,expected)
        bounds[model]=(lower,upper)
        cohorts[model]={**sums,"visible_predictions":sums["joined"]+sums["prediction_only"],
                        "visible_labels":sums["joined"]+sums["label_only"],
                        "correct":correct,"wrong":n-correct,"unknown_expected":unknown,
                        "observed_accuracy":correct/n if n else None,
                        "prediction_coverage":(n+sums["prediction_only"])/expected,
                        "label_coverage":(n+sums["label_only"])/expected,
                        "join_coverage":n/expected,
                        "min_device_join_coverage":min(d["joined"]/d["expected"] for d in devs),
                        "expected_correctness_bounds":{"lower":float(lower),"upper":float(upper)},
                        "class_support":{k:support[k] for k in LABELS},
                        "class_accuracy":{k:hits[k]/support[k] if support[k] else None for k in LABELS},
                        "confusion":{truth:{label:sum(y.truth==truth and p.prediction==label for p,y in joined) for label in LABELS} for truth in LABELS},
                        "high_confidence_wrong":sum(p.confidence>=.9 and p.prediction!=y.truth for p,y in joined)}
    a,b=(cohorts[v] for v in VERSIONS)
    low=bounds["baseline"][0]-bounds["candidate"][1]
    high=bounds["baseline"][1]-bounds["candidate"][0]
    mix=None
    if a["joined"] and b["joined"]:
        mix=sum(abs(Fraction(a["class_support"][k],a["joined"])-Fraction(b["class_support"][k],b["joined"])) for k in LABELS)/2
    gaps=[]
    for model,c in cohorts.items():
        if c["visible_predictions"]<c["expected"]*MIN_JOIN_COVERAGE:gaps.append(model+"_prediction_coverage")
        if c["visible_labels"]<c["expected"]*MIN_JOIN_COVERAGE:gaps.append(model+"_label_coverage")
        if min(Fraction(d["joined"],d["expected"]) for d in devices if d["model"]==model)<MIN_JOIN_COVERAGE:gaps.append(model+"_device_join_coverage")
        if c["joined"]<MIN_PAIRS:gaps.append(model+"_joined_count")
        if min(c["class_support"].values())<MIN_PER_CLASS:gaps.append(model+"_class_support")
    if mix is None or mix>MAX_MIX_SHIFT:gaps.append("joined_class_mix_incomparable")
    signal="robust_regression" if low>MAX_DROP else "possible_regression" if high>MAX_DROP else "no_threshold_violation_within_bounds"
    state="hold" if gaps or signal=="possible_regression" else "block" if signal=="robust_regression" else "review"
    if signal=="possible_regression":gaps.append("accuracy_bounds_cross_threshold")
    observed_drop=(a["observed_accuracy"]-b["observed_accuracy"] if a["observed_accuracy"] is not None and b["observed_accuracy"] is not None else None)
    return {"schema":STUDY_SCHEMA,"synthetic":True,
            "study":{"devices":DEVICES,"ticks":TICKS,"session":SESSION,"start":0,"end_exclusive":TICKS,
                     "as_of":as_of,"method":"independent prediction and truth receipt with fixed expected keys"},
            "policy":{"min_join_coverage":float(MIN_JOIN_COVERAGE),"min_joined_count":MIN_PAIRS,
                      "min_per_class":MIN_PER_CLASS,"max_class_mix_shift":float(MAX_MIX_SHIFT),
                      "max_accuracy_drop":float(MAX_DROP),"high_confidence_threshold":.9},
            "devices":devices,"cohorts":cohorts,
            "comparison":{"observed_accuracy_drop":observed_drop,
                          "expected_correctness_drop_bounds":{"lower":float(low),"upper":float(high)},
                          "joined_class_mix_total_variation":None if mix is None else float(mix),
                          "signal":signal},
            "decision":{"state":state,"evidence_gaps":gaps,"advisory_only":True},
            "entries":entries}

def main():
    import argparse,json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",default="label-study.sqlite")
    parser.add_argument("--as-of",type=int,default=63)
    args=parser.parse_args()
    store=LabelStore(args.db)
    result=seed_study(store)
    print(json.dumps({"seed":result,"report":report(store,args.as_of)},indent=2,allow_nan=False))

if __name__=="__main__":main()
