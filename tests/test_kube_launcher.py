"""Agents as pods, against a Kubernetes and a registry that are only notes."""

import hashlib
import json
from pathlib import Path

import httpx
import pytest
import yaml

from search_monkey.control.kube_launcher import KubernetesDriver, Pulled, Registry, split_image
from search_monkey.control.launcher import LaunchError

LAUNCH = "0123456789abcdef"


class FakeCluster:
    def __init__(self):
        self.pods, self.services = {}, {"control": {"spec": {"clusterIP": "10.43.0.9"}}}
        self.state, self.deletes, self.count = {"running": {}}, [], 0

    def __call__(self, request):
        parts = request.url.path.removeprefix("/api/v1/namespaces/monkeys/").split("/")
        kind = getattr(self, parts[0])
        if request.method == "POST":
            made = json.loads(request.content)
            self.count += 1
            made["metadata"]["uid"] = str(self.count)
            made["status"] = {"phase": "Running", "containerStatuses": [{"state": self.state}]}
            kind[made["metadata"]["name"]] = made
            return httpx.Response(201, json=made)
        if len(parts) == 1:
            return httpx.Response(200, json={"items": list(kind.values())})
        if parts[1] not in kind:
            return httpx.Response(404, json={"message": "not found"})
        if parts[-1] == "log":
            return httpx.Response(200, text="t one\nt two\n")
        if request.method == "DELETE":
            if parts[0] == "pods":
                self.deletes.append(json.loads(request.content)["gracePeriodSeconds"])
            del kind[parts[1]]
            return httpx.Response(200, json={})
        return httpx.Response(200, json=kind[parts[1]])


class FakeRegistry:
    def __init__(self):
        self.manifests, self.tags = {}, {}
        self.push("one")

    def push(self, name):
        content = json.dumps({"config": {"digest": name}}).encode()
        digest = "sha256:" + hashlib.sha256(content).hexdigest()
        self.manifests[digest] = content
        self.tags["local"] = digest
        return digest

    def __call__(self, request):
        kind, _, name = request.url.path.removeprefix("/v2/search-monkey/").partition("/")
        if kind == "tags":
            return httpx.Response(200, json={"tags": list(self.tags)})
        if kind == "blobs":
            return httpx.Response(200, json={"created": f"built {name}"})
        if request.method == "PUT":
            self.tags[name] = "sha256:" + hashlib.sha256(request.content).hexdigest()
            return httpx.Response(201)
        if request.method == "DELETE":
            return httpx.Response(202 if self.tags.pop(name, None) else 404)
        digest = self.tags.get(name, name)
        if digest not in self.manifests:
            return httpx.Response(404)
        return httpx.Response(200, content=self.manifests[digest],
                              headers={"docker-content-digest": digest, "content-type": "application/x"})


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://x")


@pytest.fixture
def cluster():
    return FakeCluster()


@pytest.fixture
def images():
    return FakeRegistry()


@pytest.fixture
def driver(cluster, images):
    time = [0.0]
    return KubernetesDriver(
        client(cluster), Registry(client(images), "search-monkey", "local"), "monkeys", "localhost:5000/search-monkey",
        "data", "localhost:5000/search-monkey-connectors:local", wait=lambda seconds: time.__setitem__(0, time[0] + seconds), clock=lambda: time[0])


def start(driver, image=None, folders=None, shares=None):
    image = image or driver.images()["current"]
    driver.start("hr", LAUNCH, 1024, 1.5, folders or {}, image, shares or {})
    return image


def test_an_agent_runs_locked_down(driver, cluster):
    image = start(driver)
    spec = cluster.pods["monkey-agent-hr"]["spec"]
    agent = spec["containers"][0]
    assert agent["image"] == f"localhost:5000/search-monkey@{image}"
    assert agent["resources"]["limits"] == {"memory": "1024Mi", "cpu": "1500m"}
    assert spec["automountServiceAccountToken"] is False and spec["restartPolicy"] == "Never"
    assert spec["hostAliases"] == [{"ip": "10.43.0.9", "hostnames": ["control"]}]
    assert spec["dnsConfig"] == {"nameservers": ["127.0.0.1"]}
    writable = [m["mountPath"] for m in agent["volumeMounts"] if not m.get("readOnly")]
    assert writable == ["/agent/state", "/tmp"]
    assert all(m["subPath"].startswith("agents/hr/") for m in agent["volumeMounts"] if m["name"] == "data")
    beside = spec["affinity"]["podAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
    assert beside[0]["labelSelector"] == {"matchLabels": {"app": "control"}}  # they share a disk
    assert "monkey-agent-hr" in cluster.services
    assert driver.list() == [{"id": "hr", "launch": LAUNCH, "running": True, "exit_code": 0,
                              "out_of_memory": False, "attached": True}]


def test_a_new_start_replaces_the_pod(driver, cluster):
    start(driver)
    first = cluster.pods["monkey-agent-hr"]["metadata"]["uid"]
    start(driver)
    assert cluster.pods["monkey-agent-hr"]["metadata"]["uid"] != first


def test_out_of_memory(driver, cluster):
    cluster.state = {"terminated": {"exitCode": 137, "reason": "OOMKilled"}}
    start(driver)
    found = driver.list()[0]
    assert (found["running"], found["exit_code"], found["out_of_memory"]) == (False, 137, True)


def test_a_pod_that_does_not_start(driver, cluster):
    cluster.state = {"waiting": {"reason": "ImagePullBackOff", "message": "no such image"}}
    with pytest.raises(LaunchError, match="no such image"):
        start(driver)
    assert not cluster.pods


def test_stop_kill_and_remove(driver, cluster):
    start(driver)
    driver.stop("hr")
    assert driver.logs("hr", 1) == "t two\n"  # still there to read
    driver.stop("hr")
    start(driver)
    driver.kill("hr")
    assert cluster.deletes == [15, 1]
    driver.remove("hr")
    assert "monkey-agent-hr" not in cluster.services


def test_a_pod_of_someone_else_is_left_alone(driver, cluster):
    cluster.pods["monkey-agent-hr"] = {"metadata": {"uid": "0", "labels": {}}}
    with pytest.raises(LaunchError, match="not a pod of ours"):
        driver.stop("hr")
    assert cluster.pods


def test_versions_in_use_are_kept(driver, images):
    old = start(driver)
    new = images.push("two")
    assert driver.images() == {"current": new, "built": {new: "built two", old: "built one"}}
    driver.forget_images([old])
    driver.forget_images([old])
    assert set(driver.images()["built"]) == {new}
    with pytest.raises(LaunchError, match="not in the registry"):
        start(driver, "sha256:" + "0" * 64)


def test_no_shares_or_folders_yet(driver, cluster):
    for options in ({"folders": {"a": "b"}}, {"shares": {"a": {}}}):
        with pytest.raises(LaunchError, match="yet"):
            start(driver, **options)
    assert not cluster.pods


def own_pod(image_id):
    return lambda: {"status": {"containerStatuses": [{"name": "control", "imageID": "x"},
                                                     {"name": "launcher", "imageID": image_id}]}}


def test_versions_from_a_registry_elsewhere(cluster, tmp_path):
    one, two = ("sha256:" + digit * 64 for digit in "12")
    kept = tmp_path / "versions.json"

    def driver(image):
        return KubernetesDriver(client(cluster), Pulled(own_pod(f"ghcr.io/me/monkey@{image}"), kept, now=lambda: 0),
                                "monkeys", "ghcr.io/me/monkey", "data", "ghcr.io/me/monkey-connectors:1")

    start(driver(one))
    assert cluster.pods["monkey-agent-hr"]["spec"]["containers"][0]["image"] == f"ghcr.io/me/monkey@{one}"
    later = driver(two)  # after an upgrade of the control plane
    assert later.images() == {"current": two, "built": dict.fromkeys((one, two), "1970-01-01T00:00:00Z")}
    start(later, one)
    later.forget_images([one])
    later.forget_images([one])
    assert set(driver(two).images()["built"]) == {two}
    with pytest.raises(LaunchError, match="not known"):
        start(later, one)


def test_a_version_that_no_registry_has(tmp_path):
    for image, why in (("", "not say yet"), ("sha256:" + "1" * 64, "from a registry")):
        with pytest.raises(LaunchError, match=why):
            Pulled(own_pod(image), tmp_path / "versions.json").images()


def test_names_of_images():
    for whole, found in {
        "localhost:5000/search-monkey:local": ("localhost:5000/search-monkey", "local"),
        "registry:5000/monkey": ("registry:5000/monkey", ""),
        "ghcr.io/me/monkey:1@sha256:00": ("ghcr.io/me/monkey", "1"),
    }.items():
        assert split_image(whole) == found


def test_a_connector_runs_apart_from_agents(driver, cluster):
    driver.collect("town", LAUNCH)
    pod = cluster.pods["monkey-connector-town"]
    assert pod["metadata"]["labels"] == {"search-monkey.connector": "town", "search-monkey.run": LAUNCH}
    spec, one = pod["spec"], pod["spec"]["containers"][0]
    assert spec["automountServiceAccountToken"] is False and "hostAliases" not in spec and spec["dnsPolicy"] == "ClusterFirst"
    assert one["securityContext"]["readOnlyRootFilesystem"] and one["env"] == [{"name": "HOME", "value": "/tmp"}]
    assert {m["subPath"]: m.get("readOnly") for m in one["volumeMounts"] if m["name"] == "data"} == {
        "connectors/town/job": True, "connectors/town/out": False}
    assert one["image"] == "localhost:5000/search-monkey-connectors:local"
    there = {"id": "town", "run": LAUNCH, "running": True, "no_image": False, "converts": False, "out_of_memory": False}
    assert driver.collectors() == [there]
    cluster.state = pod["status"] = {"containerStatuses": [{"state": {"waiting": {"reason": "ImagePullBackOff"}}}]}
    assert driver.collectors() == [there | {"running": False, "no_image": True}]
    driver.drop_collector("town")
    driver.drop_collector("town")
    assert not cluster.pods
    cluster.pods["monkey-connector-x"] = {"metadata": {"name": "monkey-connector-x", "uid": "1"}, "status": {}}
    with pytest.raises(LaunchError):
        driver.drop_collector("x")


def test_only_an_allowed_connector_reaches_private_networks(driver, cluster):
    driver.collect("town", LAUNCH, near=True)
    labels = cluster.pods["monkey-connector-town"]["metadata"]["labels"]
    assert labels == {"search-monkey.connector": "town", "search-monkey.run": LAUNCH, "search-monkey.near": ""}
    found = yaml.safe_load_all((Path(__file__).parents[1] / "deploy/kubernetes/control.yaml").read_text())
    policies = {one["metadata"]["name"]: one["spec"] for one in found if one and one["kind"] == "NetworkPolicy"}
    near = policies["connectors-near"]
    assert near["podSelector"] == {"matchExpressions": [{"key": "search-monkey.near", "operator": "Exists"}]} and near["policyTypes"] == ["Egress"]
    [way] = near["egress"]
    assert all(set(one) == {"port"} for one in way["ports"]) and all("ipBlock" in one for one in way["to"])  # never all ports, and no pods by name


def test_what_converts_reaches_nothing_but_the_documents(driver, cluster):
    assert driver.can_convert() is False and driver.can_attach() is False
    with pytest.raises(LaunchError, match="--with-converter"):
        driver.convert("town", LAUNCH)
    driver._converter_image = "localhost:5000/search-monkey-converter:local"
    assert driver.can_convert() is True
    driver.convert("town", LAUNCH)
    pod = cluster.pods["monkey-connector-town"]
    # By these labels the policy "converters" keeps it from every network, and "connectors" leaves it out.
    assert pod["metadata"]["labels"] == {"search-monkey.connector": "town", "search-monkey.converter": "", "search-monkey.run": LAUNCH}
    one = pod["spec"]["containers"][0]
    assert one["image"] == "localhost:5000/search-monkey-converter:local" and one["resources"]["limits"]["memory"] == "4096Mi"
    assert {m["subPath"]: m.get("readOnly") for m in one["volumeMounts"] if m["name"] == "data"} == {
        "connectors/town/job": True, "connectors/town/out": True, "connectors/town/made": False}
    assert driver.collectors()[0]["converts"] is True
