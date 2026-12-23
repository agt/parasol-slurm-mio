"""The steps of a job in its pod: job/common.sh, with processes that are named like those of Slurm, in an image that has only the most usual tools."""
import contextlib
import glob
import os
import re
import signal
import socket
import subprocess
import tempfile
import unittest

JOB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../job")
COMMON = JOB + "/common.sh"


class Steps(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.proc = d.name          # only the processes of the test: there may be a real Slurm job around it

    def seen(self, pid):
        os.symlink(f"/proc/{pid}", f"{self.proc}/{pid}")

    @staticmethod
    def end(pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

    def step(self, name):
        """A slurmstepd with one task. Returns the task's number."""
        # The task has blanks and a bracket in its name, which is what makes /proc/N/stat hard to read
        text = "cp /bin/sleep \"$1/a ) b\" 2>/dev/null; \"$1/a ) b\" 60 & echo $!; wait $!; echo $?; read"
        p = subprocess.Popen([name, "-c", text, "x", self.proc], executable="/bin/bash", stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.stdin.close)
        self.addCleanup(p.kill)
        task = int(p.stdout.readline())
        self.addCleanup(self.end, task)
        self.seen(p.pid)
        self.seen(task)
        return p, task

    def run_it(self, text):
        r = subprocess.run(["/bin/bash", "-pc", f"source {COMMON}; {text}"], env={"PATH": "/nowhere", "SLURM_MIO_DATA": "/nowhere", "SLURM_MIO_PROC": self.proc}, capture_output=True, text=True)
        self.assertEqual(r.stderr, "")
        return r.stdout.strip()

    def look(self):
        return self.run_it("steps && echo any; job_steps && echo job").split()

    def test_nothing_runs(self):
        self.step("bash slurmstepd: [5.batch]")                     # only speaks of one
        os.mkdir(self.proc + "/99999")                              # has ended while somebody looked
        self.assertEqual(self.look(), [])

    def test_the_step_that_slurm_adds_is_no_work(self):
        self.step("slurmstepd: [5.extern]")
        self.assertEqual(self.look(), ["any"])

    def test_a_job(self):
        for name in ("5.batch", "5.0", "5.interactive"):
            with self.subTest(name):
                p, _ = self.step(f"slurmstepd: [{name}]")
                self.assertEqual(self.look(), ["any", "job"])
                self.assertEqual(self.run_it('steps; echo "${stepds[@]}"'), str(p.pid))
                os.remove(f"{self.proc}/{p.pid}")

    def test_only_the_tasks_get_the_signal(self):
        steps = [self.step("slurmstepd: [5.batch]")[0], self.step("slurmstepd: [5.0]")[0]]
        _, other = self.step("python")
        self.run_it("signal_tasks TERM")
        for p in steps:
            self.assertEqual(p.stdout.readline(), "143\n")          # the task has ended, and its slurmstepd can say so
            self.assertIsNone(p.poll())
        os.kill(other, 0)                                           # still there


class Tools(unittest.TestCase):
    def test_what_some_images_lack(self):
        """Slim ones of Debian, and those of AlmaLinux and Rocky, have no ps, pgrep and pkill. openSUSE has no hostname."""
        for path in glob.glob(JOB + "/*.sh"):
            with open(path) as f:
                for line in f:
                    self.assertNotRegex(re.sub(r"(^|\s)#.*", "", line), r"(?<![\w/.$-])(ps|pgrep|pkill|hostname)(?![\w=-])", os.path.basename(path))

    def test_ctrl_c_reaches_the_jobs(self):
        """A shell starts background processes with INT and QUIT ignored, and a job would inherit that. "env --default-signal" is not in every image."""
        with open(JOB + "/node-entry.sh") as f:
            text = f.read()
        self.assertNotIn("--default-signal", text)
        run = re.search(r"(?ms)^run\(\) \{.*?^\}", text).group()
        with tempfile.TemporaryDirectory() as d:
            for name in ("sbin", "log"):
                os.mkdir(f"{d}/{name}")
            with open(d + "/sbin/slurmd", "w") as f:
                f.write("#!/bin/bash\ngrep SigIgn /proc/self/status\n")
            os.chmod(d + "/sbin/slurmd", 0o755)
            subprocess.run(["/bin/bash", "-pc", run + '\nrun; wait $slurmd'], env={"PATH": "/usr/bin:/bin", "SLURM_PREFIX": d, "DATA": d, "me": "n", "SLURM_MIO_NODE": "x"}, check=True, timeout=20)
            with open(d + "/log/slurmd.n.log") as f:
                ignored = int(f.read().split()[1], 16)
        self.assertFalse(ignored & (1 << signal.SIGINT - 1 | 1 << signal.SIGQUIT - 1))

    def test_the_log_names_the_pod(self):
        with tempfile.TemporaryDirectory() as data:
            os.mkdir(data + "/log")
            subprocess.run(["/bin/bash", "-pc", f"hostname() {{ exit 9; }}; source {COMMON}; log hello"], env={"PATH": "/usr/bin:/bin", "SLURM_MIO_DATA": data}, check=True, stdout=subprocess.DEVNULL)
            with open(data + "/log/pods.log") as f:
                self.assertRegex(f.read(), rf"^\[{re.escape(socket.gethostname())} [\d:.]+\] hello\n$")


if __name__ == "__main__":
    unittest.main()
