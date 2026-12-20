"""Foreground owner console. No account creation, service installation or autostart."""
import argparse
from contextlib import contextmanager, nullcontext
import getpass
import json
from pathlib import Path
import sqlite3
import tempfile
import threading

from .owner import create, session, uid, require
from .transport import serve, exchange
from .report_evidence import write as write_report, inspect as inspect_report
from .archive_evidence import inspect as inspect_archive
from .migration import plan as migration_plan, repropose
from .lesson_evidence import inspect_owner as inspect_lesson


@contextmanager
def monitor(owner, interval=5):
    done = threading.Event()

    def check():
        try:
            owner.tick()
        except (OSError,sqlite3.Error,ValueError):
            print("Health unavailable. Check the lab before dispatch.",flush=True)

    def loop():
        while not done.wait(interval):
            check()

    check()
    worker = threading.Thread(target=loop,daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()


def proposal(project, sample):
    return dict(project_id=project,request_id=uid(),kind="report",typed_payload=dict(sample=sample))


def smoke():
    # This explicit owner action authorizes just the fixed disposable fixture.
    with tempfile.TemporaryDirectory() as tmp:
        root = create(Path(tmp)/"butler-lab-smoke")
        with session(root) as owner, monitor(owner), serve(owner) as (port,token):
            project = exchange(port,token,"system_status",{})["data"]["project_id"]
            args = proposal(project,"missing")
            reply = exchange(port,token,"task_propose",args)
            require(reply["reason"]=="pending_owner","unexpected approval")
            row, = owner.pending()
            require(json.loads(row["args"])==args,"changed proposal")
            key = owner.decide(row["id"],row["binding"],True)["task_id"]
            revision = exchange(port,token,"task_get",dict(task_id=key))["data"]["revision"]
            checksum = owner.dispatch(key,revision)
            owner.accept(key,checksum)
            owner.stop()
            snap = owner.export()
        with session(root) as owner:
            require(owner.inherit(snap)["tasks"][0]["state"]=="accepted" and owner.stopped,"restart")
            print(json.dumps(dict(synthetic=True,report_sha256=checksum,stopped=True,
                                  restart_verified=True,inference=False)))


def command(o, words):
    match words:
        case ["status"]:
            return o.status()
        case ["pending"]:
            return o.pending()
        case ["tasks"]:
            return o.read("task_list",dict(offset=0))
        case ["health"]:
            with o.app.transaction(False) as db:
                return [dict(r) for r in db.execute("SELECT * FROM health ORDER BY slot DESC LIMIT 3")]
        case ["sample",sample]:
            return o.call("task_propose",proposal(o.project,sample))
        case ["approve" | "reject" as verb,key,binding]:
            return o.decide(key,binding,verb=="approve")
        case ["repropose",archive,anchor,*keys]:
            return repropose(o,archive,anchor,keys)
        case ["run",key,rev]:
            return o.dispatch(key,int(rev))
        case ["run-batch",*pairs]:
            items = []
            for pair in pairs:
                key, revision = pair.split(":")
                items.append((key,int(revision)))
            return o.dispatch_batch(items)
        case ["verify",key]:
            return o.verify(key)
        case ["report-evidence",key,filename]:
            return write_report(o,key,filename)
        case ["revoke",key,revision]:
            o.revoke(key,int(revision))
        case ["lessons"]:
            with o.app.transaction(False) as db:
                return [dict(r) for r in db.execute("SELECT * FROM lessons ORDER BY rowid DESC LIMIT 20")]
        case ["lesson-evidence",key]:
            return inspect_lesson(o,key)
        case ["accept",key,checksum]:
            o.accept(key,checksum)
        case ["reconcile",key]:
            return o.reconcile(key)
        case ["stopped",key,*note]:
            o.resolve_interruption(key," ".join(note))
        case ["validate",key,rev,other]:
            o.lesson(key,int(rev),other)
        case ["retract",key,rev]:
            o.lesson(key,int(rev))
        case ["stop"]:
            o.stop()
        case ["resume"]:
            o.resume()
        case ["export",filename]:
            with open(filename,"x",encoding="utf8") as stream:
                json.dump(o.export(),stream)
        case ["inherit",filename]:
            return o.inherit(json.loads(Path(filename).read_text(encoding="utf8")))
        case ["audit"]:
            with o.app.transaction(False) as db:
                return [dict(r) for r in db.execute("SELECT * FROM journal ORDER BY seq DESC LIMIT 30")]
        case _:
            raise ValueError("unknown owner action")
    return "ok"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    sub.add_parser("smoke")
    sub.add_parser("qualify-file-agent",help="optional disposable Vault document / SDK differential")
    qualify = sub.add_parser("qualify-synthetic",help="run disposable deterministic broker capability checks")
    qualify.add_argument("--transport",choices=("loopback","mcp"),default="loopback")
    framework = sub.add_parser("qualify-framework",help="compare optional PydanticAI candidate with direct synthetic broker")
    framework.add_argument("--transport",choices=("loopback","mcp","both"),default="both")
    agent_sdk = sub.add_parser("qualify-agents-sdk",help="compare separate OpenAI Agents SDK synthetic candidate")
    agent_sdk.add_argument("--transport",choices=("loopback","mcp","both"),default="both")
    evidence = sub.add_parser("inspect-report", help="verify a synthetic evidence capsule without activating a lab")
    evidence.add_argument("filename",type=Path)
    evidence.add_argument("anchor")
    archive = sub.add_parser("inspect-lab-archive", help="inspect cold synthetic lab report coverage without activation")
    archive.add_argument("archive",type=Path)
    archive.add_argument("anchor")
    lessons = sub.add_parser("inspect-lessons-archive", help="read lesson provenance in a cold synthetic lab archive")
    lessons.add_argument("archive",type=Path)
    lessons.add_argument("anchor")
    migration = sub.add_parser("migration-plan", help="read cold synthetic archive and list possible fresh proposals")
    migration.add_argument("archive",type=Path)
    migration.add_argument("anchor")
    new = sub.add_parser("init")
    new.add_argument("root",type=Path)
    new.add_argument("--goal",default="Verify synthetic reports")
    console = sub.add_parser("console")
    console.add_argument("root",type=Path)
    console.add_argument("--bridge",action="store_true")
    args = parser.parse_args()
    if args.action=="qualify-file-agent":
        from .file_agent_candidate import qualify
        return print(json.dumps(qualify(),ensure_ascii=True))
    if args.action=="qualify-synthetic":
        from .qualification import qualify
        return print(json.dumps(qualify(args.transport),ensure_ascii=True))
    if args.action=="qualify-framework":
        from .framework_candidate import compare
        return print(json.dumps(compare(args.transport),ensure_ascii=True))
    if args.action=="qualify-agents-sdk":
        from .agents_candidate import compare
        return print(json.dumps(compare(args.transport),ensure_ascii=True))
    if args.action=="smoke":
        return smoke()
    if args.action=="inspect-report":
        return print(json.dumps(inspect_report(args.filename,args.anchor),ensure_ascii=True))
    if args.action=="inspect-lab-archive":
        return print(json.dumps(inspect_archive(args.archive,args.anchor),ensure_ascii=True))
    if args.action=="inspect-lessons-archive":
        return print(json.dumps(inspect_archive(args.archive,args.anchor,include_lessons=True),ensure_ascii=True))
    if args.action=="migration-plan":
        return print(json.dumps(migration_plan(args.archive,args.anchor),ensure_ascii=True))
    if args.action=="init":
        return print(create(args.root,args.goal))
    with session(args.root) as o, monitor(o):
        endpoint = serve(o,getpass.getpass("Fresh lab token: ")) if args.bridge else nullcontext()
        with endpoint as address:
            if address:
                print("Loopback port",address[0])
            print("Synthetic lab | status health pending tasks audit sample stop resume quit")
            while True:
                try:
                    words = input("owner> ").split()
                    if words==["quit"]:
                        return
                    print(json.dumps(command(o,words),ensure_ascii=True))
                except (EOFError,KeyboardInterrupt):
                    return
                except (OSError,ValueError,sqlite3.Error,RuntimeError) as exc:
                    print(type(exc).__name__,"Check audit, tasks and pending before retry.")


if __name__=="__main__":
    main()
