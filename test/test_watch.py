"""test/live/watch.py, which looks at a whole cluster during the large live tests."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "live"))
import watch                                                    # noqa: E402


def job(name, pods, space="u1", suspend=False, galends=False, **status):
    labels = {"galends/admission-mode": "on-demand"} if galends else {}
    return {"kind": "Job", "metadata": {"namespace": space, "name": name, "labels": labels}, "spec": {"parallelism": pods, "suspend": suspend}, "status": status}


def pod(gang, phase, space="u1", gpus=0, cpu="4", gone=False, **labels):
    meta = {"namespace": space, "labels": {"slurm-mio/gang": gang, **{k.replace("_", "-"): v for k, v in labels.items()}}}
    if gone:
        meta["deletionTimestamp"] = "now"
    limits = {"cpu": cpu, **({"nvidia.com/gpu": str(gpus)} if gpus else {})}
    return {"kind": "Pod", "metadata": meta, "spec": {"containers": [{"resources": {"limits": limits, "requests": limits}}]}, "status": {"phase": phase}}


class Look(unittest.TestCase):
    def test_counts(self):
        line = watch.look([job("a", 1), job("b", 1, "u2"), job("c", 4, suspend=True, galends=True), pod("a", "Running", gpus=2, cpu="500m", gpu_class="xlarge"),
                           pod("b", "Running", "u2"), pod("b", "Succeeded", "u2"), pod("a", "Running", gone=True), pod("d", "Pending", gpus=1, gpu_class="large")], 100.4)
        self.assertEqual((line["pods"], line["waiting"], line["asleep"], line["cpus"], line["users"]), (2, 1, 1, 4.5, 2))
        self.assertEqual((dict(line["gpus"]), dict(line["gpus_waiting"])), ({"xlarge": 2}, {"large": 1}))
        self.assertEqual(line["gangs"], {"u1/c": [0, 4, "galends"]})

    def test_a_pod_that_has_ended_was_there(self):
        self.assertEqual(watch.look([job("a", 2), pod("a", "Running"), pod("a", "Succeeded")], 0)["gangs"], {"u1/a": [2, 2, "kubernetes"]})

    def test_a_job_that_has_ended_is_no_gang(self):
        self.assertEqual(watch.look([job("a", 2, conditions=[{"type": "Complete", "status": "True"}]), pod("a", "Succeeded")], 0)["gangs"], {})


class Summary(unittest.TestCase):
    def line(self, time, have=0, gpus=0, waiting=0):
        return {"time": time, "pods": have, "waiting": 0, "asleep": 0, "cpus": 0, "users": 1, "gpus": {"xlarge": gpus}, "gpus_waiting": {"xlarge": waiting} if waiting else {},
                "gangs": {"u1/a": [have, 4, "galends"]}}

    def test_a_gang_in_part(self):
        """The longest time counts, not the last one."""
        s = watch.summary([self.line(0), self.line(10, 1), self.line(110, 3), self.line(120, 4), self.line(130, 2), self.line(135, 2)])
        self.assertEqual(s["partial"], {"u1/a": (100, 3, 4, "galends")})

    def test_use_only_while_more_were_wanted(self):
        s = watch.summary([self.line(0, gpus=48, waiting=4), self.line(5, gpus=24, waiting=4), self.line(10, gpus=0)])
        self.assertEqual((s["gpus"], s["use"]), ({"xlarge": 48}, {"xlarge": 0.75}))


if __name__ == "__main__":
    unittest.main()
