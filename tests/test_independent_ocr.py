import unittest
from unittest.mock import patch
from cognitive_os import independent_ocr as ocr
from cognitive_os.independent_ocr_worker import pinned_bytes,region_ok
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import subprocess
import sys


class IndependentOCRTest(unittest.TestCase):
    def test_exact_not_numeric_normalization(self):
        first=[{"text":"0099","engine_confidence":92}]
        for text in ("99","００９９","0099 ","009O",""):
            with self.subTest(text=text):
                self.assertIsNone(ocr.compare(first,{"text":text,"engine_confidence":.99})["numeric_candidate"])
        report=ocr.compare(first,{"text":"0099","engine_confidence":.99})
        self.assertEqual(report["numeric_candidate"],"0099")
        self.assertEqual(report["status"],"candidate_agreement")
        self.assertFalse(report["transcription_verified"])
        self.assertFalse(report["claim_truth_verified"])
        self.assertFalse(report["layout_verified"])

    def test_blank_multiple_low_confidence_invalid_syntax_withheld(self):
        for words,other in [
            ([],{"text":"","engine_confidence":.99}),
            ([{"text":"10","engine_confidence":99},{"text":"20","engine_confidence":99}],{"text":"1020","engine_confidence":.99}),
            ([{"text":"41","engine_confidence":79}],{"text":"41","engine_confidence":.99}),
            ([{"text":"41","engine_confidence":99}],{"text":"41","engine_confidence":.84}),
            ([{"text":"1e3","engine_confidence":99}],{"text":"1e3","engine_confidence":.99}),
        ]:
            self.assertEqual(ocr.compare(words,other)["status"],"candidate_withheld")

    def test_region_budget_precedes_dispatch(self):
        for r in ([0,0,513,40],[0,0,100,129],[0,0,15,80],[0,0,100,True],[-1,0,100,90]):
            self.assertFalse(region_ok(r,1000,1000))
            with patch.object(ocr,"run_worker",side_effect=AssertionError("must not dispatch")):
                with self.assertRaises(ValueError):
                    ocr.worker_extract("png",b"x",None,r)
        self.assertTrue(region_ok([0,0,512,128],1000,1000))

    def test_artifact_replacement_rejected(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"model"
            path.write_bytes(b"abc")
            digest=hashlib.sha256(b"abc").hexdigest()
            self.assertEqual(pinned_bytes(path,3,digest),b"abc")
            path.write_bytes(b"abd")
            with self.assertRaises(ValueError):
                pinned_bytes(path,3,digest)
            with self.assertRaises(ValueError):
                pinned_bytes(path,2,hashlib.sha256(b"ab").hexdigest())

    @unittest.skipUnless(sys.platform.startswith("linux") or sys.platform=="win32","native profile required")
    def test_separate_native_resource_profile(self):
        code = """import json,sys
from cognitive_os.worker_limits import apply_worker_limits
profile=sys.argv[1]
receipt=apply_worker_limits(profile=profile)
if sys.platform.startswith('linux'):
    import resource,socket
    memory=resource.getrlimit(resource.RLIMIT_AS)[0]
    try: socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    except OSError: socket_denied=True
    else: socket_denied=False
    assert socket_denied and receipt['filter_loaded']
else:
    memory=receipt['process_commit_bytes']
    assert receipt['job_assigned'] and receipt['active_processes']==1
print(json.dumps({'memory':memory,'isolation':receipt['os_isolation_verified']}))
"""
        for profile,expected in [("standard",512),("independent-ocr",768)]:
            p=subprocess.run([sys.executable,"-c",code,profile],capture_output=True,text=True,timeout=20)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(json.loads(p.stdout),{"memory":expected*1024*1024,"isolation":False})
