"""Origin JWT validation using the maintained PyJWT library.

Only the configured Cloudflare issuer/audience or explicit pinned local gateway
key/audience is trusted. Unverified user-supplied headers never establish an application role.
"""
import re
import os
import time
from pathlib import Path

GATEWAY_TEAM = "cognitive-local-gateway"
GATEWAY_ISSUER = "urn:cognitive-os:domainless-gateway:v1"
# Allow a small difference between the edge and Windows clocks on issuance
# only. Expiration, the exact audience, issuer and pinned signature remain strict.
GATEWAY_FUTURE_IAT_SECONDS = 5


class GatewayAssertionRejected(ValueError):
    """Fixed owner-local diagnostic code; never include assertion contents."""

    def __init__(self, stage):
        self.stage = stage
        super().__init__('Access token rejected')


def config(team, audience):
    if not (isinstance(team,str) and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',team)
            and isinstance(audience,str) and re.fullmatch(r'[a-f0-9]{64}',audience)):
        raise ValueError('Invalid Cloudflare Access team or audience')
    return (GATEWAY_ISSUER if team == GATEWAY_TEAM else 'https://'+team+'.cloudflareaccess.com'), audience


def identity(value):
    if not isinstance(value,str) or len(value)>320:
        raise ValueError('Invalid Access identity')
    if value.startswith('email:') and re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value[6:]):return value.lower()
    if value.startswith('service:') and re.fullmatch(r'[A-Za-z0-9._-]{1,128}',value[8:]):return value
    raise ValueError('Use an exact Access email or service client ID')


def role_allowed(team, role, ident):
    # Reserved possession credentials are deliberately distinct from verified email identities.
    if team == GATEWAY_TEAM:
        return (role, ident) in (("personal", "service:domainless-owner"),
                                 ("test", "service:domainless-handoff"))
    return role == "test" or (role == "personal" and ident.startswith("email:"))


class AccessVerifier:
    def __init__(self, team, audience):
        import jwt
        self.jwt=jwt
        self.issuer,self.audience=config(team,audience)
        self.gateway = team == GATEWAY_TEAM
        if self.gateway:
            from cryptography.hazmat.primitives.serialization import load_pem_public_key
            from cryptography.hazmat.primitives.asymmetric import ec
            path = os.environ.get('COGNITIVE_GATEWAY_PUBLIC_KEY_FILE')
            if not path:
                raise ValueError('Local gateway public key not configured')
            pem = Path(path).read_bytes()
            if len(pem) > 4096:
                raise ValueError('Invalid local gateway public key')
            self.key = load_pem_public_key(pem)
            if not isinstance(self.key, ec.EllipticCurvePublicKey) or not isinstance(self.key.curve, ec.SECP256R1):
                raise ValueError('Local gateway requires a pinned P-256 public key')
        else:
            self.keys=jwt.PyJWKClient(self.issuer+'/cdn-cgi/access/certs',cache_keys=False,lifespan=300,timeout=5)

    def verify(self, token):
        if not isinstance(token,str) or not 0<len(token)<=16384:raise ValueError('Missing Access token')
        try:
            header=self.jwt.get_unverified_header(token)
            if self.gateway:
                if header != {'alg':'ES256','typ':'JWT'}:
                    raise GatewayAssertionRejected('identity-format')
                claims=self.jwt.decode(token,self.key,algorithms=['ES256'],audience=self.audience,
                    issuer=self.issuer, options={'require':['exp','iat','iss','aud','sub'],'strict_aud':True,
                                                'verify_iat':False})
                # PyJWT's global leeway would also extend expiry. Check only iat
                # here, after signature and strict issuer/audience verification.
                if type(claims['iat']) is not int or type(claims['exp']) is not int or not 0 < claims['exp']-claims['iat'] <= 60:
                    raise GatewayAssertionRejected('identity-format')
                now=time.time()
                if claims['iat'] > now + GATEWAY_FUTURE_IAT_SECONDS:
                    raise GatewayAssertionRejected('identity-future')
                if claims['exp'] <= now:
                    raise GatewayAssertionRejected('identity-expired')
                if not claims['sub'].startswith('service:'):
                    raise GatewayAssertionRejected('identity-format')
                return identity(claims['sub'])
            if header.get('alg')!='RS256' or not re.fullmatch(r'[a-fA-F0-9]{64}',header.get('kid','')):
                raise ValueError('Invalid signing key')
            key=self.keys.get_signing_key_from_jwt(token).key
            claims=self.jwt.decode(token,key,algorithms=['RS256'],audience=self.audience,issuer=self.issuer,
                options={'require':['exp','iat','iss','aud','type','sub']})
            if claims['type']!='app':raise ValueError('Application token required')
            if claims['sub'] and claims.get('email'):
                return identity('email:'+claims['email'])
            if claims['sub']=='' and claims.get('common_name'):
                return identity('service:'+claims['common_name'])
        except GatewayAssertionRejected:
            raise
        except Exception as exc:
            if self.gateway:
                errors=self.jwt.exceptions
                stage = ('identity-signature' if isinstance(exc,errors.InvalidSignatureError) else
                         'identity-audience' if isinstance(exc,errors.InvalidAudienceError) else
                         'identity-issuer' if isinstance(exc,errors.InvalidIssuerError) else
                         'identity-expired' if isinstance(exc,errors.ExpiredSignatureError) else
                         'identity-future' if isinstance(exc,errors.ImmatureSignatureError) else
                         'identity-format')
                raise GatewayAssertionRejected(stage) from None
            raise ValueError('Access token rejected') from exc
        raise ValueError('Access identity unavailable')
