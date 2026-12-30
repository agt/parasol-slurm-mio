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
    def job(self, given, pod=POD, **slurm):
        """The environment of the job, when these variables have come with it."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(d + "/pod.env", "wb") as f:
            f.write(b"".join(f"{k}={v}\0".encode() for k, v in pod.items()))
        with open(d + "/hosts", "w"), open(d + "/hosts.all", "w"):
            pass
        with open(PROLOG) as f:
            text = f.read().replace("/tmp/slurm/hosts", d + "/hosts").replace("/tmp/slurm/pod.env", d + "/pod.env")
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

    def test_another_image(self):
        """Its programs are in other places."""
        env = self.job(SHELL, {**POD, "PARASOL_IMAGE": "other"})
        self.assertEqual((env["PATH"], env["VIRTUAL_ENV"], env["PARASOL_IMAGE"]), (POD["PATH"], "/venv", "other"))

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

    def test_a_step_keeps_what_the_script_has_set(self):
        env = self.job({**SHELL, "PATH": "/set/by/script:/usr/bin:/bin", "NVIDIA_VISIBLE_DEVICES": "0", "PARASOL_IN_JOB": "7"})
        self.assertEqual((env["PATH"], env["NVIDIA_VISIBLE_DEVICES"]), ("/set/by/script:/usr/bin:/bin", "0"))

    def test_a_job_from_another_job(self):
        env = self.job({**SHELL, "PARASOL_IN_JOB": "6", "NVIDIA_VISIBLE_DEVICES": "0"})
        self.assertEqual((env["PARASOL_IN_JOB"], env["NVIDIA_VISIBLE_DEVICES"]), ("7", "void"))

    def test_names_that_the_script_uses_itself(self):
        mine = {n: "mine" for n in ("v", "x", "i", "all", "same", "pod", "given", "pair", "hosts", "missing", "node", "me")}
        self.assertEqual({k: v for k, v in self.job({**SHELL, **mine}).items() if k in mine}, mine)


class Common(unittest.TestCase):
    def test_the_slurm_of_the_head_comes_first(self):
        """Not one that the image has in /usr/sbin, where /sbin leads, too."""
        env = {"PATH": "/usr/bin:/bin", "SLURM_MIO_DATA": "/none", "SLURM_MIO_PREFIX": "/the/heads"}
        r = subprocess.run(["bash", "-xc", f"source {os.path.dirname(PROLOG)}/common.sh; find_slurm"], env=env, capture_output=True, text=True)
        self.assertEqual(re.findall(r"-x (\S*slurmd)", r.stderr)[:3], ["/none/sbin/slurmd", "/the/heads/sbin/slurmd", "/opt/k8s-support/slurm/sbin/slurmd"])


if __name__ == "__main__":
    unittest.main()
