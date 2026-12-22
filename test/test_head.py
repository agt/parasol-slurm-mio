"""What the controller's container does besides the broker: the files for others, and its end."""
import contextlib
import io
import os
import tempfile
import time
import unittest
from unittest import mock

from slurm_mio import head


class Base(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home, self.data = home.name, home.name + "/private/.slurm-mio"
        env = {"HOME": home.name, "USER": "u", "SLURM_MIO_CLUSTER": "c", "SLURM_MIO_WORKSPACE": "ORG_A", "SLURM_MIO_NAMESPACE": "u", "SLURM_MIO_SERVICE": "svc-c",
               "SLURM_MIO_IMAGE": "img", "POD_NAME": "c-head-1"}
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(head, "SHARED", home.name + "/run"), mock.patch.object(head, "LOCAL", home.name + "/local"),
                      contextlib.redirect_stdout(io.StringIO())):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        os.mkdir(head.SHARED)
        self.told = []
        patch = mock.patch.object(head, "tell_user", self.told.append)
        patch.start()
        self.addCleanup(patch.stop)
        self.head = head.Head()

    def read(self, path):
        with open(os.path.join(self.data, path)) as f:
            return f.read()


class Files(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(self.data + "/job")

    def test_jobs_keep_their_scripts(self):
        for version in ("1", "2", "2"):
            self.head.cluster["version"] = version
            self.head.job_scripts()
        self.assertEqual(sorted(os.listdir(self.data + "/job")), ["1", "2"])
        self.assertTrue(os.access(self.data + "/job/1/node-entry.sh", os.X_OK))

    def test_what_slurmctld_and_the_shell_read(self):
        head.conf.prepare(self.head.cluster, self.head.settings)
        self.head.local_conf()
        with open(head.SHARED + "/conf/slurm.conf") as f:
            text = f.read()
        self.assertRegex(text, rf"(?m)^SlurmctldHost={head.socket.gethostname()}$")
        self.assertIn("JobSubmitPlugins=lua\n", text)
        with open(head.SHARED + "/conf/job_submit.lua") as f:
            self.assertRegex(f.read(), r'^PARASOL = \{classes = \{"small", "medium", "large", "xlarge"\}, models = \{"1080", ')
        self.assertEqual(os.stat(head.SHARED + "/conf").st_mode & 0o777, 0o700)         # it has the key


class Start(Base):
    """What stops a head at once, with a reason for the user."""

    def run_head(self):
        """Up to the start of slurmctld, which fails here."""
        with mock.patch.object(self.head, "start", lambda: False), mock.patch.object(head.signal, "signal"), mock.patch.object(head.subprocess, "run") as run:
            run.return_value.stdout = "slurm 26.11.1"
            return self.head.run()

    def slurm(self):
        os.makedirs(self.home + "/slurm/sbin")
        with open(self.home + "/slurm/sbin/slurmctld", "w") as f:
            os.fchmod(f.fileno(), 0o755)
        patch = mock.patch.object(head.slurm, "PREFIX", self.home + "/slurm")
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_webhook_that_serves_only_one_container(self):
        self.slurm()
        self.assertEqual(self.run_head(), head.AGAIN)
        self.assertIn("The webhook has to give both containers", self.told[0])

    def test_slurmctld_is_killed_while_it_starts(self):
        """Then it is started again at once. Kubernetes would wait, longer each time."""
        for codes, starts, runs in (([-9, -9, None], 3, True), ([1, None], 1, False), ([-11] * 50, 20, False)):
            with self.subTest(codes):
                tries = []

                def start():
                    code = codes[len(tries)]
                    tries.append(code)
                    self.head.ctld = mock.Mock(returncode=code)
                    return code is None
                with mock.patch.object(self.head, "start_slurmctld", start):
                    self.assertEqual((self.head.start(), len(tries)), (runs, starts))

    def test_no_slurm(self):
        os.makedirs(os.path.dirname(self.data))
        self.assertEqual(self.run_head(), head.AGAIN)
        self.assertIn("has no Slurm in", self.told[0])

    def test_jobs_in_another_workspace(self):
        self.slurm()
        os.makedirs(self.data)
        for theirs, told in ("ORG_B\n", ["your Slurm still has jobs in the workspace ORG_B. Start it there: slurm-mio --workspace ORG_B"]), ("ORG_A\n", []), ("", []):
            with self.subTest(theirs):
                self.told.clear()
                with open(self.data + "/workspace", "w") as f:
                    f.write(theirs)
                self.run_head()
                self.head.lock_file.close()
                self.assertEqual(self.told, told)
                self.assertEqual(self.read("workspace"), theirs if told else "ORG_A\n")


class End(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(self.data)
        with open(self.data + "/workspace", "w") as f:
            f.write("ORG_A\n")
        self.head.started = time.monotonic() - 100

    def test_idle(self):
        self.head.seen, self.head.busy = time.time(), time.time() - 50
        self.assertGreater(self.head.idle(), 45)
        with open(head.SHARED + "/in-use", "w"):                    # somebody is in the shell
            pass
        self.assertLess(self.head.idle(), 5)
        os.utime(head.SHARED + "/in-use", (0, time.time() - 20))    # and has left
        self.head.busy = 0
        self.assertGreater(self.head.idle(), 15)
        self.head.seen = time.time() - 60                           # the broker has had no complete look for a minute: nobody knows
        self.assertLess(self.head.idle(), 5)

    def test_close(self):
        self.head.kube = mock.Mock()
        for answer in {"return_value": ""}, {"return_value": "deployments is forbidden"}, {"side_effect": head.kube.Trouble("no answer")}:
            with self.subTest(answer):
                self.head.busy = 0
                self.head.kube.scale = mock.Mock(**answer)
                self.head.close()
                self.head.kube.scale.assert_called_once_with("c-head", 0)
                self.assertFalse(self.head.stopping.is_set())       # Kubernetes sends TERM. Until then, or if it refuses, all goes on
                self.assertGreater(self.head.busy, 0)

    def leave(self, jobs):
        with mock.patch.object(head.slurm, "show", mock.Mock(**({"side_effect": jobs} if isinstance(jobs, Exception) else {"return_value": [{"job_state": [s]} for s in jobs]}))):
            self.head.leave()
        return self.read("workspace")

    def test_the_next_head_may_take_another_workspace(self):
        self.assertEqual(self.leave(["RUNNING", "COMPLETED"]), "ORG_A\n")
        self.assertEqual(self.leave(head.slurm.Away("no answer")), "ORG_A\n")
        self.assertEqual(self.leave(["COMPLETED"]), "")

    def test_a_job_that_is_being_cleared_away_is_over(self):
        self.assertEqual(self.leave(["COMPLETING"]), "")

    def test_a_slurmctld_that_has_just_started_may_be_wrong(self):
        """So it is asked a little later."""
        self.head.started = time.monotonic()
        with mock.patch.object(head.time, "sleep") as sleep:
            self.assertEqual(self.leave([]), "")
        self.assertAlmostEqual(sleep.call_args.args[0], head.SURE, delta=1)


if __name__ == "__main__":
    unittest.main()
