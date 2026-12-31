"""The record of the user's jobs, which sacct and seff read.

It is an SQLite file with the tables of Slurm's own database, because Slurm's
sacct reads it with its own queries (recipe/sacct). The tables come from the
source of the Slurm that is in use.

The broker looks at all jobs in each round. What has changed goes into a file on
the disk of this pod, and from there the whole file into the user's directory: a
new one, then a rename. So nobody needs SQLite's locks, which do not work on every NFS.

Nothing here may stop the pods of a job. Slurm keeps an ended job for four hours,
so what could not be written is written later, perhaps by the next head.
"""
import contextlib
import os
import re
import sqlite3
import time
import urllib.parse

from . import conf, slurm
from .shape import MODEL, gpus, number

KEEP = 30 * 86400           # seconds after the end of a job
PRUNE_EVERY = 86400
PUBLISH_EVERY = 3           # at least. A large file goes out less often, so that this takes no more than a small part of the time
USAGE_EVERY = 3             # between two looks at what the pods say of their jobs
GONE = 300                  # for a job to be unknown to Slurm before its record is closed
STALE = 86400               # for the word of a pod whose job nobody knows

# Numbers of Slurm (slurm.h)
STATES = {"PENDING": 0, "RUNNING": 1, "SUSPENDED": 2, "COMPLETED": 3, "CANCELLED": 4, "FAILED": 5, "TIMEOUT": 6, "NODE_FAIL": 7, "PREEMPTED": 8, "BOOT_FAIL": 9, "DEADLINE": 10, "OUT_OF_MEMORY": 11}
REQUEUED = 0x400
NO_VAL, INFINITE = 0xfffffffe, 0xffffffff
BATCH, INTERACTIVE = -5, -6                                     # the steps "batch" and "interactive"
TRES = {"cpu": 1, "mem": 2, "energy": 3, "node": 4, "billing": 5, "fs/disk": 6, "vmem": 7, "pages": 8, "pids": 9}
OUR_TRES = 1001                                                 # and up: the GPUs
QOS = {"normal": 1, "low": 2}                                   # and in recipe/sacct/plugin.c
MEMORY = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1 << 20, "P": 1 << 30}
STEP_NUMBERS = {"time_start", "time_end", "state", "exit_code", "timelimit", "task_cnt", "task_dist", "nodes_alloc", "user_sec", "user_usec", "sys_sec", "sys_usec"}
STEP_TEXTS = {"nodelist", "step_name", "cwd", "std_err", "std_in", "std_out", "submit_line"}
OUT_OF_MEMORY = 125                                             # what Slurm shows for it: 0:125


def tables():
    """Of the Slurm in use, or nothing if it has none."""
    with contextlib.suppress(FileNotFoundError), open(slurm.PREFIX + "/share/sacct/tables.sql") as f:
        return f.read()
    return ""


def clean(text):
    """As Slurm keeps names: sacct --name asks for them like this."""
    return (text or "").replace("'", "`").replace('"', "`")


def minutes(limit):
    return INFINITE if limit.get("infinite") else number(limit) if limit.get("set") else NO_VAL


def exit_status(code):
    return number(code["return_code"]) << 8 | number(code["signal"]["id"])


def last_job(path):
    """The highest number of a job in the file, for a head that begins with an empty queue. 0 if there is none, or if the file cannot be read."""
    try:
        with contextlib.closing(sqlite3.connect(f"file:{urllib.parse.quote(path)}?immutable=1", uri=True)) as db:
            names = [n for n, in db.execute("select name from sqlite_master where type = 'table'") if n.endswith("_job_table")]
            return max([db.execute(f'select max(id_job) from "{n}"').fetchone()[0] or 0 for n in names], default=0)
    except sqlite3.Error:
        return 0


class Records:
    def __init__(self, cluster, log, local, now=time.time, steps=None):
        self.cluster, self.log, self.now, self.local, self.path = cluster, log, now, local, cluster["data"] + "/jobs.db"
        self.usage = cluster["data"] + "/usage"
        self.own_steps = steps                                  # the file of slurmctld in this container
        self.db = None
        self.rows, self.steps = {}, {}                          # what the file has of the jobs that Slurm still knows: by job and run
        self.open, self.gangs = {}, {}                          # the row of each job that has not ended, and of each gang
        self.sruns, self.running = {}, {}                       # the steps that srun has started, by row, and the rows in which some have not ended
        self.derived = {}                                       # the highest exit code of them, by row
        self.read, self.waiting = {}, []                        # how far each file of steps was read, and lines whose job is not known yet
        self.ended = {}                                         # what Slurm said last of jobs that have ended
        self.over = {}                                          # when a run ended whose job runs again, by row
        self.missing = {}                                       # jobs that Slurm does not know, since when
        self.dirty, self.published, self.cost = False, 0, 0
        self.pruned = self.looked = 0
        self.trouble = ""

    # ------------------------------------------------------------ the file
    def start(self):
        """Take over what the last head has written, into new tables: this Slurm may have others than the last one."""
        text = tables()
        if not text:
            self.log("no records for sacct: this Slurm has no share/sacct/tables.sql")
            return False
        self.prefix = self.cluster["name"].replace('"', "")
        for name in (self.local, self.local + ".old", self.local + "-journal"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(name)
        self.connect(text)
        try:
            with open(self.path, "rb") as f:
                before = f.read()
        except FileNotFoundError:
            before = b""
        if before:
            conf.write(self.local + ".old", before)
            try:
                self.take_over()
            except sqlite3.Error as e:                          # a new record is better than none, and the old one stays there for a repair
                self.log("the record of the jobs cannot be read:", e, "- kept as", self.path + ".broken")
                os.replace(self.path, self.path + ".broken")
                self.db.close()
                os.remove(self.local)
                self.connect(text)
            os.remove(self.local + ".old")
        self.index()
        self.prune()
        self.dirty = True
        return True

    def connect(self, text):
        self.db = sqlite3.connect(self.local, isolation_level=None)
        self.db.execute("pragma journal_mode=memory")           # a crash costs only this copy
        self.db.execute("pragma synchronous=off")
        self.db.executescript(text.replace("@", self.prefix))
        self.db.executescript(f"""create unique index one_row on {self.table('job')} (job_db_inx); create index by_job on {self.table('job')} (id_job);
            create index by_array on {self.table('job')} (id_array_job); create unique index one_step on {self.table('step')} (job_db_inx, id_step, step_het_comp)""")
        self.insert("assoc", id_assoc=1, user=self.cluster["user"], acct=self.cluster["user"], lineage=f"/{self.cluster['user']}/0-{self.cluster['user']}/")
        for kind, n in TRES.items():
            self.db.execute("insert into tres_table (id, type, name) values (?, ?, ?)", (n, *(kind.split("/") + [""])[:2]))

    def table(self, name):
        return f'"{self.prefix}_{name}_table"'

    def columns(self, table, schema="main"):
        return [r[1] for r in self.db.execute(f"pragma {schema}.table_info({table})")]

    def take_over(self):
        self.db.execute("attach ? as old", (self.local + ".old",))
        try:
            self.db.execute("begin")
            for table, only in ((self.table("job"), "1"), (self.table("step"), "1"), (self.table("resv"), "1"), ("tres_table", f"id >= {OUR_TRES}")):
                both = ", ".join(f'"{c}"' for c in self.columns(table) if c in self.columns(table, "old"))
                if not both:
                    raise sqlite3.DatabaseError(f"it has no table {table}")
                self.db.execute(f"insert into main.{table} ({both}) select {both} from old.{table} where {only}")
            self.db.execute("commit")
        finally:
            if self.db.in_transaction:
                self.db.execute("rollback")
            self.db.execute("detach old")

    def index(self):
        """What the file has, for the comparison with what Slurm says."""
        self.db.row_factory = sqlite3.Row
        self.rows, self.open, self.gangs, self.steps, self.sruns = {}, {}, {}, {}, {}
        self.derived = dict(map(tuple, self.db.execute(f"select job_db_inx, max(exit_code) from {self.table('step')} where id_step >= 0 and exit_code > 0 group by job_db_inx")))
        for row in self.db.execute(f"select * from {self.table('job')} where time_end = 0 or time_end > ?", (self.now() - 2 * 86400,)):
            self.know(dict(row))
        unfinished = {n for n, in self.db.execute(f"select distinct job_db_inx from {self.table('step')} where id_step >= 0 and time_end = 0")}
        self.running = {r["job_db_inx"]: r for r in self.rows.values() if r["job_db_inx"] in unfinished}
        self.tres = {(f"{t}/{n}" if n else t): i for i, t, n in self.db.execute("select id, type, name from tres_table")}
        self.resv = {n: i for i, n in self.db.execute(f"select id_resv, resv_name from {self.table('resv')}")}

    def know(self, row):
        self.rows[row["id_job"], row["time_submit"]] = row
        if row["time_end"]:
            self.open.pop(row["job_db_inx"], None)
        else:
            self.open[row["job_db_inx"]] = row
        if found := re.search(r"\bgang=([\w.-]*\w)", row["extra"] or ""):
            self.gangs[found[1]] = row

    def insert(self, name, **values):
        self.db.execute(f"insert or replace into {self.table(name)} ({', '.join(values)}) values ({', '.join('?' * len(values))})", list(values.values()))
        self.dirty = True

    def write_job(self, row, new):
        """Only what has changed is written."""
        changed = {k: v for k, v in new.items() if row.get(k) != v}
        if changed and "job_db_inx" in row:
            self.db.execute(f"update {self.table('job')} set {', '.join(k + ' = ?' for k in changed)} where job_db_inx = ?", [*changed.values(), row["job_db_inx"]])
        elif changed:
            row_number = new.get("sluid") or 0                     # Slurm takes its number of the run for the row, too: sacct shows this one as SLUID
            if not row_number or self.db.execute(f"select 1 from {self.table('job')} where job_db_inx = ?", (row_number,)).fetchone():
                row_number = self.db.execute(f"select coalesce(max(job_db_inx), 0) + 1 from {self.table('job')}").fetchone()[0]
            row["job_db_inx"] = row_number
            self.insert("job", job_db_inx=row_number, **new)
        row.update(new)
        self.dirty |= bool(changed)
        self.know(row)

    # ------------------------------------------------------------ one round
    def round(self, jobs, going=()):
        """"jobs" is Slurm's answer, and "going" the gangs whose pods may still say something. Never raises: the pods must not depend on it."""
        try:
            if self.db is None and not self.start():
                self.db = False
            if self.db is False:
                return
            now, known = self.now(), set()
            for job in jobs:
                self.job(job)
                known.add(job["job_id"])
            self.forgotten(known, now)
            if now - self.looked >= USAGE_EVERY:
                self.looked = now
                self.look_at_pods(going, now)
            if now - self.pruned >= PRUNE_EVERY:
                self.prune()
            if self.dirty and now - self.published >= max(PUBLISH_EVERY, 20 * self.cost):
                self.publish()
            self.trouble = ""
        except Exception as e:                                  # NFS, a full quota, a strange job
            if str(e) != self.trouble:
                self.log("ERROR in the records for sacct:", type(e).__name__, e, "line", e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else "?")
            self.trouble = str(e)

    def finish(self):
        """The head ends. What is not written now the next one writes."""
        if self.db and self.dirty:
            try:
                self.publish()
            except OSError as e:
                self.log("the last records for sacct were not written:", e)
        if self.db:
            self.db.close()

    def publish(self):
        """Put the whole file where everybody sees it."""
        begun = time.monotonic()
        self.published = self.now()                             # after a failure, too, it waits before the next try
        with open(self.local, "rb") as f:                       # no transaction is open, so it is complete
            conf.write(self.path, f.read())
        self.dirty, self.cost = False, time.monotonic() - begun

    def prune(self):
        self.pruned, old = self.now(), self.now() - KEEP
        gone = self.db.execute(f"delete from {self.table('job')} where time_end > 0 and time_end < ?", (old,)).rowcount
        if gone:
            self.db.execute(f"delete from {self.table('step')} where job_db_inx not in (select job_db_inx from {self.table('job')})")
            self.db.execute("vacuum")
            self.dirty = True
            self.log(f"{gone} jobs older than {KEEP // 86400} days have left the records")
        self.rows = {k: r for k, r in self.rows.items() if not r["time_end"] or r["time_end"] > self.now() - 2 * 86400}
        self.gangs = {g: r for g, r in self.gangs.items() if (r["id_job"], r["time_submit"]) in self.rows}
        self.ended = {k: v for k, v in self.ended.items() if k in self.rows}
        kept = {r["job_db_inx"] for r in self.rows.values()}
        self.steps, self.sruns, self.derived = [{k: s for k, s in d.items() if k in kept} for d in (self.steps, self.sruns, self.derived)]

    # ------------------------------------------------------------ a job
    def job(self, job):
        key = job["job_id"], number(job["submit_time"])
        row = self.rows.get(key)
        can_change = job["job_state"], job["admin_comment"], job["comment"], job["extra"]       # of one that has ended. Slurm names it for four hours, in each round
        if row and row["time_end"] and self.ended.get(key) == can_change:
            return
        if row and row["time_start"] and "PENDING" in job["job_state"]:
            # It will run again, but the pods of this run are still ending. Until they are gone Slurm shows the old time of submission, and as the start only a guess
            self.over.setdefault(row["job_db_inx"], int(self.now()))
            return
        if row is None:                                         # a job that runs again has a later time of submission, and gets a row of its own
            for other in [r for r in self.open.values() if r["id_job"] == job["job_id"]]:
                self.ran_before(other, job, key[1])
            row = {}
        if row.get("time_end") and not number(job["end_time"]):
            return
        new = self.values(job, key[1])
        new["derived_ec"] = max(new["derived_ec"], self.derived.get(row.get("job_db_inx"), 0))      # slurmctld does not know the steps in a script
        self.write_job(row, new)
        if row["time_end"]:
            self.ended[key] = can_change
        if row["time_start"] and job["nodes"]:                  # one that was cancelled before has a start, too
            self.step(row, job)

    def values(self, job, submitted):
        states = set(job["job_state"])
        state = next((n for name, n in STATES.items() if name in states), 0)
        ended = state > STATES["SUSPENDED"]
        marks = dict(re.findall(r"(\w+)=(\S*)", job["extra"] or ""))
        array = number(job["array_job_id"])
        code, comment = exit_status(job["exit_code"]), (job["admin_comment"] or "").strip()
        if state == STATES["NODE_FAIL"] and comment.startswith("Out of memory"):
            # Snakemake takes NODE_FAIL for a bad machine, and avoids it. This tells it, and the user, to look at the memory
            state, code = STATES["OUT_OF_MEMORY"], OUT_OF_MEMORY
        rest = job["array_task_string"] or ""
        return {
            "id_job": job["job_id"], "time_submit": submitted, "job_name": clean(job["name"]), "state": state, "exit_code": code, "derived_ec": exit_status(job["derived_exit_code"]),
            "sluid": self.sluid(job), "id_assoc": 1, "account": self.cluster["user"], "id_user": job["user_id"], "id_group": job["group_id"],
            "id_array_job": array, "id_array_task": number(job["array_task_id"]) if job["array_task_id"]["set"] and not rest else NO_VAL,
            "array_task_str": rest or None, "array_task_pending": 0 if ended else count(rest), "array_max_tasks": number(job["array_max_tasks"]),
            "het_job_offset": NO_VAL, "restart_cnt": job["restart_cnt"], "priority": number(job["priority"]),
            "time_eligible": number(job["eligible_time"]),
            "time_start": number(job["start_time"]) if state else 0,        # of one that waits Slurm says only when it might start
            "time_end": number(job["end_time"]) if ended else 0,            # and of one that runs, when its time is up
            "timelimit": minutes(job["time_limit"]), "cpus_req": number(job["cpus"]), "mem_req": requested_memory(job),
            "nodes_alloc": number(job["node_count"]) if state else 0, "nodelist": job["nodes"] or "None assigned",
            "partition": job["partition"], "constraints": job["features"] or "", "id_qos": QOS.get(marks.get("prio"), 1), "id_resv": self.reservation(marks.get("resv"), submitted),
            "tres_req": self.tres_text(with_gpus(job["tres_req_str"], asked_gpus(job))), "tres_alloc": self.allocated(job, submitted) if state else "",
            "derived_es": job["comment"] or None, "admin_comment": comment or None, "extra": job["extra"] or None, "system_comment": job["system_comment"] or None,
            "submit_line": job["submit_line"] or None, "work_dir": job["current_working_directory"] or "",
            "std_in": job["standard_input"] or "", "std_out": job["standard_output"] or "", "std_err": job["standard_error"] or "",
            "licenses": job["licenses"] or None, "container": job["container"] or None,
        }

    def sluid(self, job):
        """Slurm's own number for one run of a job, from the text that it shows."""
        text, value = (job.get("step_id") or {}).get("sluid") or "", 0
        for c in text[1:]:
            value = value << 5 | "0123456789ABCDEFGHJKMNPQRSTVWXYZ".find(c)
        return value if 0 < value < 1 << 63 else 0

    def allocated(self, job, submitted):
        """What the job has or had. Slurm names the GPUs only while it runs, so after that they are those that the row has."""
        text, has = job["tres_alloc_str"], {}
        if not text or "gres/gpu" in text:                      # it has never started, or Slurm has begun to count them
            return self.tres_text(text)
        for kind, amount in re.findall(r"\bgpu(?::([^:,(]+))?:(\d+)(?=[(,]|$)", ",".join(job.get("gres_detail") or [])):    # gpu:a30:2(IDX:0-1), one text for each node
            has[kind] = has.get(kind, 0) + int(amount)
        if not has:
            names = {i: name for name, i in self.tres.items() if name.startswith("gres/")}
            before = (self.rows.get((job["job_id"], submitted)) or {}).get("tres_alloc") or ""
            if known := [f"{names[int(i)]}={v}" for i, v in re.findall(r"(\d+)=(\d+)", before) if int(i) in names]:
                return self.tres_text(",".join([text, *known]))
            has = asked_gpus(job)                               # it has come and gone between two rounds, or without a head
        return self.tres_text(with_gpus(text, has))

    def tres_text(self, text):
        """From cpu=2,mem=1.50G,gres/gpu:a30=1 to the numbers in Slurm's database: 1=2,2=1536,1002=1."""
        found = {}
        for part in filter(None, (text or "").split(",")):
            name, _, amount = part.rpartition("=")
            if name not in self.tres:
                n = max(OUR_TRES - 1, *self.tres.values()) + 1
                kind, _, rest = name.partition("/")
                self.db.execute("insert into tres_table (id, type, name) values (?, ?, ?)", (n, kind, rest))
                self.tres[name] = n
                self.dirty = True
            unit = MEMORY.get(amount[-1:], None)
            found[self.tres[name]] = round(float(amount[:-1]) * unit) if unit else round(float(amount))
        return ",".join(f"{n}={v}" for n, v in sorted(found.items()))

    def reservation(self, name, since):
        """The booking of the GPUs that the job named, for the column Reservation."""
        if not name:
            return 0
        if name not in self.resv:
            self.resv[name] = max(self.resv.values(), default=0) + 1
            self.insert("resv", id_resv=self.resv[name], resv_name=clean(name), time_start=1)
        return self.resv[name]

    def ran_before(self, row, job, again):
        """The run before this one. Slurm has already forgotten how it ended, but the broker has said why."""
        out_of_memory = "out of memory" in (job["admin_comment"] or "").lower()
        state, code = (STATES["OUT_OF_MEMORY"], OUT_OF_MEMORY) if out_of_memory else (REQUEUED, 0)
        self.close(row, state, code, self.over.pop(row["job_db_inx"], again))

    def close(self, row, state, code, at, **more):
        self.write_job(row, {"state": state, "exit_code": code, "time_end": max(at, row["time_start"]), **more})
        for step in self.steps.get(row["job_db_inx"], {}).values():
            self.write_step(row, step["id_step"], state=state, exit_code=code, time_end=row["time_end"])

    def forgotten(self, known, now):
        """Jobs that had not ended, and that Slurm does not know any more: its state was lost, or there was no head for some hours when they ended.
        A slurmctld that is just starting may say that there are none, so this has to last."""
        for n, row in list(self.open.items()):
            if row["id_job"] in known:
                self.missing.pop(n, None)
            elif now - self.missing.setdefault(n, now) > GONE:
                del self.missing[n]
                self.close(row, STATES["NODE_FAIL"], 0, int(now), admin_comment="Slurm does not know this job any more, nor how it ended")

    # ------------------------------------------------------------ the step of a job, with what it has used
    def step(self, row, job=None):
        """One row for the whole job: "batch", "interactive" or, of a typed srun, 0. Those that srun starts in it have rows of their own (srun)."""
        kept = self.steps.get(row["job_db_inx"])
        if not kept:
            batch = job["batch_flag"] if job else True
            interactive = re.match(r"(\S*/)?salloc(\s|$)", (job or {}).get("submit_line") or "")
            n, name = (BATCH, "batch") if batch else (INTERACTIVE, "interactive") if interactive else (0, row["job_name"])
            found = self.db.execute(f"select * from {self.table('step')} where job_db_inx = ? order by id_step", (row["job_db_inx"],)).fetchone()
            kept = self.steps[row["job_db_inx"]] = {(found["id_step"] if found else n): dict(found) if found else {"id_step": n, "step_name": name, "new": True}}
        n, = kept
        # Slurm says how many tasks a job may have, and of a batch script it is always one that is started
        self.write_step(row, n, nodelist=row["nodelist"], nodes_alloc=row["nodes_alloc"], state=row["state"], exit_code=row["exit_code"], task_cnt=1 if n else max(1, number(job["tasks"]) if job else 1),
                        time_start=row["time_start"], time_end=row["time_end"], timelimit=row["timelimit"], tres_alloc=row["tres_alloc"], submit_line=row["submit_line"])

    def write_step(self, row, n, **new):
        step = self.steps[row["job_db_inx"]][n]
        changed = {k: v for k, v in new.items() if step.get(k) != v}
        if step.pop("new", None):
            self.insert("step", job_db_inx=row["job_db_inx"], id_step=n, step_name=step["step_name"], step_het_comp=NO_VAL, **new)
        elif changed:
            self.change_step(row, n, NO_VAL, changed)
        step.update(new)

    def change_step(self, row, n, part, changed):
        self.db.execute(f"update {self.table('step')} set {', '.join(k + ' = ?' for k in changed)} where job_db_inx = ? and id_step = ? and step_het_comp = ?", [*changed.values(), row["job_db_inx"], n, part])
        self.dirty = True

    # ------------------------------------------------------------ the steps that srun starts in a script or in the shell of a salloc
    def read_steps(self, path):
        """What Slurm's plugin has written there (recipe/sacct/steps.c): a line when a step begins, and one when it ends. The file only grows. A pod
        replaces its copy whole, but two of its programs may do so in the wrong order, and then it is shorter for a moment."""
        try:
            with open(path, "rb") as f:
                f.seek(self.read.get(path, 0))
                data = f.read()
        except OSError:                                         # not there yet, or replaced just now
            return
        data = data[:data.rfind(b"\n") + 1]                     # the last line may not be complete
        self.read[path] = self.read.get(path, 0) + len(data)
        for line in data.decode(errors="replace").split("\n")[:-1]:
            self.waiting.append((self.now(), dict(part.partition("=")[::2] for part in line.split("\x1f"))))

    def take_steps(self, going, now):
        lines, self.waiting = self.waiting, []
        for since, said in lines:
            try:
                row = self.rows.get((int(said["job"]), int(said["submitted"])))
                if row and row.get("job_db_inx") in self.steps:
                    self.srun(row, int(said["id_step"]), int(said["step_het_comp"]), said)
                elif now - since < GONE:                        # the head has not heard of the job yet
                    self.waiting.append((since, said))
            except (KeyError, ValueError):                      # a line that is damaged. The others still count
                self.log("a step for sacct cannot be read:", said)
        for n, row in list(self.running.items()):               # what the end of the job has cut off, with nobody left to say so
            if row["time_end"] and now - row["time_end"] > 15 and not (set(re.findall(r"\bgang=(\S+)", row["extra"] or "")) & set(going)):
                state = STATES["CANCELLED"] if row["state"] in (STATES["COMPLETED"], STATES["FAILED"]) else row["state"]
                for (step, part), kept in self.sruns_of(row).items():
                    if not kept["time_end"]:
                        self.change_srun(row, step, part, {"state": state, "time_end": max(row["time_end"], kept["time_start"])})
                self.running.pop(n, None)

    def sruns_of(self, row):
        n = row["job_db_inx"]
        if n not in self.sruns:
            main, = self.steps.get(n) or (None,)
            self.sruns[n] = {(s["id_step"], s["step_het_comp"]): dict(s) for s in self.db.execute(f"select * from {self.table('step')} where job_db_inx = ? and id_step >= 0", (n,)) if s["id_step"] != main}
        return self.sruns[n]

    def with_model(self, text, row):
        """Slurm knows no model of the GPUs of a step that has not named one. If the job has only one, it is that."""
        step, job = (dict(re.findall(r"(\d+)=(\d+)", t or "")) for t in (text, row["tres_alloc"]))
        total, models = str(self.tres.get("gres/gpu")), {str(i) for name, i in self.tres.items() if name.startswith("gres/gpu:")}
        found = models & set(job)
        if total not in step or len(found) != 1 or models & set(step):
            return text
        return f"{text},{found.pop()}={step[total]}"

    def srun(self, row, n, part, said):
        main, = self.steps[row["job_db_inx"]]
        if n == main:                                           # a typed srun: its row is that of the job
            return
        new = {k: int(v) for k, v in said.items() if k in STEP_NUMBERS} | {k: v for k, v in said.items() if k in STEP_TEXTS or k.startswith("tres_usage_")}
        if "step_name" in new:
            new["step_name"] = clean(new["step_name"])
        if "tres" in said:
            new["tres_alloc"] = self.with_model(self.tres_text(said["tres"]), row)
        steps = self.sruns_of(row)
        if (n, part) not in steps:
            if "time_start" not in new:                         # Slurm, too, forgets the end of a step that has not begun
                return
            steps[n, part] = {}
            self.insert("step", job_db_inx=row["job_db_inx"], id_step=n, step_het_comp=part, **new)
            steps[n, part].update(new)
        else:
            if "time_start" in new and steps[n, part]["time_end"]:      # a new head reads the file from the beginning
                return
            self.change_srun(row, n, part, new)
        if not steps[n, part]["time_end"]:
            self.running[row["job_db_inx"]] = row
        elif not any(not s["time_end"] for s in steps.values()):
            self.running.pop(row["job_db_inx"], None)
        code = new.get("exit_code", 0)
        if code > row["derived_ec"]:
            self.derived[row["job_db_inx"]] = code
            self.write_job(row, {"derived_ec": code})

    def change_srun(self, row, n, part, new):
        kept = self.sruns_of(row)[n, part]
        if changed := {k: v for k, v in new.items() if kept.get(k) != v}:
            self.change_step(row, n, part, changed)
            kept.update(changed)

    # ------------------------------------------------------------ what the pods say
    def look_at_pods(self, going, now):
        """Each pod writes how much CPU time and memory its job has used (job/common.sh): "USER SYSTEM MEMORY", in microseconds and bytes. The first one of a
        batch job also has a file POD.steps, for the steps in the script. The last word may come some seconds after the end of the job."""
        try:
            names = os.listdir(self.usage)                      # this also makes NFS look for new files
        except FileNotFoundError:
            names = []
        for path in [f"{self.usage}/{name}" for name in names if name.endswith(".steps")] + [self.own_steps] * bool(self.own_steps):
            self.read_steps(path)
        self.take_steps(going, now)
        by_gang = {}
        for name in names:
            by_gang.setdefault(name.rpartition("-")[0], []).append(f"{self.usage}/{name}")
        for gang, paths in by_gang.items():                     # all pods of a job together: their numbers are added
            row, pods, age = self.gangs.get(gang), [], 0
            says = [p for p in paths if not p.endswith((".new", ".steps"))]
            for path in paths:
                with contextlib.suppress(OSError):              # replaced just now: the next look sees it
                    age = max(age, now - os.stat(path).st_mtime)
                    if path not in says:
                        continue
                    with open(path) as f:
                        words = f.read().split()
                    if len(words) == 3 and all(w.isdigit() for w in words):
                        pods.append([int(w) for w in words])
            if row and len(pods) == len(says) > 0 and row["job_db_inx"] in self.steps:
                self.write_usage(row, pods)
            if row and row["time_end"] and gang not in going and now - row["time_end"] > 60 or not row and age > STALE:
                for path in paths:
                    with contextlib.suppress(OSError):
                        os.remove(path)
                    self.read.pop(path, None)

    def write_usage(self, row, pods):
        """In the row of the whole job. sacct adds up the CPU time of all rows, so what the steps have used, which Slurm itself has measured, is taken away here.
        The memory stays that of the whole pod."""
        n, = self.steps[row["job_db_inx"]]
        user, system = sum(u for u, *_ in pods), sum(s for _, s, _ in pods)
        total = user + system
        for step in self.sruns_of(row).values():
            user -= (step.get("user_sec") or 0) * 10**6 + (step.get("user_usec") or 0)
            system -= (step.get("sys_sec") or 0) * 10**6 + (step.get("sys_usec") or 0)
        user, system = max(0, user), max(0, system)
        cpu, memory = [(u + s) * (user + system) // max(1, total) // 1000 for u, s, _ in pods], [m for *_, m in pods]

        def text(of):
            return f"1={of(cpu)},2={of(memory)}"
        most, average = text(max), text(lambda v: sum(v) // len(v))
        self.write_step(row, n, user_sec=user // 10**6, user_usec=user % 10**6, sys_sec=system // 10**6, sys_usec=system % 10**6,
                        tres_usage_in_max=most, tres_usage_in_min=text(min), tres_usage_in_ave=average, tres_usage_in_tot=text(sum))


def asked_gpus(job):
    """The GPUs that the whole job has asked for, by model, with "" for those without one. The options are the same as in shape.of()."""
    nodes, tasks = max(1, number(job["node_count"])), max(1, number(job["tasks"], 1))
    for of, times in ("job", 1), ("node", nodes), ("task", tasks), ("socket", nodes):
        found = {}
        for part in (job.get("tres_per_" + of) or "").split(","):
            if amount := gpus(part) * times:
                kind = re.search(rf"gpu:({MODEL})", part)
                kind = kind[1].lower() if kind else ""
                found[kind] = found.get(kind, 0) + amount
        if found:
            return found
    return {}


def with_gpus(text, has):
    """Slurm counts GPUs in this text only with slurmdbd: without it AccountingStorageTRES=gres/gpu stops slurmctld. So we add them, as Slurm would: the sum, and each model."""
    if not has or "gres/gpu" in (text or ""):
        return text
    return ",".join(filter(None, [text, f"gres/gpu={sum(has.values())}", *(f"gres/gpu:{kind}={n}" for kind, n in sorted(has.items()) if kind)]))


def count(tasks):
    """How many elements of an array wait: 1-3,7%2 are four."""
    total = 0
    for part in filter(None, re.sub(r"%\d+$", "", tasks).split(",")):
        first, _, last = part.partition("-")
        last, _, step = last.partition(":")
        total += len(range(int(first), int(last or first) + 1, int(step or 1)))
    return total


def requested_memory(job):
    """In MB, for each node or, with the highest of 64 bits, for each CPU. SQLite's numbers have a sign there, which Slurm reads as that bit."""
    if job["memory_per_cpu"]["set"]:
        return number(job["memory_per_cpu"]) - (1 << 63)
    return number(job["memory_per_node"])
