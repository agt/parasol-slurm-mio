"""The login script and the head's program behind it, with a kubectl that runs
here and breaks on order. The four faults that could lose a user's work, as far
as they lie in this part, are in the class Faults."""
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

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.dirname(sys.executable) + ":/usr/local/bin:/usr/bin:/bin"
USER = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = socket.create_server(("", 0), backlog=100)         # "slurmctld"

        def accept():
            try:
                while True:
                    cls.server.accept()[0].close()
            except OSError:
                pass
        threading.Thread(target=accept, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="dsmlp-slurm-test.")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        d = self.dir
        self.pod_home = f"{d}/pod/home"
        # The login node sees the workspace at another path than the pods do
        self.workspace = f"{d}/dsmlp/fs/ORG_A/home/{USER}"
        for p in ("fake/jobs", "fake/run/requests", "login", "data", "bin", "pod", self.workspace + "/work", f"{d}/dsmlp/fs/ORG_B/home/{USER}"):
            os.makedirs(os.path.join(d, p))
        os.symlink(self.workspace, self.pod_home)
        self.fake = f"{d}/fake"
        for tool in ("sbatch", "squeue", "srun", "scancel", "scontrol", "salloc"):
            os.symlink(HERE + "/../client/dsmlp-slurm", f"{d}/bin/{tool}")
        self.write("data/workspace", "ORG_A\n")
        self.write("data/head", "head-1\n")
        self.write("fake/pod", "head-1")
        self.write("manifest", "cluster: @CLUSTER@\nworkspace: @WORKSPACE@\nuser: @USER@ @UID@\nimage: @IMAGE@\n")
        base = {"HOME": self.pod_home, "PATH": PATH, "POD_NAME": "head-1", "FAKE": self.fake, "FAKE_HEAD": HERE + "/../head",
                "FROM_HEAD": "1"}
        self.write("fake/run/env.json", json.dumps(base))
        self.write("client.conf", f"WHERE=login CLUSTER=test DATA={d}/data MANIFEST={d}/manifest IMAGE=img\n"
                                  f"WORKSPACES='^({d}/dsmlp/[^/]+/([^/]+)/home/{USER})(/.*)?$'\n")
        self.env = {"PATH": f"{d}/bin:{HERE}/fake:{PATH}", "HOME": f"{d}/login", "USER": USER, "FAKE": self.fake,
                    "DSMLP_SLURM_RUN": f"{self.fake}/run", "SLURM_PREFIX": HERE + "/fake/slurm", "DSMLP_SLURM_CLIENT_CONF": f"{d}/client.conf",
                    "SLURMCTLD_PORT": str(self.server.getsockname()[1]), "FROM_LOGIN": "1", "K8S_COURSE": "ORG_A", "TMPDIR": d}
        self.script = self.write("login.sh", "#!/bin/bash\necho hello\n")
        shutil.copy(self.script, self.workspace + "/work/run.sh")

    def write(self, name, text, mode=0o755):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def type(self, *command, cwd=None, env=None, stdin="", timeout=60):
        return subprocess.run(command, cwd=cwd or self.workspace + "/work", env={**self.env, **(env or {})}, input=stdin,
                              capture_output=True, text=True, timeout=timeout)

    def read(self, name):
        path = os.path.join(self.dir, name)
        if not os.path.exists(path):
            return ""
        with open(path) as f:
            return f.read()

    def runs(self):
        return self.read("fake/srun.log").count("\n")

    def jobs(self):
        return [json.loads(self.read(p)) for p in sorted(glob.glob(self.fake + "/jobs/*"))]

    def calls(self, kind):
        with open(self.fake + "/kubectl.log") as f:
            return sum(f"run {kind}" in line for line in f)

    def faults(self, *words):
        self.write("fake/faults", " ".join(words))


class Call(Base):
    def test_sbatch(self):
        r = self.type("sbatch", "-n1", "--export=MINE=a b,FROM_LOGIN", "run.sh", "--lr", "a  b", "")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "Submitted batch job 1000\n", ""))
        job = self.jobs()[0]
        self.assertEqual(job["script"], "#!/bin/bash\necho hello\n")
        self.assertEqual(job["rest"], ["--lr", "a  b", ""])
        self.assertEqual(job["cwd"], os.path.realpath(self.pod_home + "/work"))
        self.assertEqual((job["env"]["MINE"], job["env"]["FROM_LOGIN"]), ("a b", "1"))
        self.assertNotIn("K8S_COURSE", job["env"])
        self.assertEqual(self.calls("call"), 1)

    def test_script_on_standard_input_only_when_it_is_one(self):
        r = self.type("sbatch", "-n1", stdin="#!/bin/sh\necho from stdin\n")
        self.assertEqual(r.stdout, "Submitted batch job 1000\n")
        self.assertEqual(self.jobs()[0]["script"], "#!/bin/sh\necho from stdin\n")
        r = self.type("bash", "-c", "while read -r x; do sbatch run.sh $x; done", stdin="a\nb\nc\n")
        self.assertEqual(r.stdout.count("Submitted"), 3)

    def test_wrong_guess_of_the_script(self):
        shutil.copy(self.script, self.workspace + "/work/out.sh")
        self.write(self.workspace + "/work/run.sh", "#!/bin/sh\nright\n")
        r = self.type("sbatch", "-o", "out.sh", "run.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.jobs()[0]["script"], "#!/bin/sh\nright\n")
        self.assertEqual(self.calls("call"), 2)

    def test_status_and_streams_come_back(self):
        self.write("fake/run/env.json", json.dumps({**json.loads(self.read("fake/run/env.json")), "SQUEUE_FAKE_RC": "3"}))
        r = self.type("squeue", "-u", "x")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "squeue -u x\n", "to stderr\n"))

    def test_wait(self):
        r = self.type("sbatch", "--wait", "run.sh")
        self.assertEqual((r.returncode, r.stdout), (0, "Submitted batch job 1000\n"))
        self.assertNotIn("wait", [n for n, _ in self.jobs()[0]["args"]])

    def test_refused_request(self):
        r = self.type("sbatch", "--mem=0", "run.sh")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("sbatch: error: --mem=0", r.stderr)

    def test_head_is_closing(self):
        env = self.write("fake/run/env.json", self.read("fake/run/env.json"))
        os.rename(env, env + ".away")
        threading.Timer(2, os.rename, (env + ".away", env)).start()
        self.assertEqual(self.type("sbatch", "run.sh").stdout, "Submitted batch job 1000\n")


class Place(Base):
    def test_outside_a_workspace(self):
        r = self.type("squeue", cwd=self.dir + "/login")
        self.assertEqual(r.returncode, 1)
        self.assertIn("workspace ORG_A", r.stderr)
        self.assertIn("workspace --cd ORG_A", r.stderr)
        self.assertFalse(os.path.exists(self.fake + "/kubectl.log"))        # nothing was asked of Kubernetes

    def test_the_path_comes_from_the_list_that_workspace_keeps(self):
        os.mkdir(self.dir + "/login/.dsmlp")
        self.write("login/.dsmlp/courses.json", json.dumps({"ORG_AA": {"path": "/wrong", "is_workspace": True},
                                                            "ORG_A": {"path": self.workspace, "is_workspace": True}, "X": {"path": None, "is_workspace": False}}))
        self.assertIn(f"    cd {self.workspace}\n", self.type("squeue", cwd=self.dir + "/login").stderr)
        self.write("login/.dsmlp/courses.json", json.dumps({"ORG_A": {"path": None, "is_workspace": True}}))
        self.assertIn("workspace --cd ORG_A\n", self.type("squeue", cwd=self.dir + "/login").stderr)

    def test_another_workspace(self):
        r = self.type("sbatch", "--wrap=ls", cwd=f"{self.dir}/dsmlp/fs/ORG_B/home/{USER}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("in the workspace ORG_B", r.stderr)

    def test_the_workspace_of_a_new_head(self):
        self.write("data/workspace", "ORG_B\n")         # of the last head, which had jobs: it stays
        self.assertIn("Slurm works in the workspace ORG_B", self.type("squeue").stderr)
        self.write("data/closed", "")                   # ... which closed with an empty queue: the default counts
        self.assertEqual(self.type("squeue").returncode, 0)

    def test_no_workspace_at_all(self):
        os.remove(self.dir + "/data/workspace")
        r = self.type("squeue", env={"K8S_COURSE": ""})
        self.assertIn("you have no default workspace", r.stderr)

    def test_the_top_of_the_workspace(self):
        self.assertEqual(self.type("sbatch", "--wrap=ls", cwd=self.workspace).returncode, 0)
        self.assertEqual(self.jobs()[0]["cwd"], os.path.realpath(self.pod_home))


class Head(Base):
    def test_a_head_is_started(self):
        os.remove(self.fake + "/pod")
        os.remove(self.dir + "/data/head")
        r = self.type("sbatch", "run.sh")
        self.assertEqual(r.stdout, "Submitted batch job 1000\n", r.stderr)
        self.assertEqual(self.read("fake/created").split("\n")[:4],
                         ["cluster: test", "workspace: ORG_A", f"user: {USER} {os.getuid()}", "image: img"])

    def test_the_file_names_a_head_that_is_gone(self):
        self.write("data/head", "head-0")
        self.assertEqual(self.type("sbatch", "run.sh").stdout, "Submitted batch job 1000\n")


class Faults(Base):
    """Found by t26 on the prototype; the numbers are those of docs/plan.md."""

    def test_2_export_cannot_touch_the_program_that_runs_sbatch(self):
        names = "rc=0,n=10,m=3,file=data.txt,tool=x,args=y,token=z,PATH=/nowhere,PYTHONPATH=/nowhere,FAKE=oops"
        r = self.type("sbatch", "--export=" + names.replace(",FAKE=oops", ""), "run.sh")
        self.assertEqual((r.returncode, r.stdout), (0, "Submitted batch job 1000\n"), r.stderr)
        job = self.jobs()[0]
        self.assertEqual(job["script"], "#!/bin/bash\necho hello\n")
        self.assertEqual([job["env"][n] for n in ("rc", "n", "m", "file", "tool", "args", "token")], ["0", "10", "3", "data.txt", "x", "y", "z"])
        self.assertEqual(job["env"]["DSMLP_SET_PATH"], "/nowhere")

    def test_2_the_scripts_own_variables_do_not_change_the_users(self):
        mine = {n: "mine " + n for n in ("name", "tool", "here", "user", "tmp", "args", "pod", "word", "token", "directory", "root", "workspace", "asked")}
        r = self.type("sbatch", "--export=" + ",".join(mine), "run.sh", env=mine)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({n: self.jobs()[0]["env"].get(n) for n in mine}, mine)

    def test_3_half_a_script_is_never_submitted(self):
        big = "#!/bin/bash\n" + "echo line\n" * 300000
        self.write(self.workspace + "/work/run.sh", big)
        for cut in (10, 300, 5000, 1000000, len(big)):
            self.faults(f"call:cut-request={cut}")
            r = self.type("sbatch", "run.sh")
            self.assertEqual((r.returncode, r.stdout.count("Submitted")), (0, 1), r.stderr)
        self.assertEqual([len(j["script"]) for j in self.jobs()], [len(big)] * 5)

    def test_sbatch_runs_once_whatever_is_lost(self):
        for fault in ("cut-reply=0", "cut-reply=30", "cut-reply=90", "new-head=1", "refuse"):
            for twice in (False, True):
                before = len(self.jobs())
                self.faults("call:" + fault, *(["call:cut-reply=10"] if twice else []))
                r = self.type("sbatch", "run.sh")
                self.assertEqual((r.returncode, r.stdout), (0, f"Submitted batch job {1000 + before}\n"), (fault, r.stderr))
                self.assertEqual(len(self.jobs()), before + 1, fault)

    def test_slurmctld_goes_away_under_sbatch(self):
        for when in ("before", "after"):
            before = len(self.jobs())
            self.write("fake/sbatch.away", when)
            self.assertEqual(self.type("sbatch", "run.sh").stdout, f"Submitted batch job {1000 + before}\n")
            self.assertEqual(len(self.jobs()), before + 1)

    def test_an_update_is_not_repeated(self):
        for fault in ("cut-reply=0", "new-head=1"):
            self.write("fake/scontrol.log", "")
            self.faults("call:" + fault)
            r = self.type("scontrol", "update", "jobid=5", "timelimit+=10")
            self.assertEqual(self.read("fake/scontrol.log").count("\n"), 1, fault)
            if fault == "new-head=1":                   # the new head cannot know
                self.assertEqual(r.returncode, 1)
                self.assertIn("may or may not", r.stderr)

    def test_4_srun_runs_once_when_the_connection_breaks(self):
        self.faults("attach:break=1.5")
        started = time.monotonic()
        r = self.type("srun", "bash", "-c", "echo 'Unable to connect to the server' >&2; sleep 30")
        self.assertEqual(r.returncode, 255)
        self.assertIn("Unable to connect to the server\n", r.stderr)        # the program's own words reach the user
        self.assertIn("the connection broke, and the command was ended", r.stderr)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(self.runs(), 1)

    def test_4_the_control_stream_breaks(self):
        self.faults("control:break=2")
        r = self.type("srun", "bash", "-c", "sleep 30")
        self.assertEqual(r.returncode, 255, r.stderr)
        self.assertEqual(self.runs(), 1)

    def test_4_srun_is_tried_again_while_nothing_has_started(self):
        for fault in ("control:refuse", "control:cut-request=100", "attach:refuse"):
            before = self.runs()
            self.faults(fault)
            r = self.type("srun", "echo", "once")
            self.assertEqual((r.returncode, r.stdout), (0, "once\n"), (fault, r.stderr))
            self.assertEqual(self.runs(), before + 1, fault)


class Live(Base):
    def test_status_streams_and_input(self):
        r = self.type("srun", "--export=A=1", "bash", "-c", "cat; echo $A; echo err >&2; exit 7", stdin="in\n")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (7, "in\n1\n", "err\n"))

    def test_a_progress_bar_is_seen_while_it_moves(self):
        p = subprocess.Popen(["srun", "bash", "-c", "printf 10%% >&2; sleep 4; echo done"], cwd=self.workspace, env=self.env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        started = time.monotonic()
        self.assertEqual(os.read(p.stderr.fileno(), 10), b"10%")
        self.assertLess(time.monotonic() - started, 3.5)
        p.communicate()

    def test_bytes_pass_unchanged(self):
        data = os.urandom(3 << 20)
        with open(self.workspace + "/data", "wb") as f:
            f.write(data)
        with open(self.workspace + "/data", "rb") as f:
            r = subprocess.run(["srun", "cat"], cwd=self.workspace, env=self.env, stdin=f, capture_output=True)
        self.assertTrue(r.stdout == data)

    def test_refused_request(self):
        r = self.type("srun", "--output=/abs", "hostname")
        self.assertEqual(r.returncode, 1)
        self.assertIn("srun: error: --output=/abs: give a path relative", r.stderr)

    def leftovers(self, word):
        return subprocess.run(["pgrep", "-f", word], capture_output=True, text=True).stdout.split()

    def interrupted(self, send, whole_group=False):
        seconds = str(300 + os.getpid() % 500 + send)
        p = subprocess.Popen(["srun", "sleep", seconds + ".25"], cwd=self.workspace, env=self.env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        until = time.monotonic() + 10
        while not self.leftovers(f"^sleep {seconds}.25") and time.monotonic() < until:
            time.sleep(0.1)
        self.assertTrue(self.leftovers(f"^sleep {seconds}.25"))
        (os.killpg if whole_group else os.kill)(p.pid, send)
        p.communicate(timeout=30)
        until = time.monotonic() + 15
        while self.leftovers(f"^sleep {seconds}.25") and time.monotonic() < until:
            time.sleep(0.2)
        self.assertEqual(self.leftovers(f"^sleep {seconds}.25"), [])
        return p.returncode

    def test_the_login_script_is_stopped(self):
        self.assertEqual(self.interrupted(signal.SIGTERM), 143)         # what Python's terminate() does
        self.assertEqual(self.interrupted(signal.SIGHUP), 129)
        self.assertEqual(self.interrupted(signal.SIGINT, True), 130)
        self.interrupted(signal.SIGKILL)

    def test_on_a_terminal(self):
        pid, fd = pty.fork()
        if not pid:
            os.chdir(self.workspace)
            os.execvpe("srun", ["srun", "bash", "-c", "test -t 0 && test -t 1 && echo tty $TERM; exit 5"], {**self.env, "TERM": "xterm"})
        out = b""
        try:
            while part := os.read(fd, 1000):
                out += part
        except OSError:
            pass
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 5, out)
        self.assertIn(b"tty xterm", out)

    def test_too_many(self):
        for i in range(30):
            os.mkdir(f"{self.fake}/run/requests/{i:08}")
            self.write(f"fake/run/requests/{i:08}/request", "")
        r = self.type("srun", "hostname")
        self.assertEqual(r.returncode, 1)
        self.assertIn("too many srun", r.stderr)


if __name__ == "__main__":
    unittest.main()
