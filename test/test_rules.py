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

from slurm_mio import broker, conf, settings

LUA = next(filter(None, map(shutil.which, ("lua5.4", "lua5.3", "lua"))), None)
SETTINGS = {"gpu_classes": settings.load()["gpu_classes"], "gpu_types": ["1080", "1080ti", "a5000"], "gpu_type_class": {"a5000": "medium"},
            "default_gpu_class": "small", "galends_classes": [], "default_minutes": 360, "default_lease_minutes": 60}
NO_VAL = 0xfffffffe           # Slurm's number for "not given"
# Slurm's own functions, and the job as text afterwards. Slurm gives all numbers as floats
AROUND = """
slurm = {SUCCESS = 0, ERROR = -1, NO_VAL = 0xfffffffe, NO_VAL16 = 0xfffe, ESLURM_NOT_SUPPORTED = 2036, STEPMGR_ENABLED = 2.0^41}
function slurm.log_user(...) print("say " .. string.format(...)) end
%s
local job = %s
local record = %s
print("rc " .. (record and slurm_job_modify(job, record, {}, 1000) or not record and slurm_job_submit(job, {}, 1000)))
for k, v in pairs(job) do if type(v) ~= "table" and k ~= "script" then print("job " .. k .. "=" .. tostring(v)) end end
for k, v in pairs(job.environment or {}) do print("env " .. k .. "=" .. v) end
"""


def lua(value):
    if value is None:
        return "nil"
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

    galends = []

    def submit(self, script="#!/bin/bash\n", record=None, **job):
        """Returns whether it is accepted, the job, and what the user is told. Without a script it is an srun or salloc. With a record it is a change of that job."""
        job = {"time_limit": NO_VAL, "time_min": NO_VAL, **job}
        job = job if record else {"work_dir": self.home, "bitflags": 0.0, **job, **({"script": script, "environment": job.get("environment", {"A": "1"})} if script else {})}
        r = subprocess.run([LUA, "-"], input=AROUND % (conf.submit_rules({**SETTINGS, "galends_classes": self.galends}, self.home), lua(job), lua(record)), capture_output=True, text=True)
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
        self.assertIn(rc, (0, 2036))                            # with slurm.ERROR the last line for the user would be "Unspecified error"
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

    def test_every_class(self):
        """A class that is missing in settings.json passes for a partition of another cluster. The job then goes to "small", which may cost more."""
        for name in "xsmall", "small", "medium", "large", "xlarge":
            with self.subTest(name):
                job, said = self.accepted(partition=name, tres_per_job="gres/gpu:1")
                self.assertEqual((job["partition"], job["extra"], said), ("batch", "class=" + name, []))

    def test_foreign_partition(self):
        job, said = self.accepted(partition="gpu-a100,long")
        self.assertEqual((job["partition"], job["extra"]), ("batch", ""))
        self.assertEqual(said, ["note: ignoring --partition=gpu-a100,long: PARASOL has no partition of that name, only GPU classes: xsmall small medium large xlarge"])
        job, said = self.accepted(partition="long,large,small", tres_per_job="gres/gpu:1")
        self.assertEqual((job["extra"], len(said)), ("class=large", 1))
        self.assertFalse(self.accepted(partition="large,large", tres_per_job="gres/gpu:1")[1])
        self.assertEqual(self.accepted(partition="pods")[0]["partition"], "batch")         # the broker's own

    def test_foreign_features(self):
        """Slurm itself says only "Invalid feature specification"."""
        for script in "#!/bin/bash\n", None:
            job, said = self.accepted(script=script, features="lustre&exclusive", prefer="ib", batch_features="lustre")
            self.assertEqual((job["features"], job["prefer"], job["batch_features"], job["extra"]), ("", "", "", ""))
            self.assertEqual(said, [f"note: ignoring --{o}: PARASOL's machines have no features. To choose a GPU: -p CLASS or --gpus=MODEL:N" for o in ("constraint=lustre&exclusive", "prefer=ib", "batch=lustre")])

    def test_priority_in_a_script(self):
        """sbatch drops this one without a word."""
        for line, extra in ("#SBATCH --priority=low", "prio=low"), ("#SBATCH -n 1 --priority low # x", "prio=low"), ("#SBATCH --priority=lower", ""), ("# --priority=low", ""):
            with self.subTest(line):
                self.assertEqual(self.accepted(script=f"#!/bin/bash\n{line}\ntrue\n")[0]["extra"], extra)

    def test_the_signal(self):
        """--signal and SBATCH_SIGNAL come as numbers: 1 in warn_flags is B:, 256 is R:. Without --signal it is 0, and without the patch 0006 there is nothing."""
        for signal, flags, extra in (10.0, 0.0, "signal=10"), (12.0, 1.0, "signal=B:12"), (12.0, 257.0, "signal=B:12"), (10.0, 256.0, "signal=10"), (0.0, 0.0, ""), (None, None, ""):
            for script in "#!/bin/bash\n", None:
                with self.subTest(signal=signal, flags=flags, script=script):
                    self.assertEqual(self.accepted(script=script, warn_signal=signal, warn_flags=flags)[0]["extra"], extra)

    def test_oversubscribe(self):
        """Slurm gives a number: 0 for --exclusive, 1 for --oversubscribe, 2 and more for --exclusive=user and the like, 0xfffe for neither."""
        for shared, extra in (1.0, "share=1"), (0.0, ""), (2.0, ""), (float(0xfffe), ""):
            for script in "#!/bin/bash\n", None:
                with self.subTest(shared, script=script):
                    self.assertEqual(self.accepted(shared=shared, script=script)[0]["extra"], extra)

    def test_exclusive(self):
        """Elsewhere it gives all CPUs of a machine. The numbers are those that Slurm gives for the options beside them."""
        none = float(NO_VAL)
        for options, shared, min_cpus, pn_min_cpus, min_nodes, told in (
                ("", 0.0, 1.0, 65534.0, none, True), ("-n 1 -N 1", 0.0, 1.0, 65534.0, 1.0, True), ("-N 2", 0.0, 2.0, 65534.0, 2.0, True),
                ("-c 1", 0.0, 1.0, 1.0, none, False), ("-c 4", 0.0, 4.0, 4.0, none, False), ("-n 4", 0.0, 4.0, 65534.0, none, False),
                ("-N 2 --ntasks-per-node=3", 0.0, 6.0, 65534.0, 2.0, False), ("--exclusive=user", 2.0, 1.0, 65534.0, none, False), ("no --exclusive", 65534.0, 1.0, 65534.0, none, False)):
            for script in "#!/bin/bash\n", None:
                with self.subTest(options, script=script):
                    said = self.accepted(script=script, shared=shared, min_cpus=min_cpus, pn_min_cpus=pn_min_cpus, min_nodes=min_nodes)[1]
                    self.assertEqual(said, ["note: --exclusive does not give you a whole machine: a pod has only this job in any case, and is as large as -c, -n and --mem say"] * told)

    def test_the_broker_keeps_every_mark(self):
        self.galends = ["medium"]
        extra = self.accepted(partition="medium", container="x", qos="low", shared=1, tres_per_job="gres/gpu:1", reservation="wait", warn_signal=10.0)[0]["extra"]          # and no --time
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
            for none in "gres/gpu:0", "gres/gpu=0", "gres/gpu:a5000:0":
                self.assertIn("asks for no GPU", self.accepted(partition="medium", **{field: none})[1][0])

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


    def test_a_look_at_the_memory_that_is_too_rare(self):
        """Slurm would refuse the job."""
        for typed in "30", "task=30", "energy=5,task=30":
            with self.subTest(typed):
                job, said = self.accepted(acctg_freq=typed)
                self.assertEqual((job["acctg_freq"], len(said)), ("2", 1))
                self.assertIn(f"--acctg-freq={typed}: using 2.", said[0])
        for typed in "1", "2", "task=1", "energy=30", "0":                                                  # Slurm refuses 0 itself
            self.assertEqual((self.accepted(acctg_freq=typed)[0]["acctg_freq"], self.accepted(acctg_freq=typed)[1]), (typed, []))
        self.assertEqual(self.accepted(acctg_freq="30", script=None)[0]["acctg_freq"], "30")                 # a typed srun would be refused in the pod, after it has waited


class Reservation(Rules):
    """--reservation is Slurm's name for a reservation of its own. Here it is a booking in the GPU reservation system."""
    galends = ["medium", "large"]
    GPU = {"tres_per_job": "gres/gpu:1", "time_limit": 60}

    def test_the_three_forms(self):
        for typed, mark, notes in ("res-42", "42", 0), ("42", "42", 0), ("RES-042", "42", 0), ("wait", "wait", 0), ("on-demand", "on-demand", 0), ("On-Demand", "on-demand", 0):
            for script in "#!/bin/bash\n", None:
                with self.subTest(typed, script=script):
                    job, said = self.accepted(partition="medium", reservation=typed, script=script, **self.GPU)
                    self.assertEqual((job["extra"], job["reservation"], len(said)), (f"class=medium resv={mark}", "", notes))

    def test_the_default_is_on_demand(self):
        """Everybody is told, and how to use a booking."""
        for given in {}, {"reservation": ""}:
            job, said = self.accepted(partition="medium", **given, **self.GPU)
            self.assertEqual((job["extra"], len(said)), ("class=medium", 2))
            self.assertIn("runs on demand", said[0])
            self.assertIn("--reservation=wait", said[1])

    def test_a_job_that_does_not_say_how_long(self):
        """The time limit is only the default then, which would make a long lease."""
        gpu = {"partition": "medium", "tres_per_job": "gres/gpu:1"}
        job, said = self.accepted(**gpu)
        self.assertEqual((job["extra"], len(said)), ("class=medium untimed=1", 2))
        self.assertIn("After about its first 60 minutes it may be stopped to make room. It ends after 6 hours", said[0])
        self.assertEqual(self.accepted(reservation="wait", **gpu)[0]["extra"], "class=medium resv=wait untimed=1")     # it may be changed to on-demand later
        for time in {"time_limit": 360}, {"time_min": 30}, {"time_limit": 0xffffffff}:
            self.assertEqual(self.accepted(**gpu, **time)[0]["extra"], "class=medium")
        self.assertEqual(self.accepted(partition="small", tres_per_job="gres/gpu:1")[0]["extra"], "class=small")

    def test_a_time_that_comes_later(self):
        rest = "gang=slurm-5-t1 serial=1 bad=0 restart=0 rq=0 user=a b"
        for before, after in ((f"class=medium untimed=1 {rest}", f"class=medium {rest}"), (f"untimed=1 {rest}", rest), ("class=medium untimed=1", "class=medium"), ("untimed=1", "")):
            record = {"partition": "batch", "extra": before}
            for time in {"time_limit": 120}, {"time_min": 30}:
                self.assertEqual(self.accepted(record=record, **time)[0]["extra"], after)
            self.assertEqual(self.accepted(record=record, reservation="wait", time_limit=120)[0]["extra"], f"resv=wait {after}".strip())
            self.assertEqual(self.accepted(record=record, reservation="wait")[0]["extra"], f"resv=wait {before}")
            self.assertNotIn("extra", self.accepted(record=record, admin_comment="x")[0])

    def test_what_cannot_be_read(self):
        for typed in "maint", "res-42,res-43", "res-", "res-0", "res-4x", "-1", "42 on-demand", "%d":
            with self.subTest(typed):
                self.assertIn(f"--reservation={typed}: say res-42", self.refused(partition="medium", reservation=typed, **self.GPU))

    def test_the_class_comes_from_the_model(self):
        self.assertEqual(self.accepted(tres_per_node="gres/gpu:A5000:1", reservation="res-7", time_limit=60)[0]["extra"], "resv=7")
        self.assertIn("nobody here knows the class of model 1080", self.refused(tres_per_node="gres/gpu:1080:1", reservation="res-7"))
        self.assertEqual(self.accepted(tres_per_node="gres/gpu:1080:1")[1], [])

    def test_a_class_that_needs_none(self):
        """A booking that would not be used is refused: its owner most likely forgot -p. The other forms do no harm."""
        self.assertIn("this job is of class small, which has no bookings. Name the class of your booking with -p: medium large", self.refused(reservation="res-7", **self.GPU))
        for typed in "wait", "on-demand":
            job, said = self.accepted(reservation=typed, **self.GPU)
            self.assertEqual((job["extra"], job["reservation"], said), ("", "", [f"note: ignoring --reservation={typed}: this job needs no booking"]))
        self.galends = ["small"]
        self.assertEqual(self.accepted(reservation="res-7", **self.GPU)[0]["extra"], "resv=7")         # the webhook's default class

    def test_a_job_without_gpus(self):
        job, said = self.accepted(reservation="res-7")
        self.assertEqual((job["extra"], job["reservation"], said), ("", "", ["note: ignoring --reservation=res-7: this job asks for no GPU"]))
        self.assertEqual(self.accepted()[1], [])

    def test_a_class_with_bookings_but_no_gpu(self):
        """Nobody would let its pods onto the machines, and it would wait for ever."""
        for given in {}, {"tres_per_job": "gres/gpu:0"}, {"tres_per_node": "gres/gpu:a5000:0"}, {"reservation": "wait"}, {"script": None}:
            with self.subTest(given):
                self.assertIn("--partition=medium: this job asks for no GPU, and the machines of class medium are only for jobs with GPUs. For one GPU add --gpus=1.", self.refused(partition="medium", **given))
        self.accepted(partition="medium", tres_per_job="gres/gpu:0", tres_per_node="gres/gpu:1")
        self.assertIn("note: this job asks for no GPU", self.accepted(partition="small")[1][0])           # a class without bookings takes it

    def test_where_no_class_has_bookings(self):
        """The option is Slurm's own then, and Slurm refuses it."""
        self.galends = []
        job, said = self.accepted(partition="medium", reservation="res-42", **self.GPU)
        self.assertEqual((job["extra"], job["reservation"], said), ("class=medium", "res-42", []))

    def test_a_later_change(self):
        before = {"partition": "batch", "extra": "class=medium resv=on-demand gang=slurm-5-t1 serial=1 bad=0 restart=0 rq=0 user=a b"}
        rest = "class=medium gang=slurm-5-t1 serial=1 bad=0 restart=0 rq=0 user=a b"
        for typed, mark in ("res-42", "42"), ("", "on-demand"), ("wait", "wait"):
            with self.subTest(typed):
                job, _ = self.accepted(record=before, reservation=typed)
                self.assertEqual((job["extra"], job["reservation"]), (f"resv={mark} {rest}", ""))
                self.assertEqual(broker.marks_of(job)["user"], "a b")
        self.assertEqual(self.accepted(record={"partition": "batch", "extra": "resv=1"}, reservation="2")[0]["extra"], "resv=2")
        self.assertEqual(self.accepted(record={"partition": "batch"}, reservation="2")[0]["extra"], "resv=2")
        self.assertIn("say res-42", self.refused(record=before, reservation="maint"))
        self.assertIn("has its pods already", self.refused(record={**before, "partition": "pods"}, reservation="res-42"))
        self.assertNotIn("extra", self.accepted(record=before, time_limit=5)[0])                    # what the broker does all the time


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


class Change(Rules):
    def test_a_job_that_runs_gets_no_more_time(self):
        """Slurm would say yes. But its pods would end as before, because Kubernetes moves the end of a pod only to an earlier time."""
        record = {"partition": "pods", "job_state": 1.0, "time_limit": 60.0, "end_time": 1.8e9}
        completing, suspended = 1.0 + 0x8000, 2.0
        for more in {"time_limit": 61}, {"time_limit": NO_VAL + 1}, {"end_time": 1.8e9 + 60}:
            for state in 1.0, completing, suspended:
                self.assertIn("cannot get more time", self.refused(record={**record, "job_state": state}, **more))
            self.accepted(record={**record, "job_state": 0.0}, **more)                              # it waits
        for other in {"time_limit": 60}, {"time_limit": 5}, {"end_time": 1.8e9 - 60}, {"admin_comment": "x"}:
            self.accepted(record=record, **other)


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
