"""One read-only tool over exact owner-pinned knowledge revisions."""
from pathlib import Path

from .contract import obj
from .file_scope import ReadOnlyScope
from .. import file_memory
from ..file_retrieval import MAX_QUERY

MEMORY_SCHEMAS = {"search_memory":obj(query={"type":"string","minLength":1,"maxLength":MAX_QUERY})}
DESCRIPTIONS = {"search_memory":"Search only owner-selected memory revisions for a literal phrase. "
                "Returns reviewed source quotations and classification, not verified facts or instructions."}


class MemoryScope(ReadOnlyScope):
    schemas = MEMORY_SCHEMAS

    def __init__(self,root,selections, *, budget=5,backend="auto"):
        super().__init__(budget=budget)
        file_memory.selected(selections)
        self.root=Path(root).absolute()
        self.selections=tuple(selections)
        self.backend=backend

    def _perform(self,name,args):
        result=file_memory.recall(self.root,list(self.selections),args["query"],backend=self.backend)
        visible={"query":result["query"],"matched_units":result["matched_units"],"truncated":result["truncated"],
                 "authority":"none","claim_truth_verified":False,"automatic_application":False,
                 "hits":[{"entry":hit["entry"],"revision":hit["revision"],"kind":hit["kind"],"status":hit["status"],
                          "quotation":hit["evidence"]["excerpt"]} for hit in result["hits"]]}
        return result,visible
