"""Signing in with a Keycloak that is played here, sessions and API tokens."""

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, urlsplit

import jwt
import pytest
from control_fakes import URL, Plane
from cryptography.hazmat.primitives.asymmetric import rsa

from search_monkey.control.auth import CHECK_EVERY, SESSION, Person
from search_monkey.control.updates import current_version

PROTOCOL = "/keycloak/realms/search-monkey/protocol/openid-connect"
ISSUER = f"{URL}/keycloak/realms/search-monkey"
KEY, OTHER = (rsa.generate_private_key(65537, 2048) for _ in range(2))


class Issuer(BaseHTTPRequestHandler):
    def reply(self, status, data):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        assert self.path == f"{PROTOCOL}/certs"
        key = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
        self.reply(200, {"keys": [key | {"kid": "k", "use": "sig"}]})

    def do_POST(self):
        server = self.server
        form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        server.asked.append(form)
        expected = "Basic " + base64.b64encode(b"search-monkey:hush").decode()
        if server.status != 200 or self.headers["Authorization"] != expected:
            return self.reply(server.status if server.status != 200 else 401, {"error": "invalid_grant"})
        if self.path == f"{PROTOCOL}/logout":
            server.left.append(form["refresh_token"])
            return self.reply(204, {})
        assert self.path == f"{PROTOCOL}/token"
        if form["grant_type"] == "authorization_code":
            made = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
            if made.decode() != server.challenge:
                return self.reply(400, {"error": "invalid_grant"})
        claims = {"iss": ISSUER, "aud": "search-monkey", "exp": time.time() + 60, "nonce": server.nonce,
                  "preferred_username": "ana", "roles": ["monkey-viewer"], "groups": ["/hr"]} | server.claims
        self.reply(200, {"id_token": jwt.encode(claims, server.key, "RS256", {"kid": "k"}),
                         "refresh_token": f"refresh-token-{len(server.asked)}"})

    def log_message(self, *args):
        pass


@pytest.fixture
def issuer():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Issuer)
    server.url = f"http://127.0.0.1:{server.server_port}"
    server.left = []
    server.asked, server.claims, server.status, server.key = [], {}, 200, KEY
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def plane(tmp_path, issuer):
    return Plane(tmp_path, keycloak_url=f"{issuer.url}/keycloak", client_secret="hush")


def begin(plane, issuer):
    client = plane.client()
    query = parse_qs(urlsplit(client.get("/auth/sign-in").headers["location"]).query)
    issuer.nonce, issuer.challenge = query["nonce"][0], query["code_challenge"][0]
    assert query["redirect_uri"] == [f"{URL}/auth/callback"]
    return client, query["state"][0]


def sign_in(plane, issuer):
    client, state = begin(plane, issuer)
    return client, client.get(f"/auth/callback?code=c&state={state}")


def test_signing_in_and_out(plane, issuer):
    client, reply = sign_in(plane, issuer)
    assert reply.status_code == 303 and reply.headers["location"] == "/"
    cookie = next(c for c in reply.headers.get_list("set-cookie") if c.startswith("monkey="))
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert client.get("/api/me").json() == {"user": "ana", "role": "viewer", "groups": ["hr"], "token": None,
                                         "tools_client_id": "search-monkey-tools", "accounts": True, "desktop": False,
                                         "version": current_version(), "setup": {"ai": False, "monkeys": False}}
    stored = plane.db.row("SELECT * FROM sessions")
    assert cookie.split(";")[0].split("=")[1] not in str(stored) and b"refresh-token-1" not in stored["refresh"]
    assert client.post("/auth/sign-out").status_code == 403  # not from our page
    assert client.post("/auth/sign-out", headers={"Origin": URL}).json() == {"go": "/"}
    assert issuer.left == ["refresh-token-1"]  # there too, so that the next one has to say who they are
    assert client.get("/api/me").status_code == 401


def test_groups_that_the_company_changed_count_at_once(plane, issuer):
    """Someone new has no role until their groups are known."""
    issuer.claims = {"roles": []}

    def arrived(user):
        issuer.claims = {"roles": ["monkey-viewer"], "groups": ["/Finance"]}
        return user == "ana"

    plane.auth.arrived = arrived
    client, reply = sign_in(plane, issuer)
    assert reply.status_code == 303 and client.get("/api/me").json()["groups"] == ["Finance"]
    assert issuer.asked[-1]["grant_type"] == "refresh_token"


def test_the_highest_role_counts(plane, issuer):
    issuer.claims = {"roles": ["monkey-viewer", "monkey-admin", "admin"]}
    assert sign_in(plane, issuer)[0].get("/api/me").json()["role"] == "admin"


@pytest.mark.parametrize("claims, problem", [
    ({"roles": []}, "no role"),
    ({"roles": "monkey-admin"}, "no role"),  # not a list
    ({"roles": ["admin"]}, "no role"),
    ({"nonce": "another"}, "does not match"),
    ({"aud": "another"}, "not for this"),
    ({"exp": 1}, "expired"),
    ({"preferred_username": "a\nb"}, "no usable name"),
])
def test_sign_ins_that_do_not_count(plane, issuer, claims, problem):
    issuer.claims = claims
    client, reply = sign_in(plane, issuer)
    assert reply.status_code == 403 and problem in reply.text
    assert client.get("/api/me").status_code == 401


def test_forged_and_mixed_up_sign_ins(plane, issuer):
    client, state = begin(plane, issuer)
    assert client.get("/auth/callback?code=c&state=wrong").status_code == 403
    client, state = begin(plane, issuer)  # the victim's browser did not begin this
    assert plane.client().get(f"/auth/callback?code=c&state={state}").status_code == 403
    issuer.key = OTHER
    assert sign_in(plane, issuer)[1].status_code == 403
    issuer.key = KEY
    client, state = begin(plane, issuer)
    issuer.challenge = "of another sign-in"
    assert client.get(f"/auth/callback?code=c&state={state}").status_code == 403


def test_sessions_follow_the_account(plane, issuer):
    client, _ = sign_in(plane, issuer)
    client.get("/api/me")
    assert len(issuer.asked) == 1  # not at every request
    issuer.claims = {"roles": ["monkey-operator"]}
    plane.clock.now += CHECK_EVERY + 1
    assert client.get("/api/me").json()["role"] == "operator"
    assert issuer.asked[-1]["refresh_token"] == "refresh-token-1"
    issuer.status = 503  # its trouble is not the person's
    plane.clock.now += CHECK_EVERY + 1
    assert client.get("/api/me").status_code == 200
    issuer.status = 400  # blocked
    plane.clock.now += CHECK_EVERY + 1
    assert client.get("/api/me").status_code == 401
    issuer.status = 200
    assert client.get("/api/me").status_code == 401  # for good


def test_a_session_ends(plane, issuer):
    client, _ = sign_in(plane, issuer)
    plane.clock.now += SESSION + 1
    assert client.get("/api/me").status_code == 401


def test_without_a_sign_in_service(tmp_path):
    reply = Plane(tmp_path).client().get("/auth/sign-in")
    assert reply.status_code == 503 and "./monkey sign-in" in reply.text


# --- tokens

def test_tokens(plane):
    ana = plane.session("operator")
    made = ana.post("/api/tokens", json={"name": "ci", "role": "viewer", "days": 1}, headers={"Origin": URL})
    assert made.status_code == 201
    token = made.json()["token"]
    assert token not in str(plane.db.rows("SELECT * FROM tokens"))
    script = plane.client()
    script.headers["Authorization"] = f"Bearer {token}"
    assert script.get("/api/me").json()["role"] == "viewer"
    assert script.post("/api/tokens", json={"name": "more", "role": "viewer"}).status_code == 400
    assert "token" not in ana.get("/api/tokens").json()["tokens"][0]
    # Another person neither sees nor revokes it; an administrator does.
    other = plane.client("viewer")
    path = f"/api/tokens/{made.json()['id']}"
    assert all(t["owner"] == "viewer-1" for t in other.get("/api/tokens").json()["tokens"])
    assert other.delete(path).status_code == 404
    assert plane.client("admin").delete(path).status_code == 200
    assert script.get("/api/me").status_code == 401


def test_tokens_expire(plane):
    client = plane.client("operator")
    plane.clock.now += 91 * 86400
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize("change", [
    {"role": "admin"}, {"role": "root"}, {"name": ""}, {"days": 0}, {"days": 1000}, {"days": True},
    {"agents": []}, {"agents": ["none-1"]}, {"agents": "x"},
])
def test_tokens_that_cannot_be_made(plane, change):
    values = {"name": "t", "role": "operator", "agents": None, "days": 1} | change
    with pytest.raises(ValueError):
        plane.auth.new_token(Person("ana", "operator"), **values)


# --- programs that sign in with the provider

def program(plane, issuer, key=KEY, headers=None, **claims):
    given = {"iss": ISSUER, "aud": ["search-monkey-api", "account"], "exp": time.time() + 60, "azp": "tools",
             "preferred_username": "ana", "roles": ["monkey-viewer"], "groups": ["/hr"]} | claims
    client = plane.client()
    client.headers["Authorization"] = f"Bearer {jwt.encode(given, key, 'RS256', {'kid': 'k'} | (headers or {}))}"
    return client


def test_programs_sign_in(plane, issuer):
    client = program(plane, issuer)
    about = client.get("/api/me").json()
    assert (about["user"], about["role"], about["groups"], about["token"]) == ("ana", "viewer", ["hr"], "tools")
    mine = plane.create_long_ago(access={"hr": ["documents"]})
    plane.create_long_ago(access={"law": ["documents"]})
    assert [a["id"] for a in client.get("/api/agents").json()["agents"]] == [mine]
    # It cannot turn its few minutes into months, nor do what only an administrator may.
    assert client.post("/api/tokens", json={"name": "t", "role": "viewer"}).status_code == 400
    admin = program(plane, issuer, roles=["monkey-admin"])
    assert admin.get("/api/me").json()["role"] == "operator" and admin.get("/api/audit").status_code == 403


@pytest.mark.parametrize("claims, status", [
    ({"aud": "search-monkey"}, 401),  # what signs in a browser, or is for another service
    ({"aud": "account"}, 401),
    ({"exp": 1}, 401),
    ({"iss": "https://elsewhere.example"}, 401),
    ({"key": OTHER}, 401),
    ({"roles": []}, 403),
    ({"preferred_username": None}, 403),
])
def test_program_tokens_that_do_not_count(plane, issuer, claims, status):
    assert program(plane, issuer, **claims).get("/api/me").status_code == status
    assert plane.db.rows("SELECT * FROM audit WHERE action = 'sign in refused'") == []  # programs try again and again


def test_tokens_from_before_a_change_do_not_count(plane, issuer):
    plane.clock.now = time.time()
    client = program(plane, issuer, iat=int(time.time()) - 60)
    assert client.get("/api/me").status_code == 200
    plane.auth.person_changed("ana", "viewer", [])
    assert client.get("/api/me").status_code == 401
    assert program(plane, issuer, iat=int(time.time()) + 1).get("/api/me").status_code == 200  # a new one does
    assert program(plane, issuer, iat=int(time.time()) - 60, preferred_username="bob").get("/api/me").status_code == 200


def test_the_provider_is_away(tmp_path, issuer):
    plane = Plane(tmp_path, keycloak_url=f"{issuer.url}/keycloak", client_secret="hush")
    client = program(plane, issuer)
    issuer.shutdown()
    issuer.server_close()
    assert client.get("/api/me").status_code == 503  # not 401, which would have tools sign in again


def test_tools_learn_where_to_sign_in(tmp_path, issuer):
    path = "/.well-known/oauth-protected-resource/agents/hr-1/mcp"
    without = Plane(tmp_path).client()
    assert without.get(path).status_code == 404
    assert without.post("/agents/hr-1/mcp").headers["www-authenticate"] == "Bearer"
    client = Plane(tmp_path, keycloak_url=f"{issuer.url}/keycloak", client_secret="hush").client()
    reply = client.post("/agents/hr-1/mcp")
    assert reply.status_code == 401
    assert reply.headers["www-authenticate"] == f'Bearer resource_metadata="{URL}{path}"'
    about = client.get(path).json()
    assert about["resource"] == f"{URL}/agents/hr-1/mcp" and about["authorization_servers"] == [ISSUER]
    assert client.get("/agents/hr-1/api/agent").headers["www-authenticate"] == "Bearer"
    assert client.get(path.replace("hr-1", "HR%22")).status_code == 404


def test_a_link_signs_in_once(tmp_path):
    plane = Plane(tmp_path)  # without a sign-in service
    link = plane.auth.new_link()
    assert link.startswith(f"{URL}/auth/link?code=")
    client = plane.client()
    found = client.get(link)
    assert found.status_code == 303 and found.headers["location"] == "/"
    assert "httponly" in found.headers["set-cookie"].lower()
    plane.clock.now += CHECK_EVERY + 1  # when the sign-in service would be asked
    assert client.get("/api/me").json() == {
        "user": "local", "role": "admin", "groups": [], "token": None, "tools_client_id": "", "accounts": False, "desktop": False,
        "version": current_version(), "setup": {"ai": False, "monkeys": False, "providers": 0, "provider": None}}
    again = plane.client()
    assert again.get(link).status_code == 403 and again.get("/api/me").status_code == 401
    plane.clock.now += SESSION
    assert client.get("/api/me").status_code == 401


def test_links_end_and_cannot_be_guessed(tmp_path):
    plane = Plane(tmp_path)
    link = plane.auth.new_link()
    assert link.partition("code=")[2] not in str(plane.db.rows("SELECT * FROM links"))
    for wrong in ("/auth/link", "/auth/link?code=", "/auth/link?code=x"):
        assert plane.client().get(wrong).status_code == 403
    assert plane.client().get(link, headers={"Host": "elsewhere"}).status_code == 403
    plane.clock.now += 601
    assert plane.client().get(link).status_code == 403
    plane.auth.new_link()
    assert len(plane.db.rows("SELECT * FROM links")) == 1  # the old one is gone


def test_someone_signed_in_with_a_link_can_sign_out(tmp_path):
    plane = Plane(tmp_path)
    client = plane.client()
    client.get(plane.auth.new_link())
    assert client.post("/auth/sign-out", headers={"Origin": URL}).json() == {"go": "/"}
    assert client.get("/api/me").status_code == 401
