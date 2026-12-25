"""Signed tokens, checked against an issuer that runs here."""

import asyncio
import base64
import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from starlette.requests import HTTPConnection

from search_monkey.server import oidc
from search_monkey.server.access import Access, Audit
from search_monkey.server.agent_config import ConfigError, load_agent
from search_monkey.server.oidc import IssuerUnreachable, SignInFailed, Verifier

ONE, TWO = (rsa.generate_private_key(65537, 2048) for _ in range(2))
CURVE = ec.generate_private_key(ec.SECP256R1())


def public(key, kid, **more):
    kind = jwt.algorithms.ECAlgorithm if key is CURVE else jwt.algorithms.RSAAlgorithm
    return kind.to_jwk(key.public_key(), as_dict=True) | {"kid": kid, "use": "sig"} | more


class Issuer(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        server.asked.append(self.path)
        if server.down:
            self.send_response(500)
        elif self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", f"{server.url}/keys")
        else:
            self.send_response(200)
        self.end_headers()
        if self.path == "/keys":
            self.wfile.write(json.dumps({"keys": server.keys}).encode())
        else:
            self.wfile.write(json.dumps({"issuer": server.says, "jwks_uri": server.keys_at}).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def issuer():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Issuer)
    server.url = server.says = f"http://127.0.0.1:{server.server_port}"
    server.keys_at, server.asked, server.down = f"{server.url}/keys", [], False
    server.keys = [public(ONE, "one")]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def signed(issuer, key=ONE, kid="one", algorithm="RS256", leave_out=(), **claims):
    body = {"iss": issuer.url, "aud": "monkey", "sub": "u1", "exp": time.time() + 600} | claims
    body = {name: value for name, value in body.items() if name not in leave_out}
    return jwt.encode(body, key, algorithm, headers={"kid": kid} if kid else None)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def verifier(issuer, clock):
    return Verifier(issuer.url, ["monkey"], clock=clock)


def test_a_good_token(issuer, verifier):
    issuer.keys += [public(CURVE, "curve"), {"kty": "new-kind", "kid": "x"}]
    assert verifier.claims(signed(issuer))["sub"] == "u1"
    assert verifier.claims(signed(issuer, aud=["other", "monkey"]))
    assert verifier.claims(signed(issuer, CURVE, "curve", "ES256"))
    assert verifier.claims(signed(issuer, exp=time.time() - 20))  # clocks differ a little
    assert issuer.asked == ["/.well-known/openid-configuration", "/keys"]  # once


@pytest.mark.parametrize("changes, problem", [
    ({"exp": 1}, "expired"),
    ({"leave_out": ["exp"]}, "exp"),
    ({"nbf": 9e9}, "not valid"),
    ({"aud": "another-app"}, "not for this agent"),
    ({"aud": ["another-app"]}, "not for this agent"),
    ({"leave_out": ["aud"]}, "not for this agent"),
    ({"key": TWO}, "not valid"),  # signed by someone else, under the name of a real key
    ({"key": TWO, "kid": "two"}, "does not list"),
    ({"algorithm": "PS256"}, "not valid"),  # not what the key is for
])
def test_tokens_that_do_not_count(issuer, verifier, changes, problem):
    with pytest.raises(SignInFailed, match=problem):
        verifier.claims(signed(issuer, **changes))


def forged(issuer, algorithm, sign):
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=")

    body = part({"alg": algorithm, "typ": "JWT", "kid": "one"}) + b"." + part(
        {"iss": issuer.url, "aud": "monkey", "sub": "u1", "exp": time.time() + 600})
    return (body + b"." + base64.urlsafe_b64encode(sign(body)).rstrip(b"=")).decode()


def test_forged_tokens(issuer, verifier):
    pem = ONE.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    good = signed(issuer)
    head, _, signature = good.split(".")
    other = signed(issuer, sub="admin").split(".")[1]
    for token in (
        forged(issuer, "none", lambda body: b""),
        forged(issuer, "HS256", lambda body: hmac.new(pem, body, hashlib.sha256).digest()),
        f"{head}.{other}.{signature}",
    ):
        with pytest.raises(SignInFailed, match="not valid"):
            verifier.claims(token)


def test_a_shared_key_in_the_list_is_not_used(issuer, verifier):
    secret = b"k" * 32
    issuer.keys.append({"kty": "oct", "kid": "shared", "k": base64.urlsafe_b64encode(secret).decode().rstrip("=")})
    with pytest.raises(SignInFailed, match="does not list"):
        verifier.claims(signed(issuer, secret, "shared", "HS256"))


def test_what_is_not_from_this_issuer_is_left_to_others(issuer, verifier):
    for token in ("", "a.b.c", "x" * 32, signed(issuer, iss="https://evil.example"),
                  signed(issuer, iss=issuer.url + "/"), signed(issuer, leave_out=["iss"])):
        assert verifier.claims(token) is None
    assert issuer.asked == []


def test_new_keys_are_noticed_but_the_issuer_is_not_flooded(issuer, verifier, clock):
    assert verifier.claims(signed(issuer))
    issuer.keys = [public(TWO, "two")]
    for _ in range(5):
        with pytest.raises(SignInFailed, match="does not list"):
            verifier.claims(signed(issuer, TWO, "two"))
    assert len(issuer.asked) == 2
    clock.now += oidc.WAIT
    assert verifier.claims(signed(issuer, TWO, "two"))
    with pytest.raises(SignInFailed, match="does not list"):  # withdrawn
        verifier.claims(signed(issuer))


def test_a_withdrawn_key_goes_within_the_hour(issuer, verifier, clock):
    assert verifier.claims(signed(issuer))
    issuer.keys = [public(TWO, "two")]
    clock.now += oidc.FETCH_AGAIN
    with pytest.raises(SignInFailed, match="does not list"):
        verifier.claims(signed(issuer))


def test_an_issuer_that_is_down(issuer, verifier, clock):
    issuer.down = True
    for _ in range(3):
        with pytest.raises(IssuerUnreachable, match="cannot be fetched"):
            verifier.claims(signed(issuer))
    assert len(issuer.asked) == 1
    issuer.down = False
    clock.now += oidc.WAIT
    assert verifier.claims(signed(issuer))
    issuer.down = True
    clock.now += oidc.FETCH_AGAIN
    assert verifier.claims(signed(issuer))  # the keys it had do for a while
    clock.now += oidc.KEEP_WITHOUT_ISSUER
    with pytest.raises(IssuerUnreachable):
        verifier.claims(signed(issuer))


@pytest.mark.parametrize("change", [
    lambda s: setattr(s, "says", "https://someone.example"),
    lambda s: setattr(s, "keys_at", "http://keys.example/keys"),
    lambda s: setattr(s, "keys_at", "file:///etc/passwd"),
    lambda s: setattr(s, "keys_at", f"{s.url}/moved"),
    lambda s: setattr(s, "keys", []),
    lambda s: setattr(s, "keys", "none"),
])
def test_an_issuer_that_answers_oddly(issuer, verifier, change):
    change(issuer)
    with pytest.raises(IssuerUnreachable):
        verifier.claims(signed(issuer))


@pytest.mark.parametrize("url", [
    "http://keys.example/keys", "http://localhost.evil.example/", "http://127.0.0.1@evil.example/",
    "file:///etc/passwd", "ftp://127.0.0.1/keys", "None", "",
])
def test_keys_come_only_over_a_safe_address(url):
    with pytest.raises(ValueError, match="not an https address"):
        oidc.fetch(url)


# --- as a provider

SAM = "s" * 32
AGENT = """
datasources: [hr, legal]
agent_workspace: out
roles: {people: {datasources: [hr]}, deals: {datasources: [legal]}}
"""


def open_access(folder, settings, bindings="[{role: people, provider: sso, groups: [HR]}]"):
    (folder / "agent.yaml").write_text(AGENT)
    (folder / ".env").write_text(f"SAM={SAM}\n")
    (folder / "access.yaml").write_text(
        f"providers:\n  sso: {{type: oidc, {settings}}}\n"
        f"  local: {{type: tokens, users: {{sam: {{token_env: SAM}}}}}}\nbindings: {bindings}\n")
    config = load_agent(folder)
    return Access(config, Audit(folder / "a.jsonl"))


def who(access, token):
    conn = HTTPConnection({"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())]})
    identity = asyncio.run(access.identify(conn))
    return identity and access.principal(identity)


@pytest.mark.parametrize("claim, given", [
    ("groups", {"groups": ["Other", "HR"]}),
    ("roles", {"roles": "HR"}),
    ("realm_access.roles", {"realm_access": {"roles": ["HR"]}}),
    ("'https://app.example/roles'", {"https://app.example/roles": ["HR"]}),
])
def test_groups_in_the_token_become_roles(issuer, tmp_path, claim, given):
    access = open_access(tmp_path, f"issuer: '{issuer.url}', audience: monkey, groups: {claim}")
    principal = who(access, signed(issuer, **given))
    assert (principal.id, principal.roles, principal.datasources) == ("sso:u1", ("people",), {"hr"})
    for nothing in ({}, {"groups": "hr"}, {"groups": [1, None]}, {"roles": 3}, {"realm_access": []}):
        assert who(access, signed(issuer, **nothing)) is None
    # The agent's own role names mean nothing in a token, unless they are bound.
    assert who(access, signed(issuer, **json.loads(json.dumps(given).replace("HR", "people")))) is None


def test_users_and_other_providers_beside_it(issuer, tmp_path):
    access = open_access(
        tmp_path, f"issuer: '{issuer.url}', audience: [monkey, api], user: email",
        "[{role: deals, provider: sso, users: [kim@example.com]}, {role: people, provider: local, users: [sam]}]")
    assert who(access, signed(issuer, email="kim@example.com")).roles == ("deals",)
    assert who(access, SAM).roles == ("people",)
    assert who(access, signed(issuer, email="sam")) is None
    with pytest.raises(SignInFailed, match="not verified"):
        who(access, signed(issuer, email="kim@example.com", email_verified=False))
    with pytest.raises(SignInFailed, match="no email"):
        who(access, signed(issuer))
    issuer.down = True  # which is nothing to those who sign in another way
    assert who(access, SAM).roles == ("people",)


@pytest.mark.parametrize("settings, problem", [
    ("issuer: 'https://a.example'", "audience must be text"),
    ("issuer: 'https://a.example', audience: []", "at least one"),
    ("audience: a", "issuer must be text"),
    ("issuer: 'http://a.example', audience: a", "https"),
    ("issuer: a.example, audience: a", "https"),
    ("issuer: 'https://a.example', audience: a, jwks_url: 'http://a.example/k'", "https"),
    ("issuer: 'https://a.example', audience: a, verify: false", "Unknown key"),
    ("issuer: 'https://a.example', audience: a", "gives no groups"),
])
def test_settings_that_cannot_be_used(tmp_path, settings, problem):
    with pytest.raises(ConfigError, match=problem):
        open_access(tmp_path, settings)
