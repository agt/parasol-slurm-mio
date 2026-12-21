"""The scripts of the job pods, run here with the fake Slurm commands."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
JOB = HERE + "/../job"
PATH = os.path.dirname(sys.executable) + ":/usr/local/bin:/usr/bin:/bin"


class TaskEpilog(unittest.TestCase):
    """The job's script has ended on pod 0, and pod 1 does not answer."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="slurm-mio-test.")
        self.addCleanup(shutil.rmtree, self.dir)
        prefix, self.fake = f"{self.dir}/slurm", f"{self.dir}/fake"
        os.makedirs(prefix + "/sbin")
        os.mkdir(self.fake)
        os.symlink(HERE + "/fake/slurm/bin", prefix + "/bin")
        self.write(prefix + "/sbin/slurmd", "#!/bin/sh\nexit 1\n")
        os.chmod(prefix + "/sbin/slurmd", 0o755)
        self.write(self.dir + "/hosts", "127.0.0.1 g-1\n")            # nothing listens there
        self.env = {"PATH": PATH, "FAKE": self.fake, "SLURM_MIO_PREFIX": prefix, "SLURM_MIO_HOSTS": self.dir + "/hosts",
                    "SLURM_NNODES": "2", "SLURM_JOB_NODELIST": "g-[0-1]", "SLURM_JOB_ID": "1000"}
        found = subprocess.run(["bash", "-pc", f'source {JOB}/common.sh; find_slurm; echo "$SLURM_PREFIX"'], env=self.env, capture_output=True, text=True)
        if found.stdout.strip() != prefix:
            self.skipTest(f"the job's scripts would take the Slurm in {found.stdout.strip()}, not the fake one")
        try:
            socket.create_connection(("127.0.0.1", 6818), 1).close()
        except OSError:
            return
        self.skipTest("a slurmd answers here")

    def write(self, path, text):
        with open(path if path.startswith("/") else f"{self.fake}/{path}", "w") as f:
            f.write(text)

    def epilog(self, limit=20):
        """Runs it as Slurm does, and gives its output and how long it took"""
        start = time.time()
        p = subprocess.Popen([JOB + "/task-epilog.sh"], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            out = p.communicate(timeout=limit)[0]
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.communicate()
            self.fail(f"the epilog still runs after {limit} seconds")
        self.assertEqual(p.returncode, 0, out)
        return out, time.time() - start

    def asked(self):
        """What scontrol was asked"""
        try:
            with open(self.fake + "/scontrol.log") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def test_slurm_ends_the_job_already(self):
        """Slurm heard first that pod 1 was lost, and ended the script. Pod 0 should
        go at once: Slurm would kill the epilog only after KillWait (10 s)."""
        self.write("jobs-end-state", "COMPLETING")
        out, took = self.epilog()
        self.assertLess(took, 3, out)
        self.assertEqual(self.asked(), [["-o", "show", "job", "1000"]])

    def test_the_script_ends_by_itself(self):
        """The script ended by itself while pod 1 was gone, as mpirun can. Pod 1
        goes down, and the epilog stays until Slurm ends the job, but no longer."""
        self.write("jobs-end-state", "COMPLETING")
        self.write("jobs-run-until", str(time.time() + 6))
        out, took = self.epilog()
        self.assertIn("pods gone at the end of the script: g-1", out)
        self.assertIn(["update", "nodename=g-1", "state=down", "reason=pod gone at the end of the script"], self.asked())
        self.assertGreater(took, 5, out)                # else a run that lost a pod could count as completed
        self.assertLess(took, 9, out)


if __name__ == "__main__":
    unittest.main()
