"""search-monkey new: the folder it creates must work as it is."""

import stat

import pytest

from search_monkey.cli import main
from search_monkey.config import KEY_VARIABLES, PROVIDERS
from search_monkey.server.agent_config import load_agent


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for variable in KEY_VARIABLES.values():
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_creates_a_working_agent(tmp_path, capsys, provider):
    folder = tmp_path / "agents" / "finance"
    assert main(["new", str(folder), "--provider", provider]) == 0
    assert sorted(p.name for p in folder.iterdir()) == [".env", ".gitignore", "agent.yaml", "documents"]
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


def test_uses_an_existing_document_folder(tmp_path):
    documents = tmp_path / 'my "reports": #1'
    documents.mkdir()
    folder = tmp_path / "it's: a {test}"
    assert main(["new", str(folder), "--documents", str(documents)]) == 0
    agent = load_agent(folder / "agent.yaml")
    assert agent.name == folder.name
    assert agent.settings.sources[0][1] == documents.resolve()
    assert not (folder / "documents").exists()


def test_never_overwrites(tmp_path, capsys):
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "agent.yaml").write_text("mine")
    assert main(["new", str(tmp_path / "used")]) == 2
    assert (tmp_path / "used" / "agent.yaml").read_text() == "mine"
    assert main(["new", str(tmp_path / "used" / "agent.yaml")]) == 2
    (tmp_path / "empty").mkdir()
    assert main(["new", str(tmp_path / "empty")]) == 0


def test_refuses_document_folders_that_cannot_work(tmp_path, capsys):
    assert main(["new", str(tmp_path / "a"), "--documents", str(tmp_path / "missing")]) == 2
    assert main(["new", str(tmp_path / "a"), "--documents", str(tmp_path)]) == 2
    assert "inside the document folder" in capsys.readouterr().err
    assert not (tmp_path / "a").exists()


def test_folder_without_an_agent_file(tmp_path, capsys):
    assert main(["serve", str(tmp_path)]) == 2
    assert f"no agent.yaml in {tmp_path.resolve()}" in capsys.readouterr().err
