"""The record of the jobs for sacct, as the head writes it. test_sacct.py reads one with the real sacct."""
import os
import sqlite3
import subprocess
import tempfile
import unittest
from unittest import mock

from slurm_mio import conf, records
from test_sacct import NOW, UNSET, job, n, status

JOB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../job")
# Of the tables of Slurm 26.11.1 what is used here (recipe/sacct/tables.sh)
TABLES = """
create table "@_assoc_table" ("id_assoc" integer default 0, "user" text default '', "acct" text default '', "lineage" text default null);
create table "@_resv_table" ("id_resv" integer default 0, "resv_name" text default '', "time_start" integer default 0, "time_end" integer default 0);
create table "tres_table" ("id" integer default 0, "type" text default '', "name" text default '');
create table "@_job_table" ("job_db_inx" integer default 0, "admin_comment" text, "account" text, "array_task_str" text, "array_max_tasks" integer default 0, "array_task_pending" integer default 0,
  "constraints" text, "container" text, "cpus_req" integer, "derived_ec" integer, "derived_es" text, "exit_code" integer, "extra" text, "job_name" text, "id_assoc" integer, "id_array_job" integer,
  "id_array_task" integer, "id_job" integer, "id_qos" integer, "id_resv" integer, "id_user" integer, "id_group" integer, "het_job_offset" integer, "licenses" text, "mem_req" integer, "nodelist" text,
  "nodes_alloc" integer, "partition" text, "priority" integer, "restart_cnt" integer, "sluid" integer, "state" integer, "timelimit" integer, "time_submit" integer default 0, "time_eligible" integer,
  "time_start" integer default 0, "time_end" integer default 0, "work_dir" text, "std_err" text, "std_in" text, "std_out" text, "submit_line" text, "system_comment" text, "tres_alloc" text, "tres_req" text);
create table "@_step_table" ("job_db_inx" integer default 0, "exit_code" integer, "id_step" integer, "step_het_comp" integer, "nodelist" text, "nodes_alloc" integer, "state" integer, "step_name" text,
  "task_cnt" integer, "time_start" integer, "time_end" integer, "timelimit" integer, "submit_line" text, "user_sec" integer default 0, "user_usec" integer default 0, "sys_sec" integer default 0,
  "sys_usec" integer default 0, "tres_alloc" text, "tres_usage_in_max" text default '', "tres_usage_in_min" text default '', "tres_usage_in_ave" text default '', "tres_usage_in_tot" text default '',
  "tres_usage_out_max" text default '', "task_dist" integer default 0, "cwd" text, "std_err" text, "std_in" text, "std_out" text);
"""


def line(number=1000, step=0, part=records.NO_VAL, ago=1000, **more):
    """As recipe/sacct/steps.c writes it."""
    return "\x1f".join(f"{k}={v}" for k, v in {"job": number, "submitted": NOW - ago, "id_step": step, "step_het_comp": part, **more}.items()) + "\n"


def begins(number=1000, step=0, **more):
    return line(number, step, **{"time_start": NOW - 900, "time_end": 0, "state": 1, "timelimit": records.INFINITE, "task_cnt": 2, "nodes_alloc": 1, "nodelist": "x", "step_name": "s", "tres": "cpu=2,mem=1G", **more})


def ends(number=1000, step=0, state=3, exit_code=0, **more):
    return line(number, step, time_end=NOW - 800, state=state, exit_code=exit_code, **more)


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d, self.time, self.said, self.tables = d.name, NOW, [], TABLES
        os.mkdir(self.d + "/usage")
        patch = mock.patch.object(records, "tables", lambda: self.tables)
        patch.start()
        self.addCleanup(patch.stop)
        self.new_head()

    def tearDown(self):
        if self.records.db:
            self.records.db.close()

    def new_head(self):
        if hasattr(self, "records"):
            self.tearDown()
        self.records = records.Records({"name": "c", "data": self.d, "user": "u"}, lambda *w: self.said.append(" ".join(map(str, w))), self.d + "/local.db", now=lambda: self.time, steps=self.d + "/own")

    def rounds(self, *jobs, count=1, going=()):
        for _ in range(count):
            self.records.round(list(jobs), going)
            self.time += 5

    def ask(self, query):
        """What everybody sees."""
        db = sqlite3.connect(f"file:{self.d}/jobs.db?mode=ro&immutable=1", uri=True)
        try:
            return db.execute(query.replace("JOBS", "c_job_table").replace("STEPS", "c_step_table")).fetchall()
        finally:
            db.close()

    def states(self):
        names = {v: k for k, v in records.STATES.items()} | {records.REQUEUED: "REQUEUED"}
        return [(i, names[s], bool(e)) for i, s, e in self.ask("select id_job, state, time_end from JOBS order by id_job, time_submit")]


class Jobs(Base):
    def test_from_waiting_to_the_end(self):
        for state, ended in (("PENDING", False), ("RUNNING", False), ("COMPLETED", True)):
            self.rounds(job(1000, state))
            self.assertEqual(self.states(), [(1000, state, ended)])
        self.assertEqual(self.ask("select count(*) from STEPS"), [(1,)])
        self.assertEqual(self.said, [])

    def test_slurm_guesses_when_a_job_starts_and_ends(self):
        """That is not to be taken for the truth."""
        self.rounds(job(1000, "PENDING", start_time=n(NOW + 50), end_time=n(NOW + 99)), job(1001, "RUNNING"))
        self.assertEqual(self.ask("select time_start, time_end from JOBS order by id_job"), [(0, 0), (NOW - 990, 0)])

    def test_the_elements_of_an_array(self):
        array = job(1000, "PENDING", array_job_id=n(1000), array_task_string="1-3")
        self.rounds(array)
        self.rounds({**array, "array_task_string": "2-3"}, job(1001, array_job_id=n(1000), array_task_id=n(1)))
        self.assertEqual(self.ask("select id_array_task, array_task_str, array_task_pending from JOBS order by id_job"), [(records.NO_VAL, "2-3", 2), (1, None, 0)])
        self.rounds({**array, "array_task_string": "", "array_task_id": n(3), "job_state": ["RUNNING"]})           # the last one keeps the array's own record
        self.assertEqual(self.ask("select id_array_task, array_task_str from JOBS where id_job = 1000"), [(3, None)])

    def test_a_second_run_has_a_row_of_its_own(self):
        first = job(1000, "RUNNING")
        self.rounds(first)
        again = {**first, "job_state": ["PENDING"], "submit_time": n(NOW + 3), "restart_cnt": 1}
        self.rounds(again)
        self.assertEqual(self.states(), [(1000, "REQUEUED", True), (1000, "PENDING", False)])
        self.assertEqual(self.ask("select state, time_end from STEPS"), [(records.REQUEUED, NOW + 3)])

    def test_a_run_whose_pods_are_still_ending(self):
        """After a requeue a real Slurm says for as long as that takes: PENDING and COMPLETING, the old time of submission, a new count, and the time of now as the start."""
        first = job(1000, "RUNNING", ago=200, wait=10)
        self.rounds(first)
        over = self.time
        for _ in range(3):
            self.rounds({**first, "job_state": ["PENDING", "COMPLETING"], "restart_cnt": 1, "start_time": n(self.time), "end_time": n(self.time + 300)})
            self.assertEqual(self.ask("select time_start, time_end, restart_cnt from JOBS"), [(NOW - 190, 0, 0)])
        again = {**first, "job_state": ["PENDING"], "submit_time": n(self.time), "restart_cnt": 1, "start_time": n(self.time + 120)}
        self.rounds(again)
        self.assertEqual(self.states(), [(1000, "REQUEUED", True), (1000, "PENDING", False)])
        self.assertEqual(self.ask("select time_start, time_end, restart_cnt from JOBS order by time_submit"), [(NOW - 190, over, 0), (0, 0, 1)])
        self.assertEqual(self.ask("select time_start, time_end from STEPS"), [(NOW - 190, over)])

    def test_a_job_that_had_ended_runs_again(self):
        done = job(1000)
        self.rounds(done)
        before = self.ask("select * from JOBS")
        self.rounds({**done, "job_state": ["PENDING"], "restart_cnt": 1, "end_time": n(NOW + 900)}, count=2)
        self.assertEqual(self.ask("select * from JOBS"), before)

    def test_out_of_memory(self):
        """Slurm calls it NODE_FAIL, and programs would think that the machine is bad."""
        text = "Out of memory: the job used more than its 356Mi"
        self.rounds(job(1000, "NODE_FAIL", admin_comment=text), job(1001, "NODE_FAIL", admin_comment="Pod lost"), job(1002, "RUNNING"))
        self.rounds(job(1002, "PENDING", ago=1, restart_cnt=1, admin_comment=f"Requeued. {text}. It runs once more"))
        self.assertEqual(self.states(), [(1000, "OUT_OF_MEMORY", True), (1001, "NODE_FAIL", True), (1002, "OUT_OF_MEMORY", True), (1002, "PENDING", False)])

    def test_nothing_changes_nothing_is_written(self):
        jobs = job(1000), job(1001, "RUNNING")
        self.rounds(*jobs)
        before = os.stat(self.d + "/jobs.db").st_ino
        self.rounds(*jobs, count=20)
        self.assertEqual(os.stat(self.d + "/jobs.db").st_ino, before)

    def test_a_job_that_slurm_does_not_name(self):
        """A slurmctld that is starting may say that there are none."""
        self.rounds(job(1000, "RUNNING"), job(1001))
        self.rounds(count=records.GONE // 5 - 1)
        self.rounds(job(1000, "RUNNING"))
        self.assertEqual(self.states()[0], (1000, "RUNNING", False))
        self.rounds(count=records.GONE // 5 + 3)
        self.assertEqual(self.states(), [(1000, "NODE_FAIL", True), (1001, "COMPLETED", True)])
        self.assertIn("nor how it ended", self.ask("select admin_comment from JOBS where id_job = 1000")[0][0])

    def test_numbers_of_slurm(self):
        self.rounds(job(1000, tres_alloc_str="cpu=2,mem=1.50G,node=1,billing=2,gres/gpu=1,gres/gpu:a30=1", memory_per_cpu=UNSET, memory_per_node=n(9), exit_code=status(3, 15), step_id={"sluid": "s0A1MB4DT0SK00"}))
        self.rounds(job(1001, tres_alloc_str="mem=500M,gres/gpu:a30=2"))
        self.assertEqual(self.ask("select tres_alloc, exit_code from JOBS order by id_job"), [("1=2,2=1536,4=1,5=2,1001=1,1002=1", 3 << 8 | 15), ("2=500,1002=2", 0)])
        self.assertEqual(self.ask("select type, name from tres_table where id > 1000"), [("gres", "gpu"), ("gres", "gpu:a30")])
        self.assertEqual(self.ask("select mem_req, sluid = job_db_inx from JOBS where id_job = 1000"), [(9, 1)])

    def gpus(self, *columns):
        names = dict(self.ask("select id, type || '/' || name from tres_table where id > 1000"))
        return [tuple(" ".join(f"{names[int(i)]}={v}" for i, v in (part.split("=") for part in text.split(",") if part) if int(i) in names) for text in row)
                for row in self.ask(f"select {', '.join(columns)} from JOBS order by id_job")]

    def test_gpus_that_slurm_does_not_count(self):
        """tres_req_str and tres_alloc_str never name a GPU without slurmdbd. These fields are from a real Slurm 26.11.1."""
        two = "gres/gpu=2"
        for number, (more, expected) in enumerate([
                ({"tres_per_node": "gres/gpu:1"}, "gres/gpu=1"), ({"tres_per_job": "gres/gpu:2"}, two), ({"tres_per_job": "gres/gpu:a30:1"}, "gres/gpu=1 gres/gpu:a30=1"),
                ({"tres_per_task": "gres/gpu=1", "tasks": n(2)}, two), ({"tres_per_node": "gres/gpu:2080ti:1", "node_count": n(2)}, two + " gres/gpu:2080ti=2"),
                ({"tres_per_job": "gres/gpu:1", "node_count": n(2)}, "gres/gpu=1"), ({"tres_per_node": "gres/gpu"}, "gres/gpu=1"), ({"tres_per_socket": "gres/gpu:1"}, "gres/gpu=1"),
                ({"tres_per_node": "gres/gpu:a30:1,gres/gpu:a100:1"}, two + " gres/gpu:a100=1 gres/gpu:a30=1"), ({}, "")], 1000):
            with self.subTest(more):
                self.rounds(job(number, "PENDING", tres_alloc_str="", **more), count=2)
                self.assertEqual(sorted(self.gpus("tres_req")[-1][0].split()), sorted(expected.split()))
                self.assertEqual(self.gpus("tres_alloc")[-1], ("",))
                self.rounds(job(number, **more), count=2)        # it was so short that nobody saw it run
                self.assertEqual(sorted(self.gpus("tres_alloc")[-1][0].split()), sorted(expected.split()))

    def test_the_model_that_a_job_got(self):
        """Slurm says it only while the job runs."""
        asked = {"tres_per_job": "gres/gpu:3", "node_count": n(2)}
        has = {"gres_detail": ["gpu:a30:2(IDX:0,2)", "gpu:a30:1(IDX:0)"]}
        self.rounds(job(1000, "RUNNING", **asked, **has), job(1001, "RUNNING", tres_per_node="gres/gpu:1", gres_detail=["gpu:1(IDX:0)"]))
        for _ in range(2):
            self.rounds(job(1000, **asked), job(1001, tres_per_node="gres/gpu:1"), count=2)
            self.assertEqual(self.gpus("tres_req", "tres_alloc"), [("gres/gpu=3", "gres/gpu=3 gres/gpu:a30=3"), ("gres/gpu=1", "gres/gpu=1")])
            self.assertEqual(self.ask("select tres_alloc from STEPS"), self.ask("select tres_alloc from JOBS"))
            self.new_head()

    def test_a_job_with_gpus_that_never_started(self):
        self.rounds(job(1000, "CANCELLED", nodes="", tres_alloc_str="", tres_per_node="gres/gpu:1"))
        self.assertEqual(self.gpus("tres_req", "tres_alloc"), [("gres/gpu=1", "")])


class Files(Base):
    def test_a_new_head_goes_on(self):
        self.rounds(job(1000), job(1001, "RUNNING"), job(1002, tres_alloc_str="gres/gpu:a30=1", extra="resv=res-7 gang=g"))
        self.new_head()
        self.rounds(job(1001), job(1003, tres_alloc_str="gres/gpu:a30=2", extra="resv=res-7 gang=h"))
        self.assertEqual([i for i, *_ in self.states()], [1000, 1001, 1002, 1003])
        self.assertEqual(self.states()[1], (1001, "COMPLETED", True))
        self.assertEqual(self.ask("select count(*) from STEPS"), [(4,)])
        self.assertEqual(self.ask("select tres_alloc, id_resv from JOBS where id_job > 1001"), [("1001=1", 1), ("1001=2", 1)])
        self.assertEqual(self.ask("select count(*) from c_assoc_table"), [(1,)])

    def test_the_tables_of_another_slurm(self):
        self.rounds(job(1000, comment="old"))
        self.tables = TABLES.replace('"derived_es" text', '"derived_es" text, "brand_new" integer default 5').replace('"licenses" text, ', "")
        self.new_head()
        with mock.patch.object(self.records, "values", lambda job, at, real=self.records.values: {k: v for k, v in real(job, at).items() if k != "licenses"}):
            self.rounds(job(1001))
        self.assertEqual(self.said, [])
        self.assertEqual(self.ask("select derived_es, brand_new from JOBS order by id_job"), [("old", 5), (None, 5)])

    def test_a_broken_file(self):
        for text in (b"", b"x" * 5000, b"SQLite format 3\0" + b"x" * 5000):
            with self.subTest(text[:20]):
                conf.write(self.d + "/jobs.db", text)
                self.new_head()
                self.rounds(job(1000))
                self.assertEqual(self.states(), [(1000, "COMPLETED", True)])
        with open(self.d + "/jobs.db.broken", "rb") as f:
            self.assertEqual(f.read(), text)

    def test_the_directory_cannot_be_written(self):
        self.rounds(job(1000, "RUNNING"))
        with mock.patch.object(records.conf, "write", side_effect=OSError("Disk quota exceeded")):
            self.rounds(job(1000), count=5)
        self.assertEqual(len(self.said), 1)                     # said once
        self.assertIn("Disk quota exceeded", self.said[0])
        self.assertEqual(self.states(), [(1000, "RUNNING", False)])
        self.rounds(job(1000))
        self.assertEqual(self.states(), [(1000, "COMPLETED", True)])

    def test_a_job_that_nobody_understands(self):
        self.rounds({"job_id": 1000})
        self.assertIn("ERROR", self.said[0])

    def test_a_slurm_without_the_plugin(self):
        self.tables = ""
        self.rounds(job(1000), count=3)
        self.assertEqual(len(self.said), 1)
        self.assertFalse(os.path.exists(self.d + "/jobs.db"))

    def test_thirty_days(self):
        self.rounds(job(1000), job(1001, "PENDING"), job(1002, ago=records.KEEP + 5000))
        self.new_head()
        self.rounds(job(1001, "PENDING"))
        self.assertEqual([i for i, *_ in self.states()], [1000, 1001])
        self.time += records.KEEP
        self.rounds(job(1001, "PENDING"))
        self.assertEqual([i for i, *_ in self.states()], [1001])
        self.assertEqual(self.ask("select count(*) from STEPS"), [(0,)])

    def test_the_last_words_of_a_head(self):
        self.rounds(job(1000, "RUNNING"))
        self.time -= 5                                          # too early for the next time
        self.records.round([job(1000)])
        self.assertEqual(self.states(), [(1000, "RUNNING", False)])
        self.records.finish()
        self.assertEqual(self.states(), [(1000, "COMPLETED", True)])


class Used(Base):
    def says(self, name, text):
        conf.write(f"{self.d}/usage/{name}", text)

    def used(self):
        return self.ask("select user_sec, user_usec, sys_sec, tres_usage_in_max, tres_usage_in_tot from STEPS")

    def test_all_pods_of_a_job(self):
        self.says("slurm-1000-t1-0", "1500000 0 1000\n")
        self.says("slurm-1000-t1-1", "2000000 1000000 5000\n")
        self.rounds(job(1000, "RUNNING"), going={"slurm-1000-t1"})
        self.assertEqual(self.used(), [(3, 500000, 1, "1=3000,2=5000", "1=4500,2=6000")])
        self.says("slurm-1000-t1-1", "9000000 1000000 7000\n")
        self.rounds(job(1000), going={"slurm-1000-t1"}, count=2)                            # the last word comes after the end
        self.assertEqual(self.used(), [(10, 500000, 1, "1=10000,2=7000", "1=11500,2=8000")])
        self.assertEqual(len(os.listdir(self.d + "/usage")), 2)
        self.rounds(job(1000), count=2)
        self.assertEqual(os.listdir(self.d + "/usage"), [])
        self.rounds(job(1000), count=2)
        self.assertEqual(self.used()[0][3], "1=10000,2=7000")

    def test_nobody_knows(self):
        """Then it is empty, and not 0."""
        for text in ("", "1 2", "a b c"):
            self.says("slurm-1000-t1-0", text)
            self.rounds(job(1000, "RUNNING"))
            self.assertEqual(self.used(), [(0, 0, 0, "", "")])

    def test_a_pod_without_a_job(self):
        self.says("slurm-999-t1-0", "1 2 3")
        self.rounds(job(1000))
        self.assertTrue(os.listdir(self.d + "/usage"))
        os.utime(self.d + "/usage/slurm-999-t1-0", (1, 1))
        self.rounds(job(1000))
        self.assertEqual(os.listdir(self.d + "/usage"), [])


class Steps(Base):
    """Those that srun starts in a script, as the first pod tells them, and those of a salloc, which slurmctld tells."""
    going = {"slurm-1000-t1"}

    def says(self, text, name="usage/slurm-1000-t1-0.steps"):
        conf.write(f"{self.d}/{name}", text)

    def steps(self):
        names = {v: k for k, v in records.STATES.items()}
        return [(*rest, names[s], bool(e)) for *rest, s, e in self.ask("select id_step, step_name, exit_code, state, time_end from STEPS order by job_db_inx, id_step, step_het_comp")]

    def test_from_the_beginning_to_the_end(self):
        self.says(begins(step_name="it's") + ends()[:30])                                       # the pod is still writing
        self.rounds(job(1000, "RUNNING"), going=self.going)
        self.assertEqual(self.steps(), [(-5, "batch", 0, "RUNNING", False), (0, "it`s", None, "RUNNING", False)])
        self.says(begins(step_name="it's") + ends() + begins(step=1) + ends(step=1, state=5, exit_code=768, tres_usage_in_max="1=5,2=4096"))
        self.rounds(job(1000), going=self.going)
        self.assertEqual(self.steps(), [(-5, "batch", 0, "COMPLETED", True), (0, "it`s", 0, "COMPLETED", True), (1, "s", 768, "FAILED", True)])
        self.assertEqual(self.ask("select tres_alloc, task_cnt, tres_usage_in_max from STEPS where id_step = 1"), [("1=2,2=1024", 2, "1=5,2=4096")])
        self.assertEqual(self.ask("select exit_code, derived_ec from JOBS"), [(0, 768)])
        self.rounds(job(1000, comment="new"), going=self.going)                                 # Slurm still says that it was 0
        self.assertEqual(self.ask("select derived_ec from JOBS"), [(768,)])
        self.assertEqual(self.said, [])

    def test_a_new_head(self):
        self.says(begins() + ends(state=5, exit_code=256) + begins(step=1))
        self.rounds(job(1000, "RUNNING"), going=self.going)
        self.records.finish()
        self.records.db = None
        self.new_head()
        for _ in range(2):
            self.rounds(job(1000, "RUNNING"), going=self.going)
            self.assertEqual([s[3] for s in self.steps()], ["RUNNING", "FAILED", "RUNNING"])
            self.assertEqual(self.ask("select derived_ec from JOBS"), [(256,)])
        self.rounds(job(1000), count=4)                                                         # it is the new head that sees the job end
        self.assertEqual([s[3] for s in self.steps()], ["COMPLETED", "FAILED", "CANCELLED"])

    def test_what_the_end_of_the_job_cuts_off(self):
        for state, expected in (("COMPLETED", "CANCELLED"), ("TIMEOUT", "TIMEOUT"), ("NODE_FAIL", "NODE_FAIL")):
            with self.subTest(state):
                self.setUp()
                self.says(begins())
                self.rounds(job(1000, "RUNNING"), going=self.going)
                self.rounds(job(1000, state), going=self.going, count=5)                        # its pods are still there, and may say more
                self.assertEqual(self.steps()[1][3:], ("RUNNING", False))
                self.rounds(job(1000, state))
                self.assertEqual(self.steps()[1][3:], (expected, True))
                self.says(begins() + ends())                                                    # the pod's last word comes even later
                self.rounds(job(1000, state))
                self.assertEqual(self.steps()[1][3:], ("COMPLETED", True))

    def test_cpu_time_is_counted_once(self):
        """sacct adds up all rows."""
        conf.write(self.d + "/usage/slurm-1000-t1-0", "9000000 2000000 5000\n")
        self.says(begins() + ends(user_sec=6, user_usec=500000, sys_sec=1, sys_usec=0))
        self.rounds(job(1000), going=self.going, count=2)
        self.assertEqual(self.ask("select id_step, user_sec, user_usec, sys_sec, tres_usage_in_tot from STEPS order by id_step"), [(-5, 2, 500000, 1, "1=3500,2=5000"), (0, 6, 500000, 1, "")])
        self.says(begins() + ends(user_sec=60, user_usec=0, sys_sec=0, sys_usec=0))             # never less than nothing
        self.new_head()
        self.rounds(job(1000), going=self.going, count=2)
        self.assertEqual(self.ask("select user_sec, sys_sec from STEPS where id_step = -5"), [(0, 2)])

    def test_the_gpus_of_a_step(self):
        """The plugin adds them to Slurm's text (steps.c). Slurm knows the model only if the step has named it, but the job has only one."""
        said = "cpu=1,gres/gpu=1", "cpu=1,gres/gpu=2,gres/gpu:a30=2", "cpu=1"
        self.says("".join(begins(step=i, tres=t) for i, t in enumerate(said)))
        self.rounds(job(1000, "RUNNING", tres_per_node="gres/gpu:2", gres_detail=["gpu:a30:2(IDX:0-1)"]), going=self.going)
        names = {i: n for i, n in self.ask("select id, name from tres_table where id > 1000")}
        self.assertEqual([{names[int(k)]: v for k, v in (p.split("=") for p in t.split(",")) if int(k) in names} for t, in self.ask("select tres_alloc from STEPS where id_step >= 0 order by id_step")],
                         [{"gpu": "1", "gpu:a30": "1"}, {"gpu": "2", "gpu:a30": "2"}, {}])

    def test_two_models_in_a_job(self):
        self.says(begins(tres="gres/gpu=1"))
        self.rounds(job(1000, "RUNNING", gres_detail=["gpu:a30:1(IDX:0),gpu:a100:1(IDX:1)"]), going=self.going)
        self.assertEqual([len(t.split(",")) for t, in self.ask("select tres_alloc from STEPS where id_step = 0")], [1])

    def test_two_programs_of_one_srun(self):
        self.says(begins(part=0) + begins(part=1) + ends(part=1, state=5, exit_code=512) + ends(part=0))
        self.rounds(job(1000), going=self.going)
        self.assertEqual(self.ask("select step_het_comp, state from STEPS where id_step = 0 order by 1"), [(0, 3), (1, 5)])

    def test_the_shell_of_a_salloc_and_a_typed_srun(self):
        salloc = {"batch_flag": False, "submit_line": "salloc", "name": "interactive"}
        typed = {"batch_flag": False, "submit_line": "srun bash", "name": "bash"}
        self.says(begins(1000) + ends(1000) + begins(1001, step_name="not this") + begins(1001, 1, step_name="inner") + ends(1001, 1), "own")
        self.rounds(job(1000, **salloc), job(1001, "RUNNING", **typed), count=2)
        self.assertEqual([s[:2] for s in self.steps()], [(-6, "interactive"), (0, "s"), (0, "bash"), (1, "inner")])
        self.records.finish()
        self.new_head()
        os.remove(self.d + "/own")                                                              # that was in the old pod
        self.rounds(job(1000, **salloc), job(1001, **typed), count=2)
        self.assertEqual([(s[0], s[3]) for s in self.steps()], [(-6, "COMPLETED"), (0, "COMPLETED"), (0, "COMPLETED"), (1, "COMPLETED")])

    def test_two_runs(self):
        self.says(begins())
        first = job(1000, "RUNNING")
        self.rounds(first, going=self.going)
        self.says(begins(ago=500) + ends(ago=500), "usage/slurm-1000-t2-0.steps")
        self.rounds({**first, "submit_time": n(NOW - 500), "extra": "gang=slurm-1000-t2 serial=2"}, count=5)
        self.assertEqual(self.ask("select time_submit, id_step, s.state, s.time_end > 0 from JOBS j join STEPS s using (job_db_inx) order by 1, 2"),
                         [(NOW - 1000, -5, records.REQUEUED, 1), (NOW - 1000, 0, records.REQUEUED, 1), (NOW - 500, -5, 1, 0), (NOW - 500, 0, 3, 1)])

    def test_a_job_that_the_head_does_not_know_yet(self):
        self.says(begins(1007) + ends(1007), "own")
        self.rounds(job(1000))
        self.assertEqual(len(self.steps()), 1)
        self.rounds(job(1000), job(1007))
        self.assertEqual(len(self.steps()), 3)
        self.says(begins(1007) + ends(1007) + begins(1999), "own")
        self.rounds(job(1000), count=70)
        self.assertEqual(self.records.waiting, [])

    def test_a_damaged_line(self):
        self.says("what is this\n" + begins().replace("id_step=0", "id_step=x") + begins(step=1) + "\n")
        self.rounds(job(1000), going=self.going)
        self.assertEqual([s[0] for s in self.steps()], [-5, 1])
        self.assertEqual(len(self.said), 3)

    def test_the_older_copy_wins_for_a_moment(self):
        self.says(begins() + ends())
        self.rounds(job(1000), going=self.going)
        self.says(begins())
        self.rounds(job(1000), going=self.going)
        self.says(begins() + ends() + begins(step=1) + ends(step=1))
        self.rounds(job(1000), going=self.going)
        self.assertEqual([s[3] for s in self.steps()], ["COMPLETED"] * 3)

    def test_the_files_are_cleaned_up(self):
        self.says(begins() + ends())
        self.rounds(job(1000), going=self.going, count=15)
        self.assertEqual(len(os.listdir(self.d + "/usage")), 1)
        self.rounds(job(1000), count=2)
        self.assertEqual((os.listdir(self.d + "/usage"), self.records.read), ([], {}))
        self.assertEqual(len(self.steps()), 2)


class Pod(unittest.TestCase):
    """What the pod itself says (job/common.sh)."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name
        for name in ("usage", "cg/memory", "cg/cpuacct"):
            os.makedirs(f"{self.d}/{name}")

    def put(self, name, text):
        with open(f"{self.d}/cg/{name}", "w") as f:
            f.write(text)

    def v2(self, user, system, anon, shmem=0):
        self.put("memory.max", "max\n")
        self.put("cpu.stat", f"usage_usec {user + system}\nuser_usec {user}\nsystem_usec {system}\nnr_periods 0\n")
        self.put("memory.stat", f"anon {anon}\nfile 99999999\nkernel 5\nshmem {shmem}\n")

    def run_it(self, text):
        r = subprocess.run(["/bin/bash", "-pc", f"source {JOB}/common.sh; {text}"], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "SLURM_MIO_DATA": self.d, "SLURM_MIO_CGROUP": self.d + "/cg", "SLURM_MIO_USED": self.d + "/used", "SLURM_MIO_STEPS": self.d + "/steps"})
        self.assertEqual(r.stderr, "")
        return r.stdout.strip()

    def told(self):
        files = os.listdir(self.d + "/usage")
        self.assertLessEqual(len(files), 1)
        if not files:
            return None
        with open(f"{self.d}/usage/{files[0]}") as f:
            return f.read().strip()

    def test_only_what_the_job_has_used(self):
        self.v2(5000, 100, 1000)
        self.run_it("tell_use")                                 # no job has begun
        self.assertIsNone(self.told())
        self.run_it("begin_use")
        self.v2(6000, 300, 8000, 500)
        self.run_it("look_at_use")
        self.v2(9000, 400, 2000)
        self.run_it("begin_use; tell_use")                      # a second step does not begin anew
        self.assertEqual(self.told(), "4000 300 8500")

    def test_the_steps(self):
        self.run_it("tell_steps")                               # a job without srun
        self.assertIsNone(self.told())
        self.assertEqual(self.run_it(f"echo one > {self.d}/steps; tell_steps; rm {self.d}/usage/*; tell_steps; ls {self.d}/usage; echo two >> {self.d}/steps; tell_steps"), "")     # copied only when there is more
        self.assertEqual(self.told(), "one\ntwo")
        self.assertRegex(os.listdir(self.d + "/usage")[0], r"\.steps$")

    def test_cgroup_v1(self):
        self.put("memory/memory.limit_in_bytes", "268435456\n")
        self.put("memory/memory.stat", "cache 77\nrss 1\ntotal_cache 7777\ntotal_rss 4000\ntotal_shmem 50\n")
        self.put("cpuacct/cpuacct.stat", "user 150\nsystem 20\n")
        self.assertEqual(self.run_it('used && echo "${used[*]}"'), "1500000 200000 4050")

    def test_not_the_numbers_of_the_machine(self):
        self.put("cpu.stat", "user_usec 5\nsystem_usec 5\n")            # the root of cgroup v2 has these, but no memory.max
        self.put("memory.stat", "anon 5\nshmem 5\n")
        self.assertEqual(self.run_it("used || echo no"), "no")
        self.put("memory/memory.limit_in_bytes", "9223372036854771712\n")
        self.put("memory/memory.stat", "total_rss 4000\n")
        self.put("cpuacct/cpuacct.stat", "user 150\nsystem 20\n")
        self.assertEqual(self.run_it("used || echo no"), "no")
        self.run_it("begin_use; look_at_use; tell_use")
        self.assertIsNone(self.told())


if __name__ == "__main__":
    unittest.main()
