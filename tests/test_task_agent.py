from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import file_cli, knowledge_index as index, task_agent as agent
from cognitive_os.vault_candidate import Vault, hashfile

try:
    HAS_GRAPH = find_spec("langgraph.checkpoint.sqlite") is not None
except ModuleNotFoundError:
    HAS_GRAPH = False


def search(name, literal, depends=()):
    return {"id":name,"kind":"search","depends":list(depends),"args":{"literal":literal}}


def table(name, key, depends=(), aliases=("f1",)):
    return {"id":name,"kind":"table","depends":list(depends),"args":{
        "tables":[{"file":a,"sheet":None} for a in aliases],"key_column":"item","key":key,"value_column":"amount"}}


def compare(name,left,right):
    return {"id":name,"kind":"compare","depends":[left,right],"args":{"left":left,"right":right}}


def setup(root):
    file_cli.create(root)
    index.initialize(root)
    occurrences=[]
    with closing(Vault(root/"vault")) as vault:
        for batch, content in (("a","item,amount\nORCHID,41\nMAPLE,41\n"),
                               ("b","item,amount\nORCHID,42\n")):
            source=root/"inbox"/(batch+".csv")
            source.write_text(content,encoding="utf8")
            vault.ingest(batch,"owner",source)
            occ=vault.manifest(batch)[0]["entries"][0]["occurrence"]
            occurrences.append(occ)
            index.add(root,batch,occ)
    agent.initialize(root)
    return occurrences


class TaskValidation(unittest.TestCase):
    def test_dag_and_limits(self):
        occ=["a:1"]
        tasks=[compare("c","a","b"),table("a","A"),table("b","B")]
        self.assertEqual([t["id"] for t in agent.validate_tasks(tasks,occ)],["a","b","c"])
        for bad in ([search("a","a",["b"]),search("b","b",["a"])],
                    [search("a","a",["b"])], [search("a","a"),search("a","b")],
                    [table("a","x",aliases=("f2",))], [search("a","a"),compare("b","a","a")],
                    [{"id":"a","kind":"shell","depends":[],"args":{}}],
                    [search("a","a")|{"args":{"literal":"x","path":"secret"}}],
                    [search("a"+str(i),"x") for i in range(33)]):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                agent.validate_tasks(bad,occ)


@unittest.skipUnless(HAS_GRAPH,"optional LangGraph checkpoint")
class TaskIntegration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"butler-files-lab-task"
        self.occ=setup(self.root)
        self.before=hashfile(self.root/"vault"/"vault.db")

    def create(self,tasks):
        r=agent.create(self.root,self.occ,tasks)
        return (self.root,r["id"],r["plan_sha256"])

    def complete(self,p):
        return agent.advance(*p)

    def test_dependency_review_publish_revoke(self):
        p=self.create([compare("equal","left","right"),table("left","ORCHID",["locate"]),
                       search("locate","ORCHID"),table("right","MAPLE",["locate"])])
        self.assertEqual(agent.advance(*p,quantum=1)["completed"],1)
        with self.assertRaises(ValueError):
            agent.preview(*p)
        end=self.complete(p)
        self.assertEqual(end["phase"],"ready")
        self.assertEqual([x["id"] for x in end["results"]],["locate","left","right","equal"])
        r=agent.preview(*p)
        self.assertTrue(r["evidence"][-1]["equal"])
        self.assertTrue(r["manifest"]["publishable"])
        for action in (agent.publish,agent.published):
            with self.assertRaises(ValueError):
                action(*p)
        with self.assertRaises(ValueError):
            agent.approve(*p,"0"*64)
        self.assertEqual(agent.approve(*p,r["approval_binding"])["phase"],"approved")
        self.assertEqual(agent.approve(*p,r["approval_binding"])["phase"],"approved")
        self.assertTrue(agent.publish(*p)["changed"])
        self.assertFalse(agent.publish(*p)["changed"])
        self.assertEqual(agent.published(*p),r)
        self.assertEqual(agent.withdraw(*p)["phase"],"revoked")
        self.assertEqual(agent.withdraw(*p)["phase"],"revoked")
        for action in (agent.preview,agent.published,agent.publish,agent.advance):
            with self.assertRaises(ValueError):
                action(*p)
        self.assertEqual(hashfile(self.root/"vault"/"vault.db"),self.before)

    def test_conflict_unresolved_blocks_dependents_not_independent(self):
        p=self.create([table("conflict","ORCHID",aliases=("f1","f2")),
                       table("child","ORCHID",["conflict"]),search("missing","ZZZZ"),
                       search("dependent","ORCHID",["missing"]),table("independent","MAPLE")])
        end=self.complete(p)
        self.assertEqual([r["status"] for r in end["results"]],["conflict","blocked","unresolved","blocked","found"])
        r=agent.preview(*p)
        self.assertFalse(r["manifest"]["publishable"])
        with self.assertRaises(ValueError):
            agent.approve(*p,r["approval_binding"])
        self.assertEqual(agent.withdraw(*p)["phase"],"cancelled")

    def test_revoked_source_disables_published_receipt(self):
        p=self.create([table("left","ORCHID")])
        self.complete(p)
        r=agent.preview(*p)
        agent.approve(*p,r["approval_binding"])
        agent.publish(*p)
        with closing(Vault(self.root/"vault")) as v:
            v.withdraw("a")
        for action in (agent.preview,agent.published,agent.publish):
            with self.assertRaisesRegex(ValueError,"source/catalog changed"):
                action(*p)
        self.assertEqual(agent.withdraw(*p)["phase"],"revoked")

    def test_effect_rollback_and_idempotency(self):
        p=self.create([table("left","ORCHID")])
        self.complete(p)
        r=agent.preview(*p)
        agent.approve(*p,r["approval_binding"])
        path=self.root/agent.PARENT/p[1]/"effect.sqlite3"
        with self.assertRaises(RuntimeError),agent.ledger(path.parent,p[2]) as (db,phase,*_):
            self.assertEqual(phase,"approved")
            db.execute("UPDATE effect SET phase='published' WHERE id=1")
            raise RuntimeError("injected before commit")
        self.assertTrue(agent.publish(*p)["changed"])
        self.assertFalse(agent.publish(*p)["changed"])
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*),phase FROM effect").fetchone(),(1,"published"))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(),("ok",))

    def test_checkpoint_replay_tampering_and_scope(self):
        p=self.create([table("left","ORCHID")])
        self.complete(p)
        with patch.object(agent,"execute",return_value={"status":"found","forged":True}):
            with self.assertRaisesRegex(ValueError,"evidence changed"):
                agent.preview(*p)
        with self.assertRaises(ValueError):
            agent.preview(p[0],p[1],"0"*64)
        r=agent.preview(*p)
        agent.approve(*p,r["approval_binding"])
        with patch.object(agent,"execute",return_value={"status":"found","forged":True}):
            with self.assertRaises(ValueError):
                agent.publish(*p)
        self.assertTrue(agent.publish(*p)["changed"])

    @unittest.skipUnless(find_spec("pdfplumber") and find_spec("pypdf"),"optional geometry")
    def test_integrated_rotated_pdf_csv_and_effect(self):
        from test_file_layout import make_pdf
        source=self.root/"inbox"/"rotated.pdf"
        make_pdf(source,rotation=270)
        with closing(Vault(self.root/"vault")) as v:
            v.ingest("pdf","owner",source)
            occurrence=v.manifest("pdf")[0]["entries"][0]["occurrence"]
        self.occ.append(occurrence)
        index.add(self.root,"pdf",occurrence)
        p=self.create([table("csv","ORCHID"),
                       {"id":"pdf","kind":"pdf_table","depends":[],"args":{
                           "file":"f3","page":1,"mode":"upright","region":None,"table":1,
                           "key_column":"item","key":"ORCHID","value_column":"amount"}},
                       compare("agree","csv","pdf")])
        self.complete(p)
        r=agent.preview(*p)
        self.assertTrue(r["evidence"][-1]["equal"])
        self.assertEqual(r["evidence"][1]["receipt"]["source_display_rotation"],270)
        self.assertFalse(r["evidence"][1]["claim_truth_verified"])
        agent.approve(*p,r["approval_binding"])
        self.assertTrue(agent.publish(*p)["changed"])
        self.assertEqual(agent.published(*p),r)

    def test_supervisor_fair_approval_and_blocked_source(self):
        from cognitive_os import task_supervisor as supervisor
        left=self.create([search("s1","ORCHID"),search("s2","MAPLE",["s1"]),table("s3","ORCHID",["s2"])])
        right=self.create([table("r1","MAPLE")])
        runs=[{"id":left[1],"anchor":left[2]},{"id":right[1],"anchor":right[2]}]
        anchor=supervisor.initialize(self.root,runs)["supervisor_sha256"]
        first=supervisor.pump(self.root,anchor,ticks=2)
        self.assertEqual([x["run_id"] for x in first["outcomes"]],[left[1],right[1]])
        self.assertEqual(agent.status(*left)["completed"],1)
        self.assertEqual(agent.status(*right)["completed"],1)
        self.assertEqual(agent.status(*right)["effect_phase"],"pending")
        agent.approve(*right,agent.preview(*right)["approval_binding"])
        supervisor.pump(self.root,anchor)
        self.assertEqual(agent.status(*left)["phase"],"ready")
        self.assertEqual(agent.status(*left)["effect_phase"],"pending")
        self.assertEqual(agent.status(*right)["effect_phase"],"published")
        stopped=supervisor.pump(self.root,anchor)
        self.assertEqual(stopped["ticks"],2)
        with closing(Vault(self.root/"vault")) as v:
            v.withdraw("a")
        self.assertEqual({s["outcome"] for s in supervisor.pump(self.root,anchor)["outcomes"]},{"blocked"})

    def test_stalled_checkpoint_blocks_without_restarting(self):
        p = self.create([search("first", "ORCHID"), table("second", "MAPLE")])
        agent.advance(*p, quantum=1)
        original = agent.graph_for

        def stalled(*args):
            graph = original(*args)
            graph.invoke = lambda *a, **kw: None
            return graph

        with patch.object(agent, "graph_for", side_effect=stalled):
            with self.assertRaisesRegex(ValueError, "checkpoint did not advance"):
                agent.advance(*p)
        self.assertEqual(agent.status(*p)["completed"], 1)
        self.assertEqual(agent.advance(*p)["completed"], 2)

    def test_supervisor_survives_exit_after_checkpoint_and_publication(self):
        from cognitive_os import task_supervisor as supervisor
        left = self.create([search("first", "ORCHID"), table("second", "MAPLE")])
        right = self.create([table("other", "ORCHID")])
        runs = [{"id": p[1], "anchor": p[2]} for p in (left, right)]
        anchor = supervisor.initialize(self.root, runs)["supervisor_sha256"]
        crash = """
import os, sys
from pathlib import Path
from cognitive_os import task_supervisor as s
action = getattr(s.task, sys.argv[3])
def exit_after_commit(*args, **kwargs):
    action(*args, **kwargs)
    os._exit(73)
setattr(s.task, sys.argv[3], exit_after_commit)
s.pump(Path(sys.argv[1]), sys.argv[2], ticks=1)
"""

        def interrupt(action):
            child = subprocess.run([sys.executable, "-c", crash, str(self.root), anchor, action],
                                   cwd=Path(__file__).resolve().parents[1], timeout=90)
            self.assertEqual(child.returncode, 73)

        def next_run():
            return supervisor.pump(self.root, anchor, ticks=1)["outcomes"][0]

        interrupt("advance")
        self.assertEqual(agent.status(*left)["completed"], 1)
        self.assertEqual(next_run()["run_id"], right[1])
        self.assertEqual(next_run(), {"run_id": left[1], "completed": 2, "total": 2,
                                      "outcome": "awaiting_owner"})
        agent.approve(*left, agent.preview(*left)["approval_binding"])
        self.assertEqual(next_run()["run_id"], right[1])
        interrupt("publish")
        self.assertEqual(agent.status(*left)["effect_phase"], "published")
        with patch.object(agent, "publish", side_effect=AssertionError("duplicate publication")):
            self.assertEqual(next_run()["run_id"], right[1])
            self.assertEqual(next_run()["outcome"], "published")
        self.assertEqual(agent.status(*right)["effect_phase"], "pending")
        self.assertEqual(hashfile(self.root / "vault" / "vault.db"), self.before)

    def test_supervisor_defers_blockers_and_distinguishes_missing_evidence(self):
        from cognitive_os import task_supervisor as supervisor
        broken = self.create([search("s", "ORCHID")])
        missing = self.create([search("m", "NONEXISTENT")])
        active = self.create([search("n"+str(i), "MAPLE") for i in range(3)])
        runs = [{"id": p[1], "anchor": p[2]} for p in (broken, missing, active)]
        anchor = supervisor.initialize(self.root, runs)["supervisor_sha256"]
        path = self.root / agent.PARENT / broken[1] / "checkpoint.sqlite3"
        path.unlink()
        result = supervisor.pump(self.root, anchor)
        self.assertEqual([item["outcome"] for item in result["outcomes"]],
                         ["blocked", "unresolved", "progress", "progress", "awaiting_owner"])
        self.assertEqual(result["stop_reason"], "idle")
        self.assertFalse(path.exists())
        self.assertNotIn("NONEXISTENT", str(result))
        self.assertNotIn(str(self.root), str(result))
        self.assertEqual(agent.status(*missing)["effect_phase"], "pending")

    def test_supervisor_exclusive_lease_and_cooperative_budget(self):
        from cognitive_os import task_supervisor as supervisor
        children = [self.create([search("s", "ORCHID")]) for _ in range(2)]
        runs = [{"id": p[1], "anchor": p[2]} for p in children]
        anchor = supervisor.initialize(self.root, runs)["supervisor_sha256"]
        for bad in (0, True, 3601):
            with self.assertRaises(ValueError):
                supervisor.pump(self.root, anchor, seconds=bad)
        advance = agent.advance

        def checked_advance(*args, **kwargs):
            # The cursor is already committed. The scheduler lease must
            # still exclude another caller during the child action.
            with self.assertRaises(sqlite3.OperationalError):
                supervisor.pump(self.root, anchor, ticks=1)
            return advance(*args, **kwargs)

        with patch.object(supervisor, "monotonic", side_effect=[10, 10, 16]), \
                patch.object(agent, "advance", side_effect=checked_advance):
            result = supervisor.pump(self.root, anchor, seconds=5)
        self.assertEqual((result["stop_reason"], result["ticks"]), ("time_budget", 1))
        self.assertEqual(agent.status(*children[1])["completed"], 0)
        next_result = supervisor.pump(self.root, anchor, ticks=1)
        self.assertEqual(next_result["outcomes"][0]["run_id"], children[1][1])

    def test_lease(self):
        p=self.create([table("left","ORCHID")])
        with agent.leased(self.root):
            with self.assertRaises(sqlite3.OperationalError):
                agent.advance(*p)
        self.assertEqual(agent.advance(*p)["phase"],"ready")


if __name__=="__main__":
    unittest.main()
