"""Do the broker's limits still agree with launch.sh? Needs a working copy of it:
LAUNCH_SH, or ../launch-sh."""
import os
import re
import unittest

from dsmlp_slurm import conf, settings

LAUNCH = os.environ.get("LAUNCH_SH", os.path.join(os.path.dirname(__file__), "../../launch-sh"))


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
    CLUSTER = {"name": "c", "namespace": "u", "user": "u", "data": "/home/u/private/.dsmlp-slurm", "version": "1"}

    def test_each_gpu_model_has_a_template(self):
        text = conf.slurm_conf(self.CLUSTER, settings.load())
        for kind in settings.load()["gpu_types"]:
            self.assertRegex(text, rf"(?m)^NodeName=template-{kind}-1 .*Gres=gpu:{kind}:8 State=FUTURE$")

    def test_job_pods_find_the_head_by_its_service(self):
        self.assertIn("SlurmctldHost=c-head(c.u.svc.cluster.local)\n", conf.slurm_conf(self.CLUSTER, settings.load()))


if __name__ == "__main__":
    unittest.main()
