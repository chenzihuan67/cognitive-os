"""Offline pinned verifier qualification (no live identity or secret)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cognitive_os.remote_identity import AccessVerifier, GATEWAY_TEAM, GATEWAY_ISSUER, role_allowed

class PinnedGateway(unittest.TestCase):
    def test_role_mapping(self):
        for role,ident,ok in [
            ("personal","service:domainless-owner",True),("test","service:domainless-handoff",True),
            ("personal","service:domainless-handoff",False),("test","service:domainless-owner",False),
            ("personal","email:fixture@example.invalid",False),("test","service:other",False)]:
            self.assertEqual(role_allowed(GATEWAY_TEAM,role,ident),ok)
        self.assertTrue(role_allowed("legacy","personal","email:fixture@example.invalid"))
        self.assertFalse(role_allowed("legacy","personal","service:domainless-owner"))
        self.assertTrue(role_allowed("legacy","test","service:fixture"))

    def test_verify(self):
        key = ec.generate_private_key(ec.SECP256R1())
        aud = "a" * 64
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "pub.pem"
            p.write_bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
            with patch.dict(os.environ, {"COGNITIVE_GATEWAY_PUBLIC_KEY_FILE": str(p)}):
                v = AccessVerifier(GATEWAY_TEAM, aud)
                now = int(time.time())
                claims = dict(iss=GATEWAY_ISSUER,aud=aud,sub="service:domainless-test",iat=now,exp=now+30)
                def sign(**changes):
                    return jwt.encode({**claims, **changes},key,algorithm="ES256")
                self.assertEqual(v.verify(sign()),"service:domainless-test")
                for tok in [sign(aud="b"*64),sign(iss="evil"),sign(sub="email:other@example.invalid"),
                            sign(exp=now+3600),sign(iat=now-100,exp=now-70),
                            jwt.encode(claims,ec.generate_private_key(ec.SECP256R1()),algorithm="ES256")]:
                    with self.assertRaises(ValueError):v.verify(tok)
            with patch.dict(os.environ, {"COGNITIVE_GATEWAY_PUBLIC_KEY_FILE":""}):
                with self.assertRaises(ValueError):AccessVerifier(GATEWAY_TEAM,aud)

if __name__ == "__main__":
    unittest.main()
