"""PARASOL's rules for submitted jobs: head/slurm_mio/job_submit.lua. Needs a lua
of version 5.3 or 5.4. Slurm itself is not here: the job is a Lua table with the
fields that Slurm fills in, as seen with Slurm 26.11.1."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from slurm_mio import broker, conf

LUA = next(filter(None, map(shutil.which, ("lua5.4", "lua5.3", "lua"))), None)
SETTINGS = {"gpu_classes": ["small", "medium", "large", "xlarge"], "gpu_types": ["1080", "1080ti", "a5000"]}
# Slurm's own functions, and the job as text afterwards. Slurm gives all numbers as floats
AROUND = """
slurm = {SUCCESS = 0, ERROR = -1, STEPMGR_ENABLED = 2.0^41}
function slurm.log_user(...) print("say " .. string.format(...)) end
%s
local job = %s
print("rc " .. slurm_job_submit(job, {}, 1000))
for k, v in pairs(job) do if type(v) ~= "table" and k ~= "script" then print("job " .. k .. "=" .. tostring(v)) end end
for k, v in pairs(job.environment or {}) do print("env " .. k .. "=" .. v) end
"""


def lua(value):
    if isinstance(value, dict):
        return "{" + ", ".join(f"[{json.dumps(k)}] = {lua(v)}" for k, v in value.items()) + "}"
    return json.dumps(value)


@unittest.skipUnless(LUA, "no lua here: the rules were not tested")
class Rules(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        patch = mock.patch.object(conf, "POD_ONLY", ("/pod-tmp", "/scratch"))           # the home directory of the tests may be in /tmp
        patch.start()
        self.addCleanup(patch.stop)

    def submit(self, script="#!/bin/bash\n", **job):
        """Returns whether it is accepted, the job, and what the user is told. Without a script it is an srun or salloc."""
        job = {"work_dir": self.home, "bitflags": 0.0, **job, **({"script": script, "environment": job.get("environment", {"A": "1"})} if script else {})}
        r = subprocess.run([LUA, "-"], input=AROUND % (conf.submit_rules(SETTINGS, self.home), lua(job)), capture_output=True, text=True)
        self.assertEqual(r.stderr, "")
        said, after, env, rc = [], {}, {}, None
        for line in r.stdout.splitlines():
            kind, _, rest = line.partition(" ")
            if kind == "say":
                said.append(rest)
            elif kind == "rc":
                rc = int(rest)
            else:
                name, _, value = rest.partition("=")
                (after if kind == "job" else env)[name] = value
        after["environment"] = env
        return rc == 0, after, said

    def refused(self, **job):
        ok, _, said = self.submit(**job)
        self.assertFalse(ok, job)
        return said[-1]

    def accepted(self, **job):
        ok, after, said = self.submit(**job)
        self.assertTrue(ok, said)
        return after, said


class Marks(Rules):
    def test_an_ordinary_job(self):
        for script in "#!/bin/bash\n", None:
            job, said = self.accepted(script=script)
            self.assertEqual((job["partition"], job["extra"], job["admin_comment"], said), ("batch", "", " ", []))

    def test_what_is_for_the_broker(self):
        job, said = self.accepted(partition="medium", container="ghcr.io/x/y:z", qos="low", tres_per_job="gres/gpu:1")
        self.assertEqual((job["partition"], job["extra"], said), ("batch", "image=ghcr.io/x/y:z class=medium prio=low", []))
        self.assertEqual((job["container"], job["qos"]), ("", ""))         # or Slurm would look for a directory of that name, and for an account

    def test_foreign_partition(self):
        job, said = self.accepted(partition="gpu-a100,long")
        self.assertEqual((job["partition"], job["extra"]), ("batch", ""))
        self.assertEqual(said, ["note: ignoring --partition=gpu-a100,long: PARASOL has no partition of that name, only GPU classes: small medium large xlarge"])
        job, said = self.accepted(partition="long,large,small", tres_per_job="gres/gpu:1")
        self.assertEqual((job["extra"], len(said)), ("class=large", 1))
        self.assertFalse(self.accepted(partition="large,large", tres_per_job="gres/gpu:1")[1])
        self.assertEqual(self.accepted(partition="pods")[0]["partition"], "batch")         # the broker's own

    def test_priority_in_a_script(self):
        """sbatch drops this one without a word."""
        for line, extra in ("#SBATCH --priority=low", "prio=low"), ("#SBATCH -n 1 --priority low # x", "prio=low"), ("#SBATCH --priority=lower", ""), ("# --priority=low", ""):
            with self.subTest(line):
                self.assertEqual(self.accepted(script=f"#!/bin/bash\n{line}\ntrue\n")[0]["extra"], extra)

    def test_oversubscribe(self):
        """Slurm gives a number: 0 for --exclusive, 1 for --oversubscribe, 2 and more for --exclusive=user and the like, 0xfffe for neither."""
        for shared, extra in (1.0, "share=1"), (0.0, ""), (2.0, ""), (float(0xfffe), ""):
            for script in "#!/bin/bash\n", None:
                with self.subTest(shared, script=script):
                    self.assertEqual(self.accepted(shared=shared, script=script)[0]["extra"], extra)

    def test_the_broker_keeps_every_mark(self):
        extra = self.accepted(partition="medium", container="x", qos="low", shared=1, tres_per_job="gres/gpu:1")[0]["extra"]
        self.assertEqual(tuple(m.partition("=")[0] for m in extra.split()), broker.OURS)

    def test_an_image_that_would_break_the_marks(self):
        self.assertIn("cannot read --container=a b", self.refused(container="a b"))

    def test_extra(self):
        job, said = self.accepted(extra="gang=x")
        self.assertEqual((job["extra"], said), ("", ["note: ignoring --extra: PARASOL uses it itself"]))

    def test_a_percent_sign_in_what_was_typed(self):
        self.assertIn("ignoring --partition=%d%s", self.accepted(partition="%d%s")[1][0])


class Requests(Rules):
    def test_models_in_small_letters(self):
        for field, typed, given in (("tres_per_node", "gres/gpu:A5000:2", "gres/gpu:a5000:2"), ("tres_per_job", "gres/gpu:1080Ti:1,gres/gpu:a5000:1", "gres/gpu:1080ti:1,gres/gpu:a5000:1"),
                                    ("tres_per_job", "gres/gpu:gpu:a5000:1", "gres/gpu:a5000:1"), ("tres_per_job", "gres/gpu:gpu:2", "gres/gpu:2"), ("tres_per_node", "gres/gpu:1080:1", "gres/gpu:1080:1"),
                                    ("tres_per_node", "gres/gpu:a5000", "gres/gpu:a5000"), ("tres_per_node", "gres/gpu", "gres/gpu"), ("tres_per_task", "gres/gpu=1", "gres/gpu=1"),
                                    ("tres_per_task", "gres/gpu:a5000=1", "gres/gpu:a5000=1"), ("tres_per_node", "gres/gpu:4", "gres/gpu:4")):
            with self.subTest(typed):
                self.assertEqual(self.accepted(**{field: typed})[0][field], given)

    def test_an_unknown_model(self):
        for field, typed, option in (("tres_per_job", "gres/gpu:k80:1", "--gpus"), ("tres_per_node", "gres/gpu:k80", "--gres"), ("tres_per_task", "gres/gpu:a5000=1,gres/gpu:k80=1", "--gpus-per-task")):
            with self.subTest(typed):
                self.assertEqual(self.refused(**{field: typed}), f"{option}: there is no GPU model k80 here. There are: 1080, 1080ti, a5000")

    def test_a_class_without_a_gpu_gets_a_note(self):
        self.assertIn("asks for no GPU", self.accepted(partition="medium")[1][0])
        for field in ("tres_per_node", "tres_per_job", "tres_per_task", "tres_per_socket"):
            self.assertFalse(self.accepted(partition="medium", **{field: "gres/gpu:1"})[1])

    def test_all_the_memory(self):
        self.assertIn("--mem=0", self.refused(min_mem_per_node=0))
        self.accepted(min_mem_per_node=4096)


class Directory(Rules):
    """Slurm starts a job in /tmp if it does not have the directory, and the output is lost with the pod."""

    def test_one_that_is_not_there(self):
        self.assertIn("do not have the directory " + self.home + "/new", self.refused(work_dir=self.home + "/new"))
        os.mkdir(self.home + "/new")
        self.accepted(work_dir=self.home + "/new")

    def test_one_of_the_pod_alone(self):
        for directory in "/", "/pod-tmp", "/pod-tmp/x", "/scratch":
            with self.subTest(directory):
                self.assertIn(f"{directory} is a directory of this pod alone", self.refused(work_dir=directory))
                self.assertIn("alone", self.refused(work_dir=directory, std_out="/pod-tmp/o"))
                self.assertIn("alone", self.refused(work_dir=directory, std_out=directory + "/o"))        # --output=o: sbatch makes a full path of it
                self.assertIn("alone", self.refused(work_dir=directory, std_out=self.home + "/o", std_err=directory + "/e"))
                self.assertEqual(self.accepted(work_dir=directory, std_out=self.home + "/o")[1], [])
                self.accepted(work_dir=directory, std_out=self.home + "/o", std_err=self.home + "/e")
                self.accepted(work_dir=directory, std_out=self.home + "/o", std_err="/dev/null")
                self.assertEqual(self.accepted(work_dir=directory, script=None)[1], [])         # the output of srun comes back

    def test_one_that_perhaps_the_image_has(self):
        """The rules run in the controller's container, which has another image than the shell and the job. They cannot look there."""
        for directory in "/opt/of-the-image", "/pod-tmpx", self.home + "x":
            with self.subTest(directory):
                for files in {}, {"std_out": directory + "/o"}, {"std_out": self.home + "/o", "std_err": directory + "/e"}:
                    said = self.refused(work_dir=directory, **files)
                    self.assertIn(f"{directory} is not one of your directories", said)
                    self.assertNotIn("alone", said)
                for job in {"std_out": self.home + "/o"}, {"script": None}:
                    said = self.accepted(work_dir=directory, **job)[1]
                    self.assertEqual(len(said), 1)
                    self.assertIn(f"note: {directory} is not one of your directories, which all pods have. If the job's image does not have it either", said[0])


class Output(Rules):
    """What only the job's pod has is gone with it, and the job is COMPLETED all the same."""

    def test_a_file_of_the_pod_alone(self):
        for file, directory in ("/scratch/o", "/scratch"), ("/pod-tmp/%u/%x-%j.out", "/pod-tmp"):
            for option, field in ("--output", "std_out"), ("--error", "std_err"):
                with self.subTest(file, option=option):
                    said = self.refused(**{"std_out": self.home + "/o", field: file})
                    self.assertEqual(said, f"{option}={file}: each pod has a {directory} of its own, and the file would be lost with the job's pod. Name a file in your home")

    def test_any_other(self):
        for file in self.home + "/o", self.home + "/%x/%j.out", "/home/%u/o", "/dev/null", "/scratchy/o":
            with self.subTest(file):
                self.assertEqual(self.accepted(std_out=file, std_err=file)[1], [])


class Steps(Rules):
    """Only batch jobs get a step manager. A typed srun or salloc would wait for ever if its pod dies, because slurmctld tells nobody but the step manager in that pod."""

    def test_a_batch_job(self):
        for flags in 0, 8, 1 << 41:
            job, _ = self.accepted(bitflags=float(flags))
            self.assertEqual(int(float(job["bitflags"])), flags | 1 << 41)

    def test_a_typed_command(self):
        """With --stepmgr it asks for one itself: srun --async needs that."""
        for flags in 8, 1 << 41:
            self.assertEqual(int(float(self.accepted(script=None, bitflags=float(flags))[0]["bitflags"])), flags)


class Export(Rules):
    def test_no_login_environment(self):
        """--export=NAME makes Slurm ask for one, which it cannot get here, and the job would be held."""
        env = {"A": "1", "SLURM_GET_USER_ENV": "1"}
        self.assertEqual(self.accepted(environment=env)[0]["environment"], {"A": "1", "SLURM_GET_USER_ENV": "0"})


if __name__ == "__main__":
    unittest.main()
