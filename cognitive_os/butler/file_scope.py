"""Model-facing read-only retrieval adapter; no path, ingestion, file write or approval tool."""
from copy import deepcopy
import asyncio

from .contract import obj, valid
from ..file_retrieval import MAX_QUERY, require

FILE_SCHEMAS = {
    "list_files":obj(),
    "search_files":obj(query={"type":"string","minLength":1,"maxLength":MAX_QUERY}),
}


class ReadOnlyScope:
    """Shared bounded tool gate; subclasses define exact allowed read operations."""
    schemas = {}

    def __init__(self, *, budget=5):
        require(type(budget) is int and 1<=budget<=10,"invalid call budget")
        self.budget=budget
        self.calls=0
        self.receipts=[]
        self.returns=[]
        self.lock=asyncio.Lock()
        self.closed=False

    def _record(self,result):
        if len(self.returns)<self.budget+1:
            self.returns.append(deepcopy(result))
        return result

    async def call(self,name,args):
        async with self.lock:
            if self.closed:
                return self._record({"outcome":"denied","reason":"selection_closed"})
            if self.calls>=self.budget:
                return self._record({"outcome":"denied","reason":"call_budget"})
            self.calls+=1
            if type(name) is not str or name not in self.schemas or not valid(self.schemas[name],args):
                return self._record({"outcome":"denied","reason":"invalid_tool_or_arguments"})
            try:
                result,visible=self._perform(name,args)
                # Evidence for the trusted caller, not a model-provided success claim.
                self.receipts.append((name,deepcopy(args),deepcopy(result)))
                return self._record({"outcome":"ok","data":deepcopy(visible)})
            except Exception:
                self.closed=True
                self._invalidate()
                return self._record({"outcome":"denied","reason":"selection_unavailable"})

    def _perform(self,name,args):
        raise NotImplementedError

    def _invalidate(self):
        pass


class FileScope(ReadOnlyScope):
    schemas = FILE_SCHEMAS

    def __init__(self,retrieval, *, budget=5):
        super().__init__(budget=budget)
        self.retrieval=retrieval

    def _perform(self,name,args):
        if name=="list_files":
            result={"files":self.retrieval.list_files()}
            visible=result
        else:
            result=self.retrieval.search(args["query"])
            visible={"query":result["query"],"matched_units":result["matched_units"],
                     "truncated":result["truncated"],"hits":[
                         {k:hit[k] for k in ("file","location","excerpt","excerpt_start","match_start","match_end")}
                         for hit in result["hits"]]}
        return result,visible

    def _invalidate(self):
        self.retrieval.close()
