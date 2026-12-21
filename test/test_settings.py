"""Do the broker's limits still agree with launch.sh? Needs a working copy of it:
LAUNCH_SH, or ../launch-sh."""
import json
import os
import re
import unittest
from unittest import mock

from slurm_mio import conf, head, settings

LAUNCH = os.environ.get("LAUNCH_SH", os.path.join(os.path.dirname(__file__), "../../launch-sh"))
TOP = os.path.join(os.path.dirname(__file__), "..")


def read(path):
    with open(os.path.join(LAUNCH, path)) as f:
        return f.read()


@unittest.skipUnless(os.path.exists(LAUNCH + "/bin/launch.sh"), "no working copy of launch-sh: the limits were not compared")
class SameAsLaunchSh(unittest.TestCase):
    def setUp(self):
        self.ours = settings.load()

    def find(self, pattern, path):
        found = re.search(pattern, read(path))
        self.assertTrue(found, f"{path} has changed: look there for {pattern!r}, and adapt this test")
        return found.group(1)

    def test_gpu_models(self):
        models = self.find(r"-v <model>: Specify GPU model \(([^)]*)\)", "bin/launch.sh").split("|")
        self.assertEqual(sorted(models), sorted(self.ours["gpu_types"]))

    def test_times(self):
        text = "lib/pod_scheduling.sh"
        self.assertEqual(int(self.find(r"3600 \* 48 (\))", text) and 48 * 60), self.ours["longest_minutes"]["low"])
        self.assertEqual(int(self.find(r"\$\(\( 3600 \* (6) \)\)", text)) * 60, self.ours["default_minutes"])
        self.assertEqual(int(self.find(r"may not exceed (\d+) hours", text)) * 60, self.ours["longest_minutes"]["normal"])

    def test_time_zone(self):
        zone = self.find(r'"TZ"\s+"([^"]+)"', "lib/init_podspec.sh")
        self.assertEqual(zone, self.ours["job_env"]["TZ"])
        with open(os.path.join(os.path.dirname(__file__), "../client/head.json")) as f:
            self.assertIn(f'"value": "{zone}"', f.read())

    def test_requests(self):
        self.assertEqual(int(self.find(r"K8S_LIMIT_DIVISOR:-(\d+)", "lib/pod_resources.sh")), self.ours["request_divisor"])


class Config(unittest.TestCase):
    CLUSTER = {"name": "c", "service": "svc-c", "namespace": "u", "user": "u", "data": "/home/u/private/.slurm-mio", "version": "1"}

    def test_each_gpu_model_has_a_template(self):
        text = conf.slurm_conf(self.CLUSTER, settings.load())
        for kind in settings.load()["gpu_types"]:
            self.assertRegex(text, rf"(?m)^NodeName=template-{kind}-1 .*Gres=gpu:{kind}:8 State=FUTURE$")

    def test_job_pods_find_the_head_by_its_service(self):
        self.assertIn("SlurmctldHost=c-head(svc-c.u.svc.cluster.local)\n", conf.slurm_conf(self.CLUSTER, settings.load()))


class Manifest(unittest.TestCase):
    """client/head.json, with the names filled in as the login script does it."""

    def clusters(self):
        with open(TOP + "/client/client.conf") as f:
            ours = re.search(r"(?m)^CLUSTER=(\S+)", f.read()).group(1)
        return [ours, "probe-t1"]                       # the user's, and that of a live check

    def items(self, cluster):
        with open(TOP + "/client/head.json") as f:
            return json.loads(f.read().replace("@CLUSTER@", cluster))["items"]

    def services(self, cluster):
        """Only a Service with an address gives variables. A headless one gives none, and nor do Jobs and pods."""
        return [i["metadata"]["name"] for i in self.items(cluster) if i["kind"] == "Service" and i["spec"].get("clusterIP") != "None"]

    def test_no_variables_that_begin_with_slurm(self):
        """Kubernetes puts variables for every Service with an address, named after it, into the user's other pods: a
        Service slurm-mio gives SLURM_MIO_SERVICE_HOST, SLURM_MIO_PORT and more. Slurm takes every variable that begins
        with SLURM into each job, whatever --export says."""
        for cluster in self.clusters():
            for name in self.services(cluster):
                prefix = name.upper().replace("-", "_")
                self.assertFalse(prefix.startswith("SLURM"), f"the Service {name} would give {prefix}_SERVICE_HOST")

    def test_the_head_is_guaranteed(self):
        """Requests equal to the limits. When a machine runs short of memory, kubelet evicts first the pods that use more
        than they asked for, and the kernel's OOM killer takes the processes of Burstable pods first. srun and salloc
        typed on the login node end with the head."""
        resources = next(i for i in self.items("probe-t1") if i["kind"] == "Job")["spec"]["template"]["spec"]["containers"][0]["resources"]
        self.assertEqual(resources["requests"], resources["limits"])

    def test_the_head_is_told_the_name_of_its_service(self):
        for cluster in self.clusters():
            container = next(i for i in self.items(cluster) if i["kind"] == "Job")["spec"]["template"]["spec"]["containers"][0]
            env = {e["name"]: e.get("value") for e in container["env"]}
            self.assertEqual([env.get("SLURM_MIO_SERVICE")], self.services(cluster))

    def test_a_manifest_from_before_names_no_service(self):
        """It gave the Service the cluster's name, and a new head must still find that one."""
        env = {"HOME": "/home/u", "USER": "u", "SLURM_MIO_CLUSTER": "slurm-mio", "SLURM_MIO_WORKSPACE": "ORG_A", "SLURM_MIO_NAMESPACE": "u"}
        for given, found in (({"SLURM_MIO_SERVICE": "svc-slurm-mio"}, "svc-slurm-mio"), ({}, "slurm-mio")):
            with mock.patch.dict(os.environ, {**env, **given}, clear=True):
                self.assertEqual(head.Head().cluster["service"], found)


if __name__ == "__main__":
    unittest.main()
