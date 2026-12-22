"""Cloudflare Access origin JWT validation using the maintained PyJWT library.

Only explicitly configured Cloudflare team issuer and application audience are
trusted. Unverified user-supplied headers never establish an application role.
"""
import re


def config(team, audience):
    if not (isinstance(team,str) and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',team)
            and isinstance(audience,str) and re.fullmatch(r'[a-f0-9]{64}',audience)):
        raise ValueError('Invalid Cloudflare Access team or audience')
    return 'https://'+team+'.cloudflareaccess.com', audience


def identity(value):
    if not isinstance(value,str) or len(value)>320:
        raise ValueError('Invalid Access identity')
    if value.startswith('email:') and re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value[6:]):return value.lower()
    if value.startswith('service:') and re.fullmatch(r'[A-Za-z0-9._-]{1,128}',value[8:]):return value
    raise ValueError('Use an exact Access email or service client ID')


class AccessVerifier:
    def __init__(self, team, audience):
        import jwt
        self.jwt=jwt
        self.issuer,self.audience=config(team,audience)
        self.keys=jwt.PyJWKClient(self.issuer+'/cdn-cgi/access/certs',cache_keys=False,lifespan=300,timeout=5)

    def verify(self, token):
        if not isinstance(token,str) or not 0<len(token)<=16384:raise ValueError('Missing Access token')
        try:
            header=self.jwt.get_unverified_header(token)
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
        except Exception as exc:
            raise ValueError('Access token rejected') from exc
        raise ValueError('Access identity unavailable')
