import unittest
from cognitive_os.scanned_layout import grid
from cognitive_os import file_ocr


class GridTest(unittest.TestCase):
    def test_grid_stable_order_and_boundary(self):
        data={"width":100,"height":100,"words":[
            {"text":"B","bbox":[20,4,30,20],"engine_confidence":80},
            {"text":"A","bbox":[4,4,15,20],"engine_confidence":90}]}
        result=grid(data,[0,50,100],[0,50,100])
        self.assertEqual(result["cells"][0][0]["text_candidate"],"A B")
        self.assertTrue(result["cells"][0][1]["empty_not_verified"])
        self.assertFalse(result["layout_verified"])
        self.assertEqual(grid(data,[0,10,100],[0,50,100])["status"],"ambiguous_boundary")
        with self.assertRaises(ValueError):
            grid(data,[0,50,50],[0,100])

    def test_region_and_alphabet_validation(self):
        result={"width":100,"height":100,"engine":"synthetic","words":[
            {"text":"A","bbox":[1,1,20,20],"engine_confidence":90}],
            "region":[0,0,50,50],"alphabet":"numeric"}
        with self.assertRaisesRegex(ValueError,"alphabet violation"):
            file_ocr.validate_response(result,"png",None,granularity="word",region=[0,0,50,50],alphabet="numeric")
        result["words"][0]["text"]="41"
        self.assertIs(file_ocr.validate_response(result,"png",None,granularity="word",region=[0,0,50,50],alphabet="numeric"),result)
        result["words"][0]["bbox"]=[40,40,60,60]
        with self.assertRaisesRegex(ValueError,"outside requested region"):
            file_ocr.validate_response(result,"png",None,granularity="word",region=[0,0,50,50],alphabet="numeric")

    def test_ambiguous_cell_order(self):
        data={"width":100,"height":100,"words":[{"text":"A","bbox":[1,1,18,12],"engine_confidence":95},
                                               {"text":"B","bbox":[2,25,18,36],"engine_confidence":95}]}
        self.assertEqual(grid(data,[0,100],[0,100])["status"],"ambiguous_cell_order")


if __name__=="__main__":
    unittest.main()
