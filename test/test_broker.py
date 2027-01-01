"""The broker, with a Slurm and a Kubernetes that live in this file."""
import copy
import os
import re
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from slurm_mio import broker, conf, limits, pods, quota, settings, shape
from slurm_mio.kube import Trouble
from slurm_mio.slurm import Away

CLUSTER = {"name": "slurm-mio", "service": "svc-slurm-mio", "workspace": "ORG_A", "namespace": "u", "user": "u", "data": "/home/u/private/.slurm-mio", "job_prefix": "slurm", "version": "1", "image": "shell-image", "slurm": pods.SLURM, "slurm_image": "head-image"}


def n(value):
    return {"set": True, "infinite": False, "number": value}


UNSET = {"set": False, "infinite": False, "number": 0}
FOREVER = {"set": True, "infinite": True, "number": 0}           # --time=UNLIMITED


def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class FakeSlurm:
    def __init__(self, world):
        self.world, self.jobs, self.nodes, self.log = world, {}, {}, []
        self.mode = "up"                        # "away": no answer; "empty": the wrong answer of a slurmctld that is starting

    def job(self, number, **more):
        j = dict(job_id=number, array_job_id=n(0), array_task_id=UNSET, array_task_string="", array_max_tasks=n(0), job_state=["PENDING"], partition="batch",
                 hold=False, dependency="", eligible_time=n(0), state_reason="Resources", priority=n(1000 - number), extra="", admin_comment=" ",
                 restart_cnt=0, requeue=False, features="", submit_line="sbatch x.sh", start_time=n(0), time_limit=n(60), batch_flag=True,
                 tasks=n(1), cpus_per_task=n(1), cpus=n(1), memory_per_cpu=n(2048), memory_per_node=UNSET, tasks_per_node=n(0), node_count=n(1),
                 flags=["JOB_IMPLICIT_MAX_NODES"], minimum_cpus_per_node=n(1), tres_per_task="", tres_per_node="", tres_per_job="", tres_per_socket="",
                 cpus_per_tres="", memory_per_tres="", tasks_per_tres=n(0))
        j.update(more)
        self.jobs[broker.name_of(j) if not j["array_task_string"] else f"{number}_[]"] = j
        return j

    def show(self, what, name=None):
        if self.mode == "away" or self.mode == "empty" and what == "node":
            raise Away("Unable to contact slurm controller")
        if self.mode == "empty":
            return []
        return copy.deepcopy(list((self.jobs if what == "job" else self.nodes).values()))

    def script(self, job_id):
        return ""

    def command(self, *words, tool="scontrol"):
        if self.mode != "up":
            return "Unable to contact slurm controller"
        self.log.append(" ".join((tool,) + words))
        if words[0] == "show":
            sid, array = words[2], words[2].split("_")[0]
            if sid in map(broker.name_of, self.jobs.values()):
                return ""
            return f"Job {sid} not found" if sid != array and any(k.split("_")[0] == array for k in self.jobs) else "slurm_load_jobs error: Invalid job id specified"
        if tool == "scancel" and len(words) == 1:
            job = self.jobs[words[0]]
            job["job_state"] = ["CANCELLED", "COMPLETING"] if job["job_state"] == ["RUNNING"] else ["CANCELLED"]
        if words[0] == "delete":
            self.nodes.pop(words[1].partition("=")[2], None)
        if words[0] == "hold":
            for j in [j for k, j in self.jobs.items() if k == words[1] or k.split("_")[0] == words[1].split("_")[0] and "[" in words[1]]:
                j["hold"] = True
        if words[0] == "update":
            kind, _, name = words[1].partition("=")
            for w in words[2:]:
                k, _, v = w.partition("=")
                if kind == "nodename":
                    if k == "state":
                        self.nodes[name]["state"] = [v.upper(), "DYNAMIC_NORM"]
                    continue
                j = self.jobs.get(name) or self.split(name)
                if not j:
                    continue
                key = {"admincomment": "admin_comment"}.get(k, k)
                j[key] = bool(int(v)) if k == "requeue" else v
        return ""

    def cancel_waiting(self, number):
        """scancel -t PENDING, and so do -u and -n with what waits. The array's own record then no longer says which element was the last."""
        for k, j in self.jobs.items():
            if k.split("_")[0] == str(number) and j["job_state"] == ["PENDING"]:
                j.update(job_state=["CANCELLED"], array_task_string="")

    def split(self, name):
        """One element of a waiting array becomes a record of its own."""
        array, _, element = name.partition("_")
        group = self.jobs.get(f"{array}_[]")
        if not group or not element.isdigit():
            return None
        left = [e for e in broker.elements(group["array_task_string"]) if e != int(element)]
        if not left:
            return group                                    # as it is in Slurm: the last one keeps the array's own record
        one = {**copy.deepcopy(group), "job_id": int(array) * 100 + int(element), "array_task_string": "", "array_task_id": n(int(element))}
        group["array_task_string"] = ",".join(map(str, left))
        self.jobs[name] = one
        return one


class FakeKube:
    def __init__(self, world):
        self.world, self.jobs, self.pods, self.deleted, self.refusal, self.away, self.events = world, {}, [], [], "", False, []
        self.trouble, self.said, self.deaf, self.asked, self.lists, self.whys = False, {}, False, 0, 0, 0
        self.watched, self.known = True, None
        self.quota, self.ranges, self.head, self.looks = {"cpu": "1024", "memory": "8Ti"}, [], {"cpu": "1", "memory": "3Gi"}, 0      # as the broker reads them
        self.others, self.tries = None, []                      # CPUs of the user's other pods: from then on the quota is enforced. And when which Job was made

    def limits(self, head):
        self.looks += 1
        if self.quota is None:
            raise Trouble("403")
        pod = {"metadata": {}, "spec": {"containers": [{"resources": {"requests": self.head}}]}, "status": {"phase": "Running"}}
        return [{"spec": {"hard": self.quota}}], [{"spec": {"limits": self.ranges}}], [pod]

    def changed(self, labels):
        """As the watches say it, or as it is without them."""
        before, self.known = self.known, copy.deepcopy((self.jobs, self.pods))
        return not self.watched or before != self.known

    def list_jobs(self, labels):
        self.lists += 1
        if self.away:
            raise Trouble("no answer")
        return copy.deepcopy(list(self.jobs.values()))

    def list_pods(self, labels):
        return copy.deepcopy(self.pods)

    def refusals(self):
        self.whys += 1
        if self.others is not None:
            return {"uid-" + name: f'Error creating: pods "{name}-0-abc" is forbidden: exceeded quota: u' for name in self.jobs if not self.pods_of(name)}
        return {"uid-" + name: self.events[0] for name in self.jobs} if self.events else {}

    def pods_of(self, name):
        return [p for p in self.pods if p["metadata"]["labels"]["slurm-mio/gang"] == name]

    def notices(self):
        self.asked += 1
        if self.deaf:
            raise Trouble("403")
        return self.said

    def create_job(self, manifest):
        if self.trouble:
            raise Trouble("503")
        if self.refusal:
            return self.refusal
        name = manifest["metadata"]["name"]
        self.tries.append((round(self.world.time - self.world.began), name))
        self.jobs[name] = {**copy.deepcopy(manifest), "status": {}}
        self.jobs[name]["metadata"].update(creationTimestamp=stamp(self.world.time), uid="uid-" + name)
        if not manifest["spec"].get("suspend"):
            self.make_pods(name)
        return ""

    def make_pods(self, name):
        manifest = self.jobs[name]
        if self.others is not None:
            cpus = sum(quota.of_pod(p["spec"], "requests", "cpu") for p in [*self.pods, manifest["spec"]["template"]])
            if cpus + self.others + quota.amount(self.head["cpu"]) > quota.amount(self.quota["cpu"]):
                return
        for i in range(manifest["spec"]["completions"]):
            p = copy.deepcopy(manifest["spec"]["template"])
            p["metadata"]["name"] = f"{name}-{i}-abc"
            p["metadata"]["labels"]["batch.kubernetes.io/job-completion-index"] = str(i)
            p["status"] = {"phase": "Pending", "startTime": stamp(self.world.time)}
            self.pods.append(p)

    def admit(self, name):
        """What the controller of the reservations does when one covers the Job."""
        self.jobs[name]["spec"]["suspend"] = False
        self.jobs[name]["metadata"]["annotations"]["galends/booking-reference"] = "res-42"
        self.make_pods(name)

    def stop(self, name, why="", grace=None):
        """And when it takes it back. The pods go at once, or have some seconds left."""
        job = self.jobs[name]
        job["spec"]["suspend"] = True
        notes = job["metadata"]["annotations"]
        notes["galends/admission-attempt"] = str(int(notes.get("galends/admission-attempt", 0)) + 1)
        notes.pop("galends/booking-reference", None)
        self.said["uid-" + name] = ("JobSuspended", why)
        if grace is None:
            self.pods = [p for p in self.pods if p["metadata"]["labels"]["slurm-mio/gang"] != name]
        for p in self.pods:
            if p["metadata"]["labels"]["slurm-mio/gang"] == name:
                p["metadata"]["deletionTimestamp"] = stamp(self.world.time + grace)

    def delete_job(self, name):
        self.deleted.append(name)
        self.jobs.pop(name, None)
        self.pods = [p for p in self.pods if p["metadata"]["labels"]["slurm-mio/gang"] != name]

    def set_deadline(self, pod, seconds):
        for p in self.pods:
            if p["metadata"]["name"] == pod:
                p["spec"]["activeDeadlineSeconds"] = seconds
        return ""


class World(unittest.TestCase):
    def setUp(self):
        self.time = self.began = time.time()
        self.slurm, self.kube, self.messages = FakeSlurm(self), FakeKube(self), []
        self.settings = {**settings.load(), "job_limit": {"pods": 4, "cpus": 64, "memory_mb": 400000, "gpus": 8}, "galends_classes": []}
        self.restart_head()

    def restart_head(self):
        self.broker = broker.Broker(CLUSTER, self.settings, self.slurm, self.kube, lambda *w: self.messages.append(" ".join(map(str, w))), now=lambda: self.time)

    def rounds(self, count=1, seconds=1.0):
        for _ in range(count):
            try:
                self.broker.round()
            except (Away, Trouble):
                pass
            self.time += seconds

    def told(self, sid="1000"):
        """What has come to the terminal of this job, without the end of the line."""
        return [w.split(" ", 3)[3].rstrip() for w in self.slurm.log if w.startswith(f"scontrol notify {sid} ")]

    def arrive(self, gang, state="IDLE"):
        """The pods of a gang start, and register."""
        for p in self.kube.pods:
            if p["metadata"]["labels"]["slurm-mio/gang"] == gang:
                p["status"]["phase"] = "Running"
                name = f"{gang}-{broker.index_of(p)}"
                self.slurm.nodes[name] = {"name": name, "state": [state, "DYNAMIC_NORM"], "reason": ""}

    def start(self, name="1000", **more):
        """A job that runs on its pods."""
        self.slurm.job(int(name), **more)
        self.rounds()
        gang = f"slurm-{name}-t1"
        self.arrive(gang)
        self.rounds()
        job = self.slurm.jobs[name]
        self.assertEqual(job["partition"], "pods", self.messages)
        self.slurm.jobs[name].update(job_state=["RUNNING"], start_time=n(int(self.time)))
        for node in self.slurm.nodes.values():
            if node["name"].startswith(gang):
                node["state"] = ["ALLOCATED", "DYNAMIC_NORM"]
        self.rounds()
        return gang

    def start_array(self, elements, waiting=0):
        """An array whose elements run on their pods, but for the last ones, whose pods have not come yet."""
        self.slurm.job(2000, array_job_id=n(2000), array_task_string=elements)
        self.rounds()
        all_ = list(broker.elements(elements))
        for e in all_[:len(all_) - waiting]:
            self.arrive(f"slurm-2000-{e}-t1")
        self.rounds()
        for e in all_[:len(all_) - waiting]:
            job = next(j for j in self.slurm.jobs.values() if broker.name_of(j) == f"2000_{e}")
            self.assertEqual(job["partition"], "pods", self.messages)
            job.update(job_state=["RUNNING"], array_task_string="", array_task_id=n(e), start_time=n(int(self.time)))
            self.slurm.nodes[f"slurm-2000-{e}-t1-0"]["state"] = ["ALLOCATED", "DYNAMIC_NORM"]
        self.rounds()


class Fault1(World):
    """A restarting slurmctld answers "no jobs" without an error, and the prototype then deleted the pods of running jobs."""

    def test_the_empty_answer(self):
        gang = self.start()
        for mode in ("empty", "away", "empty"):
            self.slurm.mode = mode
            self.rounds(20)
            self.slurm.mode = "up"
            self.rounds(3)
        self.assertEqual(self.kube.deleted, [])
        self.assertIn(gang, self.kube.jobs)
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "ALLOCATED")

    def test_the_jobs_are_missing_but_the_nodes_are_there(self):
        gang = self.start()
        job = self.slurm.jobs.pop("1000")
        self.rounds(100)
        self.assertEqual(self.kube.deleted, [])
        self.assertIn(gang + "-0", self.slurm.nodes)
        self.assertTrue(self.broker.alive)                  # so the head does not close
        self.slurm.jobs["1000"] = job
        self.rounds(200)
        self.assertEqual(self.kube.deleted, [])

    def test_a_job_that_slurm_has_really_forgotten(self):
        gang = self.start()
        del self.slurm.jobs["1000"]
        self.rounds(broker.UNKNOWN_WAIT + 5)
        self.assertEqual(self.kube.deleted, [gang])

    def test_an_element_that_slurm_has_really_forgotten(self):
        """If it still knows others of the array, it says so in other words."""
        self.start_array("1-3")
        del self.slurm.jobs["2000_1"]
        self.rounds(broker.UNKNOWN_WAIT - 5)
        self.assertEqual(self.kube.deleted, [])
        self.rounds(10)
        self.assertEqual(self.kube.deleted, ["slurm-2000-1-t1"])

    def test_a_head_that_is_new_keeps_the_pods_too(self):
        self.start()
        self.slurm.mode = "empty"
        self.restart_head()
        self.rounds(100)
        self.slurm.mode = "up"
        self.rounds(5)
        self.assertEqual(self.kube.deleted, [])

    def test_kubernetes_does_not_answer(self):
        self.start()
        self.kube.away = True
        self.rounds(100)
        self.kube.away = False
        self.rounds(3)
        self.assertEqual(self.kube.deleted, [])
        self.assertEqual(self.slurm.jobs["1000"]["job_state"], ["RUNNING"])

    def test_without_gangs_kubernetes_is_hardly_asked(self):
        self.slurm.job(1000, hold=True, state_reason="JobHeldUser")     # has no pods, and may stay for days
        self.rounds(600)
        self.assertLessEqual(self.kube.lists, 600 / broker.LOOK_EVERY + 1)
        # A job that comes then is served as fast as before
        before = self.kube.lists
        gang = self.start("1001")
        self.assertLessEqual(self.kube.lists - before, 4)
        self.assertIn(gang, self.kube.jobs)

    def test_while_a_job_runs_kubernetes_is_asked_only_about_changes(self):
        gang = self.start()
        self.rounds(3)
        before = self.kube.lists
        self.rounds(600)
        self.assertLessEqual(self.kube.lists - before, 600 / broker.LOOK_EVERY + 1)
        self.kube.pods[0]["status"] = {"phase": "Failed", "containerStatuses": [{"state": {"terminated": {"reason": "Error", "exitCode": 1}}}]}
        self.rounds()                                                   # seen as soon as with a list each second
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "DOWN")

    def test_without_watches_it_asks_in_each_round(self):
        self.kube.watched = False
        self.start()
        before = self.kube.lists
        self.rounds(60)
        self.assertEqual(self.kube.lists - before, 60)

    def test_a_change_that_the_watches_miss_is_found_in_time(self):
        gang = self.start()
        self.rounds(3)
        self.kube.changed = lambda labels: False
        self.kube.pods = []
        self.rounds(broker.LOOK_EVERY + broker.GONE_WAIT + 3)
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "DOWN")

    def test_a_gang_that_nobody_expects_is_found_in_time(self):
        """Such as one of a request without an answer, which arrives after all."""
        self.rounds(3)
        self.kube.create_job(pods.job_manifest("slurm-1000-t1", "1000", shape.Shape(1, 1, 1024, 0, ""), {}, CLUSTER, self.settings, []))
        self.rounds(broker.LOOK_EVERY + broker.UNKNOWN_WAIT + 5)
        self.assertEqual(self.kube.deleted, ["slurm-1000-t1"])

    def test_after_a_request_without_an_answer_it_looks_again(self):
        self.rounds(3)
        make = self.kube.create_job

        def lost(manifest):
            make(manifest)
            raise Trouble("timed out")
        self.slurm.job(1000)
        with mock.patch.object(self.kube, "create_job", lost):
            self.rounds()
        before = self.kube.lists
        self.rounds()
        self.assertEqual(self.kube.lists, before + 1)
        self.assertEqual((list(self.kube.jobs), self.slurm.jobs["1000"]["hold"]), (["slurm-1000-t1"], False))

    def test_a_look_without_an_answer_does_not_count(self):
        self.rounds(3)
        self.kube.away, before = True, self.kube.lists
        self.rounds(broker.LOOK_EVERY + 10)
        self.assertGreater(self.kube.lists - before, 5)         # each round once the last answer is too old

    def test_the_pods_of_an_ended_job_go_at_once(self):
        gang = self.start()
        self.slurm.jobs["1000"]["job_state"] = ["COMPLETED"]
        self.slurm.nodes[gang + "-0"]["state"] = ["IDLE", "DYNAMIC_NORM"]
        self.rounds(2)
        self.assertEqual(self.kube.deleted, [gang])
        self.assertEqual(self.slurm.nodes, {})
        self.rounds()
        self.assertFalse(self.broker.alive)


class Life(World):
    def test_the_marks_from_the_submission_stay(self):
        gang = self.start(extra="image=ghcr.io/x/y:1 class=medium prio=low share=1 resv=42 untimed=1 signal=B:10")
        marks = broker.marks_of(self.slurm.jobs["1000"])
        self.assertEqual([marks[m] for m in (*broker.OURS, "gang")], ["ghcr.io/x/y:1", "medium", "low", "1", "42", "1", "B:10", "slurm-1000-t1"])
        self.assertEqual(self.kube.jobs[gang]["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"], {"cpu": "500m", "memory": "1074Mi"})

    def test_a_pod_is_lost(self):
        gang = self.start()
        self.kube.pods = []
        self.rounds()
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "ALLOCATED")        # one look is not enough
        self.rounds(4)
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "DOWN")

    def test_slurm_cannot_be_copied_into_the_pod(self):
        """The job's container then never starts. The webhook's init container, which comes with ours, was well."""
        self.slurm.job(1000)
        self.rounds()
        self.kube.pods[0]["status"] = {"phase": "Failed", "containerStatuses": [{"name": "job", "state": {"waiting": {"reason": "PodInitializing"}}}], "initContainerStatuses": [
            {"name": "init", "state": {"terminated": {"reason": "Completed", "exitCode": 0}}},
            {"name": "slurm", "state": {"terminated": {"reason": "Error", "exitCode": 1, "message": "cp: No space left on device"}}}]}
        self.rounds(3)
        self.assertIn("Pod 0 could not be made ready: slurm ended with Error, exit code 1: cp: No space left on device", "\n".join(self.messages))

    def out_of_memory(self, reason="OOMKilled"):
        self.kube.pods[0]["status"] = {"phase": "Failed", "containerStatuses": [{"state": {"terminated": {"reason": reason, "exitCode": 137}}}]}

    def runs_again(self, serial):
        """Slurm has requeued the job. Its new pods come, and it runs."""
        job, gang = self.slurm.jobs["1000"], f"slurm-1000-t{serial}"
        job.update(job_state=["PENDING"], restart_cnt=job["restart_cnt"] + 1)
        self.rounds(2)
        self.assertEqual((list(self.kube.jobs), job["hold"]), ([gang], False), self.messages)
        self.arrive(gang)
        self.rounds()
        self.assertEqual(job["partition"], "pods", self.messages)
        job.update(job_state=["RUNNING"], start_time=n(int(self.time)))
        self.slurm.nodes[gang + "-0"]["state"] = ["ALLOCATED", "DYNAMIC_NORM"]
        self.rounds()

    def test_out_of_memory(self):
        """Without --requeue nothing runs again. The machine may have been the cause, so the message names both. The memory is what the job asked for, and not the
        limit of the pod, which has some more for slurmd."""
        self.start()
        self.out_of_memory()
        self.rounds()
        self.assertRegex(self.slurm.jobs["1000"]["admin_comment"], r"^Out of memory: the job used more than its 2048M, or its machine had none left\. .* --mem$")
        self.assertNotIn("oom", broker.marks_of(self.slurm.jobs["1000"]))

    def test_out_of_memory_with_requeue_runs_once_more(self):
        gang, job = self.start(requeue=True, features="fast"), self.slurm.jobs["1000"]
        self.out_of_memory()
        self.rounds()
        self.assertIn("It runs once more", job["admin_comment"])
        self.assertEqual((job["requeue"], self.slurm.nodes[gang + "-0"]["state"][0]), (True, "DOWN"))
        self.slurm.nodes[gang + "-0"]["state"] = ["ALLOCATED", "DYNAMIC_NORM"]           # as if Slurm had not heard it: the same run does not count twice
        self.rounds()
        self.assertTrue(job["requeue"])
        self.runs_again(2)
        self.assertEqual(broker.marks_of(job)["user"], "fast")
        self.restart_head()                                                             # a new head knows it, too
        self.out_of_memory()
        self.rounds()
        self.assertIn("This was the second time", job["admin_comment"])
        self.assertFalse(job["requeue"])

    def test_out_of_memory_that_kubernetes_calls_an_error(self):
        """Seen on PARASOL, once in about a hundred times: the second run was not counted, and there was a third."""
        self.start(requeue=True)
        self.out_of_memory()
        self.rounds()
        self.runs_again(2)
        self.out_of_memory("Error")
        self.rounds()
        job = self.slurm.jobs["1000"]
        self.assertRegex(job["admin_comment"], r"^Out of memory, probably \(exit code 137\): the job used more than its 2048M, or .* --mem\. This was the second time")
        self.assertFalse(job["requeue"])

    def test_a_deleted_pod_that_is_killed_did_not_run_out_of_memory(self):
        """When the grace period is over it ends with 137, too."""
        self.start(requeue=True)
        self.out_of_memory("Error")
        self.kube.pods[0]["metadata"]["deletionTimestamp"] = "2026-12-30T00:00:00Z"
        self.rounds()
        job = self.slurm.jobs["1000"]
        self.assertEqual(job["admin_comment"], "Pod 0 ended: Error, exit code 137")
        self.assertTrue(job["requeue"])
        self.assertNotIn("oom", broker.marks_of(job))

    def test_another_loss_does_not_count_as_out_of_memory(self):
        self.start(requeue=True)
        self.kube.pods[0]["status"] = {"phase": "Failed", "reason": "Evicted"}
        self.rounds()
        self.runs_again(2)
        self.out_of_memory()
        self.rounds()
        self.assertTrue(self.slurm.jobs["1000"]["requeue"])
        self.runs_again(3)

    def test_out_of_memory_that_slurm_sees_first(self):
        """The job is back in the queue before the broker has looked."""
        self.start(requeue=True)
        self.out_of_memory()
        self.runs_again(2)
        self.assertEqual(broker.marks_of(self.slurm.jobs["1000"])["oom"], "slurm-1000-t1")
        self.assertIn("requeued. Out of memory: ", "\n".join(self.messages))
        self.out_of_memory()
        self.slurm.jobs["1000"].update(job_state=["PENDING"], restart_cnt=2)
        self.rounds(2)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("Out of memory", self.slurm.jobs["1000"]["admin_comment"])
        self.assertNotIn("oom", broker.marks_of(self.slurm.jobs["1000"]))               # once released, it starts anew

    def test_a_typed_command_is_told_why(self):
        """Slurm itself says only "Node failure" there."""
        gang = self.start(batch_flag=False)
        self.kube.pods[0]["status"] = {"phase": "Failed", "containerStatuses": [{"state": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}}]}
        self.rounds()
        told = [w for w in self.slurm.log if " notify " in w or "state=down" in w]
        self.assertRegex(told[0], "^scontrol notify 1000 Out of memory: .* ask for more with --mem$")
        self.assertIn(f"nodename={gang}-0 state=down", told[1])                         # after it, the command has gone

    def test_kubernetes_ends_the_pod_of_a_batch_job(self):
        gang = self.start()
        self.kube.pods[0]["metadata"]["deletionTimestamp"] = stamp(self.time + 30)
        self.rounds()
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "DOWN")
        self.assertEqual(self.slurm.jobs["1000"]["admin_comment"], "Kubernetes ends pod 0: it was deleted")
        self.assertFalse([w for w in self.slurm.log if "scancel" in w or " notify " in w])

    def test_kubernetes_ends_the_pod_of_a_typed_command(self):
        """If its node were down, srun would come back at once, and what the program still says would be lost."""
        gang = self.start(batch_flag=False)
        self.kube.pods[0]["metadata"]["deletionTimestamp"] = stamp(self.time + 30)
        self.rounds(3)
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "ALLOCATED")
        self.assertEqual(self.slurm.jobs["1000"]["admin_comment"], "Kubernetes ends pod 0: it was deleted")
        self.assertEqual([w for w in self.slurm.log if "scancel" in w or " notify " in w], ["scontrol notify 1000 Kubernetes ends pod 0: it was deleted", "scancel 1000"])

    def test_a_typed_command_without_time_for_last_words(self):
        """If the tasks are cut off, srun never hears how they ended, and says 0."""
        gang = self.start(batch_flag=False)
        self.kube.pods[0]["metadata"]["deletionTimestamp"] = stamp(self.time + 5)
        self.rounds()
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "DOWN")
        self.assertFalse([w for w in self.slurm.log if "scancel" in w])

    def test_hold_gives_the_pods_back(self):
        self.slurm.job(1000)
        self.rounds()
        self.slurm.jobs["1000"]["hold"] = True
        self.rounds(2)
        self.assertEqual(self.kube.deleted, ["slurm-1000-t1"])
        self.slurm.jobs["1000"]["hold"] = False
        self.rounds(2)
        self.assertIn("slurm-1000-t2", self.kube.jobs)

    def test_a_changed_request(self):
        self.slurm.job(1000)
        self.rounds()
        self.slurm.jobs["1000"]["cpus_per_task"] = n(4)
        self.rounds(5)
        self.assertEqual(self.kube.jobs["slurm-1000-t2"]["metadata"]["annotations"]["slurm-mio/shape"], "1 x 4 CPU, 8192 MB, 0 GPU")

    def test_not_yet_eligible(self):
        self.slurm.job(1000, dependency="afterok:5(unfulfilled)", state_reason="Dependency")
        self.slurm.job(1001, eligible_time=n(int(self.time) + 100), state_reason="BeginTime")
        self.rounds(3)
        self.assertEqual(self.kube.jobs, {})

    def test_kubernetes_refuses(self):
        self.kube.refusal = 'admission webhook "x" denied the request: no'
        self.slurm.job(1000)
        self.rounds(3)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("denied the request: no", self.slurm.jobs["1000"]["admin_comment"])

    def test_an_outage_of_kubernetes_is_not_the_jobs_fault(self):
        self.kube.trouble = True
        self.slurm.job(1000)
        self.rounds(50)
        self.assertFalse(self.slurm.jobs["1000"]["hold"])
        self.kube.trouble = False
        self.rounds()
        self.assertEqual(list(self.kube.jobs), ["slurm-1000-t1"])

    def test_the_pods_are_refused_later(self):
        self.slurm.job(1000)
        self.rounds()
        self.kube.pods, self.kube.events = [], ['Error creating: admission webhook "x" denied the request: bad image']
        self.rounds(5)
        self.assertIn("Kubernetes refuses the pods", self.slurm.jobs["1000"]["admin_comment"])
        self.rounds(20)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])

    def test_an_outage_of_the_webhook(self):
        """It is no refusal: the job waits until the webhook is back. On 29 December Kubernetes put the whole page of a web server into its words."""
        page = r'an error on the server ("<html>\r\n<head><title>502 Bad Gateway</title></head>\r\n<body>\r\n</body>\r\n</html>") has prevented the request from succeeding'
        late = 'Post "https://10.0.0.1:443/validate?timeout=10s": context deadline exceeded'
        for answer, why in (page, "502 Bad Gateway"), (late, late):
            with self.subTest(why=why):
                self.setUp()
                self.slurm.job(1000, batch_flag=False)
                self.rounds()
                pods, self.kube.pods = self.kube.pods, []
                self.kube.events = [f'Error creating: Internal error occurred: failed calling webhook "x.ucsd.edu": failed to call webhook: {answer}']
                self.rounds(60)
                text = f"Waiting for the check of new pods: x.ucsd.edu fails ({why}). Kubernetes tries again by itself"
                self.assertEqual(self.slurm.jobs["1000"]["admin_comment"], text)
                self.assertEqual(self.told(), [text])
                self.kube.pods, self.kube.events = pods, []
                self.arrive("slurm-1000-t1")
                self.rounds(3)
                self.assertEqual((self.slurm.jobs["1000"]["partition"], self.kube.deleted), ("pods", []))

    def test_one_answer_says_why_for_all_gangs(self):
        self.kube.make_pods = lambda name: None
        self.kube.events = ["Error creating: something else"]
        for i in range(10):
            self.slurm.job(1000 + i)
        self.rounds(4)
        for i in range(10):
            self.assertIn("Kubernetes refuses the pods: something else", self.slurm.jobs[str(1000 + i)]["admin_comment"])
        self.assertEqual(self.kube.whys, 1)
        self.rounds(60)
        self.assertLessEqual(self.kube.whys, 1 + 60 / broker.REFUSALS_EVERY)
        # A gang that is younger than the answer does not have to wait for the next one
        self.rounds(20, 0.1)
        self.slurm.job(1010)
        self.rounds(5)
        self.assertIn("something else", self.slurm.jobs["1010"]["admin_comment"])

    def test_pods_that_never_register(self):
        self.slurm.job(1000)
        for t in range(1, 4):
            self.rounds(2)
            for p in self.kube.pods:
                p["status"]["phase"] = "Running"
            self.rounds(broker.MUTE + 5)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("Given up after 3 tries", self.slurm.jobs["1000"]["admin_comment"])

    def ends_and_says(self, text, *before):
        """A typed srun or salloc would wait for ever. "before" is what it has heard while it waited."""
        job, log = self.slurm.jobs["1000"], [w for w in self.slurm.log if w.split()[1] in ("notify", "hold") or w.startswith("scancel")]
        self.assertEqual((job["hold"], job["job_state"]), (False, ["CANCELLED"]))
        self.assertIn(text, job["admin_comment"])
        self.assertNotIn("release it", job["admin_comment"])
        self.assertEqual(log, ["scontrol notify 1000 " + t for t in (*before, job["admin_comment"])] + ["scancel 1000"])        # once, and in this order

    def test_a_typed_job_that_is_too_large(self):
        self.slurm.job(1000, batch_flag=False, flags=[], node_count=n(5), tasks=n(5))
        self.rounds(3)
        self.ends_and_says("Refused: it asks for 5 pods")
        self.assertEqual(self.kube.jobs, {})

    def test_a_typed_job_that_kubernetes_refuses(self):
        self.kube.refusal = 'admission webhook "x" denied the request: no'
        self.slurm.job(1000, batch_flag=False)
        self.rounds(3)
        self.ends_and_says("denied the request: no")

    def test_a_typed_job_whose_pods_never_register(self):
        self.slurm.job(1000, batch_flag=False)
        for t in range(1, 4):
            self.rounds(2)
            for p in self.kube.pods:
                p["status"]["phase"] = "Running"
            self.rounds(broker.MUTE + 5)
        self.ends_and_says("Given up after 3 tries", "The pods run, but Slurm knows only 0 of 1")
        self.assertEqual(self.kube.deleted, ["slurm-1000-t1", "slurm-1000-t2", "slurm-1000-t3"])

    def test_a_typed_command_hears_why_it_waits(self):
        """Slurm itself says only that it waits for resources. Each reason comes once, however often its numbers change, and not before it has lasted."""
        self.settings["user_limit"] = {"pods": 1, "cpus": 100, "memory_mb": 10**6, "gpus": 2}
        self.start("900")
        self.slurm.job(1000, batch_flag=False)
        self.slurm.job(1001, batch_flag=False)
        self.rounds(5)
        self.assertEqual(self.slurm.jobs["1000"]["admin_comment"], "Waiting for your limit of 1 pods (in use 1, this job needs 1)")
        self.assertEqual(self.told(), [])
        self.rounds(300)
        self.assertEqual(self.told(), [self.slurm.jobs["1000"]["admin_comment"]])
        self.settings["user_limit"] = {**self.settings["user_limit"], "pods": 0}
        self.rounds(300)
        self.assertEqual(self.slurm.jobs["1000"]["admin_comment"], "Waiting for your limit of 0 pods (in use 1, this job needs 1)")
        self.assertEqual(len(self.told()), 1)
        self.assertEqual(self.told("1001"), ["Waiting for job 1000, which comes first"])

    def test_a_batch_job_waits_in_silence(self):
        self.settings["user_limit"] = {**self.settings["user_limit"], "pods": 0}
        self.slurm.job(1000)
        self.rounds(60)
        self.assertIn("your limit of 0 pods", self.slurm.jobs["1000"]["admin_comment"])
        self.assertEqual(self.told(), [])

    def test_pods_that_start_in_good_time_are_not_worth_a_word(self):
        self.slurm.job(1000, batch_flag=False)
        self.rounds(25)
        self.assertEqual(self.told(), [])
        self.rounds(300)
        self.assertEqual(self.told(), ["Pods starting: 0 of 1 ready"])
        self.arrive("slurm-1000-t1")
        self.rounds(3)
        self.assertEqual(self.slurm.jobs["1000"]["partition"], "pods")
        self.assertEqual(len(self.told()), 1)

    def test_a_reason_that_comes_back_is_not_told_again(self):
        self.slurm.job(1000, batch_flag=False)
        self.rounds()
        for state in ("ErrImagePull", "ImagePullBackOff") * 5:
            self.kube.pods[0]["status"]["containerStatuses"] = [{"state": {"waiting": {"reason": state, "message": "no such image"}}}]
            self.rounds(20)
            self.kube.pods[0]["status"]["containerStatuses"] = []
            self.rounds(5)
        self.assertEqual(self.told(), ["Waiting for the image: ErrImagePull: no such image"])

    def test_a_typed_command_hears_that_its_time_is_nearly_up(self):
        """Slurm says so only when it ends the tasks, and then it is too late to save anything."""
        for limit, before, words in (60, 300, "in 5 minutes"), (10, 120, "in 2 minutes"), (2, 24, r"in 2\d seconds"):
            with self.subTest(limit=limit):
                self.setUp()
                self.start(batch_flag=False, time_limit=n(limit))
                end = self.slurm.jobs["1000"]["start_time"]["number"] + limit * 60
                self.rounds(int(end - before - self.time) - 1)
                self.assertEqual(self.told(), [])
                self.rounds(5)
                self.assertRegex("|".join(self.told()), f"^Your job ends {words}, at {time.strftime('%H:%M', time.localtime(end))}, .*gets no more time$")
                self.rounds(before)
                self.assertEqual(len(self.told()), 1)

    def test_who_does_not_hear_it(self):
        for job in {"time_limit": n(5)}, {"time_limit": FOREVER, "batch_flag": False}:
            self.setUp()
            self.start(**job)
            self.rounds(400)
            self.assertEqual(self.told(), [])

    def test_a_message_in_the_shell_of_a_salloc(self):
        """srun has that terminal in raw mode, so the line needs its own way back to the left side. A file that takes what srun says does not."""
        for line, end in ("salloc", "\r"), ("salloc -t 5 bash", "\r"), ("/opt/x/bin/salloc -n1", "\r"), ("srun -J salloc x", ""), ("srun ./salloc x", ""), (None, ""):
            with self.subTest(line=line):
                self.setUp()
                self.settings["user_limit"] = {**self.settings["user_limit"], "pods": 0}
                self.slurm.job(1000, batch_flag=False, submit_line=line)
                self.rounds(20)
                self.assertEqual([w for w in self.slurm.log if " notify " in w], ["scontrol notify 1000 Waiting for your limit of 0 pods (in use 0, this job needs 1)" + end])

    def test_an_answer_that_is_missing_does_not_make_it_say_it_again(self):
        self.settings["user_limit"] = {**self.settings["user_limit"], "pods": 0}
        self.slurm.job(1000, batch_flag=False)
        self.rounds(20)
        for mode in ("away", "empty", "up") * 3:
            self.slurm.mode = mode
            self.rounds(20)
        self.assertEqual(len(self.told()), 1)

    def test_an_array(self):
        self.slurm.job(2000, array_job_id=n(2000), array_task_string="1-5%2", array_max_tasks=n(2))
        self.rounds(3)
        self.assertEqual(sorted(self.kube.jobs), ["slurm-2000-1-t1", "slurm-2000-2-t1"])

    def test_the_last_one_of_an_array(self):
        self.slurm.job(2000, array_job_id=n(2000), array_task_string="1,2", array_max_tasks=n(0))
        self.rounds(3)
        self.assertEqual(sorted(self.kube.jobs), ["slurm-2000-1-t1", "slurm-2000-2-t1"])
        for gang in list(self.kube.jobs):
            self.arrive(gang)
        self.rounds(2)
        self.assertEqual([j["partition"] for j in self.slurm.jobs.values()], ["pods", "pods"], self.messages)

    def test_an_array_is_cancelled_while_its_pods_start(self):
        self.slurm.job(2000, array_job_id=n(2000), array_task_string="1-3")
        self.rounds(3)
        self.assertEqual(len(self.kube.jobs), 3)
        self.slurm.cancel_waiting(2000)
        self.rounds(2)
        self.assertEqual(self.kube.jobs, {})
        self.assertFalse(self.broker.alive)                 # or the head would never close

    def test_only_what_waits_of_an_array_is_cancelled(self):
        self.start_array("0-2", waiting=1)
        self.slurm.cancel_waiting(2000)
        self.rounds(broker.UNKNOWN_WAIT * 2)
        self.assertEqual(self.kube.deleted, ["slurm-2000-2-t1"])
        self.assertEqual(sorted(self.kube.jobs), ["slurm-2000-0-t1", "slurm-2000-1-t1"])

    def test_the_users_share(self):
        self.settings["user_limit"] = {"pods": 2, "cpus": 100, "memory_mb": 10**6, "gpus": 2}
        for i in range(4):
            self.slurm.job(1000 + i)
        self.rounds(2)
        self.assertEqual(len(self.kube.jobs), 2)
        self.assertIn("your limit of 2 pods", self.slurm.jobs["1002"]["admin_comment"])
        self.assertIn("job 1002, which comes first", self.slurm.jobs["1003"]["admin_comment"])

    def test_limits(self):
        for job, text in (({"cpus_per_task": n(200)}, "CPUs"),
                          ({"tres_per_node": "gres/gpu:k80:1"}, "no GPU type k80"), ({"node_count": n(9), "flags": []}, "pods (nodes)")):
            self.setUp()
            self.slurm.job(1000, **job)
            self.rounds(2)
            self.assertEqual(self.kube.jobs, {}, job)
            self.assertIn(text, self.slurm.jobs["1000"]["admin_comment"])

    def test_a_job_may_run_as_long_as_it_likes(self):
        """How long is for the reservation system to say. The pods must not end before the job: 14 days were once the most."""
        for limit, seconds in (n(10), 720), (n(60 * 24 * 60), 60 * 86400 + 120), (FOREVER, 2**31 - 1):
            for prio in "", "prio=low":
                with self.subTest(limit=limit, prio=prio):
                    self.setUp()
                    self.start(time_limit=limit, extra=prio)
                    self.assertLess(abs(self.kube.pods[0]["spec"]["activeDeadlineSeconds"] - seconds), 5)

    def test_one_strange_job_does_not_hide_an_error(self):
        self.slurm.job(1000, extra=None)
        self.rounds()
        self.assertIn("slurm-1000-t1", self.kube.jobs)


class Gpus(World):
    QUOTA = ('Error creating: pods "slurm-1000-t1-0-abc" is forbidden: admission webhook "x" denied the request: '
             "GPU quota exceeded. Wanted {} but with {} already in use, the quota of {} would be exceeded.")

    def refused(self, *numbers, gpus=2):
        self.slurm.job(1000, tres_per_node=f"gres/gpu:{gpus}")
        self.rounds()
        self.kube.pods, self.kube.events = [], [self.QUOTA.format(*numbers)]
        self.rounds(broker.REFUSED_WAIT * 3)
        return self.slurm.jobs["1000"]

    def test_the_gpu_quota_is_waited_for(self):
        job = self.refused(2, 1, 2)
        self.assertTrue(any(m.startswith("job 1000: Waiting for your GPU quota: 1 of 2 in use. Next try at ") for m in self.messages), self.messages)
        self.assertFalse(job["hold"])
        self.assertEqual(list(self.kube.jobs), ["slurm-1000-t2"])

    def test_more_than_the_quota_is_refused(self):
        job = self.refused(4, 0, 2, gpus=4)
        self.assertTrue(job["hold"])
        self.assertIn("one pod asks for 4 GPUs, and your quota is 2", job["admin_comment"])
        self.assertEqual(self.kube.jobs, {})

    def why_unscheduled(self, message, **more):
        self.slurm.job(1000, **more)
        self.rounds()
        for p in self.kube.pods:
            p["status"]["conditions"] = [{"type": "PodScheduled", "status": "False", "message": message + " preemption: 0/40 nodes are available"}]
        self.rounds(3)
        self.assertFalse(self.slurm.jobs["1000"]["hold"])
        return self.slurm.jobs["1000"]["admin_comment"]

    def test_no_free_gpus(self):
        busy = "0/40 nodes are available: 3 Insufficient nvidia.com/gpu, 37 node(s) didn't match Pod's node affinity/selector."
        self.assertEqual(self.why_unscheduled(busy, tres_per_node="gres/gpu:2", extra="class=medium"), "Waiting for free GPUs: no machine of class medium has 2 free now")

    def test_no_free_gpus_of_a_model(self):
        busy = "0/40 nodes are available: 3 Insufficient nvidia.com/gpu, 37 node(s) didn't match Pod's node affinity/selector."
        self.assertEqual(self.why_unscheduled(busy, tres_per_node="gres/gpu:a5000:2"), "Waiting for free GPUs: no machine with GPU model a5000 has 2 free now")

    def test_no_machine_with_that_model(self):
        """--gpus=h100:1 while the only machine that has them for our users takes no pods."""
        closed = "0/42 nodes are available: 15 node(s) were unschedulable, 22 node(s) had untolerated taint(s), 5 node(s) didn't match Pod's node affinity/selector."
        self.assertEqual(self.why_unscheduled(closed, tres_per_job="gres/gpu:h100:1"), f"Waiting for Kubernetes: no machine with GPU model h100 takes this job now. {closed}")

    def test_no_machine_for_a_job_without_gpus(self):
        full = "0/42 nodes are available: 42 Insufficient memory."
        self.assertEqual(self.why_unscheduled(full), "Waiting for Kubernetes: " + full)


class Quota(World):
    """What the user may have in the namespace. Other pods of theirs take a part of it, and nobody here knows when they end."""

    def setUp(self):
        super().setUp()
        self.kube.quota = {"cpu": "16", "memory": "64Gi"}

    def comment(self, name="1000"):
        return self.slurm.jobs[name]["admin_comment"]

    def cpus(self, number, count, **more):
        return self.slurm.job(number, cpus_per_task=n(count), cpus=n(count), **more)

    # what can never fit
    def test_the_head_takes_its_part(self):
        self.cpus(1000, 16)
        self.cpus(1001, 15)
        self.rounds(3)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("Refused: it takes 16 CPUs, your Slurm itself takes 1, and your quota is 16. Held", self.comment())
        self.assertEqual(list(self.kube.jobs), ["slurm-1001-t1"])

    def test_other_pods_do_not_count(self):
        self.kube.others = 10
        self.cpus(1000, 15)
        self.rounds(100)
        self.assertFalse(self.slurm.jobs["1000"]["hold"])
        self.assertIn("Waiting for quota: exceeded quota: u", self.comment())

    def test_a_typed_job_ends_and_says_why(self):
        self.cpus(1000, 16, batch_flag=False)
        self.rounds(3)
        self.assertEqual(self.slurm.jobs["1000"]["job_state"], ["CANCELLED"])
        self.assertEqual(self.told(), ["Refused: it takes 16 CPUs, your Slurm itself takes 1, and your quota is 16"])

    def test_what_is_refused(self):
        def each(**limits):
            return [{"type": "Container", **limits}]
        memory = {"memory_per_node": n(8192)}
        for quota_, ranges, more, text in (
                ({"memory": "11Gi"}, [], memory, "it takes 8292 MB of memory, your Slurm itself takes 3072, and your quota is 11264"),
                ({"requests.memory": "12Gi", "limits.memory": "12Gi"}, [], memory, ""),
                ({"limits.memory": "8Gi"}, [], memory, "it takes 8292 MB of memory, and your quota is 8192 (counted by the limits of the pods)"),
                ({"requests.cpu": "4500m"}, [], {"cpus_per_task": n(4)}, "it takes 4 CPUs, your Slurm itself takes 1, and your quota is 4.5"),
                ({"requests.cpu": "4500m"}, [], {"cpus_per_task": n(4), "extra": "share=1"}, ""),              # half of it counts
                ({"cpu": "8"}, [], {"cpus_per_task": n(4), "tasks": n(2), "node_count": n(2), "flags": []}, "it takes 8 CPUs"),      # all pods together
                ({"pods": "1", "count/jobs.batch": "1"}, [], {}, ""),
                ({}, each(max={"cpu": "2"}), {"cpus_per_task": n(4)}, "one pod takes 4 CPUs, and the most that you may have in one is 2"),
                ({}, each(max={"cpu": "4", "memory": "9Gi"}), {"cpus_per_task": n(4), **memory}, ""),
                ({}, [{"type": "Pod", "max": {"memory": "8Gi"}}], memory, "one pod takes 8292 MB of memory, and the most that you may have in one is 8192"),
                ({}, [{"type": "PersistentVolumeClaim", "max": {"storage": "1Gi"}}], memory, ""),
                ({}, each(min={"cpu": "2"}), {}, "one pod takes 1 CPUs, and the least that it may ask for is 2"),
                ({}, each(maxLimitRequestRatio={"cpu": "1"}), {"extra": "share=1"}, "Leave out --oversubscribe"),
                ({}, each(maxLimitRequestRatio={"cpu": "1"}), {}, "")):
            with self.subTest(quota=quota_, ranges=ranges, more=more):
                self.setUp()
                self.kube.quota, self.kube.ranges = quota_, ranges
                self.slurm.job(1000, **more)
                self.rounds(2)
                self.assertEqual(self.slurm.jobs["1000"]["hold"], bool(text), self.comment())
                self.assertIn(text, self.comment())
                self.assertEqual(len(self.kube.jobs), 0 if text else 1)

    def test_a_quota_for_some_pods_only_is_left_to_kubernetes(self):
        limits = [{"spec": {"hard": {"cpu": "0"}, "scopes": ["BestEffort"]}}], [], []
        with mock.patch.object(self.kube, "limits", lambda head: limits):
            self.slurm.job(1000)
            self.rounds()
        self.assertEqual(list(self.kube.jobs), ["slurm-1000-t1"])

    def test_the_quota_grows(self):
        """It is not read for each job, but always before one is refused."""
        self.slurm.job(1000)
        self.rounds(60)
        self.slurm.job(1001)
        self.rounds()
        self.assertEqual(self.kube.looks, 1)
        self.kube.quota = {"cpu": "32"}
        self.cpus(1002, 20)
        self.rounds()
        self.assertEqual((self.kube.looks, self.slurm.jobs["1002"]["hold"]), (2, False))
        self.assertIn("slurm-1002-t1", self.kube.jobs)

    def test_a_quota_that_nobody_may_read(self):
        """As before the rights were given. Kubernetes decides, and the log says it once."""
        self.kube.quota = None
        self.cpus(1000, 16, dependency="")
        self.rounds()
        self.assertEqual(list(self.kube.jobs), ["slurm-1000-t1"])
        self.rounds(3, broker.LIMITS_EVERY)
        self.slurm.job(1001)
        self.rounds()
        self.assertEqual((self.kube.looks, [m for m in self.messages if "cannot read the quota" in m]), (2, ["cannot read the quota and the limits: 403"]))

    def test_what_the_client_shows(self):
        self.kube.quota = {"cpu": "16", "memory": "64Gi", "pods": "50"}
        whole = self.kube.limits
        with mock.patch.object(self.kube, "limits", lambda head: [[{**q, "status": {"used": {"cpu": "2500m", "memory": "3172Mi"}}} for q in whole(head)[0]], *whole(head)[1:]]):
            self.broker.read_limits()
            lines = limits.text(self.broker).splitlines()
        self.assertEqual([line.split() for line in lines[2:5]], [["quota", "in", "use", "free"], ["CPUs", "16", "2.5", "13.5"], ["Memory", "in", "GB", "64", "3.1", "60.9"]])
        self.assertEqual(lines[6:8], ["Your Slurm itself takes 1 CPUs and 3 GB of it while it runs.",
                                      "With nothing else of yours running, a job can have up to 15 CPUs and 60 GB of memory in one pod."])
        # The broker says the same
        for i, more in enumerate((self.settings["largest_pod"], {"cpus": 15, "memory_mb": 61440}, {"cpus": 16, "memory_mb": 1024}, {"cpus": 1, "memory_mb": 61 * 1024})):
            self.cpus(1000 + i, more["cpus"], memory_per_node=n(more["memory_mb"]))
        self.settings["job_limit"] = self.settings["largest_pod"] | {"pods": 4}
        self.rounds(2)
        self.assertEqual([self.slurm.jobs[str(1000 + i)]["hold"] for i in range(4)], [True, False, True, True])

    def test_what_the_client_shows_without_an_answer(self):
        self.kube.quota = None
        self.broker.read_limits()
        self.assertRaisesRegex(Trouble, "403", limits.text, self.broker)

    # what does not fit now
    def test_it_is_tried_again_and_each_time_later(self):
        self.kube.others = 10
        self.cpus(1000, 8)
        self.rounds(900)
        times = [t for t, _ in self.kube.tries]
        waits = [b - a for a, b in zip(times, times[1:])]
        for wait, wanted in zip(waits, [10, 20, 40, 80] + 10 * [160]):
            self.assertTrue(wanted <= wait <= wanted + 6, waits)
        self.assertGreater(len(waits), 6)
        self.assertRegex(self.comment(), r"^Waiting for quota: exceeded quota: u\. Next try at \d\d:\d\d:\d\d$")
        self.assertIn("bad=0", self.slurm.jobs["1000"]["extra"])
        self.kube.others = 0
        self.rounds(170)
        gang = list(self.kube.jobs)[0]
        self.assertEqual(len(self.kube.pods_of(gang)), 1)
        self.arrive(gang)
        self.rounds()
        self.assertEqual((self.slurm.jobs["1000"]["partition"], self.broker.backoff.full), ("pods", []))

    def test_one_tries_for_all(self):
        self.kube.others = 15
        for i in range(10):
            self.slurm.job(1000 + i)
        self.rounds(8)
        self.assertEqual(self.kube.jobs, {})
        before = len(self.kube.tries)
        self.rounds(400)
        self.assertLessEqual(len(self.kube.tries) - before, 6)
        self.assertEqual({re.sub("-t.*", "", name) for _, name in self.kube.tries[before:]}, {"slurm-1000"})           # the first in the queue
        self.assertTrue(all("Waiting for quota" in self.comment(str(1000 + i)) for i in range(10)))
        self.kube.others = 5
        self.rounds(170)
        self.assertEqual(len(self.kube.pods), 10)

    def test_a_job_that_takes_less_is_tried(self):
        self.kube.others = 10
        self.cpus(1000, 8)
        self.rounds(6)
        self.cpus(1001, 8)
        self.cpus(1002, 2)
        self.rounds()
        self.assertEqual(list(self.kube.jobs), ["slurm-1002-t1"])

    def test_a_large_job_does_not_keep_a_small_one_waiting(self):
        """Both were refused. Then there is room for the small one, but the large one comes first in the queue and is refused again and again."""
        self.kube.others = 15
        self.cpus(1000, 8)
        self.cpus(1001, 2)
        self.rounds(60)
        self.assertEqual(self.kube.pods, [])
        self.kube.others = 10
        self.rounds(100)
        self.assertEqual([p["metadata"]["labels"]["slurm-mio/job"] for p in self.kube.pods], ["1001"])
        self.assertIn("Waiting for quota", self.comment())

    def test_when_a_job_ends_the_next_one_does_not_wait_long(self):
        self.kube.others = 0
        self.cpus(1001, 10)
        self.start("1000", cpus_per_task=n(10), cpus=n(10))
        self.rounds(500)
        self.assertEqual(self.kube.pods_of(self.kube.tries[-1][1]), [])
        self.slurm.jobs["1000"]["job_state"] = ["COMPLETED"]
        self.rounds(quota.FREED + 3)
        self.assertEqual(len(self.kube.pods), 1)

    def test_a_new_job_does_not_wait_for_one_that_is_gone(self):
        self.kube.others = 10
        self.cpus(1000, 8)
        self.rounds(300)
        self.slurm.jobs["1000"]["job_state"] = ["CANCELLED"]
        self.rounds(3)
        self.kube.others = 0
        self.cpus(1001, 8)
        self.rounds()
        self.assertEqual(list(self.kube.jobs), ["slurm-1001-t1"])

    def test_the_job_itself_is_refused_for_a_quota(self):
        """There may be one for the number of Jobs, too."""
        self.kube.refusal = 'jobs.batch "slurm-1000-t1" is forbidden: exceeded quota: u, requested: count/jobs.batch=1, used: count/jobs.batch=5, limited: count/jobs.batch=5'
        with mock.patch.object(self.kube, "create_job", wraps=self.kube.create_job) as create:
            self.slurm.job(1000)
            self.slurm.job(2000, array_job_id=n(2000), array_task_string="1-5")
            self.rounds(100)
            self.assertEqual(create.call_count, 4)              # after 0, 10, 30 and 70 s
        self.assertFalse(self.slurm.jobs["1000"]["hold"] or self.slurm.jobs["2000_[]"]["hold"])
        self.assertIn("Waiting for quota: exceeded quota: u, requested: count/jobs.batch=1", self.comment())
        self.assertTrue(any(m.startswith("job 2000_[1,2,3,4,5]: Waiting for quota") for m in self.messages))
        self.kube.refusal = ""
        self.rounds(80)
        self.assertEqual(len(self.kube.jobs), 6)

    def test_a_typed_job_waits_too(self):
        """And hears why, once. The time of the next try would soon be out of date there, so only squeue shows it."""
        self.kube.others = 10
        self.cpus(1000, 8, batch_flag=False)
        self.rounds(3 + broker.PATIENCE + 2)                    # Kubernetes refuses it after 2 s. Then comes the first try, and does not start the clock anew
        self.assertEqual(self.told(), ["Waiting for quota: exceeded quota: u"])
        self.rounds(400)
        self.assertEqual(self.slurm.jobs["1000"]["job_state"], ["PENDING"])
        self.assertTrue(any("job 1000: Waiting for quota: exceeded quota: u. Next try at " in m for m in self.messages))
        self.assertEqual(len(self.told()), 1)
        self.assertGreater(len(self.kube.tries), 4)
        self.assertEqual(sum("job 1000: Pods starting" in m for m in self.messages), 1)         # only the first time: a new try still waits for the quota
        self.kube.others = 0
        self.rounds(170)
        self.assertIn("Pods starting: 0 of 1 ready", self.comment())

    def test_a_typed_job_hears_why_although_it_is_tried_all_the_time(self):
        """Others of the user's jobs end every few seconds, and never leave enough for this one."""
        self.kube.others = 10
        self.cpus(1000, 8, batch_flag=False)
        for _ in range(10):
            self.rounds(4)
            self.broker.backoff.freed(0)
        self.assertGreaterEqual(len(self.kube.tries), 5)
        self.assertEqual(self.told(), ["Waiting for quota: exceeded quota: u"])


class Reservations(World):
    """Jobs for a GPU class that only the reservation system lets anybody onto. Its controller wakes the Kubernetes Job."""
    GANG = "slurm-1000-t1"

    def setUp(self):
        super().setUp()
        self.settings = {**self.settings, "galends_classes": ["medium"]}
        self.restart_head()

    def gpu(self, number=1000, extra="class=medium", **more):
        return self.slurm.job(number, **{"extra": extra, "tres_per_node": "gres/gpu:2", **more})

    def comment(self, name="1000"):
        return self.slurm.jobs[name]["admin_comment"]

    def run_it(self, **more):
        self.gpu(**more)
        self.rounds()
        self.kube.admit(self.GANG)
        self.arrive(self.GANG)
        self.rounds()
        job = self.slurm.jobs["1000"]
        self.assertEqual(job["partition"], "pods", self.messages)
        job.update(job_state=["RUNNING"], start_time=n(int(self.time)))
        self.slurm.nodes[self.GANG + "-0"]["state"] = ["ALLOCATED", "DYNAMIC_NORM"]
        self.rounds()

    def warn(self, risk, text="A booking needs GPUs"):
        self.kube.pods[0]["metadata"]["annotations"] = {"galends/termination-warning-risk": risk, "galends/termination-warning-message": text} if text else {}
        self.rounds(20)

    def signals(self):
        return [line for line in self.slurm.log if line.startswith("scancel")]

    def test_what_the_controller_is_told(self):
        for resv, more, mode, notes in (
                ("", {}, "on-demand", {"minimum-runtime-seconds": "3600"}),
                (" untimed=1", {"time_limit": n(360)}, "on-demand", {"minimum-runtime-seconds": "3600"}),          # not six hours, which is only the default
                (" untimed=1", {"time_limit": n(360), "time_minimum": n(1)}, "on-demand", {"minimum-runtime-seconds": "3600"}),
                (" untimed=1", {"time_limit": n(30)}, "on-demand", {"minimum-runtime-seconds": "1800"}),
                ("", {"time_limit": n(360)}, "on-demand", {"minimum-runtime-seconds": "21600"}),
                (" resv=wait untimed=1", {"time_limit": n(360)}, "reservation", {"minimum-runtime-seconds": "20700"}),
                (" resv=wait", {}, "reservation", {"minimum-runtime-seconds": "2700"}),                         # an hour, less the slack
                (" resv=wait", {"time_minimum": n(30)}, "reservation", {"minimum-runtime-seconds": "900"}),
                (" resv=wait", {"time_limit": n(5)}, "reservation", {"minimum-runtime-seconds": "60"}),
                (" resv=on-demand", {}, "on-demand", {"minimum-runtime-seconds": "3600"}),
                (" resv=on-demand", {"time_minimum": n(20)}, "on-demand", {"minimum-runtime-seconds": "1200"}),
                (" resv=on-demand", {"time_minimum": n(1)}, "on-demand", {"minimum-runtime-seconds": "3600"}),    # Slurm's, for --deadline
                (" resv=42", {}, "reservation-id", {"reservation-id": "res-42"})):
            with self.subTest(resv, **more):
                self.setUp()
                self.gpu(extra="class=medium" + resv, **more)
                self.rounds()
                job = self.kube.jobs[self.GANG]
                self.assertEqual((job["spec"]["suspend"], job["metadata"]["labels"]["galends/admission-mode"]), (True, mode))
                self.assertEqual({k: v for k, v in job["metadata"]["annotations"].items() if k.startswith("galends/")},
                                 {"galends/" + k: v for k, v in {**notes, "usage-group": "ORG_A"}.items()})
                template = job["spec"]["template"]
                self.assertEqual(template["metadata"]["labels"]["gpu-class"], "medium")
                self.assertNotIn("galends", str(template))                                                       # the pods are the controller's
                self.assertNotIn("tolerations", template["spec"])

    def test_who_needs_no_reservation(self):
        for more in {"tres_per_node": ""}, {"extra": "class=small"}, {"extra": ""}, {"extra": "", "tres_per_node": "gres/gpu:1080ti:1"}:
            with self.subTest(**more):
                self.setUp()
                self.gpu(**more)
                self.rounds()
                self.assertNotIn("galends", str(self.kube.jobs[self.GANG]))
                self.assertNotIn("suspend", self.kube.jobs[self.GANG]["spec"])

    def test_the_default_class_is_said(self):
        self.settings["galends_classes"] = ["small"]
        self.gpu(extra="")
        self.rounds()
        self.assertEqual(self.kube.jobs[self.GANG]["spec"]["template"]["metadata"]["labels"]["gpu-class"], "small")

    def test_a_job_waits_and_starts(self):
        self.gpu(extra="class=medium resv=42")
        self.rounds(5)
        self.assertEqual(self.comment(), "Waiting for your GPU booking res-42")
        self.kube.said["uid-" + self.GANG] = ("WaitingForReservation", "Reservation res-42 opens at 14:00.")
        self.rounds(24 * 6, 600)
        self.assertEqual(self.comment(), "Reservation res-42 opens at 14:00.")
        self.assertEqual((list(self.kube.jobs), self.slurm.jobs["1000"]["hold"], self.kube.deleted), ([self.GANG], False, []))
        self.kube.admit(self.GANG)
        self.rounds(3)
        self.assertEqual(self.comment(), "Pods starting: 0 of 1 ready")
        self.arrive(self.GANG)
        self.rounds()
        self.assertEqual(self.slurm.jobs["1000"]["partition"], "pods")

    def test_its_advice_is_for_users_of_slurm(self):
        """The controller speaks to people who use Kubernetes directly. The texts are those of its app/main.py."""
        other = "Name another: scontrol update jobid=1000 reservation=res-NUMBER (or wait, or on-demand)"
        no_booking = "No GPU reservation of yours for class medium (usage group ORG_A) is booked. This Job waits for one that holds 2 GPUs for 1 hour"
        named = "GPU reservation #42 (1 x medium, Dec 30 14:00 to Dec 30 16:00) holds fewer GPUs than this Job's 1 pod of 2 GPUs (2 x medium) need at once, so it can never start under it."
        for reason, said, shown in (
                ("NoReservation", no_booking + ": book one, or set its galends/admission-mode label to on-demand to start it without a booking.",
                 no_booking + ". Book one, or run on demand: scontrol update jobid=1000 reservation=on-demand"),
                ("ReservationUnavailable", "GPU reservation #42 has ended. The Job stays suspended: name another reservation in galends/reservation-id, or change its galends/admission-mode label.",
                 "GPU reservation #42 has ended. The Job stays suspended. " + other),
                # The reason itself names the annotation here
                ("ReservationUnavailable", "GPU reservation #42 named in galends/reservation-id is not one of yours. The Job stays suspended: "
                 "name another reservation in galends/reservation-id, or change its galends/admission-mode label.",
                 "GPU reservation #42 is not one of yours. The Job stays suspended. " + other),
                ("ReservationTooSmall", named + " Name a bigger reservation in galends/reservation-id, or run fewer pods at once.",
                 named + " Name a bigger reservation, or run fewer pods at once. " + other),
                ("ReservationTooShort", "None of your GPU reservations for class medium that hold 2 GPUs is open for the 2 hours this Job declares in "
                 "galends/minimum-runtime-seconds; the longest, #42, runs until 16:00. Book a longer one, or lower the duration.",
                 "None of your GPU reservations for class medium that hold 2 GPUs is open for the 2 hours this Job declares; the longest, #42, runs until 16:00. "
                 "Book a longer one, or lower the duration."),
                ("OnDemandPaused", "Nothing about this Job needs to change. A job asking for fewer GPUs or a shorter galends/minimum-runtime-seconds may start sooner. "
                 "If this persists, contact support: help@example.edu", "Nothing about this Job needs to change. If this persists, contact support: help@example.edu"),
                ("JobHeld", "On hold (galends/admission-hold), so it is not admitted. Remove the annotation to have it admitted.", "On hold, so it is not admitted."),
                ("JobNotAdmissible", "This Job cannot be admitted for GPUs as written: on-demand admission is turned off on this cluster -- use reservation or reservation-id instead. "
                 "It stays suspended until that is fixed; if it looks right, contact support: help@example.edu",
                 "This Job cannot be admitted for GPUs as written: on-demand admission is turned off on this cluster -- use a booking instead: "
                 "scontrol update jobid=1000 reservation=res-NUMBER (or wait). It stays suspended until that is fixed; if it looks right, contact support: help@example.edu"),
                ("NoReservation", "Set its galends/admission-mode label.",                                      # nothing is left of it
                 "Waiting for your GPU booking res-42. Book one, or run on demand: scontrol update jobid=1000 reservation=on-demand"),
                ("JobIgnored", "Set its galends/admission-mode label.", "Waiting for your GPU booking res-42"),
                ("NoReservation", "Book one: see the calendar.", "Book one: see the calendar.")):               # nothing to replace
            with self.subTest(said):
                self.setUp()
                self.gpu(extra="class=medium resv=42")
                self.kube.said["uid-" + self.GANG] = (reason, said)
                self.rounds(20)
                self.assertEqual(self.comment(), shown)

    def test_our_advice_is_not_cut_off(self):
        self.gpu(1003, extra="class=medium resv=wait", array_job_id=n(1000), array_task_id=n(3))
        self.kube.said["uid-slurm-1000-3-t1"] = ("NoReservation", "No GPU reservation is booked" + " for you" * 100 + ": book one, or set its galends/admission-mode label to on-demand.")
        self.rounds(20)
        self.assertEqual(len(self.comment("1000_3")), 400)
        self.assertTrue(self.comment("1000_3").startswith("No GPU reservation is booked for you"))
        self.assertTrue(self.comment("1000_3").endswith("... Book one, or run on demand: scontrol update jobid=1000_3 reservation=on-demand"), self.comment("1000_3"))
        self.assertNotIn("galends/", self.comment("1000_3"))

    def test_what_it_says_is_read_now_and_then(self):
        for i in range(10):
            self.gpu(1000 + i, extra="class=medium resv=wait")
        self.rounds(60)
        self.assertLessEqual(self.kube.asked, 5)
        self.kube.deaf = True
        self.kube.said = {}
        self.rounds(60)
        self.assertEqual(len(self.kube.jobs), 10)

    def test_a_gang_that_was_let_in_and_stopped_again(self):
        """Not all of its pods got a place. The controller tries again by itself, with pods of the same names."""
        self.gpu(node_count=n(2), flags=[])
        self.rounds()
        for i in range(broker.ADMISSIONS - 1):
            self.kube.admit(self.GANG)
            self.arrive(self.GANG)
            self.kube.pods[1]["status"]["phase"] = "Pending"
            self.slurm.nodes.pop(self.GANG + "-1")
            self.rounds(3)
            self.kube.stop(self.GANG, "Not all pods were placed in time.")
            self.rounds(20)
            self.assertEqual((self.comment(), self.slurm.nodes, self.slurm.jobs["1000"]["partition"]), ("Not all pods were placed in time.", {}, "batch"))
        self.assertEqual(self.kube.deleted, [])
        self.kube.admit(self.GANG)
        self.rounds()
        self.kube.stop(self.GANG, "Not all pods were placed in time.")
        self.rounds(3)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("Given up after 5 tries to start its pods", self.comment())
        self.assertEqual(self.kube.deleted, [self.GANG])

    def test_old_pods_beside_the_new_ones(self):
        self.gpu()
        self.rounds()
        self.kube.admit(self.GANG)
        self.arrive(self.GANG)                                          # and before the broker has looked
        self.kube.stop(self.GANG, grace=30)
        self.kube.admit(self.GANG)
        for p in self.kube.pods, self.kube.pods[::-1]:
            self.kube.pods = p
            self.rounds(3)
            self.assertEqual(self.slurm.jobs["1000"]["partition"], "batch")     # the node is that of the old pod
        self.kube.pods = [p for p in self.kube.pods if "deletionTimestamp" not in p["metadata"]]
        self.arrive(self.GANG)
        self.rounds()
        self.assertEqual(self.slurm.jobs["1000"]["partition"], "pods")
        self.assertEqual(self.kube.deleted, [])

    def test_the_reservation_system_gives_up(self):
        self.gpu()
        self.rounds()
        self.kube.jobs[self.GANG]["metadata"]["annotations"]["galends/admission-hold"] = "conflict"
        self.rounds(3)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("has given up on this job", self.comment())

    def test_an_image_that_does_not_come(self):
        """The GPUs are paid for meanwhile."""
        self.gpu()
        self.rounds()
        self.kube.admit(self.GANG)
        self.kube.pods[0]["status"]["containerStatuses"] = [{"state": {"waiting": {"reason": "ImagePullBackOff", "message": "x"}}}]
        self.rounds(self.settings["image_wait_seconds"] - 5)
        self.assertEqual(self.kube.deleted, [])
        self.rounds(10)
        self.assertEqual(self.kube.deleted, [self.GANG])

    def test_pods_that_do_not_get_ready(self):
        self.gpu()
        self.rounds(100, 60)                                            # waiting for a booking does not count
        self.kube.admit(self.GANG)
        self.rounds(29, 60)
        self.assertEqual(self.kube.deleted, [])
        self.rounds(4, 60)
        self.assertEqual(self.kube.deleted, [self.GANG])

    def test_another_booking(self):
        self.gpu(extra="class=medium resv=on-demand")
        self.rounds()
        job = self.slurm.jobs["1000"]
        job["extra"] = job["extra"].replace("resv=on-demand", "resv=42")
        self.rounds(4)
        self.assertEqual(self.kube.deleted, [self.GANG])
        self.assertEqual(self.kube.jobs["slurm-1000-t2"]["metadata"]["annotations"]["galends/reservation-id"], "res-42")
        self.assertIn("GPU, your GPU booking res-42; back to the queue", str(self.messages))
        job["extra"] = job["extra"].replace("resv=42", "resv=on-demand")
        self.rounds(4)
        self.assertIn("GPU, GPUs on demand for at least 60 minutes; back to the queue", str(self.messages))

    def test_who_waits_for_a_booking_is_in_nobodys_way(self):
        self.settings["user_limit"] = {"pods": 3, "cpus": 100, "memory_mb": 10**6, "gpus": 2}
        for i in range(5):
            self.gpu(1000 + i, extra="class=medium resv=wait")
        self.gpu(1005, extra="class=medium resv=on-demand")
        self.gpu(1006, extra="class=medium resv=on-demand")
        self.rounds(3)
        self.assertEqual(sorted(self.kube.jobs), ["slurm-1000-t1", "slurm-1001-t1", "slurm-1002-t1", "slurm-1005-t1"])
        self.assertEqual(self.comment("1003"), "Waiting for your 3 other jobs that wait for a GPU booking")
        self.assertIn("your limit of 2 GPUs", self.comment("1006"))
        self.kube.admit("slurm-1000-t1")
        self.rounds()
        self.assertIn("slurm-1003-t1", self.kube.jobs)

    def test_time_limits(self):
        """Galends decides how long is too long. We only need a number to ask it for."""
        month, endless = {"time_limit": n(43200)}, {"time_limit": FOREVER}
        for resv, more, seconds in (("", month, "2592000"), (" resv=wait", month, "2591100"), (" resv=42", month, None), (" resv=42", endless, None),
                                    ("", {**endless, "time_minimum": n(120)}, "7200"), ("", endless, ""), (" resv=wait", endless, ""), ("", {**endless, "time_minimum": n(1)}, "")):
            with self.subTest(resv, **more):
                self.setUp()
                self.gpu(extra="class=medium" + resv, **more)
                self.rounds()
                self.assertEqual(self.slurm.jobs["1000"]["hold"], seconds == "")
                if seconds == "":
                    self.assertIn("Refused: a GPU reservation cannot be without an end. Say how long", self.comment())
                    self.assertEqual(self.kube.jobs, {})
                else:
                    self.assertEqual(self.kube.jobs[self.GANG]["metadata"]["annotations"].get("galends/minimum-runtime-seconds"), seconds)

    def test_a_running_job_is_stopped(self):
        for requeue in False, True:
            with self.subTest(requeue=requeue):
                self.setUp()
                self.run_it(requeue=requeue, submit_line="sbatch --signal=B:USR1@60 x.sh")
                self.kube.stop(self.GANG, "Its GPUs were needed for a booking.", grace=60)
                self.rounds(3)
                self.assertEqual(self.signals(), ["scancel --signal=USR1 --batch 1000"])
                self.assertEqual(self.comment(), "Stopped by the GPU reservation system. Its GPUs were needed for a booking.")
                self.assertEqual(self.slurm.nodes[self.GANG + "-0"]["state"][0], "ALLOCATED")                    # time to save
                self.rounds(35)
                self.assertEqual("scontrol requeue 1000" in self.slurm.log, requeue)
                self.assertEqual(self.slurm.nodes[self.GANG + "-0"]["state"][0], "ALLOCATED" if requeue else "DOWN")

    def test_a_running_job_whose_pods_are_gone_at_once(self):
        self.run_it()
        self.kube.said["uid-" + self.GANG] = ("JobAdmitted", "Admitted.")
        self.kube.stop(self.GANG, "Its booking was cancelled.")
        self.rounds(5)
        self.assertEqual(self.slurm.nodes[self.GANG + "-0"]["state"][0], "DOWN")
        self.assertEqual(self.comment(), "Stopped by the GPU reservation system. Its booking was cancelled.")

    def test_a_stop_is_told_without_kubernetes(self):
        self.run_it()
        self.kube.stop(self.GANG, "Suspended: put on hold (galends/admission-hold). Remove the annotation to have it admitted again.", grace=60)
        self.rounds(3)
        self.assertEqual(self.comment(), "Stopped by the GPU reservation system. Suspended: put on hold.")

    def test_an_old_word_is_not_the_reason(self):
        self.run_it()
        self.kube.stop(self.GANG)
        self.kube.said["uid-" + self.GANG] = ("JobAdmitted", "Admitted.")
        self.rounds(5)
        self.assertEqual(self.comment(), "Stopped by the GPU reservation system")

    def test_a_requeued_job_asks_anew(self):
        self.run_it(requeue=True)
        self.kube.stop(self.GANG)
        self.slurm.jobs["1000"].update(job_state=["PENDING"], restart_cnt=1)
        self.rounds(4)
        self.assertEqual((self.kube.deleted, list(self.kube.jobs)), ([self.GANG], ["slurm-1000-t2"]))
        self.assertTrue(self.kube.jobs["slurm-1000-t2"]["spec"]["suspend"])

    def test_a_likely_stop_is_signalled_once(self):
        self.run_it(submit_line="sbatch --signal=USR1@60 x.sh")
        self.warn("0.49")
        self.assertEqual((self.comment(), self.signals()), ("Warning: A booking needs GPUs", []))
        self.warn("0.5")
        self.assertEqual(self.signals(), ["scancel --signal=USR1 1000"])
        self.restart_head()
        self.warn("0.9")
        self.assertEqual(len(self.signals()), 1)
        self.warn("", "")
        self.assertEqual(self.comment(), " ")
        self.assertEqual(self.slurm.jobs["1000"]["job_state"], ["RUNNING"])

    def test_the_signal_that_was_noted(self):
        """What came from SBATCH_SIGNAL is not in the command line, and goes before what the script says."""
        self.slurm.script = lambda job_id: "#!/bin/bash\n#SBATCH --signal=USR1@60\n"
        for mark, sent in (" signal=B:12", "scancel --signal=12 --batch 1000"), (" signal=10", "scancel --signal=10 1000"), ("", "scancel --signal=USR1 1000"):
            with self.subTest(mark):
                self.slurm.jobs, self.slurm.nodes, self.slurm.log, self.kube.jobs, self.kube.pods = {}, {}, [], {}, []
                self.restart_head()
                self.run_it(extra="class=medium" + mark)
                self.kube.stop(self.GANG, "Its GPUs were needed for a booking.", grace=60)
                self.rounds(3)
                self.assertEqual(self.signals(), [sent])

    def test_a_risk_that_cannot_be_read_is_a_high_one(self):
        self.run_it(submit_line="sbatch --signal=USR1@60 x.sh")
        self.warn("?")
        self.assertEqual(len(self.signals()), 1)

    def test_a_job_without_a_signal_is_only_warned(self):
        self.run_it()
        self.warn("1.00")
        self.assertEqual((self.comment(), self.signals()), ("Warning: A booking needs GPUs", []))


class Manifest(unittest.TestCase):
    def make(self, marks=None, **more):
        s = shape.Shape(**{**dict(pods=1, cpus=3, memory_mb=8192, gpus=0), **more})
        return pods.job_manifest("slurm-5-t1", "5", s, marks or {}, CLUSTER, settings.load(), ["big"])

    def resources(self, marks=None, **more):
        return self.make(marks, **more)["spec"]["template"]["spec"]["containers"][0]["resources"]

    def test_the_pods_are_guaranteed(self):
        """When a machine runs short of memory, such pods go last. A GPU job stays so, whatever it asks for."""
        self.assertEqual(self.resources(gpus=2)["limits"], {"cpu": "3", "memory": "8292Mi", "nvidia.com/gpu": "2"})
        for marks, more in ({}, {}), ({}, {"gpus": 2}), ({"share": "1"}, {"gpus": 2}):
            with self.subTest(marks=marks, more=more):
                r = self.resources(marks, **more)
                self.assertEqual(r["requests"], r["limits"])

    def test_oversubscribe_gets_requests_as_in_launch_sh(self):
        r = self.resources({"share": "1"})
        self.assertEqual((r["limits"], r["requests"]), ({"cpu": "3", "memory": "8292Mi"}, {"cpu": "1500m", "memory": "4146Mi"}))

    def start_pod(self, home, ls="", **env):
        """Run the container's command without tini and initenv, with an "ls" that also does what is given. Its last words go to home/last-words."""
        data = home + "/private/.slurm-mio"
        with mock.patch.dict(CLUSTER, data=data):
            command = self.make()["spec"]["template"]["spec"]["containers"][0]["command"][3:]
        self.assertEqual(command[0], "/bin/bash")
        os.makedirs(home + "/bin")
        with open(home + "/bin/ls", "w") as f:
            f.write(f'#!/bin/bash\necho "$*" >> {home}/asked\n{ls}\n')
            os.fchmod(f.fileno(), 0o755)
        command = [word.replace("/dev/termination-log", home + "/last-words") for word in command]
        return subprocess.run(command, env={"PATH": home + "/bin:/usr/bin:/bin", "SLURM_MIO_DATA": data, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def test_a_machine_that_does_not_see_the_script_yet(self):
        """NFS says for a while that a directory does not exist, if it was looked for before. Reading the one above it helps."""
        with tempfile.TemporaryDirectory() as home:
            job = home + "/private/.slurm-mio/job/1"
            seen = f"mkdir -p {job}; echo 'echo \"it runs: $0\"; exit 3' > {job}/node-entry.sh"
            r = self.start_pod(home, f"[[ $* != '{home}/private '* ]] || {{ {seen}; }}")
            self.assertEqual((r.returncode, r.stdout, r.stderr), (3, f"it runs: {job}/node-entry.sh\n", ""))
            with open(home + "/asked") as f:
                self.assertEqual(len(f.readlines()), 1)             # and at once

    def test_a_script_that_never_comes(self):
        with tempfile.TemporaryDirectory() as home:
            r = self.start_pod(home, SECONDS="88")                  # bash counts on from there
            self.assertEqual(r.returncode, 1)
            with open(home + "/last-words") as f:
                self.assertRegex(f.read(), "^this machine does not see /.*/job/1/node-entry.sh, which the head")
            with open(home + "/asked") as f:
                self.assertIn(len(f.readlines()), (1, 2, 3))

    def test_the_pods_look_for_slurm_where_the_head_has_it(self):
        env = {e["name"]: e["value"] for e in self.make()["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(env["SLURM_MIO_PREFIX"], CLUSTER["slurm"])

    def test_the_pods_bring_slurm_from_the_image_of_the_head(self):
        """A new version of the image then never meets a head that runs with the old one."""
        for marks, more in ({}, {}), ({}, {"gpus": 2}), ({"share": "1"}, {}):
            with self.subTest(marks=marks, more=more):
                spec = self.make(marks, **more)["spec"]["template"]["spec"]
                (init,), (job,) = spec["initContainers"], spec["containers"]
                self.assertEqual(init["image"], "head-image")
                self.assertIn({"name": "slurm", "emptyDir": {}}, spec["volumes"])
                self.assertIn({"name": "slurm", "mountPath": CLUSTER["slurm"], "readOnly": True}, job["volumeMounts"])
                self.assertEqual([m["name"] for m in init["volumeMounts"]], ["slurm"])
                # No GPU for it, and else the same: the pod asks for nothing more, and stays Guaranteed
                for kind in ("requests", "limits"):
                    self.assertEqual(init["resources"][kind], {k: job["resources"][kind][k] for k in ("cpu", "memory")})

    def test_a_slurm_in_the_workspace_is_not_copied(self):
        with mock.patch.dict(CLUSTER, slurm="/home/u/slurm", slurm_image=""):
            spec = self.make()["spec"]["template"]["spec"]
        self.assertNotIn("initContainers", spec)
        self.assertNotIn("slurm", [v["name"] for v in spec["volumes"]])

    def test_workspace_class_type_priority(self):
        m = self.make({"class": "medium", "prio": "low", "image": "img"}, gpus=1, gpu_type="a30")["spec"]["template"]
        self.assertEqual((m["metadata"]["labels"]["dsmlp/course"], m["metadata"]["labels"]["gpu-class"]), ("ORG_A", "medium"))
        self.assertEqual((m["spec"]["nodeSelector"], m["spec"]["priorityClassName"], m["spec"]["containers"][0]["image"]), ({"gputype": "a30"}, "low", "img"))

    def test_a_job_gets_the_image_of_the_shell(self):
        """What is set up in the shell then works in the job. The job is told which image it has, for its TaskProlog."""
        for marks, image in ({}, "shell-image"), ({"image": "img"}, "img"):
            container = self.make(marks)["spec"]["template"]["spec"]["containers"][0]
            self.assertEqual((container["image"], {e["name"]: e["value"] for e in container["env"]}["PARASOL_IMAGE"]), (image, image))

    def test_a_model_brings_its_class(self):
        def gpu_class(marks=None, **more):
            return self.make(marks, gpus=1, **more)["spec"]["template"]["metadata"]["labels"].get("gpu-class")
        self.assertEqual(gpu_class(gpu_type="l40s"), "large")
        self.assertEqual(gpu_class({"class": "xlarge"}, gpu_type="l40s"), "xlarge")      # what the user said counts more
        self.assertIsNone(gpu_class(gpu_type="1080ti"))                                  # the webhook's default, small

    def test_a_job_with_just_a_number_of_gpus_gets_the_default_class(self):
        for default in "small", "medium":
            with self.subTest(default), mock.patch.object(settings, "load", return_value={**settings.load(), "default_gpu_class": default}):
                self.assertEqual(self.make(gpus=1)["spec"]["template"]["metadata"]["labels"]["gpu-class"], default)
                self.assertNotIn("gpu-class", self.make()["spec"]["template"]["metadata"]["labels"])

    def test_a_pod_without_gpus_sees_none(self):
        def env(**more):
            return {e["name"]: e["value"] for e in self.make(**more)["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(env()["NVIDIA_VISIBLE_DEVICES"], "void")
        self.assertNotIn("NVIDIA_VISIBLE_DEVICES", env(gpus=1))

    def test_a_waiting_pod_has_a_long_deadline(self):
        self.assertEqual(self.make()["spec"]["template"]["spec"]["activeDeadlineSeconds"], settings.load()["waiting_deadline_seconds"])

    def test_what_it_takes_from_the_share(self):
        self.assertEqual(pods.shape_of(self.make(gpus=2, pods=2)), {"pods": 2, "cpus": 6, "memory_mb": 16584, "gpus": 4})

    def test_the_configuration_has_no_backfill(self):
        text = conf.slurm_conf(CLUSTER, settings.load())
        self.assertIn("SchedulerType=sched/builtin\n", text)
        self.assertIn("SlurmctldHost=slurm-mio-head(svc-slurm-mio.u.svc.cluster.local)\n", text)
        self.assertTrue(re.search(r"^NodeName=template-any-\[1-8\] .*Gres=gpu:8 State=FUTURE$", text, re.M))


class Shapes(unittest.TestCase):
    def of(self, **more):
        job = FakeSlurm(None).job(1, **more)
        return shape.of(job, {"cpus": 64, "memory_mb": 512000, "gpus": 8}, 2048)

    def test_forms(self):
        self.assertEqual(self.of(tasks=n(4), cpus_per_task=n(2), cpus=n(8)), shape.Shape(1, 8, 16384, 0))
        self.assertEqual(self.of(tres_per_node="gres/gpu:a30:2"), shape.Shape(1, 1, 2048, 2, "a30"))
        self.assertEqual(self.of(tres_per_node="gres/gpu:2080ti:2"), shape.Shape(1, 1, 2048, 2, "2080ti"))
        self.assertEqual(self.of(tres_per_node="gres/gpu:1080ti"), shape.Shape(1, 1, 2048, 1, "1080ti"))
        self.assertEqual(self.of(tres_per_job="gres/gpu:1080:2"), shape.Shape(1, 1, 2048, 2, "1080"))
        self.assertEqual(self.of(tasks=n(2), cpus=n(2), tres_per_task="gres/gpu:1"), shape.Shape(1, 2, 4096, 2))
        self.assertEqual(self.of(node_count=n(2), flags=[], tres_per_job="gres/gpu:3", cpus=n(2)), shape.Shape(2, 1, 2048, 2))
        self.assertEqual(self.of(memory_per_node=n(1000), memory_per_cpu=UNSET), shape.Shape(1, 1, 1000, 0))
        self.assertEqual(self.of(tres_per_job="gres/gpu:2", memory_per_tres="gres/gpu:10000", cpus_per_tres="gres/gpu:6"), shape.Shape(1, 12, 20000, 2))


if __name__ == "__main__":
    unittest.main()
