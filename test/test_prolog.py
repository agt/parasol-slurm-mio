"""The environment of a job: job/task-prolog.sh, run as slurmstepd does it."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

PROLOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../job/task-prolog.sh")
POD = {"PATH": "/pod/bin:/usr/bin:/bin", "HOME": "/home/u", "PARASOL_IMAGE": "nb", "KUBERNETES_SERVICE_HOST": "10.0.0.1", "LD_PRELOAD": "libnss_wrapper.so", "NSS_WRAPPER_PASSWD": "/pod/passwd",
       "NVIDIA_VISIBLE_DEVICES": "void", "CONDA_DIR": "/opt/conda", "SLURM_CONF": "/tmp/slurm/conf/slurm.conf", "SLURM_MIO_NODE": "x"}
SHELL = {"PATH": "/venv/bin:/shell/bin:/usr/bin:/bin", "HOME": "/home/u", "VIRTUAL_ENV": "/venv", "PARASOL_IMAGE": "nb", "KUBERNETES_SERVICE_HOST": "9", "NSS_WRAPPER_PASSWD": "/shell/passwd",
         "NVIDIA_DRIVER": "q", "SLURM_CONF": "/run/slurmctld/conf/slurm.conf", "SLURM_CONTAINER": "nb", "DISPLAY": ":0"}


class Prolog(unittest.TestCase):
    def job(self, given, pod=POD, gpus=0, hosts="", **slurm):
        """The environment of the job, when these variables have come with it, in a pod with so many GPUs. hosts has the pods of the job."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(d + "/pod.env", "wb") as f:
            f.write(b"".join(f"{k}={v}\0".encode() for k, v in pod.items()))
        with open(d + "/hosts", "w") as f, open(d + "/hosts.all", "w"):
            f.write(hosts)
        with open(d + "/gres.conf", "w") as f:
            f.write("AutoDetect=off\n" + "".join(f"Name=gpu Type=a5000 File=/dev/nvidia{i}\n" for i in range(gpus)))
        with open(PROLOG) as f:
            text = f.read().replace("/tmp/slurm/hosts", d + "/hosts").replace("/tmp/slurm/pod.env", d + "/pod.env").replace("/tmp/slurm/conf/gres.conf", d + "/gres.conf")
        with open(d + "/prolog", "w") as f:
            f.write(text)
        env = {"SLURM_JOB_ID": "7", **given, **slurm}
        out = subprocess.run(["bash", "-p", d + "/prolog"], env=env, capture_output=True, text=True, check=True)
        self.assertEqual(re.sub("(?m)^ERROR: ld.so: .*\n", "", out.stderr), "")
        for line in out.stdout.splitlines():
            word, _, rest = line.partition(" ")
            name, _, value = rest.partition("=")
            if word == "export":
                env[name] = value
            elif word == "unset":
                env.pop(name, None)
            else:
                self.fail(line)
        return env

    def test_what_is_set_up_in_the_shell_works_in_the_job(self):
        env = self.job(SHELL)
        self.assertEqual((env["PATH"], env["VIRTUAL_ENV"], env["CONDA_DIR"]), (SHELL["PATH"], "/venv", "/opt/conda"))

    def test_the_machine_is_that_of_the_job(self):
        env = self.job(SHELL)
        for name in ("KUBERNETES_SERVICE_HOST", "NSS_WRAPPER_PASSWD", "LD_PRELOAD", "NVIDIA_VISIBLE_DEVICES", "SLURM_CONF"):
            self.assertEqual(env[name], POD[name])
        for name in ("NVIDIA_DRIVER", "DISPLAY", "SLURM_CONTAINER"):               # srun would take the last for its --container
            self.assertNotIn(name, env)
        self.assertFalse([n for n in env if n.startswith("SLURM_MIO_")])

    def test_a_job_that_came_over_ssh(self):
        """launch.sh -H sets this variable. With it the ~/.bash_profile of many users takes the environment of the first process,
        where a job's pod has no Slurm in its PATH. A script that starts with "#!/bin/bash -l" would not find srun."""
        self.assertNotIn("IMPORT_TINI_ENV", self.job({**SHELL, "IMPORT_TINI_ENV": "yes"}))

    def test_a_job_that_a_step_of_another_job_has_submitted(self):
        """With MpiDefault=pmix each step has these variables, and "srun ./submit-more.sh" gives them to the new jobs. There Open MPI's programs crashed without srun, and MPICH's mpirun stopped."""
        step = {"PMIX_NAMESPACE": "slurm.pmix.6.0", "PMIX_RANK": "0", "SLURM_MPI_TYPE": "pmix"}
        self.assertFalse(step.keys() & self.job({**SHELL, **step}).keys())
        own = {**step, "PMIX_NAMESPACE": "slurm.pmix.7.0"}                                          # a typed srun: its first step has its own
        self.assertLessEqual(own.items(), self.job({**SHELL, **own}).items())
        self.assertEqual(self.job({**SHELL, "SLURM_MPI_TYPE": "pmi2"})["SLURM_MPI_TYPE"], "pmi2")    # the user's, from the shell

    def test_another_image(self):
        """Its programs are in other places."""
        env = self.job(SHELL, {**POD, "PARASOL_IMAGE": "other"})
        self.assertEqual((env["PATH"], env["VIRTUAL_ENV"], env["PARASOL_IMAGE"]), (POD["PATH"], "/venv", "other"))

    def test_the_wait_for_the_names_of_the_pods(self):
        """A DNS server that is asked for a name too early says "no" for five seconds, and there are several. So the prolog asks only for the Service of all pods."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for name, text in {"sleep": "", "getent": f"""echo "$@" >> {d}/asked; echo "10.0.0.20 STREAM c-nodes"; (( $(wc -l < {d}/asked) < 3 )) || echo "10.0.0.2 STREAM"; """}.items():
            with open(f"{d}/{name}", "w") as f:
                f.write("#!/bin/bash\n" + text)
            os.chmod(f"{d}/{name}", 0o755)
        given = {**SHELL, "PATH": d + ":/usr/bin:/bin", "SLURMD_NODENAME": "c-j-7-0", "SLURM_CLUSTER_NAME": "c"}
        self.assertNotIn("NSS_WRAPPER_HOSTS", self.job(given, hosts="10.0.0.1 c-j-7-0\n10.0.0.2 c-j-7-1\n"))
        with open(d + "/asked") as f:
            self.assertEqual(f.read(), "ahostsv4 c-nodes\n" * 3)
        self.job(given, hosts="10.0.0.1 c-j-7-0\n")            # a job with one pod asks for nothing
        with open(d + "/asked") as f:
            self.assertEqual(len(f.readlines()), 3)

    def test_module(self):
        """bash gets it from BASH_ENV (job/modules), also in another image and with --export=NONE. The next to be read is that of the job's image."""
        ours = {"BASH_ENV": "/tmp/slurm/modules/bash-env.sh"}
        pod = {**POD, **ours, "PARASOL_IMAGE": "other", "PARASOL_BASH_ENV": "/etc/bash.bashrc"}
        for given in {**SHELL, **ours, "PARASOL_BASH_ENV": "/shells"}, {}:
            env = self.job(given, pod)
            self.assertEqual((env["BASH_ENV"], env["PARASOL_BASH_ENV"]), (ours["BASH_ENV"], "/etc/bash.bashrc"))

    def test_modules_turned_off(self):
        """What the user has set in the shell reaches the job, also in another image."""
        for image in "other", SHELL["PARASOL_IMAGE"]:
            self.assertEqual(self.job({**SHELL, "PARASOL_MODULES": "off"}, {**POD, "PARASOL_IMAGE": image})["PARASOL_MODULES"], "off")

    def test_named_variables(self):
        """With --export=NAME nothing else comes, and what is named counts more than the pod's, whatever it is."""
        env = self.job({"HOME": "/h", "PATH": "/p:/usr/bin:/bin", "BASH_ENV": "/none", "LD_PRELOAD": "y.so", "TMPDIR": "/t", "SLURM_EXPORT_ENV": "HOME,PATH", "SLURM_GET_USER_ENV": "0"})
        self.assertEqual([env[n] for n in ("HOME", "PATH", "BASH_ENV", "LD_PRELOAD", "TMPDIR")], ["/h", "/p:/usr/bin:/bin", "/none", "y.so", "/t"])
        self.assertEqual((env["CONDA_DIR"], env["SLURM_EXPORT_ENV"], env["PARASOL_IMAGE"]), ("/opt/conda", "ALL", "nb"))
        self.assertNotIn("SLURM_GET_USER_ENV", env)

    def test_the_gpus_that_slurm_gave(self):
        for given in SHELL, {}:
            self.assertEqual(self.job({**given, "CUDA_VISIBLE_DEVICES": "1"}, {**POD, "CUDA_VISIBLE_DEVICES": "0,1"})["CUDA_VISIBLE_DEVICES"], "1")

    def test_a_step_without_gpus(self):
        """Slurm takes CUDA_VISIBLE_DEVICES away from a step with --gres=none. Without it CUDA sees all GPUs of the pod, and with an empty one none."""
        for given in SHELL, {**SHELL, "PARASOL_IN_JOB": "7"}, {}:                       # typed in the shell of the head, in the job's script, and with --export
            for pod in POD, {**POD, "CUDA_VISIBLE_DEVICES": "0,1"}:
                with self.subTest(given=given, pod=pod):
                    self.assertEqual(self.job(given, pod, gpus=2).get("CUDA_VISIBLE_DEVICES"), "")
                    self.assertEqual(self.job({**given, "CUDA_VISIBLE_DEVICES": "1"}, pod, gpus=2)["CUDA_VISIBLE_DEVICES"], "1")
            self.assertNotIn("CUDA_VISIBLE_DEVICES", self.job(given))                   # there is nothing to hide

    def test_the_model_of_the_gpus(self):
        """srun in the script takes these for options of its own, and Slurm refuses a step with --gpus=a5000:2 and --gpus-per-task=1."""
        for typed, number in ("a5000:2", "2"), ("1080:2", "2"), ("A5000", "1"), ("2", "2"), ("a5000:1,h100:1", "a5000:1,h100:1"):
            for name in "SLURM_GPUS", "SLURM_GPUS_PER_NODE", "SLURM_GPUS_PER_SOCKET":
                with self.subTest(typed=typed, name=name):
                    self.assertEqual(self.job(SHELL, gpus=2, **{name: typed})[name], number)
        self.assertFalse([n for n in self.job(SHELL, gpus=2) if n.startswith("SLURM_GPUS")])

    def test_the_model_stays_where_it_has_to(self):
        """When the tasks name it, too, a plain srun would have both kinds. And what the script sets itself is its own."""
        env = self.job(SHELL, gpus=2, SLURM_GPUS="a5000:2", SLURM_TRES_PER_TASK="cpu=1,gres/gpu:a5000=1")
        self.assertEqual((env["SLURM_GPUS"], env["SLURM_TRES_PER_TASK"]), ("a5000:2", "cpu=1,gres/gpu:a5000=1"))
        self.assertEqual(self.job(SHELL, gpus=2, SLURM_GPUS="a5000:2", SLURM_TRES_PER_TASK="cpu=4")["SLURM_GPUS"], "2")
        self.assertEqual(self.job({**SHELL, "PARASOL_IN_JOB": "7"}, gpus=2, SLURM_GPUS="a5000:2")["SLURM_GPUS"], "a5000:2")

    def test_a_step_keeps_what_the_script_has_set(self):
        env = self.job({**SHELL, "PATH": "/set/by/script:/usr/bin:/bin", "NVIDIA_VISIBLE_DEVICES": "0", "PARASOL_IN_JOB": "7"})
        self.assertEqual((env["PATH"], env["NVIDIA_VISIBLE_DEVICES"]), ("/set/by/script:/usr/bin:/bin", "0"))

    HINTS = "OMP_NUM_THREADS", "PYTHON_CPU_COUNT", "NUMBA_NUM_THREADS", "TF_NUM_INTRAOP_THREADS"

    def threads(self, given=SHELL, pod=POD, name="OMP_NUM_THREADS", **slurm):
        return self.job(given, pod, **{"SLURM_CPUS_ON_NODE": "8", "SLURM_GTIDS": "0", **slurm}).get(name)

    def test_the_number_of_threads(self):
        """A pod shows all cores of its machine, and a program would start a thread for each."""
        inner = {**SHELL, "PARASOL_IN_JOB": "7"}
        for given in SHELL, {}, inner:
            for slurm, number in (({}, "8"), ({"SLURM_CPUS_PER_TASK": "2"}, "2"), ({"SLURM_GTIDS": "4,5,6,7"}, "2"), ({"SLURM_GTIDS": "0,1,2"}, "2"), ({"SLURM_GTIDS": ",".join(map(str, range(20)))}, "1")):
                with self.subTest(given=given, slurm=slurm):
                    self.assertEqual(self.threads(given, **slurm), number)

    def test_the_others_that_say_how_many_threads(self):
        """Each goes by itself: one that is set by the user or the image stays, and the others have our number."""
        for name in self.HINTS:
            for given, pod in ({**SHELL, name: "3"}, POD), (SHELL, {**POD, "PARASOL_IMAGE": "other", name: "3"}), ({}, {**POD, name: "3"}):
                with self.subTest(name=name, given=given):
                    self.assertEqual([self.threads(given, pod, n) for n in self.HINTS], ["3" if n == name else "8" for n in self.HINTS])
        script = {**self.job(SHELL, SLURM_CPUS_ON_NODE="8", SLURM_GTIDS="0"), "PYTHON_CPU_COUNT": "5", "pod": "mine"}
        self.assertEqual([self.threads(script, name=n, SLURM_GTIDS="0,1,2,3") for n in self.HINTS], ["2", "5", "2", "2"])
        for v in self.HINTS:                                # Python does not start with anything but a number
            self.assertRegex(self.threads({}, name=v, SLURM_CPUS_PER_TASK="x"), r"^\d+$")
            self.assertNotIn(v, self.job(SHELL))            # Slurm has not said how many CPUs there are

    def test_a_number_of_threads_that_is_set(self):
        """By the user in the shell or the script, or by the image."""
        self.assertEqual(self.threads({**SHELL, "OMP_NUM_THREADS": "3"}), "3")
        self.assertEqual(self.threads({"OMP_NUM_THREADS": "3"}), "3")
        for image in "nb", "other":
            for given in SHELL, {}:
                with self.subTest(image=image, given=given):
                    self.assertEqual(self.threads({**given, **({"OMP_NUM_THREADS": "1"} if given and image == "nb" else {})}, {**POD, "PARASOL_IMAGE": image, "OMP_NUM_THREADS": "1"}), "1")

    def test_the_threads_of_a_step(self):
        """It has what the script has. If that is ours, each task gets its own part, and if it is the user's, it stays."""
        script = self.job(SHELL, SLURM_CPUS_ON_NODE="8", SLURM_GTIDS="0")
        self.assertEqual((script["OMP_NUM_THREADS"], script["PARASOL_THREADS"]), ("8", "8"))
        self.assertEqual(self.threads(script, SLURM_GTIDS="0,1,2,3"), "2")
        self.assertEqual(self.threads({**script, "OMP_NUM_THREADS": "5"}, SLURM_GTIDS="0,1,2,3"), "5")
        self.assertEqual(self.threads(script, SLURM_JOB_ID="8", SLURM_CPUS_ON_NODE="4"), "4")       # another job, submitted by the script

    def test_a_job_from_another_job(self):
        env = self.job({**SHELL, "PARASOL_IN_JOB": "6", "NVIDIA_VISIBLE_DEVICES": "0"})
        self.assertEqual((env["PARASOL_IN_JOB"], env["NVIDIA_VISIBLE_DEVICES"]), ("7", "void"))

    def test_names_that_the_script_uses_itself(self):
        mine = {n: "mine" for n in ("v", "x", "i", "all", "same", "pod", "given", "pair", "hosts", "missing", "address", "node", "known", "me", "tasks", "cpus")}
        self.assertEqual({k: v for k, v in self.job({**SHELL, **mine}).items() if k in mine}, mine)


class Common(unittest.TestCase):
    def test_the_slurm_of_the_head_comes_first(self):
        """Not one that the image has in /usr/sbin, where /sbin leads, too."""
        env = {"PATH": "/usr/bin:/bin", "SLURM_MIO_DATA": "/none", "SLURM_MIO_PREFIX": "/the/heads"}
        r = subprocess.run(["bash", "-xc", f"source {os.path.dirname(PROLOG)}/common.sh; find_slurm"], env=env, capture_output=True, text=True)
        self.assertEqual(re.findall(r"-x (\S*slurmd)", r.stderr)[:3], ["/none/sbin/slurmd", "/the/heads/sbin/slurmd", "/opt/k8s-support/slurm/sbin/slurmd"])


if __name__ == "__main__":
    unittest.main()
