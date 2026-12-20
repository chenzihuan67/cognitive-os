"""Real cross-platform child processes; no private fixtures or network."""
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from cognitive_os.worker_transport import (
    MAX_REQUEST, MAX_STDERR, MAX_STDOUT, WorkerTimeout, WorkerTransportError, run_worker,
)


class BoundedTransportTests(unittest.TestCase):
    def child(self, code, *, payload=b"", limit=1024, stderr=1024, timeout=8):
        # Child runs with a synthetic environment and cwd, as in actual parsers.
        with tempfile.TemporaryDirectory() as directory:
            env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
            return run_worker([sys.executable, "-I", "-c", code], input=payload,
                              cwd=directory, env=env, stdout_limit=limit,
                              stderr_limit=stderr, timeout=timeout)

    def tearDown(self):
        self.assertFalse(any(t.name == "bounded-document-pipe" for t in threading.enumerate()))

    def test_full_duplex_and_exact_limits(self):
        body = b"synthetic" * 300_000
        digest = hashlib.sha256(body).hexdigest().encode()
        result = self.child(
            "import hashlib,sys; "
            "sys.stdout.buffer.write(b'x'*131072); sys.stdout.flush(); "
            "sys.stderr.buffer.write(b'd'*65536); sys.stderr.flush(); "
            "sys.stdout.buffer.write(hashlib.sha256(sys.stdin.buffer.read()).hexdigest().encode())",
            payload=body, limit=131072+64, stderr=MAX_STDERR,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"x"*131072+digest)
        self.assertFalse(hasattr(result, "stderr"))

    def test_stdout_overflow_real_stream(self):
        with self.assertRaisesRegex(WorkerTransportError, "output budget"):
            self.child("import os; b=b'x'*65536\nwhile True: os.write(1,b)", limit=MAX_STDOUT)

    def test_stderr_overflow_real_stream(self):
        with self.assertRaisesRegex(WorkerTransportError, "output budget"):
            self.child("import os; b=b'private-canary'*8192\nwhile True: os.write(2,b)", stderr=MAX_STDERR)

    def test_limit_plus_one(self):
        with self.assertRaisesRegex(WorkerTransportError, "output budget"):
            self.child("import sys; sys.stdout.write('x'*1025)", limit=1024)

    def test_timeout_with_blocked_input(self):
        started = time.monotonic()
        with self.assertRaisesRegex(WorkerTimeout, "timed out"):
            self.child("import time; time.sleep(30)", payload=b"x"*(2<<20), timeout=1)
        self.assertLess(time.monotonic()-started, 8)

    def test_timeout_after_pipe_eof(self):
        with self.assertRaisesRegex(WorkerTimeout, "timed out"):
            self.child("import os,time; [os.close(i) for i in (0,1,2)]; time.sleep(30)", timeout=1)

    def test_child_error_and_diagnostic_not_retained(self):
        result = self.child("import sys; sys.stderr.write('synthetic private canary'); sys.exit(7)")
        self.assertEqual((result.returncode,result.stdout), (7,b""))
        self.assertNotIn("canary",repr(result))

    def test_broken_input(self):
        with self.assertRaises(WorkerTransportError):
            self.child("import os,time; os.close(0); time.sleep(0.2)", payload=b"x"*(2<<20))

    def test_budget_invalid_rejected_without_launch(self):
        with patch("cognitive_os.worker_transport.subprocess.Popen") as launch:
            for payload, limit, stderr, timeout in (
                (b"x"*(MAX_REQUEST+1),1,1,1), (b"",MAX_STDOUT+1,1,1),
                (b"",1,MAX_STDERR+1,1), (b"",1,1,float("nan")),
                (b"",True,1,1), (b"",1,1,61),
            ):
                with self.assertRaisesRegex(WorkerTransportError, "invalid"):
                    self.child("",payload=payload,limit=limit,stderr=stderr,timeout=timeout)
            launch.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "new POSIX process group")
    def test_inherited_pipes_in_same_process_group_are_cleaned(self):
        # A descendant that inherits stdout would keep a communicate-style
        # reader blocked after the immediate child exits.
        with self.assertRaisesRegex(WorkerTimeout,"timed out"):
            self.child("import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])",
                       timeout=1)
