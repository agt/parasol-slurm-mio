"""Do the broker's limits still agree with launch.sh? Needs a working copy of it:
LAUNCH_SH, or ../launch-sh."""
import json
import os
import re
import unittest
from unittest import mock

from slurm_mio import conf, head, pods, settings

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

    def test_default_time(self):
        """Only the default. The longest times of launch.sh are not ours: the reservation system decides that."""
        text = "lib/pod_scheduling.sh"
        self.assertEqual(int(self.find(r"\$\(\( 3600 \* (6) \)\)", text)) * 60, self.ours["default_minutes"])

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
            self.assertRegex(text, rf"(?m)^NodeName=template-{kind}-\[1-8\] .*Gres=gpu:{kind}:8 State=FUTURE$")

    def test_a_job_may_have_as_many_pods_as_there_are_templates(self):
        """sbatch refuses a job with more nodes than the partition has, before the broker can say why."""
        for pods, nodes in ((1, "template-any-1"), (8, "template-any-[1-8]")):
            ours = settings.load()
            text = conf.slurm_conf(self.CLUSTER, {**ours, "job_limit": {**ours["job_limit"], "pods": pods}})
            self.assertIn(f"NodeName={nodes} ", text)

    def test_what_needs_a_reservation(self):
        """A name that is no class would be ignored without a word, and the jobs would run without a reservation."""
        ours = settings.load()
        self.assertEqual(ours["galends_classes"], ["medium", "large", "xlarge"])
        self.assertLessEqual(set(ours["galends_classes"]), set(ours["gpu_classes"]))
        self.assertNotIn(ours["default_gpu_class"], ours["galends_classes"])

    def test_not_every_job_gets_a_step_manager(self):
        """job_submit.lua gives it to batch jobs only. That needs Contain."""
        text = conf.slurm_conf(self.CLUSTER, settings.load())
        self.assertNotIn("enable_stepmgr", text)
        self.assertIn("PrologFlags=Contain\n", text)

    def test_a_dependency_that_cannot_be_met_ends_the_job(self):
        self.assertIn("DependencyParameters=kill_invalid_depend\n", conf.slurm_conf(self.CLUSTER, settings.load()))

    def test_short_steps_have_a_memory(self):
        """Slurm looks for the first time after this many seconds. With 10, sacct had no MaxRSS for a step of 8."""
        self.assertIn("JobAcctGatherFrequency=2\n", conf.slurm_conf(self.CLUSTER, settings.load()))

    def test_a_stopped_srun_reads_its_messages_later(self):
        """After fg, which may come days after Ctrl-Z. Slurm refuses a message that is older than 60 s if nothing else is said, and then srun waits for ever for the end of a program that has ended."""
        self.assertRegex(conf.slurm_conf(self.CLUSTER, settings.load()), r"(?m)^AuthInfo=ttl=604800$")

    def test_plain_srun_of_a_program_with_mpi(self):
        """Without a default each task was a program of its own."""
        self.assertIn("MpiDefault=pmix\n", conf.slurm_conf(self.CLUSTER, settings.load()))

    def test_two_pods_of_a_job_on_one_machine(self):
        """UCC takes them for one, and then programs with Open MPI hang."""
        self.assertEqual(settings.load()["job_env"]["OMPI_MCA_coll_ucc_enable"], "0")

    def test_job_pods_find_the_head_by_its_service(self):
        self.assertIn("SlurmctldHost=c-head(svc-c.u.svc.cluster.local)\n", conf.slurm_conf(self.CLUSTER, settings.load()))


class Overrides(unittest.TestCase):
    """SETTINGS in client.conf, as it arrives in the controller's container."""

    def load(self, given):
        self.told = []
        with mock.patch.dict(os.environ, SLURM_MIO_OVERRIDES=given if isinstance(given, str) else json.dumps(given)):
            return settings.load.__wrapped__(lambda *w: self.told.append(" ".join(w)))

    def test_only_what_is_named_changes(self):
        ours = self.load("")
        self.assertEqual((ours, self.told), (settings.load(), []))
        new = self.load({"idle_seconds": 900, "warning_signal_risk": 1, "job_limit": {"pods": 2}, "galends_classes": ["large"], "gpu_type_class": {"h200": "xlarge"}, "labels": {"a": "b"}})
        self.assertEqual(new, {**ours, "idle_seconds": 900, "warning_signal_risk": 1, "job_limit": {**ours["job_limit"], "pods": 2}, "galends_classes": ["large"],
                               "gpu_type_class": {**ours["gpu_type_class"], "h200": "xlarge"}, "labels": {"a": "b"}})
        self.assertEqual(len(self.told), 1)                         # the log says what is in use

    def test_a_name_that_this_image_does_not_know(self):
        self.assertEqual(self.load({"of_tomorrow": 1, "job_limit": {"disks": 1}}), self.load(""))
        self.load({"of_tomorrow": 1, "job_limit": {"disks": 1}})
        self.assertIn("of_tomorrow is not known here", self.told[1])
        self.assertIn("job_limit.disks is not known here", self.told[2])

    def test_what_cannot_be_used(self):
        for given, says in (("{'idle_seconds': 900}", "not proper JSON"), ("[]", "JSON object"), ({"idle_seconds": "900"}, 'idle_seconds has to be a whole number from 0, and not "900"'),
                            ({"idle_seconds": True}, "whole number"), ({"idle_seconds": 1.5}, "whole number"), ({"idle_seconds": -1}, "whole number"), ({"warning_signal_risk": None}, "a number"),
                            ({"galends_classes": "large"}, "a list of names"), ({"job_limit": 2}, "a JSON object"), ({"job_limit": {"pods": "2"}}, "job_limit.pods has to be"),
                            ({"job_env": {"A": 1}}, "job_env.A has to be a text")):
            with self.subTest(given), self.assertRaises(settings.Wrong) as e:
                self.load(given)
            self.assertIn(says, str(e.exception))

    def test_the_user_hears_what_is_wrong(self):
        told = []
        with mock.patch.object(head, "Head", side_effect=settings.Wrong("SETTINGS is wrong")), mock.patch.object(head, "tell_user", told.append), mock.patch.object(head, "log"):
            self.assertEqual(head.main(), head.AGAIN)
        self.assertEqual(told, ["SETTINGS is wrong"])


class Manifest(unittest.TestCase):
    """client/head.json, with the names filled in as client/slurm-mio does it."""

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

    def pod(self, cluster="slurm-mio"):
        return next(i for i in self.items(cluster) if i["kind"] == "Pod")["spec"]

    def containers(self, cluster="slurm-mio"):
        return {c["name"]: c for c in self.pod(cluster)["containers"]}

    def env(self, container, cluster="slurm-mio"):
        return {e["name"]: e.get("value") for e in self.containers(cluster)[container]["env"]}

    def test_the_head_is_told_the_name_of_its_service(self):
        for cluster in self.clusters():
            self.assertEqual([self.env("slurmctld", cluster)["SLURM_MIO_SERVICE"]], self.services(cluster))

    def test_jobs_find_the_head_by_the_name_of_its_pod(self):
        """The mpirun of MPICH tells its helpers that name, when it is started with "salloc -N 2 mpirun"."""
        for cluster in self.clusters():
            head_pod = next(i for i in self.items(cluster) if i["kind"] == "Pod")
            service = next(i for i in self.items(cluster) if i["kind"] == "Service" and i["metadata"]["name"] == head_pod["spec"]["hostname"])
            self.assertLessEqual(service["spec"]["selector"].items(), head_pod["metadata"]["labels"].items())
            self.assertEqual((service["spec"]["clusterIP"], service["spec"]["publishNotReadyAddresses"]), ("None", True))

    def test_the_two_containers_meet_in_one_directory(self):
        """slurmctld says there who the user is, and leaves slurm.conf there. Without it no command in the shell works."""
        for name in ("shell", "slurmctld"):
            self.assertIn("/run/slurmctld", [m["mountPath"] for m in self.containers()[name]["volumeMounts"]])
        self.assertEqual(self.env("shell")["SLURM_CONF"], head.SHARED + "/conf/slurm.conf")

    def test_the_shell_gets_the_slurm_of_the_controllers_image(self):
        """The head copies it for the shell as for the pods of jobs. slurmctld has it in its image, and needs no volume."""
        (init,), shell, slurmctld = self.pod()["initContainers"], self.containers()["shell"], self.containers()["slurmctld"]
        jobs = pods.bring_slurm("@HEAD_IMAGE@", init["resources"])
        self.assertEqual(init, jobs)
        self.assertEqual((init["image"], self.env("slurmctld")["SLURM_MIO_HEAD_IMAGE"]), (slurmctld["image"],) * 2)
        self.assertIn({"name": "slurm", "mountPath": pods.SLURM, "readOnly": True}, shell["volumeMounts"])
        self.assertNotIn("slurm", [m["name"] for m in slurmctld["volumeMounts"]])
        self.assertIn({"name": "slurm", "emptyDir": {}}, self.pod()["volumes"])

    def test_the_controller_mounts_what_the_webhook_gives_only_to_the_first_container(self):
        """By the names that the webhook's volumes have. They are not in the manifest, so only a bare pod may name them."""
        self.assertEqual(self.pod()["containers"][0]["name"], "shell")
        mounts, own = {m["mountPath"]: m for m in self.containers()["slurmctld"]["volumeMounts"]}, [v["name"] for v in self.pod()["volumes"]]
        for path, name in (("/home/@USER@", "course-workspace"), ("/home/@USER@/private", "home"), ("/opt/k8s-support", "support")):
            self.assertEqual(mounts[path]["name"], name)
            self.assertNotIn(name, own)
        self.assertEqual(mounts["/home/@USER@"]["subPath"], "home/@USER@")
        self.assertEqual(self.env("slurmctld")["HOME"], "/home/@USER@")

    def test_the_pod_of_the_head_does_not_end_by_itself(self):
        """The webhook would give it 6 hours. And a container that ends has to come back."""
        self.assertEqual((self.pod()["activeDeadlineSeconds"], self.pod()["restartPolicy"]), (pods.LONGEST, "Always"))

    def test_one_place_for_slurm(self):
        """Where it is built to be, where the image has it, and where the client says that it is."""
        for path, pattern in (("client/client.conf", r"(?m)^SLURM=(\S+)$"), ("recipe/build-slurm.sh", r"(?m)^PREFIX=(\S+)$"), ("recipe/Dockerfile.head", r"(?m)^COPY --from=slurm /out/slurm (\S+)/$")):
            with self.subTest(path), open(f"{TOP}/{path}") as f:
                self.assertEqual(re.search(pattern, f.read()).group(1), pods.SLURM)

    def test_the_shell_has_no_variables_of_ours_that_jobs_would_get(self):
        """A job gets the environment of the shell, and SLURM_MIO_* there would take the place of the job pod's own."""
        self.assertFalse([n for n in self.env("shell") if n.startswith("SLURM_MIO_")])
        self.assertEqual(self.env("shell")["PARASOL_IMAGE"], self.env("slurmctld")["SLURM_MIO_IMAGE"])

    def test_the_shell_comes_first(self):
        """That is where kubectl exec goes if nobody names a container."""
        self.assertEqual(list(self.containers())[0], "shell")

    def test_where_others_look_for_initenv(self):
        """The kubesh of launch.sh starts what is asked for with the third word of the pod's command. That gives the user their name."""
        self.assertEqual(self.containers()["shell"]["command"][2], "/opt/k8s-support/bin/initenv-createhomedir.sh")


if __name__ == "__main__":
    unittest.main()
