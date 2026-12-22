"""The commands as they are typed in one of the user's pods: client/slurm-mio,
job/typed.sh and slurm_mio/typed.py run as they are, with a kubectl and a Slurm
that live in fake/. What the head puts into the user's directory comes from
head.py itself."""
import contextlib
import fcntl
import glob
import json
import os
import pty
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from slurm_mio import conf, head

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE = TOP + "/test/fake"
USER = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
RUN = next((d for d in ("/run/lock", "/run/slurm", "/run") if os.access(d, os.W_OK)), None)          # as typed.sh looks for it


def wait_until(condition, seconds=10):
    until = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > until:
            raise AssertionError("waited for nothing")
        time.sleep(0.02)


def alive(pid):
    with contextlib.suppress(FileNotFoundError, ProcessLookupError), open(f"/proc/{pid}/stat") as f:
        return f.read().rpartition(")")[2].split()[0] != "Z"
    return False


@unittest.skipUnless(RUN, "there is no directory below /run to write to")
class Base(unittest.TestCase):
    """One pod of the user, where no Slurm has run yet."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="slurm-mio-test.")
        self.cluster = "test-" + self.dir.rpartition(".")[2].replace("_", "-")
        self.addCleanup(self.clean)
        self.home, self.fake, self.data = self.dir + "/home", self.dir + "/fake", self.dir + "/home/private/.slurm-mio"
        for d in (self.home + "/private", self.home + "/work", self.fake + "/jobs"):
            os.makedirs(d)
        # Slurm's commands get only the variables that were named, so the fakes find theirs here
        for path in glob.glob(FAKE + "/slurm/*/*"):
            mine = self.dir + path[len(FAKE):]
            os.makedirs(os.path.dirname(mine), exist_ok=True)
            self.write(mine, f"#!/bin/bash\nexport FAKE={self.fake} FAKE_HEAD={TOP}/head\nexec {path} \"$@\"\n", 0o755)
        with socket.create_server(("127.0.0.1", 0)) as s:
            self.port = s.getsockname()[1]
        self.env = {"PATH": f"{TOP}/client/bin:{FAKE}:{os.path.dirname(sys.executable)}:/usr/bin:/bin", "HOME": self.home, "USER": USER, "FAKE": self.fake,
                    "SLURM_MIO_CLIENT_CONF": self.dir + "/client.conf", "SLURM_MIO_PREFIX": self.dir + "/slurm", "SLURMCTLD_PORT": str(self.port)}
        self.write(self.dir + "/manifest", "@CLUSTER@ @NAMESPACE@ @WORKSPACE@ @USER@ @IMAGE@\n")
        self.pod_is_in("ORG_A")

    def clean(self):
        for entry in self.sackds():
            with contextlib.suppress(ProcessLookupError):
                os.kill(entry["pid"], signal.SIGKILL)
        for d in (self.dir, f"/tmp/{self.cluster}", f"{RUN}/{self.cluster}"):
            shutil.rmtree(d, ignore_errors=True)

    # ------------------------------------------------------------ files
    def write(self, path, text, mode=0o644):
        path = os.path.join(self.fake, path)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)

    def read(self, path):
        with contextlib.suppress(FileNotFoundError), open(os.path.join(self.fake, path)) as f:
            return f.read()
        return ""

    def environment(self, path):
        return dict(pair.split("=", 1) for pair in self.read(path).split("\0") if pair)

    def jobs(self):
        return [json.loads(self.read(p)) for p in sorted(glob.glob(self.fake + "/jobs/*"))]

    def sackds(self):
        return [json.loads(line) for line in self.read("sackd.log").splitlines()]

    # ------------------------------------------------------------ the pod, the head and the user
    def pod_is_in(self, workspace):
        self.write(self.dir + "/client.conf", f"CLUSTER={self.cluster} DATA=$HOME/private/.slurm-mio MANIFEST={self.dir}/manifest IMAGE=img NAMESPACE=ns WORKSPACE={workspace}\n")

    def head_runs(self, workspace="ORG_A", user=USER):
        """What a head does before slurmctld answers, and then it answers."""
        with mock.patch.dict(os.environ, {"HOME": self.home, "USER": user, "SLURM_MIO_CLUSTER": self.cluster, "SLURM_MIO_WORKSPACE": workspace, "SLURM_MIO_NAMESPACE": "ns"}):
            h = head.Head()
        os.makedirs(self.data, exist_ok=True)
        conf.write(self.data + "/workspace", workspace + "\n")
        conf.prepare(h.cluster, h.settings)
        h.job_scripts()
        conf.write(self.data + "/slurm.conf", self.read(self.data + "/slurm.conf").replace(f"({self.cluster}.ns.svc.cluster.local)", "(127.0.0.1)"))
        self.listener = socket.create_server(("127.0.0.1", self.port), backlog=100)
        self.addCleanup(self.listener.close)

    def head_starts(self, seconds=0.3, **more):
        """Play Kubernetes and the head from now on: the Job that is created gets a head."""
        over = threading.Event()

        def play():
            wait_until(lambda: over.is_set() or " starting" in self.read("job"), 60)
            if not over.wait(seconds):
                self.head_runs(**more)
                self.write("job.new", self.read("job").split()[0] + " ready")
                os.rename(self.fake + "/job.new", self.fake + "/job")
        thread = threading.Thread(target=play)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(over.set)

    def start(self, *command, cwd="", **env):
        return subprocess.Popen(command, cwd=os.path.join(self.home, cwd), env={**self.env, **env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def type(self, *command, cwd="work", stdin="", **env):
        return subprocess.run(command, cwd=os.path.join(self.home, cwd), env={**self.env, **env}, input=stdin, capture_output=True, text=True, timeout=60)


class Start(Base):
    """client/slurm-mio when no head answers."""

    def test_the_first_command(self):
        self.head_starts()
        r = self.type("squeue", "-t", "PD")
        self.assertEqual((r.returncode, r.stdout.splitlines()[0], r.stderr), (0, "-t|PD|", "to stderr\n"))
        self.assertEqual(self.read("created"), f"{self.cluster} ns ORG_A {USER} img\n")
        os.remove(self.fake + "/kubectl.log")
        self.assertEqual(self.type("squeue").returncode, 0)
        self.assertEqual(self.read("kubectl.log"), "")          # a head that answers needs no Kubernetes

    def test_ten_at_once(self):
        self.head_starts(1)
        many = [self.start("squeue") for _ in range(10)]
        self.assertEqual([(p.communicate(timeout=60)[1], p.returncode) for p in many], [("to stderr\n", 0)] * 10)
        self.assertEqual(self.read("created").count("\n"), 1)
        self.assertEqual(len(self.sackds()), 1)

    def test_from_the_pod_of_a_job(self):
        """A job pod that has lost the head starts one with what the head before had put there."""
        self.head_runs()
        self.listener.close()
        self.write(self.data + "/head.json", "from the first start\n")
        self.head_starts()
        r = self.type(self.data + "/job/current/slurm-mio", "start", SLURM_MIO_CLIENT_CONF="")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(self.read("created"), "from the first start\n")

    def test_the_copy_for_the_pods_of_jobs(self):
        self.head_starts()
        self.assertEqual(self.type(TOP + "/client/slurm-mio", "start").returncode, 0)
        self.assertEqual(self.read(self.data + "/head.json"), self.read("created"))
        self.assertIn("call this script by the name of a Slurm command", self.type(TOP + "/client/slurm-mio", "squeue").stderr)

    def test_a_job_that_is_over_makes_room(self):
        self.write("job", "old Complete")
        self.head_starts()
        self.assertEqual(self.type("squeue").returncode, 0)

    def test_a_head_that_dies_again_and_again(self):
        self.write("next", "failed")
        self.write("last-words", "slurmctld: fatal: no such thing")
        r = self.type("squeue")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", "squeue: error: your Slurm does not start: slurmctld: fatal: no such thing\n"))
        self.assertEqual(self.read("created").count("\n"), 3)

    def test_what_kubernetes_says(self):
        self.write("event", "Error creating: exceeded quota: x")
        r = self.type("squeue", START_LIMIT="1")
        self.assertRegex(r.stderr, r"squeue: error: your Slurm did not start within 1 seconds\.[^$]*\nError creating: exceeded quota: x\n")
        os.remove(self.fake + "/job")
        self.write("refusal", 'Error from server (Forbidden): jobs.batch is forbidden: User "x" cannot create it')
        r = self.type("squeue")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("Kubernetes refuses to start your Slurm: Error from server (Forbidden)", r.stderr)

    def test_no_kubernetes(self):
        self.write("no-kubernetes", "")
        r = self.type("squeue", START_LIMIT="25")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("cannot reach Kubernetes: Unable to connect to the server", r.stderr)

    def test_a_head_that_cannot_be_reached(self):
        self.write("job", "uid ready")
        r = self.type("squeue", START_LIMIT="5")
        self.assertEqual((r.returncode, r.stderr), (1, f"squeue: error: your Slurm runs, but its files are not in {self.data}\n"))
        self.head_runs()
        self.listener.close()
        r = self.type("squeue", START_LIMIT="5")
        self.assertEqual((r.returncode, r.stderr), (1, "squeue: error: your Slurm runs, but this pod does not reach it at 127.0.0.1\n"))
        self.assertEqual(self.read("created"), "")

    def test_ctrl_c(self):
        pid, terminal = pty.fork()
        if not pid:
            os.chdir(self.home)
            os.execvpe("bash", ["bash", "-c", "squeue; echo status $?"], self.env)
        wait_until(lambda: "wait" in self.read("kubectl.log"))
        os.write(terminal, b"\x03")
        out = b""
        with contextlib.suppress(OSError):
            while part := os.read(terminal, 1000):
                out += part
        os.waitpid(pid, 0)
        self.assertIn(b"squeue: starting your Slurm", out)
        self.assertNotIn(b"status 0", out)

    def test_kill(self):
        """Nothing goes on behind it, and holds the pipes of who called it."""
        p = self.start("squeue")
        wait_until(lambda: "wait" in self.read("kubectl.log"))
        p.terminate()
        p.communicate(timeout=10)
        self.assertEqual(p.returncode, -signal.SIGTERM)


class Workspace(Base):
    """A path means the same here and in the jobs only if both are in the same workspace."""

    def test_another_one(self):
        self.head_runs("ORG_B")
        r = self.type("squeue")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("your Slurm works in the workspace ORG_B, and this pod is in ORG_A", r.stderr)
        self.pod_is_in("ORG_B")
        self.assertEqual(self.type("squeue").returncode, 0)

    def test_a_head_for_another_one_comes_first(self):
        self.head_starts(workspace="ORG_B")
        r = self.type("squeue")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("your Slurm works in the workspace ORG_B", r.stderr)

    def test_after_a_close(self):
        self.head_runs("ORG_B")
        conf.write(self.data + "/workspace", "")                # as head.py does it
        self.assertEqual(self.type("squeue").returncode, 0)

    @unittest.skipIf(os.path.exists("/etc/podinfo/labels"), "this pod says itself which workspace it is in")
    def test_the_label_of_the_pod(self):
        self.pod_is_in("")
        self.head_runs("ORG_B")
        self.assertIn("this pod is in no workspace", self.type("squeue").stderr)
        self.write("label", "ORG_B")
        self.assertEqual(self.type("squeue").returncode, 0)
        os.remove(self.fake + "/label")
        self.assertEqual(self.type("squeue").returncode, 0)     # kept: the label of a pod does not change


class Typed(Base):
    """job/typed.sh and typed.py, with a head that runs."""

    def setUp(self):
        super().setUp()
        self.head_runs()
        self.write(self.home + "/work/own.sh", "#!/bin/bash\n#SBATCH --image=a/b:c -p medium\n#SBATCH --gpus=1\necho hello\n")
        self.write(self.home + "/work/plain.sh", "#!/bin/bash\n#SBATCH -n 2\necho hello\n")

    def test_other_commands_are_slurms_own(self):
        """They get the arguments and the environment as they were typed. Fault 2 began with a variable of ours in the place of the user's."""
        names = {n: f"my {n}\nsecond line" for n in ("name", "here", "tool", "user", "text", "mine", "run", "pid", "state", "word", "lock", "python", "socket", "address", "limit", "DATA",
                                                     "CLUSTER", "NAMESPACE", "WORKSPACE", "MANIFEST", "IMAGE", "KUBECONFIG", "SLURM_PREFIX")}
        r = self.type("squeue", "-o", "%i %k", "a  b", "", "*", SQUEUE_FAKE_RC="3", **names)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "-o|%i %k|a  b||*|\n1000 batch (null)  \n", "to stderr\n"))
        got, before = self.environment("squeue.env"), {**self.env, **names, "SQUEUE_FAKE_RC": "3"}
        self.assertEqual({k: v for k, v in got.items() if k in before}, before)
        self.assertEqual(set(got) - set(before) - {"_", "PWD", "OLDPWD", "SHLVL", "FAKE_HEAD"}, {"SLURM_CONF", "SLURM_SACK_SOCKET"})
        self.assertEqual(got["SLURM_SACK_SOCKET"], f"{RUN}/{self.cluster}/sack.socket")
        self.assertEqual(self.read(got["SLURM_CONF"]), self.read(self.data + "/slurm.conf") + "MessageTimeout=60\n")

    def test_the_format_of_squeue(self):
        """Ours has the broker's message, and nothing where there is none. Slurm's own views, and the user's, stay as they are."""
        def ours(*args, **env):
            self.type("squeue", *args, **env)
            return self.environment("squeue.env").get("SQUEUE_FORMAT2", "").startswith("JobArrayID")
        r = self.type("squeue", SQUEUE_FAKE_RC="3")
        self.assertEqual((r.returncode, r.stdout), (3, "|\n1000 batch\n"))
        for args in ([], ["-u", "x"], ["--states=PD"], ["-ht", "PD"], ["-uoscar"], ["--sort=i"], ["-i", "5"], ["-j1"]):
            with self.subTest(args):
                self.assertTrue(ours(*args))
        for args in (["-s"], ["-l"], ["-ho", "%i"], ["-O", "JobID"], ["--start"], ["--steps"], ["--json"], ["--format=%i"], ["--long"]):
            with self.subTest(args):
                self.assertFalse(ours(*args))
        self.assertFalse(ours(SQUEUE_FORMAT="%i"))
        self.assertFalse(ours(SQUEUE_FORMAT2="JobID"))

    def test_sackd(self):
        """The first command starts it, and later ones find it. It holds nothing of its caller's."""
        with open(self.dir + "/lock", "w") as mine:
            os.set_inheritable(mine.fileno(), True)
            fcntl.flock(mine, fcntl.LOCK_EX)
            subprocess.run(["squeue"], cwd=self.home, env=self.env, capture_output=True, close_fds=False, timeout=20)
        with open(self.dir + "/lock", "w") as mine:
            fcntl.flock(mine, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertEqual(self.type("squeue").returncode, 0)
        first, = self.sackds()
        self.assertTrue(alive(first["pid"]))
        with open(self.data + "/slurm.key", "rb") as f:
            self.assertEqual(first["key"], f.read().hex())
        # It dies, and leaves its socket behind
        os.kill(first["pid"], signal.SIGKILL)
        self.assertEqual(self.type("squeue").returncode, 0)
        _, second = self.sackds()
        # The head has another key, because the user has deleted the directory
        conf.write(self.data + "/slurm.key", b"x" * 1024)
        self.assertEqual(self.type("squeue").returncode, 0)
        _, _, third = self.sackds()
        self.assertEqual(third["key"], (b"x" * 1024).hex())
        self.assertEqual((alive(second["pid"]), alive(third["pid"])), (False, True))

    def test_sackd_does_not_start(self):
        self.write("sackd.broken", "")
        r = self.type("squeue")
        self.assertEqual((r.returncode, r.stderr), (1, "squeue: error: sackd of Slurm does not start: sackd: fatal: it is broken\n"))

    def test_a_shell_without_the_users_name(self):
        """As kubectl exec opens it. Slurm's commands only say that they do not know SlurmUser."""
        self.listener.close()
        self.head_runs(user="somebody")
        r = self.type("squeue")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("this shell does not know the user somebody", r.stderr)

    def test_sbatch(self):
        r = self.type("sbatch", "-o", self.dir + "/x.out", "--export=A=a b,PYTHONPATH", "own.sh", "a  b", "", PYTHONPATH="/mine", SECRET="s", LANG="C")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "Submitted batch job 1000\n", "sbatch: warning: a warning\n"))
        job, = self.jobs()
        self.assertEqual((job["script"], job["rest"]), ("#!/bin/bash\n# (read by PARASOL)\n#SBATCH --gpus=1\necho hello\n", ["a  b", ""]))
        self.assertEqual((os.path.basename(job["path"]), job["cwd"]), ("own.sh", self.home + "/work"))          # Slurm names the job after the file
        self.assertFalse(os.path.exists(job["path"]))
        self.assertRegex(job["extra"], r"^tok=\w{16} image=a/b:c class=medium$")
        for name, value in {"A": "a b", "PYTHONPATH": "/mine", "SECRET": None, "LANG": None, "HOME": self.home, "SLURM_CONF": f"/tmp/{self.cluster}/slurm.conf"}.items():
            self.assertEqual(job["env"].get(name), value, name)

    def test_where_the_script_is(self):
        self.write(self.home + "/tool.sh", "#!/bin/sh\necho tool\n", 0o755)
        for args, more, path in ((["plain.sh"], {}, "/work/plain.sh"), (["../work/plain.sh"], {}, "/work/plain.sh"), (["-D", self.home, "tool.sh"], {}, "/tool.sh"),
                                 (["tool.sh"], {"PATH": self.home + ":" + self.env["PATH"]}, "/tool.sh")):
            with self.subTest(args):
                self.assertEqual(self.type("sbatch", *args, **more).returncode, 0)
                self.assertEqual(self.jobs()[-1]["path"], self.home + path)                 # the user's file itself, whose name Slurm shows
        self.assertEqual(self.type("sbatch", "-n1", stdin="#!/bin/sh\necho in\n").returncode, 0)
        self.assertEqual((self.jobs()[-1]["path"], self.jobs()[-1]["script"]), ("", "#!/bin/sh\necho in\n"))
        r = self.type("sbatch", "nowhere.sh")
        self.assertEqual((r.returncode, r.stderr), (1, "sbatch: error: cannot read the job script nowhere.sh: No such file or directory\n"))

    def test_slurmctld_goes_away_under_sbatch(self):
        """The job is there once, whether slurmctld had it already or not."""
        for number, when in enumerate(("before", "after", "closing"), 1000):
            with self.subTest(when):
                self.write("sbatch.away", when)
                r = self.type("sbatch", "own.sh")
                self.assertEqual((r.returncode, r.stdout), (0, f"Submitted batch job {number}\n"), r.stderr)
                self.assertNotIn("failed", r.stderr)
        self.write("sbatch.away", "after")
        r = self.type("sbatch", "--parsable", "plain.sh")
        self.assertEqual((r.returncode, r.stdout, len(self.jobs())), (0, "1003\n", 4))
        self.write("sbatch.away", "after")
        r = self.type("sbatch", "--wait", "plain.sh")
        self.assertEqual((r.returncode, r.stdout, len(self.jobs())), (1, "Submitted batch job 1004\n", 5))
        self.assertIn("job 1004 is submitted", r.stderr)

    def test_the_time_is_over_when_slurmctld_goes_away(self):
        """The job is looked for even then. Only it is not submitted again."""
        self.write("sbatch.away", "after")
        r = self.type("sbatch", "plain.sh", SLURM_MIO_PATIENCE="0.01")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "Submitted batch job 1000\n", ""))
        self.write("sbatch.away", "before")
        r = self.type("sbatch", "plain.sh", SLURM_MIO_PATIENCE="0.01")
        self.assertEqual((r.returncode, r.stdout, len(self.jobs())), (1, "", 1))
        self.assertIn("submission failed: Unable to contact slurm controller", r.stderr)

    def test_nobody_can_tell_whether_a_job_got_through(self):
        """Then the message says so, and the job is not submitted again."""
        self.write("sbatch.away", "after")
        self.write("partition", "UP " + "DOWN " * 100)
        r = self.type("sbatch", "plain.sh", SLURM_MIO_PATIENCE="1")
        self.assertEqual((r.returncode, r.stdout, len(self.jobs())), (1, "", 1))
        self.assertIn("Socket timed out", r.stderr)                                         # what Slurm said, which is not shown if all ends well
        self.assertIn("sbatch: error: your Slurm has taken no jobs for 1 seconds. The job may have been submitted; look with squeue", r.stderr)

    def test_a_head_that_closes(self):
        """It says so by the state of its partition. Then the command waits for the next one."""
        for tool in ("sbatch", "srun", "salloc"):
            self.write("partition", "DOWN DRAIN UP")
            self.assertEqual(self.type(tool, "plain.sh" if tool == "sbatch" else "true").returncode, 0)
            self.assertEqual(self.read("partition"), "")
        self.write("partition", "DOWN " * 100)
        r = self.type("sbatch", "plain.sh", SLURM_MIO_PATIENCE="1")
        self.assertEqual((r.returncode, r.stderr), (1, "sbatch: error: your Slurm has taken no jobs for 1 seconds\n"))
        self.write("partition", "denied")
        r = self.type("sbatch", "plain.sh")
        self.assertEqual((r.returncode, r.stderr), (1, "sbatch: error: slurm_load_partitions error: Protocol authentication error\n"))
        self.assertEqual(len(self.jobs()), 1)

    def test_sbatch_wait(self):
        p = self.start("sbatch", "--wait", "plain.sh", cwd="work")
        self.assertEqual(p.stdout.readline(), "Submitted batch job 1000\n")                 # at once
        self.write("ended", "")
        out, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, out), (5, ""))
        self.assertIn("retrying", err)                                                      # this is no lost submission

    def test_sbatch_wait_is_killed(self):
        """With kill -9, as Python's subprocess.run(timeout=...) does."""
        p = self.start("sbatch", "--wait", "plain.sh", cwd="work")
        wait_until(lambda: self.read("sbatch.pid"))
        p.kill()
        p.communicate(timeout=5)
        wait_until(lambda: not alive(self.read("sbatch.pid")))

    def test_srun(self):
        r = self.type("srun", "--export=A=1", "-p", "small", "bash", "-c", "cat; echo $A$SECRET; echo err >&2; exit 7", stdin="in\n", SECRET="s", TERM="xterm")
        self.assertEqual((r.returncode, r.stdout), (7, "in\n1\n"))
        self.assertEqual(r.stderr, "srun: note: this job asks for no GPU, and will get none on a machine of class small. For one GPU: --gpus=1\nerr\n")
        self.assertRegex(self.read("srun.args"), r"(?m)^--extra=tok=\w{16} class=small$")
        self.assertEqual(self.environment("srun.env")["TERM"], "xterm")

    def ignored(self, number):
        return bool(int(self.read("srun.ignored").split()[1], 16) & 1 << (number - 1))

    def test_signals(self):
        """Python ignores SIGPIPE, and would hand that on. A script's background ignores Ctrl-C, and has to go on doing so."""
        self.type("srun", "true")
        self.assertEqual([self.ignored(n) for n in (signal.SIGPIPE, signal.SIGXFSZ, signal.SIGINT)], [False] * 3)
        self.type("bash", "-c", "trap '' INT; srun true")
        self.assertTrue(self.ignored(signal.SIGINT))

    def test_salloc(self):
        """Its command runs here, with all that is set here. In it srun is a step of the job, and Slurm's own."""
        r = self.type("salloc", "-n2", "bash", "-c", "echo $SECRET; SLURM_JOB_ID=7 srun -n1 echo step", SECRET="s", SALLOC_PARTITION="small", SALLOC_TIMELIMIT="5")
        self.assertEqual((r.returncode, r.stdout), (0, "s\nstep\n"), r.stderr)
        self.assertRegex(self.read("salloc.args"), r"(?m)^--extra=tok=\w{16} class=small$")
        env = self.environment("salloc.env")
        self.assertEqual((env.get("SALLOC_TIMELIMIT"), env.get("SALLOC_PARTITION")), ("5", None))
        self.assertEqual(self.read("srun.args"), "-n1\necho\nstep\n")
        self.type("salloc", "-n2", SECRET="s")                  # the shell opens in a pod of the job
        self.assertNotIn("SECRET", self.environment("salloc.env"))

    def test_python(self):
        """It is not one of the user's own, and does not see what the user has set for it."""
        self.write(self.home + "/work/json.py", "raise SystemExit('the wrong module')\n")
        self.type("squeue")                                     # the fake sackd is Python, too
        r = self.type("sbatch", "plain.sh", PYTHONPATH=self.home + "/work", PYTHONHOME="/nowhere")
        self.assertEqual((r.returncode, r.stdout), (0, "Submitted batch job 1000\n"), r.stderr)


if __name__ == "__main__":
    unittest.main()
