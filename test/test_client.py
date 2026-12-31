"""client/slurm-mio on the login node, with a kubectl that knows only the head's
pod (test/fake/kubectl). What runs "in the shell" runs here."""
import json
import os
import re
import shutil
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class World(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.home = self.dir + "/login/u"
        self.pods = self.dir + "/fs/ORG_A/home/u"                   # the workspace, as this machine shows it
        for d in (self.home, self.pods + "/sub dir", self.dir + "/fs/ORG_B/home/u/there", self.dir + "/fake", self.dir + "/slurm/bin"):
            os.makedirs(d)
        self.process(1, "tini", 1)                                  # of the shell's container: its own, and its loop
        self.process(17, "a) S 1 1 40 (b", 1)                       # a name can be anything
        with open(self.dir + "/slurm/bin/squeue", "w") as f:
            f.write('#!/bin/bash\ncat "$FAKE/jobs" 2>/dev/null; true\n')
            os.fchmod(f.fileno(), 0o755)
        with open(self.dir + "/client.conf", "w") as f:
            f.write(f"user=u NAMESPACE=u CLUSTER=c MANIFEST={HERE}/../client/head.json IMAGE=nb HEAD_IMAGE=hd SLURM={self.dir}/slurm\n"
                    f"WORKSPACES='^({self.dir}/fs/([^/]+)/home/u)(/.*)?$' PROC={self.dir}/proc MODULES={self.dir}/modules SITE_IMAGES={self.dir}/site.images SITE_NAMES={self.dir}/site.names\n")
        self.env = {"PATH": f"{HERE}/fake:{os.path.dirname(sys.executable)}:/usr/bin:/bin", "HOME": self.home, "FAKE": self.dir + "/fake", "SLURM_MIO_CLIENT_CONF": self.dir + "/client.conf", "K8S_COURSE": "ORG_A"}

    def process(self, pid, name, session):
        os.makedirs(f"{self.dir}/proc/{pid}")
        with open(f"{self.dir}/proc/{pid}/stat", "w") as f:
            f.write(f"{pid} ({name}) S 0 {pid} {session} 0 -1 4194560 1 0\n")

    def order(self, name, text):
        with open(f"{self.dir}/fake/{name}", "w") as f:
            f.write(text)

    def start(self, *args, cwd=None, **env):
        return subprocess.Popen([HERE + "/../client/slurm-mio", *args], cwd=cwd or self.home, env={**self.env, **env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True,
                                preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))      # a script that runs the tests in the background has it ignored

    def mio(self, *args, stdin="", **more):
        child = self.start(*args, **more)
        out, err = child.communicate(stdin, timeout=60)
        return child.returncode, out, err

    def pod(self):
        """That of the head, or None."""
        with open(self.dir + "/fake/head") as f:
            return json.loads(f.read() or "null")

    def calls(self, word):
        with open(self.dir + "/fake/log") as f:
            return [c for c in map(json.loads, f) if c[0] == word]


class Start(World):
    def test_the_first_command_starts_it(self):
        self.assertEqual(self.mio("echo", "a b", "$x", "")[:2], (0, "a b $x \n"))
        pod = self.pod()
        self.assertEqual((pod["kind"], pod["metadata"]["name"]), ("Pod", "c-head"))
        self.assertEqual({c["name"]: c["image"] for c in pod["spec"]["containers"]}, {"shell": "nb", "slurmctld": "hd"})
        self.assertNotRegex(json.dumps(pod), "@[A-Z_]+@")
        self.mio("true")
        self.assertEqual(len(self.calls("create")), 1)

    def test_the_settings_of_the_site(self):
        """They are JSON inside JSON, and arrive as they were written, but for the ends of the lines."""
        given = {"idle_seconds": 900, "job_env": {"A": "a & b \\ \"c\" 'd' @IMAGE@ \\n $HOME"}, "labels": {}}
        with open(self.dir + "/client.conf", "a") as f:
            f.write("SETTINGS=" + shlex.quote(json.dumps(given, indent=1)) + "\n")
        self.assertEqual(self.mio("true", SETTINGS="not ours")[0], 0)
        self.assertEqual(json.loads(self.settings()), given)

    def settings(self):
        containers = self.pod()["spec"]["containers"]
        return next(e["value"] for c in containers for e in c["env"] if e["name"] == "SLURM_MIO_OVERRIDES")

    def test_no_settings_of_the_site(self):
        self.assertEqual(self.mio("true", SETTINGS="{}")[0], 0)                     # a variable of the user's is not meant
        self.assertEqual(self.settings(), "")

    def test_what_the_site_knows_about_images(self):
        """The head gets it when it starts. If the site has taken it back, that counts, too."""
        os.makedirs(self.dir + "/modules/images")
        self.write("site.names", "ours* | command:gcc\n# a word")                    # without an end of the line, as some editors leave it
        self.write("site.images", "image a\nend\n")
        self.assertEqual(self.mio("true"), (0, "", ""))
        self.assertEqual(self.site(), "names ours* | command:gcc\nnames # a word\nimage a\nend\n")
        self.assertEqual(os.listdir(self.dir + "/modules/images"), [".site"])
        self.write("site.images", "image b\nend\n")
        self.mio("true")
        self.assertIn("image a\n", self.site())                     # not in a Slurm that runs already
        self.mio("--stop")
        os.remove(self.dir + "/site.names")
        os.remove(self.dir + "/site.images")
        self.mio("true")
        self.assertEqual(self.site(), "")

    def write(self, name, text):
        with open(f"{self.dir}/{name}", "w") as f:
            f.write(text)

    def site(self):
        with open(self.dir + "/modules/images/.site") as f:
            return f.read()

    def test_module_in_the_shell(self):
        """The head's file is read before the command starts, with the PATH of Slurm. An older head has none, as in the other tests."""
        os.makedirs(self.dir + "/modules")
        self.write("modules/shell.sh", 'module() { echo "$PATH|$*"; }; export -f module\n')
        code, out, err = self.mio("bash", "-c", "module 'a b'")
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, rf"^{self.dir}/slurm/bin:.*\|a b\n$")

    def test_one_that_was_closed(self):
        self.mio("--image", "other", "true")
        self.assertEqual(self.mio("--stop")[0], 0)
        self.assertIsNone(self.pod())
        self.assertEqual(self.mio("true"), (0, "", ""))             # the Services are still there, and that is no fault
        self.assertEqual((self.image(), len(self.calls("create"))), ("nb", 2))

    def image(self):
        return next(c["image"] for c in self.pod()["spec"]["containers"] if c["name"] == "shell")

    def test_somebody_else_makes_the_same(self):
        self.mio("true")
        with open(self.dir + "/fake/head") as f:
            theirs = f.read()
        self.mio("--stop")
        self.order("other", theirs)
        self.assertEqual(self.mio("true"), (0, "", ""))
        self.mio("--stop")
        self.order("other", theirs)
        self.order("pods", "head-1||False\n" * 50)
        self.assertEqual(self.mio("true", START_LIMIT="1")[0], 1)
        self.assertIsNotNone(self.pod())                            # theirs, and so not ours to delete

    def test_a_refusal_that_passes(self):
        self.order("refusal", "etcdserver: request timed out\n")
        self.assertEqual(self.mio("true"), (0, "", ""))

    def test_a_refusal(self):
        """The webhook answers when the pod is made."""
        self.order("refusal", 'admission webhook "x" denied the request: user u is not in ORG_A\n' * 2)
        rc, _, err = self.mio("true")
        self.assertEqual((rc, os.path.exists(self.dir + "/fake/head")), (1, False))
        self.assertIn("error: Kubernetes refuses to start your Slurm: ", err)
        self.assertIn("denied the request: user u is not in ORG_A", err)
        self.assertNotIn("AlreadyExists", err)

    def lose(self, **status):
        pod = self.pod()
        pod["status"] = status
        self.order("head", json.dumps(pod))

    def test_a_pod_that_kubernetes_has_given_up(self):
        """Nothing else would bring it back, and the new one needs its name."""
        self.mio("-i", "old", "true")
        self.lose(phase="Failed")
        self.assertEqual(self.mio("--stop"), (0, "", "slurm-mio: your Slurm does not run\n"))
        self.assertEqual(self.mio("true"), (0, "", ""))
        self.assertEqual(self.image(), "nb")

    def test_a_machine_that_does_not_answer(self):
        """Its pod stays on the list, and the new one needs the name."""
        self.mio("true")
        self.order("stays", "x")
        self.assertEqual(self.mio("--stop")[0], 0)
        self.assertEqual(self.mio("true", END_LIMIT="1"), (0, "", "slurm-mio: the machine of your last Slurm does not answer. Starting without it\n"))
        self.assertNotIn("deletionTimestamp", self.pod()["metadata"])

    def test_it_closes_just_after_the_look(self):
        """Or the command would wait for a pod that nobody makes."""
        self.mio("true")
        self.order("closes", "x")
        self.assertEqual(self.mio("true", START_LIMIT="5"), (0, "", ""))
        self.assertEqual(len(self.calls("create")), 2)

    def test_an_old_pod_does_not_count(self):
        self.order("pods", "head-0|2026-12-22T04:00:00Z|True\nhead-0|2026-12-22T04:00:00Z|True;head-1||False\n")
        self.assertEqual(self.mio("true")[0], 0)                                    # the fake refuses an exec into another pod than head-1

    def test_what_makes_waiting_hopeless(self):
        for name, text, says in (("trouble", "\npod|\nover|Failed: Evicted The node was low on resource: memory.\nplace|", "Kubernetes has given its pod up: Evicted The node was low"),
                                 ("trouble", "\npod|\nplace|\nwaits|slurmctld: : \n0|\nwaits|shell: ImagePullBackOff: Back-off pulling image \"x\"\n0|", 'shell: ImagePullBackOff: Back-off pulling image "x"'),
                                 # of the init container that brings Slurm. The others wait for it
                                 ("trouble", "\npod|\nplace|\nwaits|slurm: ImagePullBackOff: no slurm-head\n0|\nwaits|shell: PodInitializing: \n0|\nwaits|slurmctld: PodInitializing: \n0|", "slurm: ImagePullBackOff: no slurm-head"),
                                 ("trouble", "\npod|\nplace|\nwaits|slurmctld: CrashLoopBackOff: back-off 10s\n12|the controller's container has no Slurm in /x\nwaits|shell: : \n0|", "has no Slurm in /x"),
                                 ("trouble", "\npod|\nover|Running:  \nplace|\nwaits|shell: : \n0|\nwaits|slurmctld: CrashLoopBackOff: back-off 10s\n3|a warning\nmore\nfatal: a|b\n", "does not start: fatal: a|b\n")):
            with self.subTest(name):
                self.order(name, text)
                self.order("pods", "head-1||False\n" * 50)
                rc, _, err = self.mio("true")
                self.assertEqual(rc, 1)
                self.assertIn("error: your Slurm does not start: ", err)
                self.assertIn(says, err)
                self.assertIsNone(self.pod())                                       # or it would try for ever, and the next try with another image would be refused
                os.remove(f"{self.dir}/fake/{name}")

    def test_waiting(self):
        self.order("pods", "head-1||False\n" * 3)
        self.order("trouble", "\npod|\nplace|0/9 nodes are available")
        self.assertEqual(self.mio("true"), (0, "", "slurm-mio: waiting: 0/9 nodes are available\n"))
        self.order("pods", "head-1||False\n" * 50)
        rc, _, err = self.mio("true", START_LIMIT="2")
        self.assertEqual((rc, self.pod() is None), (1, False))                      # it was there before, perhaps with jobs: not ours to close

    def test_the_pod_of_a_failed_try_says_nothing(self):
        self.order("pods", "head-1||False\n" * 3)
        self.order("trouble", "\npod|2026-12-22T04:00:00Z\nplace|\nwaits|shell: ImagePullBackOff: x\n5|old\npod|\nplace|\nwaits|shell: ContainerCreating: \n1|once")
        self.assertEqual(self.mio("true"), (0, "", ""))

    def test_a_head_that_has_ended_before_comes_back(self):
        """Its last words are old, or Kubernetes only waits a little. It is not ours to close."""
        self.mio("true")
        for waits in "", "CrashLoopBackOff: back-off 40s":
            with self.subTest(waits):
                self.order("pods", "head-1||False\n" * 3)
                self.order("trouble", f"\npod|\nplace|\nwaits|slurmctld: {waits}\n8|old words")
                self.assertEqual(self.mio("true")[0], 0)
                self.assertIsNotNone(self.pod())

    def test_a_machine_that_fetches_the_image(self):
        """That takes as long as it takes, and the usual limit begins when it is done."""
        fetches = "\npod|\nplace|\nwaits|shell: PodInitializing: \n0|\nwaits|slurmctld: : \n0|"
        self.order("trouble", fetches)
        self.order("pods", "head-1||False\n" * 6)
        self.assertEqual(self.mio("true", START_LIMIT="1"), (0, "", ""))            # a usual start is as quiet as before
        self.mio("--stop")
        self.order("pods", "head-1||False\n" * 50)
        rc, _, err = self.mio("true", START_LIMIT="1", PULL_LIMIT="4", START_QUIET="0")
        self.assertEqual((rc, self.pod()), (1, None))
        self.assertEqual([re.sub("If it has not had the image nb before, it fetches that first.*", "IMAGE", line) for line in err.splitlines()],
                         ["slurm-mio: waiting: a machine gets the pod ready. IMAGE", "slurm-mio: error: your Slurm does not start: a machine gets the pod ready. IMAGE"])

    def test_no_kubernetes(self):
        self.order("away", "x")
        rc, _, err = self.mio("true")
        self.assertEqual(rc, 1)
        self.assertIn("cannot reach Kubernetes", err)


class Place(World):
    """The pods show the workspace as the home directory. "cd" goes to $HOME here, which stands for it."""

    def workspace(self):
        return self.pod()["metadata"]["labels"]["dsmlp/course"]

    def image(self):
        return next(c["image"] for c in self.pod()["spec"]["containers"] if c["name"] == "shell")

    def closed(self):
        return len([c for c in self.calls("delete") if c[1] == "pod"])

    def test_the_directory_comes_along(self):
        os.makedirs(self.home + "/sub dir")
        self.assertEqual(self.mio("pwd", cwd=self.pods + "/sub dir")[1], self.home + "/sub dir\n")
        self.assertEqual(self.mio("pwd")[1], self.home + "\n")

    def test_which_workspace(self):
        for args, cwd, env, found in (([], self.dir + "/fs/ORG_B/home/u", {}, "ORG_B"), (["-w", "ORG_C"], self.dir + "/fs/ORG_B/home/u", {}, "ORG_C"), ([], None, {}, "ORG_A")):
            with self.subTest(args, cwd=cwd):
                self.assertEqual(self.mio(*args, "true", cwd=cwd, **env)[0], 0)
                self.assertEqual(self.workspace(), found)
                self.mio("--stop")

    def test_one_with_nothing_to_do_gives_way(self):
        os.makedirs(self.home + "/there")
        self.mio("true")
        for args, cwd, old, new in ((["-w", "ORG_C"], None, "ORG_A", "ORG_C"), ([], self.dir + "/fs/ORG_B/home/u/there", "ORG_C", "ORG_B")):
            with self.subTest(new):
                self.assertEqual(self.mio(*args, "pwd", cwd=cwd), (0, self.home + ("/there" if cwd else "") + "\n", f"slurm-mio: closing your Slurm in the workspace {old}, because it has nothing to do\n"))
                self.assertEqual(self.workspace(), new)
        self.assertEqual(self.closed(), 2)
        self.assertEqual(len([c for c in self.calls("wait") if "--for=delete" in c]), 2)       # the old one is gone before there is a new one

    def test_the_question_does_not_need_the_new_directory(self):
        self.mio("true")
        rc, _, err = self.mio("true", cwd=self.dir + "/fs/ORG_B/home/u/there")
        self.assertEqual((rc, self.workspace()), (1, "ORG_B"))      # the fake has one home for all workspaces, and it has no such directory
        self.assertIn("there: No such file or directory", err)

    def test_the_quota(self):
        """It is asked for in the controller's container, with the environment of the controller."""
        code = self.dir + "/code"
        os.makedirs(code + "/slurm_mio")
        rc, out, err = self.mio("--quota")                          # no controller is found
        self.assertEqual((rc, out), (1, ""))
        self.process(30, "python3", 1)
        with open(self.dir + "/proc/30/cmdline", "w") as f:
            f.write("python3\0-m\0slurm_mio.head\0")
        with open(self.dir + "/proc/30/environ", "w") as f:
            f.write(f"PATH={os.path.dirname(sys.executable)}:/usr/bin:/bin\0PYTHONPATH={code}\0SETTING=a b\nc\0")
        rc, out, err = self.mio("--quota")                          # an older image
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("error: your Slurm is older than this command, and does not know --quota. Close it with: slurm-mio --stop", err)
        self.assertNotIn("Traceback", err)
        for ending in 0, "no answer":
            with open(code + "/slurm_mio/limits.py", "w") as f:
                f.write(f"import os, sys\nif __name__ == '__main__':\n    print(os.environ['SETTING'])\n    sys.exit({ending!r})\n")
            self.assertEqual(self.mio("--quota"), (1 if ending else 0, "a b\nc\n", "no answer\n" if ending else ""))

    def refuses(self, *words):
        in_b = "in the workspace ORG_A, and not in ORG_B. "
        for args, cwd, why in ((["-w", "ORG_B"], None, in_b), ([], self.dir + "/fs/ORG_B/home/u", in_b), (["-i", "x"], None, "with the image nb, and not with x. ")):
            rc, _, err = self.mio(*args, "true", cwd=cwd)
            self.assertEqual((rc, self.workspace(), self.image()), (1, "ORG_A", "nb"))
            for text in ("error: your Slurm runs " + why, *words):
                self.assertIn(text, err)

    def test_one_with_jobs_stays(self):
        self.mio("true")
        self.order("jobs", "1000\n1001\n")
        self.refuses("It has jobs: 1000 1001. Cancel them first")

    def test_one_with_an_open_shell_stays(self):
        """That shell, or what was left there with nohup or tmux, would end without a word. --stop does it all the same."""
        self.mio("true")
        self.process(0, "tmux: server", 40)
        self.refuses("You have a shell open there", "close all of it with: slurm-mio --stop\n")
        shutil.rmtree(self.dir + "/proc/0")
        shell = self.start("bash", "-c", "echo up; read; exit 3")
        self.assertEqual(shell.stdout.readline(), "up\n")
        self.refuses("You have a shell open there")
        self.assertEqual(shell.communicate("\n", timeout=20)[1], "")
        self.assertEqual(shell.returncode, 3)
        self.assertEqual(self.mio("-w", "ORG_B", "true")[0], 0)     # and now nobody is there
        self.process(0, "bash", 40)
        self.assertEqual(self.mio("--stop"), (0, "", ""))
        self.assertIsNone(self.pod())

    def test_one_that_does_not_answer_stays(self):
        self.mio("true")
        self.order("pods", "head-1||False\n" * 3)
        self.refuses("It does not answer", "slurm-mio --stop\n")
        with open(self.dir + "/slurm/bin/squeue", "a") as f:
            f.write("exit 1\n")
        self.refuses("It does not answer")

    def test_only_the_default_is_another(self):
        self.mio("true")
        self.assertEqual(self.mio("true", K8S_COURSE="ORG_B", chosen="1"), (0, "", "slurm-mio: your Slurm runs in the workspace ORG_A\n"))

    def test_another_image(self):
        """It changes the image, and not the workspace, if that is only the default."""
        self.mio("true")
        closing = "slurm-mio: closing your Slurm with the image {}, because it has nothing to do\n"
        self.assertEqual(self.mio("-i", "x", "true"), (0, "", closing.format("nb")))
        self.assertEqual((self.workspace(), self.image()), ("ORG_A", "x"))
        for args in ["-i", "x"], []:                                # it has that, or the user does not say
            self.assertEqual(self.mio(*args, "true"), (0, "", ""))
        self.assertEqual(self.mio("-i", "y", "true", K8S_COURSE="ORG_B"), (0, "", "slurm-mio: your Slurm runs in the workspace ORG_A\n" + closing.format("x")))
        self.assertEqual((self.workspace(), self.image()), ("ORG_A", "y"))
        self.assertEqual(self.mio("-i", "z", "-w", "ORG_B", "true")[0], 0)
        self.assertEqual((self.workspace(), self.image()), ("ORG_B", "z"))
        self.assertEqual(self.closed(), 3)                          # both at once is one change

    def test_no_workspace(self):
        rc, _, err = self.mio("true", K8S_COURSE="")
        self.assertEqual(rc, 1)
        self.assertIn("no default workspace", err)


class Stop(World):
    def test_jobs_keep_it(self):
        self.mio("true")
        self.order("jobs", "1000\n1001\n")
        rc, _, err = self.mio("--stop")
        self.assertEqual((rc, self.pod() is None), (1, False))
        self.assertIn("your Slurm has jobs: 1000 1001.", err)

    def test_nobody_knows(self):
        self.mio("true")
        self.order("pods", "head-1||False\n")
        rc, _, err = self.mio("--stop")
        self.assertEqual((rc, self.pod() is None), (1, False))
        self.assertIn("nobody knows whether it has jobs", err)

    def test_nothing_runs(self):
        self.assertEqual(self.mio("--stop"), (0, "", "slurm-mio: your Slurm does not run\n"))


class Reset(World):
    """The head and its jobs end, whatever they do. The queue is emptied by the next head: test_head.Reset."""

    def number(self):
        containers = self.pod()["spec"]["containers"]
        return int(next(e["value"] for c in containers for e in c["env"] if e["name"] == "SLURM_MIO_RESET"))

    def reset(self, **env):
        rc, out, err = self.mio("--reset", **env)
        self.assertEqual((rc, out, self.pod()), (0, "", None), err)
        self.assertIn("The next one starts with an empty queue", err)
        return err

    def test_it_asks_nobody(self):
        """There are jobs, somebody is in the shell, and the head does not answer."""
        self.mio("true")
        self.assertEqual(self.number(), 0)
        self.order("jobs", "1000\n1001\n")
        self.process(0, "bash", 40)
        self.order("pods", "head-1||False\n" * 9)
        self.reset()
        self.assertEqual(len([c for c in self.calls("delete") if c[1] == "jobs"]), 1)
        self.order("pods", "")
        self.assertEqual(self.mio("true"), (0, "", ""))
        self.assertAlmostEqual(self.number(), time.time(), delta=60)

    def test_each_one_has_a_higher_number(self):
        """The head obeys only a higher one, and the clock of another machine may be ahead."""
        self.mio("true")
        ahead = int(time.time()) + 9999
        self.order("reset", str(ahead))
        self.reset()
        self.mio("true")
        self.assertEqual(self.number(), ahead + 1)
        self.mio("--stop")
        self.mio("true")
        self.assertEqual(self.number(), ahead + 1)                  # the same again, which the head knows

    def test_without_a_head(self):
        """It was lost, or has closed. Its jobs may still be there."""
        self.mio("true")
        self.mio("--stop")
        self.reset()
        self.mio("true")
        self.assertGreater(self.number(), 0)

    def test_a_machine_that_does_not_answer(self):
        self.mio("true")
        self.order("stays", "x")
        self.assertIn("the machine of your Slurm does not answer. Going on without it\n", self.reset(END_LIMIT="1"))

    def test_nothing_there_yet(self):
        self.assertEqual(self.mio("--reset"), (0, "", "slurm-mio: you have no Slurm yet, so there is nothing to reset\n"))

    def test_a_refusal(self):
        """Without the number the old queue would come back. So nothing is closed."""
        self.mio("true")
        self.order("refusal", "no\n")
        rc, _, err = self.mio("--reset")
        self.assertEqual((rc, self.pod() is None), (1, False))
        self.assertIn("Nothing has changed", err)

    def test_what_is_no_number(self):
        self.mio("true")
        self.mio("--stop")
        self.order("reset", 'x[$(touch hit)]"')
        self.mio("true")
        self.assertEqual(self.number(), 0)
        self.reset()


class Session(World):
    def test_help(self):
        lines = self.mio("--help")[1].splitlines()
        self.assertEqual((lines[0].split()[0], lines[-1].split()[-1]), ("slurm-mio", "shell"))      # and nothing of what is for client.conf

    def test_status_and_streams(self):
        self.assertEqual(self.mio("bash", "-c", "cat; echo err >&2; exit 7", stdin="in\n"), (7, "in\n", "err\n"))

    def wait_for(self, path):
        until = time.monotonic() + 20
        while time.monotonic() < until:
            if os.path.exists(path):
                return
            time.sleep(0.05)
        self.fail(f"no {path}")

    def ends(self, end):
        """Does what runs there get a HUP, when "end" has been done to this side?"""
        script = f"exec > /dev/null 2>&1; trap 'touch {self.dir}/hup; exit' HUP; touch {self.dir}/up; for i in {{1..300}}; do sleep 0.1; done"
        child = self.start("bash", "-c", script)
        self.wait_for(self.dir + "/up")
        time.sleep(0.3)
        end(child)
        child.communicate()
        self.wait_for(self.dir + "/hup")
        os.remove(self.dir + "/up")
        os.remove(self.dir + "/hup")

    def break_stream(self, child):
        with open(self.dir + "/fake/stream") as f:
            os.kill(int(f.read()), signal.SIGKILL)

    def test_it_ends_with_this_side(self):
        """kubectl alone would leave an srun there, with its job."""
        for how in (signal.SIGKILL, signal.SIGTERM, signal.SIGINT):
            with self.subTest(how):
                self.ends(lambda child: os.killpg(child.pid, how))      # the terminal of the login node is gone, or Ctrl-C

    def test_it_ends_with_its_stream(self):
        """This side is still there, but the stream of the command is broken, and nobody can get back to it."""
        self.ends(self.break_stream)

    def test_a_quiet_shell_is_not_cut(self):
        """A stream that carries nothing for four hours is cut. So this side makes kubectl send the size of the window now and then, and nobody sees it."""
        self.assertEqual(self.mio("bash", "-c", "sleep 4; exit 7", BEAT="0.05"), (7, "", ""))
        with open(self.dir + "/fake/winch") as f:
            self.assertRegex(f.read(), "^x+$")

    def test_initenv_may_stay_as_the_parent(self):
        """Then the first process of the session is not the shell."""
        self.order("initenv-stays", "x")
        self.ends(lambda child: os.killpg(child.pid, signal.SIGKILL))
        self.ends(self.break_stream)
        self.assertEqual(self.mio("bash", "-c", "exit 7")[0], 7)

    def test_a_normal_end_sends_no_hup(self):
        self.mio("bash", "-c", f"(trap 'touch {self.dir}/hup' HUP; for i in {{1..20}}; do sleep 0.1; done) > /dev/null 2>&1 < /dev/null & exit")
        time.sleep(1.5)
        self.assertFalse(os.path.exists(self.dir + "/hup"))


class Release(World):
    """The repository cannot know the image of the next tag, so its client.conf has a place for it. recipe/client.sh fills it in."""

    def test_the_client_of_a_release_names_its_image(self):
        subprocess.run([HERE + "/../recipe/client.sh", "ghcr.io/o/slurm-head:1.2-rc3", self.dir + "/c.tar.gz"], check=True)
        subprocess.run(["tar", "-xzf", self.dir + "/c.tar.gz", "-C", self.dir], check=True)
        client = self.dir + "/slurm-mio"
        self.assertEqual(sorted(os.listdir(client)), ["LICENSE", "client.conf", "head.json", "probe.sh", "slurm-mio", "slurm-mio-survey", "slurm-mio.1"])
        self.assertTrue(os.access(client + "/slurm-mio", os.X_OK))
        with open(client + "/client.conf") as new, open(HERE + "/../client/client.conf") as old:
            self.assertEqual(new.read(), old.read().replace("@HEAD_IMAGE@", "ghcr.io/o/slurm-head:1.2-rc3"))
        told = subprocess.run(["bash", "-c", '. "$0"; echo $HEAD_IMAGE', client + "/client.conf"], env={**self.env, "here": client}, capture_output=True, text=True).stdout
        self.assertEqual(told, "ghcr.io/o/slurm-head:1.2-rc3\n")

    def test_the_client_of_the_repository_says_what_is_missing(self):
        code, _, err = self.mio("true", SLURM_MIO_CLIENT_CONF=HERE + "/../client/client.conf", here=HERE)
        self.assertEqual((code, os.listdir(self.dir + "/fake")), (1, []))         # nothing was asked of Kubernetes
        self.assertIn("Take the client from a release", err)


if __name__ == "__main__":
    unittest.main()
