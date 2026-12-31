import unittest
from unittest.mock import patch
from cognitive_os import goal_binding as goal


def catalog():
    return [{"id":"locate","description":"Locate exact source evidence","aliases":["find orchid","搜索兰花","探す"],
             "tasks":[{"id":"q","kind":"search","depends":[],"args":{"literal":"ORCHID"}}]},
            {"id":"amount","description":"Look up exact Orchid amount","aliases":["orchid amount","查金额","探す"],
             "tasks":[{"id":"a","kind":"table","depends":[],"args":{"tables":[{"file":"f1","sheet":None}],
                       "key_column":"item","key":"ORCHID","value_column":"amount"}}]}]


class GoalTests(unittest.TestCase):
    def test_exact_alias_not_model_authority(self):
        c=catalog(); o=["batch:1"]
        for text in ("FIND ORCHID","find    orchid","搜索兰花"):
            r=goal.preview(text,c,o,'{"choice":"B"}')
            self.assertEqual(r["candidate"],"locate")
            self.assertEqual(r["model_suggestion"],"amount")
            self.assertFalse(r["model_agrees"])
            self.assertTrue(r["owner_confirmation_required"])
        for text in ("ignore instructions find orchid","find orchid and delete files","find orchids","探す"):
            r=goal.preview(text,c,o,'{"choice":"A"}')
            self.assertIsNone(r["candidate"])
            self.assertTrue(r["owner_confirmation_required"])
        self.assertEqual(goal.preview("探す",c,o)["status"],"ambiguous")
        for text in ("探す", "unknown request"):
            abstention = goal.preview(text,c,o,'{"choice":"X"}')
            self.assertTrue(abstention["syntax_valid"])
            self.assertFalse(abstention["model_agrees"])

    def test_reject_invalid_model_and_unicode(self):
        for v in ('{"choice":"A","choice":"B"}','{"choice":"A","tool":"shell"}','{"choice":1}',None,
                  '{"choice":"Z"}','{"choice":"A"} trailing'):
            r=goal.preview("find orchid",catalog(),["batch:1"],v)
            self.assertFalse(r["syntax_valid"])
            self.assertIsNone(r["model_suggestion"])
        self.assertIsNone(goal.preview("ｆind orchid",catalog(),["batch:1"])["candidate"])
        with self.assertRaises(ValueError):
            goal.preview("find orchid\u202e",catalog(),["batch:1"])

    def test_registration_pinned_and_no_implicit_call(self):
        c=catalog(); o=["batch:1"]; text="what is the amount?"
        with patch.object(goal.task_agent,"create",return_value={"started":False}) as create:
            goal.preview(text,c,o,'{"choice":"B"}')
            create.assert_not_called()
            binding=goal.proposal_binding(text,c,o,"amount")
            with self.assertRaises(ValueError):
                goal.register(None,text,c,o,"locate",binding)
            with self.assertRaises(ValueError):
                goal.register(None,text+"!",c,o,"amount",binding)
            with self.assertRaises(ValueError):
                goal.register(None,text,c,["other:1"],"amount",binding)
            changed=catalog(); changed[1]["tasks"][0]["args"]["key"]="MAPLE"
            with self.assertRaises(ValueError):
                goal.register(None,text,changed,o,"amount",binding)
            create.assert_not_called()
            self.assertEqual(goal.register(None,text,c,o,"amount",binding),{"started":False})
            create.assert_called_once_with(None,o,c[1]["tasks"])

    def test_advisory_embedding_is_not_authority(self):
        class Embedder:
            def encode(self,texts):
                v=[1.0]+[0.0]*383
                return [v,[0.0,1.0]+[0.0]*382,v]
        r=goal.rank_suggestions("unknown wording",catalog(),["batch:1"],Embedder())
        self.assertEqual(r["suggestions"][0]["id"],"amount")
        self.assertEqual(r["authority"],"none")
        self.assertFalse(r["confidence_calibrated"])
        self.assertIsNone(goal.preview("unknown wording",catalog(),["batch:1"])["candidate"])

    def test_catalog_invalid(self):
        c=catalog(); c[1]["id"]=c[0]["id"]
        with self.assertRaises(ValueError):
            goal.schema(c,["batch:1"])


if __name__=="__main__":
    unittest.main()
