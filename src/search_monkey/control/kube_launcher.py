"""Runs agents as pods in Kubernetes. The other Driver, for Docker, is in launcher.py.

It runs beside the control plane, and alone holds the right to make pods. That right is for one
namespace, which refuses pods with special rights, so it is worth less than Docker's socket.
What an agent may reach is decided by the network policies in deploy/kubernetes.
Shares and folders of the server cannot be attached yet; uploads and S3 buckets work.
"""

import json
import os
import re
import ssl
import time
from pathlib import Path

import httpx

from .launcher import (
    AGENT_PORT, CONNECTOR, CONNECTOR_COMMAND, CONNECTOR_MEMORY_MB, CONNECTOR_PREFIX, CONVERTER, CONVERTER_COMMAND, CONVERTER_CPUS, CONVERTER_MEMORY_MB, INTERNAL_PORT, KEPT,
    LABEL, LAUNCH, NEAR, NO_CONVERTER, RUN, STOP_SECONDS, USER, LaunchError, Names, Things, container_name, create_app,
)

ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
MANIFESTS = ", ".join((
    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"))
START_SECONDS = 60  # with fetching the image; LauncherClient waits for 90
UID, GID = map(int, USER.split(":"))
NOT_YET = "Shares and server folders cannot be attached on Kubernetes yet. Upload the documents, or use an S3 bucket."


class Registry:
    """Where the versions of search-monkey are. An id is a manifest's digest."""

    def __init__(self, http: httpx.Client, repository: str, tag: str):
        self._http, self._path, self._tag = http, f"/v2/{repository}", tag
        self._built: dict[str, str] = {}  # what a digest names never changes

    def _manifest(self, reference: str) -> httpx.Response | None:
        response = self._http.get(f"{self._path}/manifests/{reference}", headers={"Accept": MANIFESTS})
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response

    def _look(self, tag: str) -> str | None:
        found = self._manifest(tag)
        if found is None:
            return None
        digest = found.headers["docker-content-digest"]
        if digest not in self._built:
            about = self._http.get(f"{self._path}/blobs/{found.json()['config']['digest']}")
            about.raise_for_status()
            self._built[digest] = about.json().get("created", "")
        return digest

    def images(self) -> dict:
        current = self._look(self._tag)
        if current is None:
            raise LaunchError(f"There is no image called {self._tag} in the registry")
        listed = self._http.get(f"{self._path}/tags/list")
        listed.raise_for_status()
        kept = [self._look(tag) for tag in listed.json().get("tags") or () if tag.startswith(f"{KEPT}-")]
        return {"current": current, "built": {i: self._built[i] for i in [current, *kept] if i}}

    @staticmethod
    def _kept(image: str) -> str:
        return f"{KEPT}-{image.removeprefix('sha256:')[:32]}"

    def keep(self, image: str) -> None:
        """A name of its own, so that it stays when the current one is replaced."""
        found = self._manifest(image)
        if found is None:
            raise LaunchError("That version of Search Monkey is not in the registry")
        self._http.put(f"{self._path}/manifests/{self._kept(image)}", content=found.content,
                       headers={"Content-Type": found.headers["content-type"]}).raise_for_status()

    def forget(self, image: str) -> None:
        response = self._http.delete(f"{self._path}/manifests/{self._kept(image)}")
        if response.status_code != 404:
            response.raise_for_status()


class Pulled:
    """The same for an image from a registry elsewhere, which this may not write to. The current version
    is the one that this pod itself runs. Earlier ones are only remembered, so the registry must keep them."""

    def __init__(self, own_pod, kept: Path, now=time.time):
        self._own_pod, self._path, self._now = own_pod, kept, now
        self._current = ""

    def _known(self) -> dict[str, str]:
        """When each version was first used here, by digest."""
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _write(self, known: dict[str, str]) -> None:
        new = self._path.with_suffix(".new")
        new.write_text(json.dumps(known), encoding="utf-8")
        new.replace(self._path)

    def images(self) -> dict:
        known = self._known()
        if not self._current:
            statuses = self._own_pod().get("status", {}).get("containerStatuses") or ()
            image = next((one.get("imageID", "") for one in statuses if one.get("name") == "launcher"), "")
            found = re.search(r"@(sha256:[0-9a-f]{64})$", image)
            if not found:
                raise LaunchError("Kubernetes does not say yet which version this is" if not image else
                                  "Search Monkey's image must come from a registry, so that monkeys can use the same")
            self._current = found[1]
        if self._current not in known:
            known[self._current] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._now()))
            self._write(known)
        return {"current": self._current, "built": known}

    def keep(self, image: str) -> None:
        if image not in self.images()["built"]:
            raise LaunchError("That version of Search Monkey is not known here")

    def forget(self, image: str) -> None:
        known = self._known()
        if known.pop(image, None):
            self._write(known)


class KubernetesDriver:
    """One pod and one service for each agent, in the namespace of the control plane."""

    def __init__(self, http: httpx.Client, registry: Registry | Pulled, namespace: str, image: str, claim: str,
                 connector_image: str, control: str = "control", converter_image: str = "", wait=time.sleep, clock=time.monotonic):
        self._http, self._registry = http, registry
        self._root = f"/api/v1/namespaces/{namespace}"
        self._image, self._claim, self._control = image, claim, control
        self._connector_image, self._converter_image = connector_image, converter_image
        self._sleep, self._clock = wait, clock
        self._last: dict[str, str] = {}  # what stopped agents had logged, since that goes with the pod

    def _call(self, method: str, path: str, missing_ok: bool = False, **options) -> httpx.Response | None:
        response = self._http.request(method, self._root + path, **options)
        if response.status_code == 404 and missing_ok:
            return None
        if response.is_error:
            try:
                why = response.json()["message"]
            except (ValueError, KeyError, TypeError):
                why = response.text
            raise LaunchError(f"Kubernetes refused: {why[:400]}")
        return response

    def _pod(self, agent_id: str) -> dict | None:
        found = self._call("GET", f"/pods/{container_name(agent_id)}", missing_ok=True)
        if found is None:
            return None
        pod = found.json()
        if pod["metadata"].get("labels", {}).get(LABEL) != agent_id:
            raise LaunchError(f"{container_name(agent_id)} is not a pod of ours")
        return pod

    @staticmethod
    def _state(pod: dict) -> dict:
        """The state of its one container; empty while there is none."""
        statuses = pod.get("status", {}).get("containerStatuses") or [{}]
        return statuses[0].get("state") or {}

    def list(self) -> list[dict]:
        agents = []
        for pod in self._call("GET", "/pods", params={"labelSelector": LABEL}).json()["items"]:
            labels, ended = pod["metadata"]["labels"], self._state(pod).get("terminated")
            over = bool(ended) or pod["status"].get("phase") in ("Succeeded", "Failed")
            agents.append({
                "id": labels[LABEL],
                "launch": labels.get(LAUNCH, ""),
                "running": not over,
                "exit_code": (ended or {}).get("exitCode", 1 if over else 0),
                "out_of_memory": (ended or {}).get("reason") == "OOMKilled",
                "attached": True,  # the network policies see to that
            })
        return agents

    def attach(self) -> None:
        pass

    def images(self) -> dict:
        return self._registry.images()

    def forget_images(self, images: Names) -> None:
        for image in images:
            self._registry.forget(image)

    def folders(self, path: str) -> Names:
        raise LaunchError(NOT_YET)

    def try_share(self, share: dict) -> int:
        raise LaunchError(NOT_YET)

    def can_attach(self) -> bool:
        return False

    def _delete_pod(self, agent_id: str, seconds: int) -> None:
        """Returns when it is gone, so that nothing else still writes to its state."""
        pod = self._pod(agent_id)
        if pod is None:
            return
        self._last[agent_id] = self._read_logs(agent_id, 1000)
        uid = pod["metadata"]["uid"]
        self._call("DELETE", f"/pods/{container_name(agent_id)}", missing_ok=True,
                   json={"gracePeriodSeconds": seconds, "preconditions": {"uid": uid}})
        until = self._clock() + seconds + 15
        while (pod := self._pod(agent_id)) and pod["metadata"]["uid"] == uid:
            if self._clock() > until:
                raise LaunchError("The monkey does not stop")
            self._sleep(0.5)

    def start(self, agent_id: str, launch: str, memory_mb: int, cpus: float,
              folders: dict[str, str], image: str, shares: dict[str, dict]) -> None:
        if folders or shares:
            raise LaunchError(NOT_YET)
        self._registry.keep(image)
        control = self._call("GET", f"/services/{self._control}").json()["spec"]["clusterIP"]
        self._delete_pod(agent_id, 1)
        name, labels = container_name(agent_id), {LABEL: agent_id}
        if self._call("GET", f"/services/{name}", missing_ok=True) is None:
            self._call("POST", "/services", json={
                "apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "labels": labels},
                "spec": {"selector": labels, "ports": [{"port": AGENT_PORT}]},
            })
        self._call("POST", "/pods", json=self._agent(agent_id, launch, memory_mb, cpus, image, control))
        self._last.pop(agent_id, None)
        until = self._clock() + START_SECONDS
        while True:
            pod = self._pod(agent_id)
            state = self._state(pod) if pod else {}
            if pod is None or "running" in state or "terminated" in state:
                return  # if it has ended already, list says how
            if self._clock() > until:
                waiting = state.get("waiting") or next(
                    (c for c in pod["status"].get("conditions") or () if c.get("status") == "False"), {})
                why = waiting.get("message") or waiting.get("reason") or "no reason was given"
                self._delete_pod(agent_id, 1)
                raise LaunchError(f"The pod did not start: {why[:300]}")
            self._sleep(0.5)

    def _agent(self, agent_id: str, launch: str, memory_mb: int, cpus: float, image: str, control: str) -> dict:
        def mount(part: str, read_only: bool) -> dict:
            return {"name": "data", "mountPath": f"/agent/{part}", "subPath": f"agents/{agent_id}/{part}",
                    "readOnly": read_only}

        return {
            "apiVersion": "v1", "kind": "Pod",
            "metadata": {"name": container_name(agent_id), "labels": {LABEL: agent_id, LAUNCH: launch}},
            "spec": {
                "restartPolicy": "Never",  # only the control plane starts agents
                "automountServiceAccountToken": False,
                "enableServiceLinks": False,
                "terminationGracePeriodSeconds": STOP_SECONDS,
                # Agents know one name, and can look up no other: that would be a way out for data.
                # The documents are on a disk that one machine at a time can use.
                "affinity": {"podAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
                    {"labelSelector": {"matchLabels": {"app": self._control}}, "topologyKey": "kubernetes.io/hostname"},
                ]}},
                "dnsPolicy": "None", "dnsConfig": {"nameservers": ["127.0.0.1"]},
                "hostAliases": [{"ip": control, "hostnames": ["control"]}],
                "securityContext": {
                    "runAsNonRoot": True, "runAsUser": UID, "runAsGroup": GID,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                "containers": [{
                    "name": "agent",
                    "image": f"{self._image}@{image}",
                    "command": ["search-monkey", "serve", "/agent/config"],
                    "env": [
                        {"name": "MONKEY_CONTROL_URL", "value": f"http://control:{INTERNAL_PORT}"},
                        {"name": "MONKEY_STATE_DIR", "value": "/agent/state"},
                        {"name": "HOME", "value": "/tmp"},
                    ],
                    "securityContext": {
                        "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {"memory": "128Mi", "cpu": "50m"},
                        "limits": {"memory": f"{memory_mb}Mi", "cpu": f"{int(cpus * 1000)}m"},
                    },
                    "volumeMounts": [
                        mount("config", True), mount("documents", True), mount("state", False),
                        {"name": "tmp", "mountPath": "/tmp"},
                    ],
                }],
                "volumes": [
                    {"name": "data", "persistentVolumeClaim": {"claimName": self._claim}},
                    {"name": "tmp", "emptyDir": {"medium": "Memory", "sizeLimit": "256Mi"}},
                ],
            },
        }

    def stop(self, agent_id: str) -> None:
        self._delete_pod(agent_id, STOP_SECONDS)

    def kill(self, agent_id: str) -> None:
        self._delete_pod(agent_id, 1)  # 0 would not wait for the machine to say that it is gone

    def remove(self, agent_id: str) -> None:
        self._delete_pod(agent_id, 1)
        self._last.pop(agent_id, None)
        self._call("DELETE", f"/services/{container_name(agent_id)}", missing_ok=True)

    def _read_logs(self, agent_id: str, lines: int) -> str:
        try:
            found = self._call("GET", f"/pods/{container_name(agent_id)}/log", missing_ok=True,
                               params={"tailLines": lines, "timestamps": "true"})
        except LaunchError:
            return ""  # its container has not started yet
        return found.text if found else ""

    def logs(self, agent_id: str, lines: int) -> str:
        if self._pod(agent_id):
            return self._read_logs(agent_id, lines)
        return "".join(self._last.get(agent_id, "").splitlines(keepends=True)[-lines:])

    # --- connectors, which the policy "connectors" lets reach the internet

    def collect(self, name: str, run: str, near: bool = False) -> None:
        """The policy "connectors-near" lets it into private networks."""
        self._run_for(name, self._connector_image, CONNECTOR_COMMAND, {RUN: run} | ({NEAR: ""} if near else {}), {"job": True, "out": False}, CONNECTOR_MEMORY_MB, 1)

    def can_convert(self) -> bool:
        return bool(self._converter_image)

    def convert(self, name: str, run: str) -> None:
        """The policy "converters" keeps it from any network."""
        if not self._converter_image:
            raise LaunchError(NO_CONVERTER)
        self._run_for(name, self._converter_image, CONVERTER_COMMAND, {RUN: run, CONVERTER: ""}, {"job": True, "out": True, "made": False},
                      CONVERTER_MEMORY_MB, CONVERTER_CPUS, tmp_mb=512)

    def _run_for(self, name: str, image: str, command: Names, labels: dict, parts: dict[str, bool], memory_mb: int, cpus: int,
                 tmp_mb: int = 64) -> None:
        """parts: the folders of the connector that it sees, and whether it may only read them."""
        self.drop_collector(name)
        mounts = [{"name": "data", "mountPath": f"/collect/{part}", "subPath": f"connectors/{name}/{part}", "readOnly": read_only}
                  for part, read_only in parts.items()]
        pod = self._agent(name, "", memory_mb, cpus, "", "")
        pod["metadata"] = {"name": CONNECTOR_PREFIX + name, "labels": {CONNECTOR: name} | labels}
        spec = pod["spec"]
        for only_agents in ("hostAliases", "dnsConfig"):
            del spec[only_agents]
        spec["volumes"][-1]["emptyDir"]["sizeLimit"] = f"{tmp_mb}Mi"
        spec |= {"dnsPolicy": "ClusterFirst", "terminationGracePeriodSeconds": 1}
        spec["containers"][0] |= {
            "name": "connector", "image": image, "imagePullPolicy": "Always", "command": command, "env": [{"name": "HOME", "value": "/tmp"}],
            "volumeMounts": [*mounts, {"name": "tmp", "mountPath": "/tmp"}]}
        self._call("POST", "/pods", json=pod)

    def collectors(self) -> Things:
        found = []
        for pod in self._call("GET", "/pods", params={"labelSelector": CONNECTOR}).json()["items"]:
            labels, ended = pod["metadata"]["labels"], self._state(pod).get("terminated")
            # Kubernetes would try for ever.
            no_image = self._state(pod).get("waiting", {}).get("reason") in ("ImagePullBackOff", "InvalidImageName")
            over = bool(ended) or no_image or pod["status"].get("phase") in ("Succeeded", "Failed")
            found.append({"id": labels[CONNECTOR], "run": labels.get(RUN, ""), "running": not over, "no_image": no_image, "converts": CONVERTER in labels,
                          "out_of_memory": (ended or {}).get("reason") == "OOMKilled"})
        return found

    def drop_collector(self, name: str) -> None:
        """Returns when it is gone, as nothing of it may write any more."""
        path = f"/pods/{CONNECTOR_PREFIX}{name}"
        until = self._clock() + 30
        while found := self._call("GET", path, missing_ok=True):
            about = found.json()["metadata"]
            if about.get("labels", {}).get(CONNECTOR) != name:
                raise LaunchError(f"{CONNECTOR_PREFIX}{name} is not a pod of ours")
            if self._clock() > until:
                raise LaunchError("The connector does not stop")
            if "deletionTimestamp" not in about:
                self._call("DELETE", path, missing_ok=True,
                           json={"gracePeriodSeconds": 1, "preconditions": {"uid": about["uid"]}})
            self._sleep(0.5)


def split_image(whole: str) -> tuple[str, str]:
    """The name and the tag. A registry's port is not a tag, and a digest is left out."""
    whole = whole.partition("@")[0]
    folder, slash, last = whole.rpartition("/")
    name, _, tag = last.partition(":")
    return folder + slash + name, tag


class _Token(httpx.Auth):
    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {(ACCOUNT / 'token').read_text()}"  # it is renewed at times
        yield request


def main() -> None:
    import uvicorn

    host, port = os.environ["KUBERNETES_SERVICE_HOST"], os.environ["KUBERNETES_SERVICE_PORT"]
    api = httpx.Client(base_url=f"https://{host}:{port}", auth=_Token(), timeout=30, trust_env=False,
                       verify=ssl.create_default_context(cafile=str(ACCOUNT / "ca.crt")))
    image, tag = split_image(os.environ["AGENT_IMAGE"])  # as the machine sees it
    namespace = (ACCOUNT / "namespace").read_text().strip()
    if url := os.environ.get("REGISTRY_URL"):
        registry = Registry(httpx.Client(base_url=url, timeout=30, trust_env=False), image.partition("/")[2], tag)
    else:
        def own_pod() -> dict:
            response = api.get(f"/api/v1/namespaces/{namespace}/pods/{os.environ['HOSTNAME']}")
            if response.is_error:
                raise LaunchError(f"Kubernetes does not show this pod: status {response.status_code}")
            return response.json()

        registry = Pulled(own_pod, Path(os.environ["VERSIONS_FILE"]))
    driver = KubernetesDriver(api, registry, namespace, image, os.environ["DATA_CLAIM"], os.environ["CONNECTOR_IMAGE"],
                              converter_image=os.environ.get("CONVERTER_IMAGE", ""))
    uvicorn.run(create_app(driver), uds=os.environ.get("LAUNCHER_SOCKET", "/run/launcher/launcher.sock"),
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
