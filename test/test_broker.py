"""The broker, with a Slurm and a Kubernetes that live in this file."""
import copy
import re
import time
import unittest

from slurm_mio import broker, conf, pods, settings, shape
from slurm_mio.kube import Trouble
from slurm_mio.slurm import Away

CLUSTER = {"name": "slurm-mio", "service": "svc-slurm-mio", "workspace": "ORG_A", "namespace": "u", "user": "u", "data": "/home/u/private/.slurm-mio", "job_prefix": "slurm", "version": "1", "image": "shell-image", "slurm": "/opt/k8s-support/slurm"}


def n(value):
    return {"set": True, "infinite": False, "number": value}


UNSET = {"set": False, "infinite": False, "number": 0}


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
            self.jobs[words[0]]["job_state"] = ["CANCELLED", "COMPLETING"]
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
        self.trouble = False

    def list_jobs(self, labels):
        if self.away:
            raise Trouble("no answer")
        return copy.deepcopy(list(self.jobs.values()))

    def list_pods(self, labels):
        return copy.deepcopy(self.pods)

    def refusals(self, job):
        return self.events

    def create_job(self, manifest):
        if self.trouble:
            raise Trouble("503")
        if self.refusal:
            return self.refusal
        name = manifest["metadata"]["name"]
        self.jobs[name] = {**copy.deepcopy(manifest), "status": {}}
        self.jobs[name]["metadata"]["creationTimestamp"] = stamp(self.world.time)
        for i in range(manifest["spec"]["completions"]):
            p = copy.deepcopy(manifest["spec"]["template"])
            p["metadata"]["name"] = f"{name}-{i}-abc"
            p["metadata"]["labels"]["batch.kubernetes.io/job-completion-index"] = str(i)
            p["status"] = {"phase": "Pending", "startTime": stamp(self.world.time)}
            self.pods.append(p)
        return ""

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
        self.time = time.time()
        self.slurm, self.kube, self.messages = FakeSlurm(self), FakeKube(self), []
        self.settings = {**settings.load(), "job_limit": {"pods": 4, "cpus": 64, "memory_mb": 400000, "gpus": 8}}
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
        gang = self.start(extra="image=ghcr.io/x/y:1 class=medium prio=low share=1")
        marks = broker.marks_of(self.slurm.jobs["1000"])
        self.assertEqual([marks[m] for m in (*broker.OURS, "gang")], ["ghcr.io/x/y:1", "medium", "low", "1", "slurm-1000-t1"])
        self.assertEqual(self.kube.jobs[gang]["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"], {"cpu": "500m", "memory": "1074Mi"})

    def test_a_pod_is_lost(self):
        gang = self.start()
        self.kube.pods = []
        self.rounds()
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "ALLOCATED")        # one look is not enough
        self.rounds(4)
        self.assertEqual(self.slurm.nodes[gang + "-0"]["state"][0], "DOWN")

    def test_out_of_memory(self):
        self.start(requeue=True)
        self.kube.pods[0]["status"] = {"phase": "Failed", "containerStatuses": [{"state": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}}]}
        self.rounds()
        self.assertIn("Out of memory", self.slurm.jobs["1000"]["admin_comment"])
        self.assertFalse(self.slurm.jobs["1000"]["requeue"])

    def test_a_typed_command_is_told_why(self):
        """Slurm itself says only "Node failure" there."""
        gang = self.start(batch_flag=False)
        self.kube.pods[0]["status"] = {"phase": "Failed", "containerStatuses": [{"state": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}}]}
        self.rounds()
        told = [w for w in self.slurm.log if " notify " in w or "state=down" in w]
        self.assertRegex(told[0], "^scontrol notify 1000 Out of memory: .* Ask for more with --mem$")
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

    def test_pods_that_never_register(self):
        self.slurm.job(1000)
        for t in range(1, 4):
            self.rounds(2)
            for p in self.kube.pods:
                p["status"]["phase"] = "Running"
            self.rounds(broker.MUTE + 5)
        self.assertTrue(self.slurm.jobs["1000"]["hold"])
        self.assertIn("Given up after 3 tries", self.slurm.jobs["1000"]["admin_comment"])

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
        for job, text in (({"time_limit": n(800)}, "12 hours"), ({"time_limit": {"set": True, "infinite": True, "number": 0}}, "12 hours"), ({"cpus_per_task": n(200)}, "CPUs"),
                          ({"tres_per_node": "gres/gpu:k80:1"}, "no GPU type k80"), ({"node_count": n(9), "flags": []}, "pods (nodes)")):
            self.setUp()
            self.slurm.job(1000, **job)
            self.rounds(2)
            self.assertEqual(self.kube.jobs, {}, job)
            self.assertIn(text, self.slurm.jobs["1000"]["admin_comment"])
        self.setUp()
        self.slurm.job(1000, time_limit=n(2000), extra="prio=low")
        self.rounds()
        self.assertTrue(self.kube.jobs)

    def test_the_deadline_follows_the_time_limit(self):
        self.start(time_limit=n(10))
        self.assertLess(abs(self.kube.pods[0]["spec"]["activeDeadlineSeconds"] - 720), 5)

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
        self.assertEqual(job["admin_comment"], "Waiting for your GPU quota: 1 of 2 in use")
        self.assertFalse(job["hold"])
        self.assertEqual(list(self.kube.jobs), ["slurm-1000-t1"])

    def test_more_than_the_quota_is_refused(self):
        job = self.refused(4, 0, 2, gpus=4)
        self.assertTrue(job["hold"])
        self.assertIn("one pod asks for 4 GPUs, and your quota is 2", job["admin_comment"])
        self.assertEqual(self.kube.jobs, {})

    def test_no_free_gpus(self):
        self.slurm.job(1000, tres_per_node="gres/gpu:a5000:2")
        self.rounds()
        for p in self.kube.pods:
            p["status"]["conditions"] = [{"type": "PodScheduled", "status": "False", "message": "0/40 nodes are available: 3 Insufficient "
                                          "nvidia.com/gpu, 37 node(s) didn't match Pod's node affinity/selector. preemption: 0/40 nodes are available"}]
        self.rounds(3)
        self.assertEqual(self.slurm.jobs["1000"]["admin_comment"], "Waiting for free GPUs: no machine of class medium has 2 free now")
        self.assertFalse(self.slurm.jobs["1000"]["hold"])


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

    def test_the_pods_look_for_slurm_where_the_head_has_it(self):
        env = {e["name"]: e["value"] for e in self.make()["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(env["SLURM_MIO_PREFIX"], CLUSTER["slurm"])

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
        self.assertIsNone(gpu_class())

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
        self.assertTrue(re.search(r"^NodeName=template-any-1 .*Gres=gpu:8 State=FUTURE$", text, re.M))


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
