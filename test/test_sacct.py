"""The real sacct on a record that records.py has written: does each option find the right jobs? SQLite understands some of Slurm's queries in
another way than MySQL, and then jobs are missing without a word. So each case here has a job to find and one to leave out.

It needs a tree of Slurm with our plugin: SLURM_TREE=... test/run.sh test_sacct. The build of the image runs it, too (recipe/Dockerfile.head)."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from slurm_mio import conf, records, slurm

TREE = os.environ.get("SLURM_TREE", "")
NOW = int(time.time())
UNSET = {"set": False, "infinite": False, "number": 0}


def n(value):
    return {"set": True, "infinite": False, "number": value}


def status(code=0, sig=0):
    return {"return_code": n(code), "signal": {"id": n(sig) if sig else UNSET}}


def job(number, state="COMPLETED", ago=1000, wait=10, run=100, **more):
    """One job as "scontrol show job --json" tells it. It was submitted "ago" seconds before now."""
    submitted = NOW - ago
    waits = state == "PENDING"
    j = {"job_id": number, "name": "wrap", "job_state": [state], "array_job_id": n(0), "array_task_id": UNSET, "array_task_string": "", "array_max_tasks": n(0),
         "submit_time": n(submitted), "eligible_time": n(submitted), "start_time": n(0 if waits else submitted + wait), "end_time": n(0 if waits else submitted + wait + run),
         "exit_code": status(), "derived_exit_code": status(), "user_id": 1000, "group_id": 1000, "restart_cnt": 0, "priority": n(1), "time_limit": n(60), "cpus": n(1),
         "memory_per_cpu": n(2048), "memory_per_node": UNSET, "node_count": n(1), "tasks": n(1), "nodes": "" if waits else f"slurm-{number}-t1-0", "partition": "batch" if waits else "pods",
         "features": "", "tres_req_str": "cpu=1,mem=2G,node=1,billing=1", "tres_alloc_str": "" if waits else "cpu=1,mem=2G,node=1,billing=1", "comment": "", "admin_comment": " ",
         "extra": f"gang=slurm-{number}-t1 serial=1", "system_comment": "", "submit_line": "sbatch x.sh", "current_working_directory": "/home/u", "standard_input": "/dev/null",
         "standard_output": "slurm-%j.out", "standard_error": "", "licenses": "", "container": "", "batch_flag": True,
         "tres_per_job": "", "tres_per_node": "", "tres_per_task": "", "tres_per_socket": ""}
    j.update(more)
    return j


JOBS = [
    job(1000, name="two words", exit_code=status()),
    job(1001, "FAILED", name="it's", exit_code=status(3), group_id=7, ago=50000),
    job(1002, "TIMEOUT", cpus=n(4), time_limit=n(1), tres_req_str="cpu=4,mem=1.50G,node=1,billing=4", tres_alloc_str="cpu=4,mem=1.50G,node=1,billing=4", tres_per_node="gres/gpu:a30:2",
        memory_per_cpu=UNSET, memory_per_node=n(1536), extra="resv=res-42 gang=slurm-1002-t1 serial=1"),
    job(1003, "NODE_FAIL", admin_comment="Out of memory: the job used more than its 2148Mi"),
    job(1004, "RUNNING", features="own&slurm-1004-t1", time_limit={"set": True, "infinite": True, "number": 0}),
    job(1005, "PENDING", array_job_id=n(1005), array_task_string="3-5%2", array_max_tasks=n(2), extra=""),
    job(1006, array_job_id=n(1005), array_task_id=n(1)),
    job(1007, array_job_id=n(1005), array_task_id=n(2), name="other"),
    job(1008, batch_flag=False, submit_line="srun -n 4 hostname", name="hostname", tasks=n(4), node_count=n(2), nodes="slurm-1008-t1-[0-1]"),
    job(1009, batch_flag=False, submit_line="/opt/slurm-mio/slurm/bin/salloc -n 1", name="interactive"),
    job(1010, "CANCELLED", wait=20, run=0, nodes="", node_count=n(1), tres_alloc_str="", name="never"),
]


STEPS = "".join("\x1f".join(f"{k}={v}" for k, v in {"job": 1000, "submitted": NOW - 1000, "step_het_comp": records.NO_VAL, **said}.items()) + "\n" for said in (
    {"id_step": 0, "time_start": NOW - 990, "time_end": 0, "state": 1, "timelimit": records.INFINITE, "task_cnt": 2, "nodes_alloc": 1, "nodelist": "slurm-1000-t1-0", "step_name": "train", "tres": "cpu=1,mem=2G,node=1",
     "submit_line": "srun -n2 train"},
    {"id_step": 0, "time_end": NOW - 950, "state": 5, "exit_code": 768, "user_sec": 1, "user_usec": 0, "sys_sec": 0, "sys_usec": 0, "tres_usage_in_max": "1=600,2=4194304", "tres_usage_in_ave": "1=500,2=3145728", "tres_usage_in_tot": "1=1000,2=6291456"}))


@unittest.skipUnless(os.path.exists(TREE + "/lib/slurm/accounting_storage_sqlite.so"), "SLURM_TREE names no Slurm with the plugin for sacct")
class Sacct(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        cls.d = d.name
        os.mkdir(cls.d + "/usage")
        for name, text in {"slurm-1000-t1-0": "1500000 500000 1073741824", "slurm-1008-t1-0": "1000000 0 1000000", "slurm-1008-t1-1": "3000000 0 3000000",
                           "slurm-1000-t1-0.steps": STEPS}.items():
            conf.write(f"{cls.d}/usage/{name}", text)
        cluster = {"name": "slurm-mio", "data": cls.d, "user": "u"}
        said = []
        with mock.patch.object(slurm, "PREFIX", TREE):
            cls.records = records.Records(cluster, lambda *w: said.append(w), cls.d + "/local.db", now=lambda: cls.time)
            cls.time = NOW
            again = job(1011, "RUNNING", ago=900, wait=5)
            cls.records.round([*JOBS, again])
            cls.time += 60                                      # it runs a second time, after Kubernetes has ended its pod
            cls.records.round([*JOBS, {**again, "job_state": ["COMPLETED"], "submit_time": n(NOW - 500), "start_time": n(NOW - 400), "end_time": n(NOW - 300), "restart_cnt": 1}])
        if said:
            raise AssertionError(said)
        text = "ClusterName=slurm-mio\nSlurmctldHost=nowhere\nAuthType=auth/slurm\nCredType=cred/slurm\nNodeName=x\nPartitionName=batch Nodes=x\n" + conf.plugin_dir(TREE)
        conf.write(cls.d + "/slurm.conf", text)
        conf.write(cls.d + "/sacct.conf", conf.sacct_conf(text, cluster))
        conf.write(cls.d + "/slurm.key", b"x" * 1024)

    def run_it(self, *words, tool="sacct", zone="UTC"):
        return subprocess.run([f"{TREE}/bin/{tool}", *words], env={"PATH": "/usr/bin:/bin", "SLURM_CONF": self.d + "/slurm.conf", "TZ": zone}, capture_output=True, text=True, timeout=30)

    def lines(self, *words):
        r = self.run_it(*words)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout.splitlines()

    def found(self, *words, since="now-1day"):
        return " ".join(self.lines("-n", "-P", "-X", "-S", since, "-o", "JobID", *words))

    def test_all(self):
        self.assertCountEqual(self.found().split(), [*(str(i) for i in (1000, 1001, 1002, 1003, 1004, 1008, 1009, 1010, 1011)), "1005_1", "1005_2", "1005_[3-5%2]"])

    def test_an_image_without_time_zones(self):
        """The C library leaves an errno when it looks for a file that is not there, and sacct asks for errno after the connection."""
        r = self.run_it("-n", "-P", "-X", "-S", "2025-01-01", "-E", "2039-01-01", "--name=two words", "-o", "JobID", zone=":Nowhere/Never")
        self.assertEqual((r.stdout, r.stderr), ("1000\n", ""))

    def test_which_jobs(self):
        def when(t):
            return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))
        for words, jobs in {
                "-j 1000": "1000", "-j 1000,1002": "1000 1002", "-j 1005_2": "1005_2", "-j 1005_1,1000": "1000 1005_1", "-j 1006": "1005_1",
                "-E now -s F": "1001", "-E now -s OOM,TO": "1002 1003", "-E now -s CA": "1010",
                "-u 1000 -j 1000": "1000", "-g 7": "1001", "-A u -j 1000": "1000", "-A nobody": "", "-r batch -j 1005": "1005_[3-5%2]", "-r nowhere": "",
                "--name=other": "1005_2", "--name=never,other": "1010 1005_2", "-q normal -j 1000,1002": "1000 1002", "-I 4": "1002", "-I 1 -j 1000,1002": "1000", "-I 2-5": "1002", "-i 2": "1008", "-i 2-3": "1008",
                "-k 1": "1002", "-k 1 -K 5": "1002", "-C own&slurm-1004-t1": "1004", "-W none": "", "-F SchedBackfill": "", "-x 1 -j 1000": "1000", "-x 2": "",
                f"-S {when(NOW - 51000)} -E {when(NOW - 40000)}": "1001"}.items():
            with self.subTest(words):
                self.assertCountEqual(self.found(*words.split(" ")).split(), jobs.split())
        for name, jobs in {"two words": "1000", "it's": "1001"}.items():
            self.assertEqual(self.found("--name=" + name), jobs)
        # With -s sacct finds a job that was in this state at any time between -S and -E, and without -E only at -S. So these have run, or waited, before
        self.assertEqual(self.found("-s", "R", "-j", "1004", since="now"), "1004")
        self.assertEqual(self.found("-s", "PD", "-j", "1004,1005", since="now"), "1005_[3-5%2]")

    def test_what_it_says(self):
        for number, columns, expected in (
                ("1000", "JobName,State,ExitCode,Elapsed,Partition,QOS,User,Account,NNodes,NodeList", "two words|COMPLETED|0:0|00:01:40|pods|normal|u|u|1|slurm-1000-t1-0"),
                ("1002", "State,AllocCPUS,ReqMem,Timelimit,QOS,Reservation,AllocTRES", "TIMEOUT|4|1.50G|00:01:00|normal|res-42|billing=4,cpu=4,gres/gpu:a30=2,gres/gpu=2,mem=1.50G,node=1"),
                ("1002", "ReqTRES", "billing=4,cpu=4,gres/gpu:a30=2,gres/gpu=2,mem=1.50G,node=1"),
                ("1001", "State,ExitCode,JobName", "FAILED|3:0|it`s"),
                ("1003", "State,ExitCode,AdminComment", "OUT_OF_MEMORY|0:125|Out of memory: the job used more than its 2148Mi"),
                ("1004", "State,End,Timelimit,Constraints", "RUNNING|Unknown|UNLIMITED|own&slurm-1004-t1"),
                ("1010", "State,Start,WorkDir,SubmitLine", f"CANCELLED|{time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(NOW - 980))}|/home/u|sbatch x.sh"),
                ("1000", "ReqMem,ReqCPUS,StdOut", "2G|1|slurm-%j.out")):
            with self.subTest(number=number, columns=columns):
                self.assertEqual(self.lines("-n", "-P", "-X", "-j", number, "-o", columns), [expected])

    def test_steps_and_what_they_used(self):
        self.assertEqual(self.lines("-n", "-P", "-j", "1000", "-o", "JobID,State,MaxRSS,TotalCPU,UserCPU,SystemCPU,NTasks"),
                         ["1000|COMPLETED||00:00:02|00:01.500|00:00.500|", "1000.batch|COMPLETED|1G|00:00:01|00:00.500|00:00.500|1", "1000.0|FAILED|4M|00:00:01|00:00:01|00:00:00|2"])
        self.assertEqual(self.lines("-n", "-P", "-j", "1000.0", "-o", "JobID,JobName,ExitCode,Elapsed,AveRSS,ReqTRES,AllocTRES,SubmitLine"), ["1000.0|train|3:0|00:00:40|3M||cpu=1,mem=2G,node=1|srun -n2 train"])
        self.assertEqual(self.lines("-n", "-P", "-X", "-j", "1000", "-o", "ExitCode,DerivedExitCode"), ["0:0|3:0"])
        self.assertEqual(self.lines("-n", "-P", "-j", "1000.batch", "-o", "JobID"), ["1000.batch"])
        self.assertEqual(self.lines("-n", "-P", "-j", "1008", "-o", "JobID,JobName,TotalCPU,TRESUsageInMax,TRESUsageInTot%80,NTasks")[1],
                         "1008.0|hostname|00:00:04|cpu=00:00:03,mem=3000000|cpu=00:00:04,mem=4000000|4")
        self.assertEqual(self.lines("-n", "-P", "-j", "1009", "-o", "JobID"), ["1009", "1009.interactive"])

    def test_a_job_that_ran_twice(self):
        self.assertEqual(self.lines("-n", "-P", "-X", "-j", "1011", "-o", "State,Restarts"), ["COMPLETED|1"])
        self.assertEqual(self.lines("-n", "-P", "-X", "-D", "-j", "1011", "-o", "State,Restarts"), ["REQUEUED|0", "COMPLETED|1"])

    def test_as_the_programs_call_it(self):
        since = time.strftime("%Y-%m-%dT%H:%M", time.gmtime(NOW - 2000))
        self.assertEqual(self.lines("-X", "--parsable2", "--clusters", "all", "--noheader", "--format=JobIdRaw,State", "--starttime", since, "--endtime", "now", "--name", "other"), ["1007|COMPLETED"])   # Snakemake
        self.assertEqual(self.lines("-o", "JobID,State,NodeList", "--parsable2", "-j", "1000", "-j", "1005_2")[1:],
                         ["1000|COMPLETED|slurm-1000-t1-0", "1000.batch|COMPLETED|slurm-1000-t1-0", "1000.0|FAILED|slurm-1000-t1-0", "1005_2|COMPLETED|slurm-1007-t1-0", "1005_2.batch|COMPLETED|slurm-1007-t1-0"])       # submitit
        answer = json.loads("\n".join(self.lines("--json", "-j", "1002")))["jobs"]
        self.assertEqual([(j["job_id"], j["state"]["current"]) for j in answer], [(1002, ["TIMEOUT"])])
        self.assertTrue(self.lines("-j", "1000", "--long"))

    def test_json_names_the_resources(self):
        """The writer of JSON looks the names up over the connection of the plugin. Without one it only warns, and leaves them empty."""
        for version in "", "=v0.0.45", "=v0.0.44":
            with self.subTest(version):
                answer = json.loads("\n".join(self.lines("--json" + version, "-j", "1000,1002")))
                self.assertEqual((answer["warnings"], answer["errors"]), ([], []))
                first, second = sorted(answer["jobs"], key=lambda j: j["job_id"])
                self.assertEqual((first["qos"], second["qos"]), ("normal", "normal"))
                for which in "requested", "allocated":
                    self.assertEqual({(t["type"], t["name"], t["count"]) for t in second["tres"][which]},
                                     {("cpu", "", 4), ("mem", "", 1536), ("node", "", 1), ("billing", "", 4), ("gres", "gpu", 2), ("gres", "gpu:a30", 2)})
                self.assertEqual([(t["type"], t["count"]) for t in first["steps"][0]["tres"]["requested"]["total"]], [("cpu", 1000), ("mem", 1 << 30)])      # the other second is that of its step

    def test_units(self):
        self.assertIn("4G", self.lines("-n", "-P", "-X", "-j", "1000", "-o", "ReqMem", "--units=G")[0].replace("2G", "4G"))

    def test_seff(self):
        out = self.run_it("1008", tool="seff").stdout
        for line in ("State: COMPLETED (exit code 0)", "Nodes: 2", "CPU Utilized: 00:00:04", "CPU Efficiency: 4.00% of 00:01:40 core-walltime", "Memory Utilized: 3.81 MB (all pods together)", "Memory Efficiency: 0.18% of 2.00 GB"):
            self.assertIn(line + "\n", out)
        self.assertIn("Memory Efficiency: 50.00% of 2.00 GB\n", self.run_it("1000", tool="seff").stdout)
        self.assertEqual(self.run_it("1000", tool="seff").stdout.count("A shorter peak may be missing"), 1)
        self.assertNotIn("A shorter peak", self.run_it("1001", tool="seff").stdout)              # nothing is known of its memory
        self.assertIn("What it has used is not known\n", self.run_it("1001", tool="seff").stdout)
        self.assertIn("The job has not started yet\n", self.run_it("1005", tool="seff").stdout)
        for words, code in ((["77"], 1), ([], 2), (["x"], 2)):
            self.assertEqual(self.run_it(*words, tool="seff").returncode, code)

    def test_what_is_not_there(self):
        """An error, and not a list that looks as if there were no such job."""
        for words in ("-N x", "-B -j 1000", "--env-vars -j 1000", "-M other"):
            r = self.run_it(*words.split())
            self.assertEqual(r.returncode, 1, words)
            self.assertNotIn("COMPLETED", r.stdout)
            self.assertIn("here", r.stderr)

    def test_no_accounts(self):
        """Slurm's own programs say that no "supported accounting_storage plugin" runs, which tells nobody that all is well."""
        for tool, words in ("sacctmgr", "show assoc format=account,user"), ("sreport", "cluster utilization"):
            r = self.run_it(*words.split(), tool=tool)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"{tool}: error: there are no accounts here, and no job needs one. sacct and seff show your jobs\n"))

    def test_no_file(self):
        os.rename(self.d + "/jobs.db", self.d + "/away.db")
        self.addCleanup(os.rename, self.d + "/away.db", self.d + "/jobs.db")
        r = self.run_it()
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot read the list of your jobs", r.stderr)


if __name__ == "__main__":
    unittest.main()
