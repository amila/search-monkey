"""search-monkey new: the folder it creates must work as it is."""

import stat

import pytest

from search_monkey.cli import main
from search_monkey.config import KEY_VARIABLES, PROVIDERS
from search_monkey.server.agent_config import load_agent
from search_monkey.server.checks import CheckConfig, ChecksFile


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for variable in KEY_VARIABLES.values():
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_creates_a_working_agent(tmp_path, capsys, provider):
    folder = tmp_path / "agents" / "finance"
    assert main(["new", "finance", "--folder", str(folder), "--provider", provider]) == 0
    assert sorted(p.name for p in folder.iterdir()) == [".env", ".gitignore", "agent.yaml", "checks.yaml", "documents"]
    assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600
    agent = load_agent(folder)  # the folder stands for its agent.yaml
    assert (agent.name, agent.settings.provider) == ("finance", provider)
    assert agent.workspace == (folder / "workspace").resolve()
    assert agent.settings.sources == (("documents", (folder / "documents").resolve()),)
    said = capsys.readouterr().out
    assert f"serve {folder}" in said and str(folder / "documents") in said
    if variable := KEY_VARIABLES.get(provider):
        assert variable in said
        keys = folder / ".env"
        keys.write_text(keys.read_text().replace(f"{variable}=", f"{variable}=abc"))
        assert load_agent(folder).settings.api_key == "abc"


def test_by_words_or_by_meaning(tmp_path, monkeypatch, capsys):
    assert main(["new", "a", "--folder", str(tmp_path / "a"), "--search", "meaning", "--chunks", "pages"]) == 0
    assert "ollama pull embeddinggemma" in capsys.readouterr().out
    settings = load_agent(tmp_path / "a").settings
    assert (settings.search, settings.embedding_provider, settings.chunks) == ("meaning", "ollama", "pages")
    assert main(["new", "b", "--folder", str(tmp_path / "b")]) == 0  # a script is not asked
    assert load_agent(tmp_path / "b").settings.search == "words"

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    for number, (given, search) in enumerate(((["", ], "words"), (["what?", "2"], "meaning"))):
        monkeypatch.setattr("builtins.input", lambda prompt, left=list(given): left.pop(0))
        folder = tmp_path / f"asked-{number}"
        assert main(["new", "c", "--folder", str(folder)]) == 0
        assert load_agent(folder).settings.search == search


def test_uses_an_existing_document_folder(tmp_path):
    documents = tmp_path / 'my "reports": #1'
    documents.mkdir()
    folder = tmp_path / "it's: a {test}"
    assert main(["new", folder.name, "--folder", str(folder), "--documents", str(documents)]) == 0
    agent = load_agent(folder / "agent.yaml")
    assert agent.name == folder.name
    assert agent.settings.sources[0][1] == documents.resolve()
    assert not (folder / "documents").exists()


def test_never_overwrites(tmp_path, capsys):
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "agent.yaml").write_text("mine")
    assert main(["new", "x", "--folder", str(tmp_path / "used")]) == 2
    assert (tmp_path / "used" / "agent.yaml").read_text() == "mine"
    assert main(["new", "x", "--folder", str(tmp_path / "used" / "agent.yaml")]) == 2
    (tmp_path / "empty").mkdir()
    assert main(["new", "x", "--folder", str(tmp_path / "empty")]) == 0


def test_refuses_document_folders_that_cannot_work(tmp_path, capsys):
    assert main(["new", "a", "--folder", str(tmp_path / "a"), "--documents", str(tmp_path / "missing")]) == 2
    assert main(["new", "a", "--folder", str(tmp_path / "a"), "--documents", str(tmp_path)]) == 2
    assert "inside the document folder" in capsys.readouterr().err
    assert not (tmp_path / "a").exists()


def test_folder_without_an_agent_file(tmp_path, capsys):
    assert main(["serve", str(tmp_path)]) == 2
    assert f"no agent.yaml in {tmp_path.resolve()}" in capsys.readouterr().err


def test_folder_is_the_name_unless_given(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["new", " HR policies "]) == 0
    assert load_agent(tmp_path / "HR policies").name == "HR policies"
    said = capsys.readouterr().out
    assert "Created the agent HR policies in" in said and "serve 'HR policies'" in said

    name = 'Q/A "policies": 50% {new}'
    assert main(["new", name, "--folder", "agents/hr"]) == 0
    assert load_agent(tmp_path / "agents" / "hr").name == name
    assert "serve agents/hr" in capsys.readouterr().out


@pytest.mark.parametrize("name", [" ", ".", "..", "agents/hr", "/tmp/hr"])
def test_refuses_names_that_cannot_be_folders(tmp_path, monkeypatch, capsys, name):
    monkeypatch.chdir(tmp_path)
    assert main(["new", name]) == 2
    assert capsys.readouterr().err.startswith("error: ")
    assert not list(tmp_path.iterdir())


def test_the_sample_checks_work_as_they_are_and_uncommented(tmp_path):
    folder = tmp_path / "a"
    assert main(["new", "a", "--folder", str(folder)]) == 0
    path = load_agent(folder).checks_path
    assert ChecksFile(path).config == CheckConfig()
    top, sample = path.read_text().split("# questions:")
    path.write_text(top + "questions:" + sample.replace("\n#", "\n"))
    assert [bool(q["sources"]) for q in ChecksFile(path).config.questions] == [True, False]
