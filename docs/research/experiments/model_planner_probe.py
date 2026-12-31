"""Actual public CPU model proposes only an owner-approved fair next-action ID."""
import argparse
from contextlib import closing
import http.client
import json
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from docs.research.experiments.local_model_probe import server,MODEL,MODEL_SHA,KEY
from cognitive_os.butler.structured_evidence import choice_schema,decode_choice
from cognitive_os import file_cli,knowledge_index as index,research_agent as agent
from cognitive_os.vault_candidate import Vault,hashfile


def run(url):
    counters=[]
    target=urlsplit(url)
    assert target.scheme=="http" and target.hostname=="127.0.0.1" and target.port and not target.path
    def planner(options):
        labels=[f"G{g+1} option {t+1}: {term}" for g,t,term in options]
        prompt="Select the most useful next literal search among these approved goal options. No action outside these choices. "+json.dumps(dict(zip("ABCD",labels)))
        payload={"model":MODEL,"messages":[{"role":"user","content":prompt}],"temperature":0,"seed":42,
                 "max_tokens":48,"response_format":{"type":"json_schema","json_schema":{
                     "name":"next_choice","strict":True,"schema":choice_schema(labels)}}}
        with closing(http.client.HTTPConnection("127.0.0.1",target.port,timeout=45)) as conn:
            conn.request("POST","/v1/chat/completions",json.dumps(payload).encode(),
                         {"Authorization":"Bearer "+KEY,"Content-Type":"application/json"})
            with conn.getresponse() as reply:
                assert reply.status==200
                data=reply.read(65537)
                assert len(data)<=65536
                response=json.loads(data)
                tokens=response["usage"]["completion_tokens"]
                assert tokens>0
                choice=decode_choice(response["choices"][0]["message"]["content"],labels)
                accepted=choice in tuple("ABCD"[:len(options)])
                counters.append({"generated_tokens":tokens,"valid_choice":accepted,"allowed_actions":len(options)})
                return "ABCD".index(choice) if accepted else None

    with tempfile.TemporaryDirectory(prefix="public-planner-") as tmp:
        root=Path(tmp)/"butler-files-lab-planner"
        file_cli.create(root)
        index.initialize(root)
        source=Path(tmp)/"note.txt"
        source.write_text("ORCHID 41\nMAPLE 99\nPINE 22\nCEDAR 10\n",encoding="utf8")
        with closing(Vault(root/"vault")) as vault:
            vault.ingest("batch","owner",source)
            occurrence=vault.manifest("batch")[0]["entries"][0]["occurrence"]
        index.add(root,"batch",occurrence)
        agent.initialize(root)
        before=hashfile(root/"vault"/"vault.db")
        run=agent.create(root,[["ABSENT0","ORCHID"],["ABSENT1","MAPLE"],["PINE"],["CEDAR"]],
                         8,policy="fair",planner_budget=4)
        args=(root,run["id"],run["plan_sha256"])
        first=agent.advance(*args,quantum=2,planner=planner)
        assert first["attempted"]==2
        assert agent.status(*args)["attempts"]==first["attempts"]
        end=agent.advance(*args,quantum=8,planner=planner)
        assert end["phase"]=="awaiting_owner" and end["states"]==["candidate_found"]*4
        assert end["attempted"]==6 and len({a["goal"] for a in end["attempts"][:4]})==4
        assert len(counters)<=4 and len(counters)==sum(a["proposal"]!="none" for a in end["attempts"])
        assert counters and all(row["generated_tokens"]>0 for row in counters)
        reviewed=agent.decide(*args,end["review_binding"],"reviewed")
        assert reviewed["phase"]=="reviewed" and hashfile(root/"vault"/"vault.db")==before
        return {"synthetic":True,"actual_inference":True,"model_sha256":MODEL_SHA,
                "model_proposals":len(counters),"proposal_calls":counters,
                "accepted":sum(a["proposal"]=="accepted" for a in end["attempts"]),
                "completed_actions":end["attempted"],"goals_explored":4,"fair_first_round":True,
                "owner_review":True,"vault_unchanged":True,"authority":"none","model_generated_query":False,
                "external_execution":False,"production_default":False}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("archive",type=lambda p:Path(p).resolve())
    p.add_argument("weights",type=lambda p:Path(p).resolve())
    a=p.parse_args()
    with server(a.archive,a.weights) as url:
        result=run(url)
    print(json.dumps(result,indent=2))
