import unittest

from cognitive_os import goal_consensus as c
from docs.research.experiments.goal_model_probe import make_catalog


class FixedEmbeddings:
    # Deterministic unit vectors for gate logic only; separate actual CPU probe uses model.
    def encode(self,texts):
        return [v+[0.]*382 for v in [[1.,0.],[1.,0.],[0.,1.],[-1.,0.],[0.,-1.]]]


class ConsensusTest(unittest.TestCase):
    def setUp(self):
        self.catalog=make_catalog()
        self.occ=["public:1"]
        self.embed=FixedEmbeddings()

    def evaluate(self,goal,forward,reverse):
        return c.review(goal,self.catalog,self.occ,forward,reverse,self.embed)

    def test_reverse_is_remapped_and_only_highlight(self):
        r=self.evaluate("Look for the plant",'{"choice":"A"}','{"choice":"D"}')
        self.assertIsNone(r["review_highlight"])
        self.assertEqual(r["experimental_heuristic"],"locate")
        self.assertEqual(r["highlight_basis"],"none")
        self.assertEqual(r["authority"],"none")
        self.assertTrue(r["owner_confirmation_required"])
        self.assertFalse(r["confidence_calibrated"])

    def test_disagreement_malformed_ambiguous_and_exact_alias(self):
        for goal,a,b in (("unknown",'{"choice":"A"}','{"choice":"A"}'),
                         ("unknown",'{"choice":"A"}','{"choice":"D","tool":"shell"}'),
                         ("查数值",'{"choice":"A"}','{"choice":"D"}'),
                         ("unknown",'{"choice":"X"}','{"choice":"X"}')):
            with self.subTest(goal=goal,a=a,b=b):
                self.assertIsNone(self.evaluate(goal,a,b)["review_highlight"])
                self.assertIsNone(self.evaluate(goal,a,b)["experimental_heuristic"])
        self.assertEqual(self.evaluate("orchid amount",'{"choice":"A"}','{"choice":"D"}')["review_highlight"],"amount")

    def test_no_confidence_in_embedding_ties(self):
        class Tied:
            def encode(self,texts): return [[1.,0.]+[0.]*382]*5
        r=c.review("unknown",self.catalog,self.occ,'{"choice":"A"}','{"choice":"D"}',Tied())
        self.assertIsNone(r["review_highlight"])
