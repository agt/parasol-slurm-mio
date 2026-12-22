"""What the head does besides the broker: the files for the user's other pods, and closing."""
import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from slurm_mio import head, settings


class Base(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.data = home.name + "/data"
        os.mkdir(self.data)
        env = {"HOME": home.name, "USER": "u", "SLURM_MIO_CLUSTER": "c", "SLURM_MIO_WORKSPACE": "ORG_A", "SLURM_MIO_NAMESPACE": "u", "SLURM_MIO_DATA": self.data}
        with mock.patch.dict(os.environ, env):
            self.head = head.Head()

    def read(self, path):
        with open(os.path.join(self.data, path)) as f:
            return f.read()


class JobScripts(Base):
    def test_jobs_keep_theirs(self):
        """A new head brings a new version, and what the user types takes it at once."""
        os.mkdir(self.data + "/job")
        for version in ("1", "2", "2"):
            self.head.cluster["version"] = version
            self.head.job_scripts()
            self.assertEqual(os.readlink(self.data + "/job/current"), version)
            os.symlink("nowhere", self.data + "/job/current.new")               # a head that was killed at the wrong moment
        self.assertTrue(os.access(self.data + "/job/1/node-entry.sh", os.X_OK))
        self.assertTrue(os.path.samefile(self.data + "/job/current/bin/sbatch", self.data + "/job/2/typed.sh"))
        self.assertEqual(self.read("job/2/client.conf"), f"user=u CLUSTER=c NAMESPACE=u DATA={self.data} MANIFEST={self.data}/head.json WORKSPACE=ORG_A\n")

    def test_the_settings_are_those_of_this_head(self):
        """Its limits count for what the user types, too, and another file makes another version."""
        os.mkdir(self.data + "/job")
        before = head.script_version()
        with open(self.data + "/mine.json", "w") as f:
            f.write("{}")
        with mock.patch.object(settings, "FILE", self.data + "/mine.json"):
            self.assertNotEqual(head.script_version(), before)
            self.head.job_scripts()
        self.assertEqual(self.read("job/current/slurm_mio/settings.json"), "{}")


class Close(Base):
    """A job that comes while the head closes must neither be lost nor wait for ever."""

    def close(self, looks, rc=0):
        """Close, with a slurmctld that has these jobs at the first look, at the second, ..."""
        states, looks = [], iter(looks)

        def run(tool, *args, **_):
            states.append(args[-1])
            return rc, "", "no" if rc else ""

        def show(what):
            jobs = next(looks)
            if isinstance(jobs, Exception):
                raise jobs
            return [{"job_state": [state]} for state in jobs]
        with mock.patch.object(head.slurm, "run", run), mock.patch.object(head.slurm, "show", show), mock.patch.object(head, "LAST_CALL", 0), \
                contextlib.redirect_stdout(io.StringIO()):
            return self.head.close(), states

    def test_nothing_comes(self):
        self.assertEqual(self.close([["COMPLETED"], ["COMPLETED"]]), (True, ["state=DOWN", "state=DRAIN"]))
        self.assertTrue(self.head.stopping.is_set())
        self.assertEqual(self.read("workspace"), "")                            # the next head may take another one

    def test_a_job_comes(self):
        for looks, states in (([["PENDING"]], ["state=DOWN", "state=UP"]), ([[], ["COMPLETED", "RUNNING"]], ["state=DOWN", "state=DRAIN", "state=UP"])):
            with self.subTest(looks):
                self.head.busy = 0
                self.assertEqual(self.close(looks), (False, states))
                self.assertFalse(self.head.stopping.is_set())
                self.assertGreater(self.head.busy, 0)

    def test_no_answer(self):
        """Then nobody knows whether a job came."""
        self.assertEqual(self.close([[], head.slurm.Away("no answer")]), (False, ["state=DOWN", "state=DRAIN", "state=UP"]))
        self.assertEqual(self.close([], rc=1), (False, ["state=DOWN", "state=UP"]))
        self.assertFalse(self.head.stopping.is_set())


if __name__ == "__main__":
    unittest.main()
