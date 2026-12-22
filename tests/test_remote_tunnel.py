"""Actual connector child lifecycle with a synthetic local process fixture."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from cognitive_os.remote_tunnel import Tunnel,dpapi


class TunnelTests(unittest.TestCase):
    def test_actual_connector_process_lifecycle_without_network(self):
        with TemporaryDirectory() as temp:
            t=Tunnel(Path(temp));token='a'*60
            original=subprocess.Popen
            def fixture(argv,**kwargs):
                self.assertEqual(argv[1:3],['tunnel','--config'])
                self.assertIn('--no-autoupdate',argv)
                self.assertNotIn(token,' '.join(argv))
                self.assertEqual(kwargs['env']['TUNNEL_TOKEN'],token)
                port=argv[argv.index('--metrics')+1].split(':')[-1]
                script="""from http.server import BaseHTTPRequestHandler,HTTPServer
import os,sys
assert os.environ['TUNNEL_TOKEN']=='a'*60
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200 if self.path=='/ready' else 404);self.end_headers()
HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()
"""
                return original([sys.executable,'-c',script,port],**kwargs)
            try:
                with patch.object(t,'executable',return_value=Path(sys.executable).resolve()),patch('cognitive_os.remote_tunnel.subprocess.Popen',side_effect=fixture):
                    t.configure(token,t.available(),False)
                    until=time.monotonic()+10
                    while time.monotonic()<until and not t.status()['edge_connected']:time.sleep(.05)
                    self.assertTrue(t.status()['edge_connected'])
                    self.assertFalse(t.status()['public_verified'])
                    self.assertFalse(t.secret.exists())
                    p=t.process;t.stop(forget=True)
                    self.assertIsNotNone(p.poll());self.assertFalse(t.status()['process_running'])
            finally:t.stop(forget=True)

    @unittest.skipUnless(os.name=='nt','real Windows DPAPI only')
    def test_actual_windows_dpapi(self):
        public_fixture=b'synthetic-token-not-a-real-credential'
        protected=dpapi(public_fixture)
        self.assertNotEqual(protected,public_fixture)
        self.assertEqual(dpapi(protected,True),public_fixture)
