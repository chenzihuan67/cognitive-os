import os
from pathlib import Path
import subprocess
import sys
import unittest

from cognitive_os import windows_documents as bridge


class IsolatedDocumentTests(unittest.TestCase):
    def test_location_and_output_schema(self):
        for kind,location in [('pdf',{'page':2}), ('docx',{'block':12,'kind':'paragraph'}),
                              ('docx',{'block':1,'kind':'table_row','row':2}),
                              ('xlsx',{'sheet':'明细','row':256})]:
            data=[{'location':location,'text':'example'}]
            self.assertEqual(bridge.validate_units(kind,data),data)
        for kind,location in [('pdf',{'page':17}),('pdf',{'page':True}),
                              ('xlsx',{'sheet':'s','row':1,'path':'forbidden'}),
                              ('docx',{'kind':'table_row','row':1}),('csv',{'record':1})]:
            with self.assertRaises(ValueError):
                bridge.validate_units(kind,[{'location':location,'text':'bad'}])

    def test_plain_interpreter_cannot_serve_as_appcontainer(self):
        script=Path(bridge.parser.__file__)
        p=subprocess.run([sys.executable,'-I',str(script),'--appcontainer-worker'],
                         input=b'{"kind":"txt","body":"YQ=="}',capture_output=True,timeout=15)
        self.assertNotEqual(p.returncode,0)
        self.assertEqual(p.stdout,b'')

    @unittest.skipIf(os.name=='nt','real AppContainer runs in windows-oss-worker probe')
    def test_other_platform_fail_closed(self):
        with self.assertRaises(ValueError):
            with bridge.isolated_parser('missing','a'*64):
                self.fail('unavailable backend should not run')
