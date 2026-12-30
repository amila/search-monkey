"""The install scripts, with a docker and a kubectl that only write down what they are asked."""

import base64
import hashlib
import io
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from search_monkey.control.reachable import about

ROOT = Path(__file__).parents[1]

DOCKER = r"""#!/bin/sh
echo "docker $*" >> "$CALLS"
case "$*" in
  "version -f"*) echo "${DOCKER_VERSION:-28.1.0}" ;;
  "info -f {{.SecurityOptions}}") echo "${DOCKER_SECURITY:-[name=seccomp]}" ;;
  "info -f {{.MemTotal}}") echo 16000000000 ;;
  "volume inspect monkey-control") [ -n "${INSTALLED:-}" ] ;;
  *sign_in_link) echo "  http://localhost/auth/link?key=once" ;;
  "inspect -f {{.State.Running}}"*) echo true ;;
esac
"""

KUBECTL = r"""#!/bin/sh
echo "kubectl $*" >> "$CALLS"
case " $* " in *" -f - "*) cat >> "$CALLS" ;; *"/control.yaml "*) for last; do :; done; cat "$last" >> "$CALLS" ;; esac
case "$*" in
  "config current-context") echo mine ;;
  "config view --raw"*"--context mine") echo "apiVersion: v1" ;;
  "config view --raw"*) exit 1 ;;
  "config get-contexts"*) echo mine ;;
  "config view -o"*) echo https://cluster.example ;;
  "get --raw"*) ;;
  "get storageclass"*) echo '{"storageclass.kubernetes.io/is-default-class":"true"}' ;;
  "auth can-i"*) [ -z "${MAY_NOT:-}" ] ;;
  "get "*" "*) case " ${EXISTS:-} " in *" $2/$3 "*) ;; *) exit 1 ;; esac ;;
  "-n search-monkey get pod isolation"*) echo Succeeded ;;
  "-n search-monkey logs isolation"*) echo "${ISOLATION:-shut in}" ;;
  "-n search-monkey get configmap control"*PUBLIC_URL*) echo http://localhost:8400 ;;
  "-n search-monkey get configmap control"*KEYCLOAK_URL*) echo "${KEYCLOAK_URL:-}" ;;
  "-n search-monkey get configmap control"*OIDC_ISSUER*) echo "${OIDC_ISSUER:-}" ;;
  "-n search-monkey get configmap control"*"{.data}"*) echo "${CONFIG:-}" ;;
  "-n search-monkey get secret control"*master_key*) echo "${MASTER_KEY-b25lIGtleQ==}" ;;
  "-n search-monkey get secret control"*vault_key*) echo "${VAULT_KEY:-}" ;;
  "-n search-monkey get secret control"*vault_password*) echo "${VAULT_PASSWORD:-}" ;;
  "-n search-monkey get secret control"*keycloak_client_secret*) echo "${CLIENT_SECRET:-}" ;;
esac
"""


class Place:
    """A copy of the scripts, without the keys and settings of whoever runs the tests."""

    def __init__(self, folder):
        self.root = folder / "project"
        self.deploy = self.root / "deploy"
        shutil.copytree(ROOT / "deploy", self.deploy, ignore=shutil.ignore_patterns(".env*", "secrets", ".target", "backups"))
        shutil.copy(ROOT / "monkey", self.root)
        tools = folder / "bin"
        tools.mkdir()
        for name, text in (("docker", DOCKER), ("kubectl", KUBECTL)):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        self.calls_file = folder / "calls"
        self.calls_file.touch()
        self.env = {"PATH": f"{tools}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(folder), "CALLS": str(self.calls_file),
                    "TMPDIR": str(folder)}

    def monkey(self, *arguments, **env):
        self.calls_file.write_text("")
        return self.run(self.root / "monkey", *arguments, **env)

    def run(self, *command, **env):
        return subprocess.run([str(part) for part in command], env=self.env | env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)

    @property
    def calls(self):
        return self.calls_file.read_text()

    def setting(self, name):
        lines = (self.deploy / ".env").read_text().splitlines()
        return [line.partition("=")[2] for line in lines if line.startswith(f"{name}=")]


@pytest.fixture
def place(tmp_path):
    return Place(tmp_path)


@pytest.mark.parametrize("arguments, said", [
    (["fly"], 'no command "fly"'),
    (["up", "--fast", "yes"], "--fast is not an option"),
    (["up", "--url"], "needs a value"),
    (["up", "--url", "http://monkeys.example.com"], "--url must be like"),
    (["up", "--url", "https://a.example/$(id)"], "characters"),
    (["up", "--push", "registry.example/monkey:1"], "is for Kubernetes"),
    (["status"], "Nothing was started from here yet"),
])
def test_mistakes_are_explained_before_anything_happens(place, arguments, said):
    done = place.monkey(*arguments)
    assert done.returncode == 1 and said in done.stderr
    assert place.calls == "" and not (place.deploy / ".env").exists()


def test_help_needs_nothing(place):
    assert "./monkey up kubernetes" in place.monkey().stdout
    assert place.calls == ""


# --- Docker

def test_up_makes_the_settings_starts_it_and_gives_a_link(place):
    done = place.monkey("up")
    assert done.returncode == 0, done.stderr
    assert "auth/link?key=once" in done.stdout and "master_key somewhere safe" in done.stdout
    assert place.setting("PUBLIC_URL") == ["http://localhost:8400"]
    assert " up -d " in place.calls and " build --quiet control connectors" in place.calls
    assert (place.deploy / ".env").stat().st_mode & 0o077 == 0


def test_up_again_keeps_the_key_and_other_settings(place):
    place.monkey("up", "--url", "http://localhost:8500")
    key = (place.deploy / "secrets/master_key").read_text()
    with (place.deploy / ".env").open("a") as file:
        file.write("SERVER_FOLDERS=/srv/papers\n")
    assert place.monkey("up", INSTALLED="1").returncode == 0
    assert place.setting("PUBLIC_URL") == ["http://localhost:8500"]
    assert place.monkey("up", "--url", "https://monkeys.example.com", INSTALLED="1").returncode == 0
    assert place.setting("PUBLIC_URL") == ["https://monkeys.example.com"]
    assert place.setting("LISTEN_ON") == ["0.0.0.0"]
    assert place.setting("SERVER_FOLDERS")[-1] == "/srv/papers"
    assert (place.deploy / "secrets/master_key").read_text() == key


def test_the_vault_can_read_its_settings_whatever_the_umask(place):
    for file in (place.deploy / "vault").iterdir():
        file.chmod(0o600)
    place.monkey("up")
    assert all(file.stat().st_mode & 0o044 == 0o044 for file in (place.deploy / "vault").iterdir())


def test_the_vault_needs_no_key_that_people_have_to_keep(place):
    place.monkey("up")
    folder = place.deploy / "secrets"
    names = ("vault_key", "vault_password")
    made = {name: (folder / name).read_text() for name in names}
    assert len(set(made.values())) == 2 and all(re.fullmatch("[0-9a-f]{64}", value) for value in made.values())
    master = (folder / "master_key").read_text()
    for name in names:
        assert made[name] == hashlib.sha256(f"search-monkey {name} {master.strip()}".encode()).hexdigest()
        (folder / name).unlink()
    place.monkey("up", INSTALLED="1")
    assert made == {name: (folder / name).read_text() for name in names}


def test_up_refuses_when_the_key_is_somewhere_else(place):
    done = place.monkey("up", INSTALLED="1")
    assert done.returncode == 1 and "does not have its key" in done.stderr
    assert not (place.deploy / "secrets/master_key").exists()


@pytest.mark.parametrize("env, said", [
    ({"DOCKER_VERSION": "27.5.1"}, "too old"), ({"DOCKER_SECURITY": "[name=rootless]"}, "without root")])
def test_up_refuses_a_docker_that_would_not_work(place, env, said):
    done = place.monkey("up", **env)
    assert done.returncode == 1 and said in done.stderr
    assert " up -d " not in place.calls


def test_accounts_come_along(place):
    done = place.monkey("up")
    assert "People" in done.stdout and "set_up_accounts" in place.calls
    assert place.setting("KEYCLOAK_URL") == ["http://keycloak:8080/keycloak"]
    names = ("keycloak_admin", "keycloak_db", "keycloak_client_secret")
    kept = {name: (place.deploy / "secrets" / name).read_text() for name in names}
    assert len(set(kept.values())) == 3 and all(len(value.strip()) == 64 for value in kept.values())
    assert not any(value.strip() in place.calls + done.stdout + done.stderr for value in kept.values())
    place.monkey("up", INSTALLED="1")
    assert kept == {name: (place.deploy / "secrets" / name).read_text() for name in names}


def test_accounts_can_be_left_out(place):
    done = place.monkey("up", "--no-accounts")
    assert done.returncode == 0, done.stderr
    assert "set_up_accounts" not in place.calls and place.setting("KEYCLOAK_URL") == [""]
    place.monkey("up", INSTALLED="1")
    assert "set_up_accounts" not in place.calls  # it stays that way
    place.monkey("up", "--accounts", INSTALLED="1")
    assert "set_up_accounts" in place.calls and place.setting("COMPOSE_PROFILES") == ["accounts"]


def test_an_outside_sign_in_service_is_not_replaced_unasked(place):
    place.monkey("up")
    file = place.deploy / ".env"
    kept = [line for line in file.read_text().splitlines() if not line.startswith(("KEYCLOAK_URL", "COMPOSE_PROFILES"))]
    before = "\n".join([*kept, "OIDC_ISSUER=https://id.example/realms/x", "OIDC_CLIENT_ID=c", ""])
    file.write_text(before)
    done = place.monkey("up", INSTALLED="1")
    assert done.returncode == 1 and "https://id.example/realms/x" in done.stdout and "--yes" in done.stderr
    assert file.read_text() == before and " up -d " not in place.calls
    done = place.monkey("up", "--yes", INSTALLED="1")
    assert done.returncode == 0, done.stderr
    assert "OIDC_" not in file.read_text() and place.setting("KEYCLOAK_URL") == ["http://keycloak:8080/keycloak"]


def test_with_ollama(place):
    done = place.monkey("up", "--with-ollama", "--model", "qwen3.5:4b")
    assert done.returncode == 0, done.stderr
    assert place.setting("COMPOSE_PROFILES") == ["accounts,ollama"]
    assert place.setting("OLLAMA_URL") == ["http://ollama:11434"]
    assert "exec monkey-ollama ollama pull qwen3.5:4b" in place.calls


def test_down_deletes_nothing_and_uninstall_wants_a_person(place):
    place.monkey("up")
    assert place.monkey("down").returncode == 0
    assert " stop" in place.calls and " rm" not in place.calls and "--volumes" not in place.calls
    done = place.monkey("uninstall", "--yes")
    assert done.returncode == 1 and "in a terminal" in done.stderr
    assert " rm" not in place.calls and "--volumes" not in place.calls


# --- Kubernetes

def kubernetes(place, *arguments, **env):
    return place.monkey("up", "kubernetes", "--yes", "--image", "registry.example/monkey:1", *arguments, **env)


def test_kubernetes_asks_before_it_changes_a_cluster(place):
    done = place.monkey("up", "kubernetes")
    assert done.returncode == 1 and "Add --yes" in done.stderr
    assert "Cluster: mine, at https://cluster.example" in done.stdout
    assert "apply" not in place.calls and "create secret" not in place.calls


def test_kubernetes_up(place):
    done = kubernetes(place)
    assert done.returncode == 0, done.stderr
    assert "Agents are shut in" in done.stdout
    kept = place.deploy / "secrets/kubernetes-mine-master_key"
    assert f"--from-file=master_key={kept}" in place.calls
    assert kept.stat().st_mode & 0o077 == 0
    assert kept.read_text().strip() not in place.calls + done.stdout
    assert (place.deploy / ".target").read_text().startswith("place=kubernetes\ncontext=mine\n")


THERE = "secret/control configmap/control deployment/control pvc/control"
WITH_ACCOUNTS = {
    "EXISTS": f"{THERE} namespace/search-monkey-accounts secret/keycloak pvc/accounts deployment/keycloak",
    "CONFIG": '{"KEYCLOAK_URL":"http://k"}', "KEYCLOAK_URL": "http://k", "CLIENT_SECRET": "aHVzaA==",
}


@pytest.mark.parametrize(("image", "connectors"), [
    ("registry.example:5000/monkey:1", "registry.example:5000/monkey-connectors:1"),
    ("registry.example:5000/monkey", "registry.example:5000/monkey-connectors:latest"),
    ("ghcr.io/me/monkey:2@sha256:00", "ghcr.io/me/monkey-connectors:2"),
])
def test_the_image_of_connectors_is_beside_the_other(place, image, connectors):
    done = place.monkey("up", "kubernetes", "--yes", "--push" if "@" not in image else "--image", image)
    assert done.returncode == 0, done.stderr
    assert f'{{name: CONNECTOR_IMAGE, value: "{connectors}"}}' in place.calls and "localhost:5000" not in place.calls
    assert (f"-t {connectors} --push" in place.calls) == ("@" not in image)


def test_kubernetes_keeps_the_secrets_that_are_there(place):
    done = kubernetes(place, **WITH_ACCOUNTS, **vault_secrets("one key"))
    assert done.returncode == 0, done.stderr
    assert "create secret" not in place.calls and "patch secret" not in place.calls
    assert "rollout restart deployment/control" in place.calls and "set_up_accounts" in place.calls


def vault_secrets(master):
    made = {name: hashlib.sha256(f"search-monkey {name} {master}".encode()).hexdigest() for name in ("vault_key", "vault_password")}
    return {name.upper(): base64.b64encode(value.encode()).decode() for name, value in made.items()}


def test_kubernetes_makes_what_the_vault_needs_from_the_master_key(place):
    there = WITH_ACCOUNTS | {"MASTER_KEY": base64.b64encode(b"a key\n").decode()}
    assert kubernetes(place, **there).returncode == 0
    patched = [line for line in place.calls.splitlines() if "create secret" in line]
    assert len(patched) == 2 and "vault_key" in patched[0] and "vault_password" in patched[1]
    assert "create configmap vault" in place.calls
    assert kubernetes(place, **there, **vault_secrets("a key")).returncode == 0
    assert "create secret" not in place.calls  # they are right already
    done = kubernetes(place, **there | {"MASTER_KEY": ""})
    assert done.returncode == 1 and "could not be read" in done.stderr and "patch secret" not in place.calls


def test_kubernetes_adds_accounts_to_an_older_install(place):
    old = {"EXISTS": THERE, "CONFIG": '{"OIDC_ISSUER":"https://id.example"}', "OIDC_ISSUER": "https://id.example"}
    done = kubernetes(place, **old)
    assert done.returncode == 0, done.stderr
    assert "https://id.example" in done.stdout and '"OIDC_ISSUER":null' in place.calls
    changed = [line for line in place.calls.splitlines() if "secret" in line and ("create" in line or "patch" in line)]
    assert changed and not any("master_key" in line for line in changed)


def test_kubernetes_without_accounts(place):
    assert kubernetes(place, "--no-accounts").returncode == 0
    assert "create namespace search-monkey-accounts" not in place.calls and "kind: PersistentVolumeClaim\nmetadata: {name: accounts" not in place.calls
    assert "--from-literal=KEYCLOAK_URL= " in place.calls + " "
    left_out = {"EXISTS": THERE, "CONFIG": '{"KEYCLOAK_URL":""}'}
    assert kubernetes(place, **left_out).returncode == 0 and "set_up_accounts" not in place.calls  # it stays that way
    assert kubernetes(place, "--accounts", **left_out).returncode == 0 and "set_up_accounts" in place.calls


def test_accounts_whose_passwords_are_lost(place):
    done = kubernetes(place, **WITH_ACCOUNTS | {"EXISTS": f"{THERE} pvc/accounts"})
    assert done.returncode == 1 and "but not their passwords" in done.stderr
    assert "create secret" not in place.calls


@pytest.mark.parametrize("where", ["docker", "kubernetes"])
def test_backups_need_a_folder_and_restoring_a_person(place, tmp_path, where):
    for command in ("backup", "restore"):
        done = place.monkey(command, where)
        assert done.returncode == 1 and "Say which folder" in done.stderr
    assert "There is no backup in" in place.monkey("restore", where, tmp_path).stderr
    for name in ("state.tar", "documents.tar"):
        subprocess.run(["tar", "-cf", tmp_path / name, "-C", ROOT, "monkey"], check=True)
    done = place.monkey("restore", where, tmp_path, "--yes", EXISTS=THERE)
    assert done.returncode == 1 and "in a terminal" in done.stderr
    assert "scale" not in place.calls and " run " not in place.calls


@pytest.mark.parametrize("arguments, env, said", [
    (["--context", "theirs"], {}, "no cluster called theirs"),
    ([], {"MAY_NOT": "1"}, "You may not create namespaces"),
    ([], {"EXISTS": "pvc/control"}, "but not its key"),
])
def test_kubernetes_stops_before_it_changes_anything(place, arguments, env, said):
    done = kubernetes(place, *arguments, **env)
    assert done.returncode == 1 and said in done.stderr
    assert "apply" not in place.calls and "create secret" not in place.calls


def test_a_registry_of_someone_else_is_left_alone(place):
    done = place.monkey("up", "kubernetes", "--yes", EXISTS="namespace/registry")
    assert done.returncode == 1 and "not Search Monkey's" in done.stderr
    assert "apply" not in place.calls


def test_open_agents_are_not_passed_over(place):
    done = kubernetes(place, ISOLATION="open")
    assert done.returncode == 1 and "does not enforce network policies" in done.stderr
    assert kubernetes(place, "--skip-isolation-check", ISOLATION="open").returncode == 0


# --- what status says about models

def provider(kind="ollama", key=None):
    return {"name": "Models", "kind": kind, "key": key, "base_url": "http://ollama:11434/"}


def test_reachable():
    def answers(text):
        return lambda url, timeout: io.BytesIO(text)

    def refused(url, timeout):
        raise ConnectionRefusedError

    assert about(provider(), answers(b'{"models": [{"name": "b"}, {"name": "a"}]}')) == "Models: a, b"
    assert "no models yet" in about(provider(), answers(b'{"models": []}'))
    assert "no Ollama answers at" in about(provider(), refused)
    assert "no Ollama answers at" in about(provider(), answers(b"<html>"))
    assert about(provider("openai", b"sealed"), refused) == "Models: a hosted model, with a key"


def test_converting_is_added_and_stays(place):
    build = " build --quiet converter"
    place.monkey("up")
    assert build not in place.calls
    done = place.monkey("up", "--with-converter", INSTALLED="1")
    assert done.returncode == 0, done.stderr
    assert build in place.calls and place.setting("CONVERTER") == ["yes"]
    assert place.calls.index(build) < place.calls.rindex(" up -d ")
    place.monkey("up", INSTALLED="1")
    assert build in place.calls  # a new version of it too
    place.monkey("up", "--no-converter", INSTALLED="1")
    assert build not in place.calls and place.setting("CONVERTER") == ["no"] and "docker image rm" in place.calls


def test_converting_on_kubernetes(place):
    assert kubernetes(place).returncode == 0
    assert '{name: CONVERTER_IMAGE, value: ""}' in place.calls and "CONVERTER=" not in place.calls
    done = place.monkey("up", "kubernetes", "--yes", "--push", "registry.example/monkey:1", "--with-converter")
    assert done.returncode == 0, done.stderr
    assert '{name: CONVERTER_IMAGE, value: "registry.example/monkey-converter:1"}' in place.calls
    assert "-t registry.example/monkey-converter:1 --push" in place.calls and "--from-literal=CONVERTER=yes" in place.calls


# --- the guided setup

def answering(place, *answers, **env):
    place.calls_file.write_text("")
    return subprocess.run([str(place.root / "monkey"), "setup"], env=place.env | env, input="".join(f"{one}\n" for one in answers),
                          capture_output=True, text=True, timeout=60)


def test_setup_asks_and_then_does_up_with_docker(place):
    done = answering(place, "", "2", "no dot", "https://monkeys.example.com/", "", "")
    assert done.returncode == 0, done.stderr
    assert "./monkey up --url https://monkeys.example.com\n" in done.stdout
    assert place.setting("PUBLIC_URL") == ["https://monkeys.example.com"]
    assert " up -d " in place.calls


@pytest.mark.parametrize("answers", [(), ("", "", "", "2")])
def test_setup_that_is_stopped_changes_nothing(place, answers):
    done = answering(place, *answers)
    assert "Nothing was changed." in done.stdout + done.stderr
    assert not (place.deploy / ".env").exists() and " up -d " not in place.calls


def test_setup_asks_about_a_cluster(place):
    done = answering(place, "2", "9", "1", "", "3", "2")
    assert "Type a number from 1 to" in done.stdout
    assert "./monkey up kubernetes --context " in done.stdout and "--with-ollama" in done.stdout
    assert not (place.deploy / ".env").exists()
