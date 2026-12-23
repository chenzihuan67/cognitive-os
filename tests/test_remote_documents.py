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


class TransferIntegrityTests(unittest.TestCase):
    def test_different_path_and_handle_clocks_are_checked_independently(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from types import SimpleNamespace
        from cognitive_os import remote_vault as rv
        from cognitive_os.ship import instance_config
        from cognitive_os.vault_cli import opened
        from cognitive_os.remote_access import Denied
        with TemporaryDirectory() as temp:
            root=Path(temp)
            config=instance_config(root/'instance')
            payload=root/'source.txt'
            payload.write_bytes(b'original')
            with opened(config) as vault:
                vault.ingest('named','private',payload)
            real=os.fstat
            change=0
            def handle_view(fd):
                nonlocal change
                s=real(fd)
                out=SimpleNamespace(**{k:getattr(s,k) for k in (
                    'st_dev','st_ino','st_mode','st_size','st_mtime_ns','st_nlink','st_ctime_ns')})
                out.st_ctime_ns+=1+change
                return out
            with patch.object(rv.os,'fstat',handle_view):
                with rv.download(config,'personal','named','named:0',lambda:True) as info:
                    self.assertEqual(info[0].read(),b'original')
                def mutate():
                    nonlocal change
                    change+=1
                    return True
                with self.assertRaises(Denied):
                    with rv.download(config,'personal','named','named:0',mutate):
                        self.fail('changed handle was accepted')
