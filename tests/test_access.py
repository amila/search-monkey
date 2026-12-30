"""Who may use what: roles, sign-in, bindings, and a limited view of the index."""

import asyncio
import json

import pytest
from starlette.requests import HTTPConnection

from search_monkey import agent, keywords, store, tools
from search_monkey.config import Settings
from search_monkey.llm import Reply, ToolCall
from search_monkey.server.access import REFUSALS_A_MINUTE, Access, Audit
from search_monkey.server.agent_config import ConfigError, load_agent
from search_monkey.server.history import History
from search_monkey.server.jobs import NOTHING_TO_USE, Questions

SAM, ANA, BOB, PROXY = ("s" * 32, "a" * 32, "b" * 32, "p" * 32)
ENV = f"SAM={SAM}\nANA={ANA}\nBOB={BOB}\nPROXY={PROXY}\n"
AGENT = """
datasources: [hr, legal, handbook]
agent_workspace: out
roles:
  people: {datasources: [hr, handbook]}
  deals: {datasources: [legal]}
  keepers: {datasources: all, manage: true}
"""
ACCESS = """
providers:
  local:
    type: tokens
    users: {sam: {token_env: SAM}, ana: {token_env: ANA}, bob: {token_env: BOB}}
  okta: {type: header, secret_env: PROXY, user: X-User, groups: X-Groups}
bindings:
  - {role: people, provider: okta, groups: [HR, Personal]}
  - {role: people, provider: local, users: [sam]}
  - {role: deals, provider: okta, groups: [Legal], users: [zoe]}
  - {role: keepers, provider: local, users: [ana]}
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / ".env").write_text(ENV)
    (tmp_path / "agent.yaml").write_text(AGENT)
    (tmp_path / "access.yaml").write_text(ACCESS)
    return tmp_path


def open_access(folder):
    config = load_agent(folder)
    return Access(config, Audit(config.workspace / "logs" / "access.jsonl"))


def who(access, token=None, **headers):
    given = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    if token:
        given.append((b"authorization", f"Bearer {token}".encode()))
    identity = asyncio.run(access.identify(HTTPConnection({"type": "http", "headers": given})))
    return identity and access.principal(identity)


def audited(folder):
    return [json.loads(line) for line in (folder / "out/logs/access.jsonl").read_text().splitlines()]


# --- signing in, and the roles that follow


def test_a_token_gives_the_roles_of_its_user(folder):
    access = open_access(folder)
    sam, ana = who(access, SAM), who(access, ANA)
    assert (sam.id, sam.roles, sam.datasources, sam.manage) == (
        "local:sam", ("people",), {"hr", "handbook"}, False)
    assert ana.manage and ana.datasources == {"hr", "legal", "handbook"}
    assert who(access) is None and who(access, "x" * 32) is None
    assert who(access, BOB) is None  # known, but bound to nothing


def test_groups_from_elsewhere_become_roles_and_add_up(folder):
    access = open_access(folder)
    both = who(access, PROXY, x_user="kim", x_groups="Legal, HR,Other")
    assert both.roles == ("people", "deals") and both.datasources == {"hr", "legal", "handbook"}
    assert not both.manage
    assert who(access, PROXY, x_user="zoe").roles == ("deals",)
    assert who(access, PROXY, x_user="kim", x_groups="hr") is None  # names are exact
    # A group elsewhere that is called like a role here is not that role.
    assert who(access, PROXY, x_user="kim", x_groups="keepers") is None


def test_the_same_name_in_another_provider_is_someone_else(folder):
    access = open_access(folder)
    assert who(access, PROXY, x_user="ana") is None
    assert who(access, PROXY, x_user="sam", x_groups="Legal").id == "okta:sam"


def test_headers_count_only_from_the_proxy(folder):
    access = open_access(folder)
    assert who(access, x_user="zoe", x_groups="HR") is None
    assert who(access, "q" * 32, x_user="zoe", x_groups="HR") is None
    assert who(access, SAM, x_user="ana", x_groups="Legal").id == "local:sam"
    assert who(access, PROXY, x_groups="HR") is None  # no user
    # A user's own header, passed on beside the proxy's.
    for twice in ("x-user", "x-groups"):
        headers = [(b"authorization", f"Bearer {PROXY}".encode()), (b"x-user", b"zoe"),
                   (b"x-groups", b"HR"), (twice.encode(), b"HR")]
        conn = HTTPConnection({"type": "http", "headers": headers})
        assert asyncio.run(access.identify(conn)) is None
    assert who(access, PROXY, x_user="zoë", x_groups="HR").id == "okta:zoë"


# --- the files


@pytest.mark.parametrize("old, new, problem", [
    ("[legal]", "[law]", "no datasource law"),
    ("[legal]", "[]", "must be all, or a list"),
    ("[legal]", "[legal], manage: true", "manage needs datasources: all"),
    ("[legal]", "[legal], admin: true", "Unknown key"),
    ("handbook]\nagent", "{name: handbook, path: hr/book}]\nagent", "is inside hr"),
    ("handbook]\nagent", "{name: handbook, path: hr}]\nagent", "is inside"),
    ("roles:", "server: {auth_token: x}\nroles:", "does not say who is asking"),
    ("roles:", "server: {public_url: agent.example}\nroles:", "public_url"),
])
def test_roles_that_cannot_be_used(folder, old, new, problem):
    assert AGENT.count(old) == 1
    (folder / "agent.yaml").write_text(AGENT.replace(old, new))
    with pytest.raises(ConfigError, match=problem):
        load_agent(folder)


def test_empty_roles_are_not_taken_for_none(folder):
    (folder / "agent.yaml").write_text(AGENT.split("roles:")[0] + "roles: {}\n")
    with pytest.raises(ConfigError, match="at least one role"):
        load_agent(folder)


def test_roles_do_for_a_network_and_open_the_page_to_managers(folder):
    (folder / "agent.yaml").write_text(AGENT + "server: {host: 0.0.0.0}\n")
    assert load_agent(folder).page_edits


@pytest.mark.parametrize("old, new, problem", [
    ("role: deals", "role: dealers", "no role 'dealers'"),
    ("role: deals, provider: okta", "role: deals, provider: entra", "no provider 'entra'"),
    ("users: [sam]", "users: [sma]", "no user sma"),
    ("users: [sam]", "groups: [HR]", "gives no groups"),
    (", users: [sam]", "", "needs users, groups"),
    ("users: [sam]", "users: sam", "must be a list"),
    ("users: [sam]", "users: [12]", "must be text"),
    ("type: header", "type: ldap", "must be one of: tokens, header"),
    ("user: X-User", "users: X-User", "Unknown key"),
    (", groups: X-Groups", "", "gives no groups"),
    ("{token_env: SAM}", "{token_env: ANA}", "same token"),
    ("{token_env: SAM}", "{token_env: PROXY}", "same token"),
    ("{token_env: SAM}", "{token_env: NONE_SUCH}", "not set"),
    ("{token_env: SAM}", f"{{token: {SAM}}}", "Unknown key"),
    ("providers:", "people:", "Unknown key"),
    ("bindings:", "bindings: [", "Not valid YAML"),
])
def test_an_access_file_that_cannot_be_used(folder, old, new, problem):
    assert ACCESS.count(old) == 1
    (folder / "access.yaml").write_text(ACCESS.replace(old, new))
    with pytest.raises(ConfigError, match=problem):
        open_access(folder)


def test_a_missing_file_or_weak_token_stops_the_start(folder):
    (folder / ".env").write_text(ENV.replace(SAM, "short"))
    with pytest.raises(ConfigError, match="at least 32") as error:
        open_access(folder)
    assert "short" not in str(error.value)
    (folder / "access.yaml").unlink()
    with pytest.raises(ConfigError, match="no such file"):
        open_access(folder)


def test_warnings_for_what_nobody_can_use(folder):
    assert open_access(folder).warnings() == []
    (folder / "agent.yaml").write_text(
        AGENT.replace("[hr, handbook]}", "[hr]}").replace("  keepers: {datasources: all, manage: true}\n", ""))
    (folder / "access.yaml").write_text(
        "\n".join(line for line in ACCESS.splitlines() if "keepers" not in line and "deals" not in line))
    assert open_access(folder).warnings() == [
        "nobody has the role deals: access.yaml does not bind it", "no role can use the datasource handbook"]


def test_changes_apply_at_once_and_mistakes_do_not(folder):
    access = open_access(folder)
    file = folder / "access.yaml"
    file.write_text(ACCESS.replace("users: [sam]", "users: [bob]"))
    assert who(access, SAM) is None and who(access, BOB).roles == ("people",)
    for spoil in (lambda: file.write_text("bindings: ["), file.unlink):
        spoil()
        assert who(access, SAM) is None and who(access, BOB).roles == ("people",)
        assert "last good version" in access.error
    file.write_text(ACCESS)
    assert who(access, SAM) and access.error is None
    (folder / ".env").write_text(ENV.replace(SAM, "n" * 32))  # a new token for sam
    assert who(access, SAM) is None and who(access, "n" * 32).id == "local:sam"
    actions = [entry["action"] for entry in audited(folder)]
    assert actions == ["access file loaded", "access file not usable", "access file not usable",
                       "access file loaded", "access file loaded"]


def test_a_flood_of_refusals_is_not_all_logged(folder):
    audit = open_access(folder).audit
    for _ in range(REFUSALS_A_MINUTE * 2 + 5):
        audit.refused("not known")
    assert REFUSALS_A_MINUTE <= len(audited(folder)) <= REFUSALS_A_MINUTE * 2  # the minute may turn


# --- the index


@pytest.fixture
def index(tmp_path):
    path = str(tmp_path / "index")
    conn = store.connect(path)
    for n in range(12):  # better matches, all out of bounds
        store.replace_document(conn, store.Document(f"legal/secret{n}.pdf", f"s{n}", f"secret{n}"),
                               ["salary salary salary Zanzibar"])
    store.replace_document(conn, store.Document("hr/pay.pdf", "1", "pay"), ["The salary is paid monthly.", "More."])
    store.replace_document(conn, store.Document("hr/leave.pdf", "2", "leave"), ["Leave does not change a salary."])
    store.record_file(conn, "handbook/public name.pdf", "s3", 1, 1, "duplicate", "legal/secret3.pdf")
    conn.close()
    return path


def test_a_limited_view_has_only_its_own(index):
    everything = {doc["path"]: doc["doc_id"] for doc in store.list_documents(store.snapshot(index))}
    view = store.snapshot(index, {"hr"})
    assert [d["path"] for d in tools.list_docs(view)] == ["hr/pay.pdf", "hr/leave.pdf"]
    for exact in (False, True):  # the limit is of what may be seen, not of all that matches
        assert {h.title for h in tools.search(view, "salary", limit=2, exact=exact)} == {"pay", "leave"}
        assert tools.search(view, "Zanzibar", exact=exact) == []
        assert tools.search(view, "Zanz*" if exact else "salary OR Zanzibar", exact=exact, limit=50) == (
            [] if exact else tools.search(view, "salary", limit=50))
    hidden, nothing = everything["legal/secret1.pdf"], 999
    for name, args in (("read_pages", {"start": 1, "end": 1}), ("search", {"query": "salary"})):
        replies = [tools.run_tool(view, name, args | {"doc_id": n}).text.replace(str(n), "N")
                   for n in (hidden, nothing)]
        assert replies[0] == replies[1] and "No document with id" in replies[0]
    assert store.page_range(view, hidden, 1, 1) == [] == list(store.iter_pages(view, hidden))
    assert {page["title"] for page in store.iter_pages(view, None)} == {"pay", "leave"}
    assert set(store.document_hashes(view)) == {"hr/pay.pdf", "hr/leave.pdf"}
    with pytest.raises(tools.ToolError):
        keywords.extra_results(view, "salary", hidden, "")
    for listing in (store.file_records, store.find_files):  # these would name copies elsewhere
        with pytest.raises(RuntimeError):
            listing(view)


def test_query_syntax_does_not_reach_further(index):
    view = store.snapshot(index, {"hr"})
    for query in ("*", "path:legal", "doc_id:1", "kind:document", "(salary) OR (kind:page)", "NOT leave",
                  "salary OR (Zanzibar)", 'content:"Zanzibar"'):
        for exact in (False, True):
            assert "secret" not in tools.run_tool(view, "search", {"query": query, "exact": exact, "limit": 50}).text


def test_a_copy_goes_by_the_name_that_may_be_seen(index):
    view = store.snapshot(index, {"handbook"})
    (doc,) = tools.list_docs(view)
    assert (doc["path"], doc["title"]) == ("handbook/public name.pdf", "public name")
    (hit,) = tools.search(view, "Zanzibar")
    assert hit.title == "public name" and tools.read_pages(view, doc["doc_id"], 1, 1)[0].title == "public name"
    whole = store.snapshot(index, {"handbook", "legal"})
    assert "legal/secret3.pdf" in store.document_hashes(whole)


def test_every_kind_of_agent_keeps_the_rest_hidden(index_path):
    conn = store.connect(index_path)
    store.replace_document(conn, store.Document("legal/secret.pdf", "s", "secret"), ["Zanzibar"])
    store.replace_document(conn, store.Document("hr/pay.pdf", "1", "pay"), ["Salary.", "More."])
    store.record_file(conn, "handbook/public name.pdf", "s", 1, 1, "duplicate", "legal/secret.pdf")
    conn.close()
    view = store.snapshot(index_path, {"hr"})
    assert store.document_hashes(view) == {"hr/pay.pdf": "1"}
    assert [page["content"] for page in store.iter_pages(view, None)] == ["Salary.", "More."]
    assert store.page_range(view, 1, 1, 1) == [] == list(store.iter_pages(view, 1))
    assert store.get_document(view, 1) is None
    for listing in (store.file_records, store.find_files):
        with pytest.raises(RuntimeError):
            listing(view)
    copy = store.snapshot(index_path, {"handbook"})
    assert [(doc["path"], doc["title"]) for doc in tools.list_docs(copy)] == [("handbook/public name.pdf", "public name")]
    assert tools.read_pages(copy, 1, 1, 1)[0].title == "public name"
    nobody = store.snapshot(index_path, set())
    assert tools.list_docs(nobody) == [] == list(store.iter_pages(nobody, None))


def test_names_that_begin_alike_are_not_mixed_up(tmp_path):
    path = str(tmp_path / "index")
    conn = store.connect(path)
    for name in ("hr-old/a.pdf", "HR/b.pdf", "a.pdf"):
        store.replace_document(conn, store.Document(name, name, name), ["text"])
    conn.close()
    assert tools.list_docs(store.snapshot(path, {"hr"})) == [] == tools.search(store.snapshot(path, set()), "text")


# --- questions


class Snoop:
    """A model that tries to read every document, whatever it was told."""

    model = "snoop"

    def __init__(self):
        self.seen = []

    def chat(self, messages, tools=None, schema=None):
        self.seen.append(json.dumps([m["content"] for m in messages]))
        turn = sum(m["role"] == "tool" for m in messages)
        if tools and turn < 14:
            call = ToolCall("read_pages", {"doc_id": turn + 1, "start": 1, "end": 1}, str(turn))
            return Reply("", [call])
        return Reply("Not found.")


@pytest.fixture
def asking(folder, index):
    access, model = open_access(folder), Snoop()
    settings = Settings(folder, folder / "m", index, log_path=folder / "q.jsonl", max_tool_calls=14)
    history = History(folder / "h.db")
    yield access, model, Questions(settings, model, history, access=access)
    history.close()


def test_the_model_never_gets_what_the_person_may_not_see(asking, folder):
    access, model, questions = asking
    job = questions.submit("Salary?", "rest", who(access, SAM))
    assert job.finished.wait(20) and job.status == "done", job.error
    seen = "".join(model.seen)
    assert "The salary is paid monthly" in seen
    # The copy of secret3 is in the handbook, which sam may use, but its other name is not told.
    assert "legal" not in seen and "secret" not in seen and "public name" in seen
    job = questions.submit("Salary?", "rest", who(access, ANA))
    assert job.finished.wait(20) and "secret1" in "".join(model.seen)
    entries = audited(folder)
    assert [(e["action"], e["user"]) for e in entries] == [("ask", "local:sam"), ("ask", "local:ana")]
    text = json.dumps(entries)
    assert "Salary?" not in text and not any(secret in text for secret in (SAM, ANA, PROXY))


def test_questions_are_for_their_owner_while_they_have_access(asking, folder):
    access, _, questions = asking
    sam, ana, kim = who(access, SAM), who(access, ANA), who(access, PROXY, x_user="kim", x_groups="HR")
    jobs = [questions.submit(q, "rest", p) for q, p in (("sam's", sam), ("ana's", ana))]
    for job in jobs:
        # Before and after it is saved.
        assert questions.get(job.id, kim) is None and questions.find(principal=kim) == ([], 0)
    assert all(job.finished.wait(20) for job in jobs)
    assert questions.find(principal=kim) == ([], 0)
    assert [q["question"] for q in questions.find(principal=sam)[0]] == ["sam's"]
    assert questions.find("ana", principal=sam) == ([], 0)
    assert questions.get(jobs[1].id, sam) is None and questions.get(jobs[0].id, sam)["asked_by"] == "local:sam"
    assert questions.find(principal=ana)[1] == 2

    # Fewer datasources than the answer may have used: it is gone, until they are back.
    (folder / "agent.yaml").write_text(AGENT.replace("[hr, handbook]", "[handbook]"))
    less = who(open_access(folder), SAM)
    assert questions.get(jobs[0].id, less) is None and questions.find(principal=less) == ([], 0)
    assert questions.find(principal=sam)[1] == 1


def test_access_lost_while_a_question_waits(asking, folder):
    access, model, questions = asking
    sam = who(access, SAM)
    (folder / "access.yaml").write_text(ACCESS.replace("users: [sam]", "users: [bob]"))
    job = questions.submit("Salary?", "rest", sam)
    assert job.finished.wait(20)
    assert job.status == "failed" and "no longer have access" in job.error and not model.seen


def test_nothing_to_use_needs_no_model(asking, folder, tmp_path):
    access, model, questions = asking
    conn = store.connect(questions._settings.index_path)
    for path in [p for p in store.document_hashes(conn) if p.startswith("legal")]:
        store.delete_document(conn, path)
    conn.close()
    job = questions.submit("Salary?", "rest", who(access, PROXY, x_user="zoe"))
    assert job.finished.wait(20)
    assert job.as_dict()["answer"] == NOTHING_TO_USE and job.answer.not_found and not model.seen


def test_a_follow_up_goes_on_only_from_ones_own_question(asking, folder):
    access, model, questions = asking
    sam, ana = who(access, SAM), who(access, ANA)
    kim = who(access, PROXY, x_user="kim", x_groups="HR")
    first = questions.submit("Salary?", "rest", sam)
    assert first.finished.wait(20)
    for other in (kim, ana):  # ana manages the agent, and can read it
        with pytest.raises(ValueError, match="not yours"):
            questions.submit("And before?", "rest", other, first.id)
    with pytest.raises(ValueError, match="not there"):
        questions.submit("And before?", "rest", sam, "none")
    model.seen.clear()
    second = questions.submit("And before?", "rest", sam, first.id)
    assert second.finished.wait(20) and "Salary?" in model.seen[0]
    third = questions.submit("And after?", "rest", sam, second.id)
    model.seen.clear()
    assert third.finished.wait(20)
    assert questions.get(third.id, sam)["follows"] == {"id": second.id, "question": "And before?"}
    assert [text for text, _ in questions._earlier(third)] == ["Salary?", "And before?"]

    # Theirs alone, also for those who manage the agent.
    assert questions.find(principal=ana)[1] == 3 and questions.find(principal=ana, mine=True) == ([], 0)
    assert questions.find(principal=sam, mine=True)[1] == 3


def test_a_conversation_is_not_told_again_once_access_to_it_is_lost(asking, folder):
    access, model, questions = asking
    sam = who(access, SAM)
    first = questions.submit("Salary?", "rest", sam)
    assert first.finished.wait(20)
    (folder / "agent.yaml").write_text(AGENT.replace("[hr, handbook]", "[handbook]"))
    questions._access = open_access(folder)  # as if it changed while the next question waited
    model.seen.clear()
    job = questions.submit("And before?", "rest", sam, first.id)
    assert job.finished.wait(20) and job.status == "failed" and "not there" in job.error and not model.seen
