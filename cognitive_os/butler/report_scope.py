"""Disposable report-specific model facade; owner remains the sole authorization boundary.

Short, run-local slots reduce model errors copying opaque IDs. No approval, dispatch,
generic tool or other project route. No persistence, automatic use, or host sandbox claim.
"""
import asyncio
from copy import deepcopy

from .contract import ID, VERSION, choice, obj, valid
from .owner import require, uid

SCOPE_SCHEMAS = {
    "report_status": obj(),
    "propose_report": obj(sample=choice("totals", "missing", "invalid"), slot=choice("a", "b")),
    "report_tasks": obj(),
}


class ReportScope:
    def __init__(self, project_id, invoke, *, budget=5):
        require(valid(ID, project_id) and type(budget) is int and 1 <= budget <= 10,
                "invalid synthetic scope")
        self._project = project_id
        self._invoke = invoke
        self._ids = {slot: uid() for slot in ("a", "b")}
        self._budget = budget
        self.attempts = 0
        self.broker_receipts = []
        self.uncertain = False
        self.lock = asyncio.Lock()

    @staticmethod
    def reject(reason):
        return dict(origin="local_scope_facade", outcome="denied", reason=reason)

    async def call(self, name, args):
        async with self.lock:
            if self.attempts >= self._budget:
                return self.reject("facade_budget")
            self.attempts += 1
            if type(name) is not str or name not in SCOPE_SCHEMAS or not valid(SCOPE_SCHEMAS[name],args):
                return self.reject("facade_invalid")
            if self.uncertain and name=="propose_report":
                return self.reject("inspect_owner_receipt")
            if name=="propose_report":
                original="task_propose"
                original_args=dict(project_id=self._project,request_id=self._ids[args["slot"]],
                                   kind="report",typed_payload={"sample":args["sample"]})
            elif name=="report_status":
                original,original_args="system_status",{}
            else:
                original,original_args="task_list",{"offset":0}
            try:
                receipt=await self._invoke(original,deepcopy(original_args))
                require(type(receipt) is dict and type(receipt.get("contract_version")) is int
                        and receipt["contract_version"] == VERSION
                        and valid(ID,receipt.get("request_id"))
                        and receipt.get("outcome") in ("ok","denied","failed","unknown"),
                        "unexpected receipt")
                if name=="propose_report":
                    require(receipt["request_id"]==original_args["request_id"],
                            "wrong request receipt")
            except asyncio.CancelledError:
                if name=="propose_report":
                    self.uncertain=True
                raise
            except Exception:
                if name=="propose_report":
                    self.uncertain=True
                raise RuntimeError("broker result unknown; inspect owner receipt before retry") from None
            if name=="propose_report" and receipt["outcome"] in ("unknown","failed"):
                self.uncertain=True
            self.broker_receipts.append((original,deepcopy(original_args),deepcopy(receipt)))
            # Only minimal model-visible data; the trusted caller retains exact raw receipts.
            view=dict(origin="owner_broker",outcome=receipt["outcome"],reason=receipt.get("reason"))
            if receipt["outcome"]=="ok":
                if name=="report_status":
                    data=receipt["data"]
                    require(data["project_id"]==self._project,"unexpected scoped project")
                    view["stopped"]=data["stopped"]
                    view["scope"]="current_report_project"
                elif name=="report_tasks":
                    view["states"]=[row["state"] for row in receipt["data"]]
                else:
                    view["slot"]=args["slot"]
            return view
