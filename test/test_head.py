"""What the controller's container does besides the broker: the files for others, and its end."""
import contextlib
import io
import os
import re
import sqlite3
import struct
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
               "SLURM_MIO_IMAGE": "img", "POD_NAME": "c-head", "POD_UID": "uid-1"}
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
        self.assertNotIn("AccountingStorage", text)             # a Slurm without our plugin for the steps
        with open(head.SHARED + "/conf/sacct.conf") as f:                               # only sacct reads this one
            self.assertEqual(f.read(), f"{text}AccountingStorageType=accounting_storage/sqlite\nAccountingStorageParameters=jobs={self.data}/jobs.db\n")
        os.makedirs(self.data + "/tree/lib/slurm")
        with open(self.data + "/tree/lib/slurm/accounting_storage_steps.so", "w"), mock.patch.object(head.slurm, "PREFIX", self.data + "/tree"):
            self.head.local_conf()
        for name, lines in {"slurm": ["Type=accounting_storage/steps", f"Parameters=steps={head.LOCAL}/steps"], "sacct": ["Type=accounting_storage/sqlite", f"Parameters=jobs={self.data}/jobs.db"]}.items():
            with open(f"{head.SHARED}/conf/{name}.conf") as f:
                self.assertEqual(re.findall("^AccountingStorage(.*)", f.read(), re.M), lines)
        with open(head.SHARED + "/conf/job_submit.lua") as f:
            first = f.readline()
        self.assertRegex(first, r'^PARASOL = \{classes = \{"xsmall", "small", "medium", "large", "xlarge"\}, models = \{"1080", .*pod_only = \{"/tmp", ')
        self.assertIn(f'home = "{self.home}"}}\n', first)
        self.assertEqual(os.stat(head.SHARED + "/conf").st_mode & 0o777, 0o700)         # it has the key

    def test_module_for_the_shell(self):
        """The same files as in the pods of jobs. Called again when the container starts again, while somebody uses them."""
        head.conf.prepare(self.head.cluster, self.head.settings)
        for _ in 1, 2:
            self.head.modules()
            there = head.SHARED + "/modules"
            self.assertEqual(sorted(os.listdir(there)), ["bash-env.sh", "bin", "images", "module.sh", "my-names", "names", "probe.sh", "shell.sh"])
            self.assertEqual(sorted(os.listdir(there + "/bin")), ["activate", "deactivate", "module"])
            self.assertTrue(os.access(there + "/bin/module", os.X_OK))
            self.assertTrue(os.path.samefile(there + "/images", self.data + "/images"))
            self.assertEqual(os.readlink(there + "/my-names"), self.home + "/private/.slurm-mio-names")

    def test_every_change_of_the_scripts_is_a_new_version(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(head, "JOB_SCRIPTS", d):
            os.mkdir(d + "/modules")
            versions = []
            for name in ("a.sh", "modules/names", "modules/names"):
                with open(f"{d}/{name}", "a") as f:
                    f.write("x")
                versions.append(head.script_version())
            self.assertEqual(len(set(versions)), 3)


    def test_one_name_for_the_user(self):
        """Some machines have a line of their own for the uid, before the user's and with the group 0. slurmctld would take that."""
        root, theirs, ours = "root:x:0:0:root:/root:/bin/bash\n", "108:x:108:0:108 user:/:/sbin/nologin\n", "u:x:108:1000:u:/home/u:/bin/bash\n"
        path = self.home + "/passwd.wrap"
        with mock.patch.dict(os.environ, NSS_WRAPPER_PASSWD=path), mock.patch.object(head.os, "getuid", lambda: 108):
            for before, after in ((root + theirs + ours, root + ours), (root + ours, root + ours), (root + theirs, root + theirs)):     # a name with the group 0 is better than none
                with open(path, "w") as f:
                    f.write(before)
                self.head.one_name()
                with open(path) as f:
                    self.assertEqual(f.read(), after)
            os.remove(path)
            self.head.one_name()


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

    def test_a_container_without_the_directories(self):
        self.slurm()
        self.assertEqual(self.run_head(), head.AGAIN)
        self.assertIn("The manifest has to mount the user's directories", self.told[0])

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
        for theirs, told in ("ORG_B\n", ["your Slurm still has jobs in the workspace ORG_B. Start it there: slurm-mio --workspace ORG_B. Or give them up: slurm-mio --reset"]), ("ORG_A\n", []), ("", []):
            with self.subTest(theirs):
                self.told.clear()
                with open(self.data + "/workspace", "w") as f:
                    f.write(theirs)
                self.run_head()
                self.head.lock_file.close()
                self.assertEqual(self.told, told)
                self.assertEqual(self.read("workspace"), theirs if told else "ORG_A\n")


class Reset(Base):
    """slurm-mio --reset, as the next head finds it."""

    def setUp(self):
        super().setUp()
        os.makedirs(self.data + "/state/hash.4/job.1004")
        self.write("workspace", "ORG_B\n")

    def write(self, name, text):
        with open(f"{self.data}/{name}", "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode())

    def job_state(self, number):
        """The beginning of a real one."""
        return struct.pack(">I17sHQI", 17, b"PROTOCOL_VERSION\0", 11776, 1798068456, number) + b"jobs"

    def reset(self, number):
        with mock.patch.dict(os.environ, SLURM_MIO_RESET=number):
            self.head.reset()

    def test_the_queue_is_empty_once(self):
        self.write("state/job_state", self.job_state(1008))
        self.reset("7")
        self.assertFalse(os.path.exists(self.data + "/state"))
        self.assertTrue(os.path.exists(self.data + "/state.before-reset/hash.4/job.1004"))
        self.assertEqual((self.read("workspace"), self.read("first-job")), ("", "1008\n"))       # any workspace may be next
        for number in "7", "6", "0", "":                            # the container starts again, an old pod comes back, or there was none
            os.makedirs(self.data + "/state", exist_ok=True)
            self.reset(number)
            self.assertTrue(os.path.exists(self.data + "/state"), number)
        self.write("state/job_state", self.job_state(1010))
        self.reset("8")
        self.assertEqual((self.read("first-job"), os.listdir(self.data + "/state.before-reset")), ("1010\n", ["job_state"]))

    def test_the_last_try_did_not_get_through(self):
        """What it has put away stays, and so does the number of the next job."""
        self.write("state/job_state", self.job_state(1008))
        with mock.patch.object(head, "log", side_effect=OSError), contextlib.suppress(OSError):
            self.reset("7")
        os.remove(self.data + "/reset")
        self.reset("7")
        self.assertTrue(os.path.exists(self.data + "/state.before-reset/job_state"))
        self.assertEqual(self.read("first-job"), "1008\n")

    def test_the_numbers_of_jobs_go_on(self):
        self.assertEqual(self.head.next_job(), 1005)                # nothing but a script
        for text in b"", b"\0\0\0\x11PROTOCOL", os.urandom(64), self.job_state(2**32 - 1):
            self.write("state/job_state", text)
            self.assertEqual(self.head.next_job(), 1005, text)
        self.write("jobcomp.txt", "JobId=1005 UserId=u\nJobId=1006 Name=JobId=9999\n")
        self.assertEqual(self.head.next_job(), 1007)
        self.write("jobs.db", "no database")
        self.assertEqual(self.head.next_job(), 1007)
        os.remove(self.data + "/jobs.db")
        with contextlib.closing(sqlite3.connect(self.data + "/jobs.db")) as db:
            db.executescript('create table "c_job_table" (id_job); insert into c_job_table values (1006), (1007)')
        self.assertEqual(self.head.next_job(), 1008)
        os.remove(self.data + "/jobs.db")
        self.write("state/job_state", self.job_state(1008))         # an srun that has no script, and had not ended
        self.assertEqual(self.head.next_job(), 1008)
        self.write("first-job", "2000\n")
        self.assertEqual(self.head.next_job(), 2000)

    def test_the_whole_start(self):
        """The workspace of the lost jobs is gone, and the head starts in another one."""
        self.write("state/job_state.old", self.job_state(1008))
        with mock.patch.object(self.head, "right_place", lambda: ""), mock.patch.object(self.head, "start", lambda: False), mock.patch.object(head.signal, "signal"), \
                mock.patch.object(head.subprocess, "run") as run, mock.patch.dict(os.environ, SLURM_MIO_RESET="7"):
            run.return_value.stdout = "slurm 26.11.1"
            self.head.run()
        self.head.lock_file.close()
        self.assertEqual((self.told, self.read("workspace"), os.listdir(self.data + "/state")), ([], "ORG_A\n", []))
        self.assertIn("\nFirstJobId=1008\n", self.read("slurm.conf"))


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

    def close(self, jobs=(), deleted="", busy=0):
        """Returns whether new jobs are taken after it, and what was asked for, in turn."""
        asked = []
        self.head.seen, self.head.busy = time.time(), busy
        self.head.kube, self.head.stopping = mock.Mock(), mock.Mock()
        self.head.kube.delete_pod.side_effect = lambda *a: asked.append(a) or self.answer(deleted)
        with mock.patch.object(head.slurm, "open_partition", lambda name, is_open=True: asked.append((name, is_open))), \
                mock.patch.object(head.slurm, "show", lambda what: asked.append(what) or [{"job_state": [s]} for s in self.answer(jobs)]):
            self.head.close()
        return [a for a in asked if a[0] == "batch"][-1][1], asked

    def answer(self, what):
        if isinstance(what, Exception):
            raise what
        return what

    def test_close(self):
        """No job is taken from before the look for one, because after the pod nobody would bring another one."""
        self.assertEqual(self.close(["COMPLETED", "COMPLETING"]), (False, [("batch", False), "job", ("c-head", "uid-1")]))
        self.assertTrue(self.head.closing)                          # until TERM comes

    def test_a_job_has_just_come(self):
        self.assertEqual(self.close(["PENDING"]), (True, [("batch", False), "job", ("batch", True)]))
        self.assertFalse(self.head.closing)
        self.assertGreater(self.head.busy, 0)

    def test_somebody_has_just_opened_the_shell(self):
        with open(head.SHARED + "/in-use", "w"):
            pass
        self.assertEqual(self.close(), (True, [("batch", False), ("batch", True)]))

    def test_kubernetes_refuses(self):
        """Then all goes on, and it does not ask again at once."""
        self.assertTrue(self.close(deleted="pods is forbidden")[0])
        self.assertFalse(self.head.closing)
        self.assertGreater(self.head.busy, 0)

    def test_no_answer(self):
        """The pod may be deleted all the same. So no job is taken, and it asks again, until it is clear that this pod stays."""
        for trouble in {"deleted": head.kube.Trouble("no answer")}, {"jobs": head.slurm.Away("no answer")}:
            with self.subTest(trouble):
                self.assertFalse(self.close(**trouble)[0])
                self.assertTrue(self.head.closing)
        self.assertTrue(self.close(["RUNNING"])[0])
        self.assertFalse(self.head.closing)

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
