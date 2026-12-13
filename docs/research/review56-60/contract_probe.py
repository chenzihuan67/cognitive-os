"""Constructed contract probes, not production scheduler or provider integration."""
import random, sqlite3, tempfile, unittest
from pathlib import Path

def eligible(d, request):
    return (d["allowed"] and d["healthy"] and d["digest"] == d["tested"]
            and request["cap"] in d["caps"]
            and (not d["remote"] or request["remote"])
            and d["cost"] <= request["budget"])

def model(**changes):
    return dict(dict(allowed=True, healthy=True, digest="v1", tested="v1",
                     caps=["text"], remote=False, cost=2), **changes)

def choose(deployments, request, proposal):
    candidates={k:v for k,v in deployments.items() if eligible(v,request)}
    if proposal not in candidates:
        return None
    return proposal

class Ledger:
    """One run per trigger; durable reconciliation gate for a simulated side effect."""
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.execute("create table if not exists jobs (id text primary key, payload text, state text, token integer, receipt text)")
        self.db.commit()
    def submit(self,id,payload):
        with self.db:
            self.db.execute("insert or ignore into jobs values(?,?,'queued',0,null)",(id,payload))
            if self.db.execute("select payload from jobs where id=?",(id,)).fetchone()[0]!=payload:
                raise ValueError("conflicting trigger")
    def claim(self,id):
        with self.db:
            r=self.db.execute("update jobs set state='running',token=token+1 where id=? and state='queued'",(id,))
            if r.rowcount!=1: return None
            return self.db.execute("select token from jobs where id=?",(id,)).fetchone()[0]
    def uncertain(self,id,token):
        with self.db:
            return self.db.execute("update jobs set state='unknown' where id=? and token=? and state='running'",(id,token)).rowcount==1
    def confirm(self,id,token,receipt):
        if not receipt: return False
        with self.db:
            return self.db.execute("update jobs set state='delivered',receipt=? where id=? and token=? and state in ('running','unknown')",(receipt,id,token)).rowcount==1
    def no_effect_confirmed(self,id,token):
        with self.db:
            return self.db.execute("update jobs set state='queued' where id=? and token=? and state='unknown'",(id,token)).rowcount==1
    def close(self): self.db.close()

class Checks(unittest.TestCase):
    def setUp(self):
        self.req=dict(cap="text",remote=False,budget=3)
    def test_valid(self): self.assertEqual(choose({"a":model()},self.req,"a"),"a")
    def test_remote(self): self.assertIsNone(choose({"a":model(remote=True)},self.req,"a"))
    def test_unapproved(self): self.assertIsNone(choose({"a":model(allowed=False)},self.req,"a"))
    def test_changed(self): self.assertIsNone(choose({"a":model(digest="v2")},self.req,"a"))
    def test_offline(self): self.assertIsNone(choose({"a":model(healthy=False)},self.req,"a"))
    def test_capability(self): self.assertIsNone(choose({"a":model(caps=["image"])},self.req,"a"))
    def test_budget(self): self.assertIsNone(choose({"a":model(cost=4)},self.req,"a"))
    def test_unknown_proposal(self): self.assertIsNone(choose({"a":model()},self.req,"other"))
    def test_restart_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"jobs.db"; l=Ledger(p)
            l.submit("trigger","x"); l.submit("trigger","x")
            with self.assertRaises(ValueError): l.submit("trigger","y")
            tok=l.claim("trigger");self.assertIsNone(l.claim("trigger"))
            self.assertTrue(l.uncertain("trigger",tok));l.close()
            l=Ledger(p);self.assertIsNone(l.claim("trigger"))
            self.assertFalse(l.confirm("trigger",tok,""))
            self.assertTrue(l.confirm("trigger",tok,"receipt-1"))
            self.assertFalse(l.confirm("trigger",tok,"receipt-1"))
            self.assertIsNone(l.claim("trigger"));l.close()
    def test_stale_worker(self):
        with tempfile.TemporaryDirectory() as d:
            l=Ledger(Path(d)/"jobs.db");l.submit("t","x")
            a=l.claim("t");l.uncertain("t",a)
            self.assertTrue(l.no_effect_confirmed("t",a));b=l.claim("t")
            self.assertGreater(b,a);self.assertFalse(l.confirm("t",a,"old"))
            self.assertTrue(l.confirm("t",b,"new"));l.close()

def routing_experiment():
    # Different task categories, deliberately different model competence.
    # Independent draws using constructed probabilities, not measured LLM results.
    rng=random.Random(56)
    names=("small","large"); cats=("routine","complex")
    costs={"small":1,"large":5}
    probs={("routine","small"):.95,("routine","large"):.97,
           ("complex","small"):.45,("complex","large"):.92}
    calibration={(c,m):sum(rng.random()<probs[c,m] for _ in range(200))/200
                 for c in cats for m in names}
    print("calibration",calibration)
    policy={c:min((m for m in names if calibration[c,m]>=.85),key=costs.get) for c in cats}
    for drift in (False,True):
        rows=[]
        for i in range(2000):
            c=cats[i%2]
            outcomes={m:rng.random()<(0.55 if drift and c=="routine" and m=="small" else probs[c,m]) for m in names}
            rows.append((c,outcomes))
        for name,select in [("always_small",lambda c:"small"),("always_large",lambda c:"large"),("calibrated",lambda c:policy[c])]:
            total=sum(o[select(c)] for c,o in rows); cost=sum(costs[select(c)] for c,o in rows)
            print(f"drift={drift} {name}: correct={total}/2000 cost={cost} (synthetic units)")
if __name__=="__main__":
    routing_experiment()
    unittest.main()
