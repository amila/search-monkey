"""Keeping what runs in step with what is wanted."""

import pytest
from control_fakes import Plane

from search_monkey.control.supervisor import FRESH, STARTING, STEADY, WAITS


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


@pytest.fixture
def agent(plane):
    return plane.create(memory_mb=2048, cpus=1.5)


def state(plane, agent):
    return plane.supervisor.status(plane.db.agent(agent))["state"]


def tick(plane):
    plane.supervisor.tick(wait=True)
    plane.supervisor.tick(wait=True)


def starts(plane):
    return len([d for d in plane.driver.done if d[0] == "start"])


def heartbeat(plane, agent):
    plane.supervisor.heard(plane.db.agent(agent), {"version": "1"})


def test_a_normal_life(plane, agent):
    assert state(plane, agent) == "stopped"
    plane.supervisor.start(agent)
    assert state(plane, agent) == "starting"
    tick(plane)
    launch = plane.db.agent(agent)["launch"]
    assert plane.driver.done == [("start", agent, launch, 2048, 1.5, {})]
    assert state(plane, agent) == "starting"
    heartbeat(plane, agent)
    assert state(plane, agent) == "running"
    plane.clock.now += FRESH + 1
    assert state(plane, agent) == "not responding"
    plane.supervisor.stop(agent)
    assert state(plane, agent) == "stopping"
    tick(plane)
    assert state(plane, agent) == "stopped"
    plane.supervisor.start(agent)
    tick(plane)
    assert plane.db.agent(agent)["failures"] == 0  # a stop is not a crash
    assert starts(plane) == 2


def test_one_stopped_while_learning_says_how_far_it_was(plane, agent):
    def says(status, **more):
        plane.supervisor.heard(plane.db.agent(agent), {"ingest": {"status": status, "current": "a.pdf", **more}})

    def learning():
        return plane.supervisor.status(plane.db.agent(agent))["learning"]

    plane.run(agent)
    says("converting", position=38, total=120)
    assert learning() is None  # it says so itself, in its report
    plane.supervisor.stop(agent)
    plane.supervisor.kill(agent)  # a second order changes nothing
    tick(plane)
    kept = {"status": "converting", "position": 38, "total": 120}
    assert state(plane, agent) == "stopped" and learning() == kept
    plane.run(agent)
    assert learning() is None
    plane.supervisor.stop(agent)  # before it said anything
    tick(plane)
    assert learning() == kept
    plane.run(agent)
    says("checking")
    plane.supervisor.stop(agent)  # while it looks at what is left
    tick(plane)
    assert learning() == kept
    plane.run(agent)
    says("idle")  # done
    plane.supervisor.stop(agent)
    tick(plane)
    assert state(plane, agent) == "stopped" and learning() is None


def test_no_first_heartbeat(plane, agent):
    plane.run(agent)
    plane.clock.now += STARTING + 1
    assert state(plane, agent) == "not responding"


def test_restart_gives_a_new_secret(plane, agent):
    before = plane.run(agent)
    heartbeat(plane, agent)
    plane.supervisor.restart(agent)
    tick(plane)
    row = plane.db.agent(agent)
    assert plane.settings.box.decrypt(row["secret"]).decode() != before
    assert [d[0] for d in plane.driver.done] == ["start", "stop", "start"]
    assert state(plane, agent) == "starting"  # the old heartbeat does not count
    assert row["failures"] == 0


def test_kill(plane, agent):
    plane.run(agent)
    plane.supervisor.kill(agent)
    tick(plane)
    assert state(plane, agent) == "stopped" and starts(plane) == 1


def test_crashes_wait_longer_and_then_end(plane, agent):
    plane.run(agent)
    for wait in WAITS:
        count = starts(plane)
        plane.driver.end(agent, 1)
        tick(plane)
        assert state(plane, agent) == "starting" and starts(plane) == count
        assert "exit code 1" in plane.db.agent(agent)["error"] and "last words" in plane.db.agent(agent)["error"]
        plane.clock.now += wait - 1
        tick(plane)
        assert starts(plane) == count
        plane.clock.now += 2
        tick(plane)
        assert starts(plane) == count + 1
    plane.driver.end(agent, 1)
    tick(plane)
    plane.clock.now += 10_000
    tick(plane)
    assert state(plane, agent) == "crashed" and starts(plane) == 1 + len(WAITS)
    plane.supervisor.start(agent)  # by hand
    tick(plane)
    assert starts(plane) == 2 + len(WAITS) and plane.db.agent(agent)["failures"] == 0


def test_a_steady_agent_is_forgiven(plane, agent):
    plane.run(agent)
    plane.driver.end(agent, 137, out_of_memory=True)
    tick(plane)
    assert "memory" in plane.db.agent(agent)["error"]
    plane.clock.now += WAITS[0] + 1
    tick(plane)
    assert plane.db.agent(agent)["failures"] == 1
    plane.clock.now += STEADY + 1
    tick(plane)
    assert plane.db.agent(agent)["failures"] == 0


def test_a_container_that_was_removed_comes_back(plane, agent):
    plane.run(agent)
    plane.driver.containers.clear()
    tick(plane)
    plane.clock.now += WAITS[0] + 1
    tick(plane)
    assert plane.driver.containers[agent]["running"]


def test_a_container_of_another_launch_is_replaced(plane, agent):
    """Such as when the control plane ended between writing the launch and starting it."""
    plane.run(agent)
    plane.driver.containers[agent]["launch"] = "other"
    tick(plane)
    assert plane.driver.containers[agent]["launch"] == plane.db.agent(agent)["launch"]


def test_a_start_that_fails(plane, agent):
    plane.db.write("DELETE FROM providers")
    plane.supervisor.start(agent)
    tick(plane)
    assert "no provider" in plane.db.agent(agent)["error"] and plane.db.agent(agent)["failures"] == 1


def test_the_launcher_is_away(plane, agent):
    plane.run(agent)
    plane.driver.broken = "gone"
    tick(plane)
    assert plane.supervisor.problem == "gone"
    assert plane.db.agent(agent)["failures"] == 0
    plane.driver.broken, plane.driver.attached = "", False
    tick(plane)
    assert plane.supervisor.problem == "" and ("attach",) in plane.driver.done


def test_unknown_containers_are_stopped_but_not_removed(plane):
    plane.driver.start("old-1", "x", 1, 1, {}, "one", {})
    tick(plane)
    assert plane.driver.done[1:] == [("stop", "old-1")]
