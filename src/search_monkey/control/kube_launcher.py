"""Runs agents as pods in Kubernetes. The other Driver, for Docker, is in launcher.py.

It runs beside the control plane, and alone holds the right to make pods. That right is for one
namespace, which refuses pods with special rights, so it is worth less than Docker's socket.
What an agent may reach is decided by the network policies in deploy/kubernetes.
Shares and folders of the server cannot be attached yet; uploads and S3 buckets work.
"""

import os
import ssl
import time
from pathlib import Path

import httpx

from .launcher import (
    AGENT_PORT, INTERNAL_PORT, KEPT, LABEL, LAUNCH, STOP_SECONDS, USER, LaunchError, Names, container_name, create_app,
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


class KubernetesDriver:
    """One pod and one service for each agent, in the namespace of the control plane."""

    def __init__(self, http: httpx.Client, registry: Registry, namespace: str, image: str, claim: str,
                 control: str = "control", wait=time.sleep, clock=time.monotonic):
        self._http, self._registry = http, registry
        self._root = f"/api/v1/namespaces/{namespace}"
        self._image, self._claim, self._control = image, claim, control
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


class _Token(httpx.Auth):
    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {(ACCOUNT / 'token').read_text()}"  # it is renewed at times
        yield request


def main() -> None:
    import uvicorn

    host, port = os.environ["KUBERNETES_SERVICE_HOST"], os.environ["KUBERNETES_SERVICE_PORT"]
    api = httpx.Client(base_url=f"https://{host}:{port}", auth=_Token(), timeout=30, trust_env=False,
                       verify=ssl.create_default_context(cafile=str(ACCOUNT / "ca.crt")))
    image, _, tag = os.environ["AGENT_IMAGE"].rpartition(":")  # as the machine sees it
    registry = Registry(httpx.Client(base_url=os.environ["REGISTRY_URL"], timeout=30, trust_env=False),
                        image.partition("/")[2], tag)
    driver = KubernetesDriver(api, registry, (ACCOUNT / "namespace").read_text().strip(), image, os.environ["DATA_CLAIM"])
    uvicorn.run(create_app(driver), uds=os.environ.get("LAUNCHER_SOCKET", "/run/launcher/launcher.sock"),
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
