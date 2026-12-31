"""Pods made to the size of each Slurm job.

A job waits in partition "batch", whose nodes are templates that never exist.
When it waits for nothing but nodes, the broker makes a Kubernetes Job of
exactly the pods it needs, its "gang". Each pod runs slurmd and registers as a
node that has the gang's name as a feature. When all have registered, the job is
let go: partition "pods", with that feature as its constraint. When it has
ended, the Kubernetes Job is deleted.

The broker keeps no state of its own. What it knows about a job stands in the
job's Extra field, and AdminComment holds a text for the user, which squeue
shows. So a new head carries on where the last one stopped.

One rule stands above the others: pods are deleted only on evidence that their
job has ended, never because a job is missing from an answer. While slurmctld
restarts it can answer "no jobs" without an error.
"""
import calendar
import os
import re
import time

from . import galends
from . import pods as podlib
from . import quota
from . import shape as shapes
from . import slurm
from .kube import Trouble
from .shape import number

WAITS_FOR_NODES = {"Resources", "Priority", "None", "ReqNodeNotAvail", "PartitionConfig"}
LIVE = {"PENDING", "RUNNING", "CONFIGURING", "COMPLETING", "SUSPENDED", "STOPPED"}
BAD_NODE = {"DOWN", "DRAIN", "INVALID_REG", "INVAL"}
OURS = ("image", "class", "prio", "share", "resv", "untimed", "signal")      # stored by job_submit.lua when the job was submitted; they stay

OOM = "Out of memory"   # how last_words() begins then
TRIES = 3               # gangs that may fail before the job is held
ADMISSIONS = 5          # times that the reservation system may let a gang in without all its pods getting a place
# Seconds
START_WAIT = 20         # for a job to start on pods that have registered
MUTE = 60               # for running pods to register
REFUSED_WAIT = 15       # before a refusal by Kubernetes is final
GONE_WAIT = 2           # for a pod to be missing before it counts as lost
UNKNOWN_WAIT = 180      # for a job to be unknown to Slurm before its pods are deleted
LAST_WORDS = 15         # that a pod must have left for the tasks of a typed command to end: KillWait and a little more. If they are cut off, srun says 0
NOTICES_EVERY = 15      # between two looks at what the reservation system says
REFUSALS_EVERY = 10     # between two looks at why Kubernetes makes no pods
LIMITS_EVERY = 300      # between two looks at the user's quota and limits. Before a job is refused for them they are read again
PATIENCE = 10           # that a typed srun or salloc has to wait for the same reason before it is told
PATIENCE_PODS = 30      # the same while its pods just start: mostly they are ready before that
LAST_CALL = 300         # before its time is up a typed command is told, or when a fifth of a short time is left
LOOK_EVERY = 60         # between two looks at Kubernetes while nothing changes there


def seconds_of(text):
    return calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S"))


def phase(pod):
    return pod["status"].get("phase")


def index_of(pod):
    return int(pod["metadata"]["labels"].get("batch.kubernetes.io/job-completion-index", 0))


def last_words(pod):
    """Why a pod is dead, for people."""
    if pod is None:
        return "Pod lost: it was deleted, or its machine is gone"
    ended = ((pod["status"].get("containerStatuses") or [{}])[0].get("state") or {}).get("terminated") or {}
    for c in pod["status"].get("initContainerStatuses") or []:      # one that fails keeps the job's container from starting
        failed = (c.get("state") or {}).get("terminated") or {}
        if failed.get("exitCode"):
            message = " ".join((failed.get("message") or "").split())[-300:]
            return f"Pod {index_of(pod)} could not be made ready: {c['name']} ended with {failed.get('reason')}, exit code {failed['exitCode']}{message and ': ' + message}"
    why = pod["status"].get("reason") or ended.get("reason") or "unknown reason"
    # Now and then Kubernetes misses why the kernel killed a container, and says only "Error". Nothing in a container can kill its first
    # process, so it was still the kernel, unless somebody has deleted the pod: that ends in the same way when the grace period is over
    unsaid = why == "Error" and ended.get("exitCode") == 137 and not pod["metadata"].get("deletionTimestamp")
    if why == "OOMKilled" or unsaid:
        # Kubernetes says the same when the whole machine ran out, and nothing on the pod tells the two apart. The pod's limit is higher than what the job asked for
        asked = re.search(r"RealMemory=(\d+)", str(pod["spec"]["containers"][0]["env"]))[1]
        return f"{OOM}{', probably (exit code 137)' if unsaid else ''}: the job used more than its {asked}M, or its machine had none left. If it was the job, ask for more with --mem"
    message = " ".join((pod["status"].get("message") or ended.get("message") or "").split())[-300:]
    return f"Pod {index_of(pod)} ended: {why}, exit code {ended.get('exitCode', '?')}{message and ': ' + message}"


def marks_of(job):
    return dict(re.findall(r"(\w+)=(.*?)(?= \w+=|$)", job["extra"] or ""))


def marks_text(job, gang, serial, bad, features, oom=None):
    """The Extra field: "rq" is whether it was submitted with --requeue, "user" the features that the user gave with "scontrol update", "oom" the gang that ran out of memory."""
    old = marks_of(job)
    oom = old.get("oom", "") if oom is None else oom
    new = {k: old[k] for k in OURS if old.get(k)}
    if oom:
        new["oom"] = oom
    new.update(gang=gang, serial=serial, bad=bad, restart=job["restart_cnt"], rq=old.get("rq", int(job["requeue"])), user=features)
    return "extra=" + " ".join(f"{k}={v}" for k, v in new.items())


def elements(text):
    """The numbers in an array's task string, such as 1-3,7,10-20:5%4."""
    for part in filter(None, re.sub(r"%\d+$", "", text).split(",")):
        first, _, last = part.partition("-")
        last, _, step = last.partition(":")
        yield from range(int(first), int(last or first) + 1, int(step or 1))


def name_of(job):
    array = number(job["array_job_id"])
    if not array:
        return str(job["job_id"])
    waiting = list(elements(job["array_task_string"] or ""))    # the last waiting element stays in the array's own record, without an array_task_id
    return f"{array}_{waiting[0] if len(waiting) == 1 else number(job['array_task_id'])}"


class Slurm:
    """What the broker needs of Slurm; the tests have another one."""

    def __init__(self):
        self.env = {**os.environ, "SLURM_BITSTR_LEN": "0"}      # the numbers of an array's tasks in full

    def show(self, what, name=None):
        return slurm.show(what, name, self.env)

    def command(self, *words, tool="scontrol"):
        rc, out, err = slurm.run(tool, *words, env=self.env)
        return "" if rc == 0 else (err or out).strip() or f"{tool} failed"

    def script(self, job_id):
        return slurm.run("scontrol", "write", "batch_script", str(job_id), "-", env=self.env)[1]


class Broker:
    def __init__(self, cluster, settings, slurm_, kube, log, now=time.time):
        self.cluster, self.settings, self.slurm, self.kube, self.log, self.now = cluster, settings, slurm_, kube, log, now
        self.labels = "slurm-mio/cluster=" + cluster["name"]
        self.said, self.true_since = {}, {}
        self.everything, self.going = [], {}                    # for records.py: Slurm's last answer, and the gangs that are there
        self.reasons = {}                                       # why typed commands wait: the reason of now, since when, and which ones they have been told
        self.heard, self.heard_at = {}, 0                       # what the reservation system says, for people. Nothing is decided on it
        self.refusals, self.refusals_at = {}, 0                 # why Kubernetes makes no pods, for all gangs
        self.backoff = quota.Backoff(now)                       # when to ask again after a quota was used up
        self.limits, self.limits_at, self.limits_trouble = None, 0, ""         # the quota and the limits of the namespace, and the head's pod. None: not known
        self.seen, self.looked_at = None, 0                     # the last answer of Kubernetes, and when it was asked. None: ask again, whatever the watches say
        self.nothing_there = False                              # whether the last round found nothing of ours there
        self.alive = None                                       # for head.py: how much there is besides the jobs. None: not known yet

    # ------------------------------------------------------------ small things
    def lasting(self, key, true):
        """Seconds for which this has been true in every round."""
        if not true:
            self.true_since.pop(key, None)
            return 0
        return self.now() - self.true_since.setdefault(key, self.now())

    def update(self, what, *words):
        """Returns "" or Slurm's reason."""
        trouble = self.slurm.command("update", what, *words)
        if trouble:
            self.log(f"refused by Slurm: update {what} {' '.join(words)[:200]}: {trouble[:300]}")
        return trouble

    def say(self, sid, job, text):
        text = text or " "                                      # with nothing at all squeue shows "(null)"
        kind, when = self.said.get(sid, ("", 0))
        if job["admin_comment"] == text or kind == text.split(":")[0] and self.now() - when < 15:
            return                                              # numbers in a message may change often
        self.said[sid] = (text.split(":")[0], self.now())
        self.update(f"jobid={sid}", f"admincomment={text}")
        self.log(f"job {sid}: {text}")

    def tell(self, job, sid, text):
        """On the terminal of a typed srun or salloc. Of a pod that is lost, Slurm itself says only "Node failure" there."""
        if not job["batch_flag"]:
            # While the shell of a salloc runs, its terminal is in raw mode: a new line alone, which salloc writes, does not go back to the left side
            raw = re.match(r"(\S*/)?salloc(\s|$)", job["submit_line"] or "")
            self.slurm.command("notify", sid, text + ("\r" if raw else ""))

    def waits(self, job, sid, text):
        """Why a job waits. squeue shows it. But whoever has typed srun or salloc sees only that nothing happens, so it comes on the terminal, too:
        each reason once, whatever its numbers do, and only when it lasts."""
        self.say(sid, job, text)
        if job["batch_flag"]:
            return
        reason = re.sub(r"\d+", "", text.split(":")[0])
        last, since, told = self.reasons.get(sid, (None, 0, ()))
        if reason != last:
            since = self.now()
        if reason and reason not in told and self.now() - since >= (PATIENCE_PODS if reason == "Pods starting" else PATIENCE):
            self.tell(job, sid, re.sub(r"\. Next try at .*", "", text))         # it comes only once, and would soon be out of date
            told += (reason,)
        self.reasons[sid] = reason, since, told

    def hold(self, job, sid, text):
        """This job does not start as it is. A typed srun or salloc has somebody waiting before it who would see nothing: it ends, and says why."""
        if not job["batch_flag"]:
            self.log(f"job {sid} cancelled: {text}")
            self.update(f"jobid={sid}", f"admincomment={text}")
            self.tell(job, sid, text)
            self.slurm.command(sid, tool="scancel")
            return
        self.log(f"job {sid} held: {text}")
        self.slurm.command("hold", sid)
        self.update(f"jobid={sid}", f"admincomment={text}. Held: change it (scontrol update) and release it, or cancel it")

    def drop(self, gang, why):
        self.log(f"delete {gang}: {why}")
        self.seen = None
        self.kube.delete_job(gang)
        self.going.pop(gang, None)

    def shape(self, job):
        return shapes.of(job, self.settings["largest_pod"], self.settings["default_mb_per_cpu"])

    def eligible(self, job):
        return not job["hold"] and not job["dependency"] and number(job["eligible_time"]) <= self.now() and job["state_reason"] in WAITS_FOR_NODES

    def terms(self, job, shape, marks):
        return galends.terms(job, shape, marks, self.settings)

    def news(self, manifest, sid, otherwise):
        """What the reservation system last said of this gang, for a user of Slurm."""
        return galends.news(*self.notices(NOTICES_EVERY).get(manifest["metadata"].get("uid"), ("", "")), sid, otherwise)

    def stopped(self, manifest):
        """Why it has stopped a gang that ran. Its last word may still be that it let it in."""
        reason, text = self.notices(2).get(manifest["metadata"].get("uid"), ("", ""))
        text = galends.plain(text)[:400] if reason == "JobSuspended" else ""
        return "Stopped by the GPU reservation system" + (f". {text}" if text else "")

    def notices(self, age):
        if self.now() - self.heard_at >= age:
            self.heard_at = self.now()
            try:
                self.heard = self.kube.notices()
            except Trouble as e:                                # the jobs do not depend on it
                self.log("cannot read what the reservation system says:", e)
        return self.heard

    def refused(self, uid, age):
        """Why Kubernetes makes no pods for this gang, or nothing. One answer serves all gangs, unless this one is younger than it."""
        if self.now() - self.refusals_at >= REFUSALS_EVERY or self.now() - self.refusals_at > age - 2:
            self.refusals = self.kube.refusals()
            self.refusals_at = self.now()
        return self.refusals.get(uid, "")

    def read_limits(self):
        self.limits, self.limits_at, trouble = None, self.now(), ""
        try:
            self.limits = self.kube.limits(self.labels + ",slurm-mio/role=head")
        except Trouble as e:
            trouble = str(e)
        if trouble and trouble != self.limits_trouble:
            self.log("cannot read the quota and the limits:", trouble)
        self.limits_trouble = trouble

    def never_fits(self, manifest):
        """Why this gang could not get its pods even if the user had nothing else but this head, or "". If nobody can tell, it is tried."""
        for age in (LIMITS_EVERY, 1):                           # nothing is refused on an old answer: the quota may have grown
            if self.now() - self.limits_at >= age:
                self.read_limits()
            text = quota.never_fits(manifest, self.limits) if self.limits else ""
            if not text:
                return ""
        return text

    # ------------------------------------------------------------ one round
    def look(self):
        """The Jobs and pods of all gangs, the Jobs first. The last answer is still good if we have written nothing since and the watches
        have heard of no change. Only this broker makes gangs, so while there are none, and no job has the mark of one, nothing is
        watched either. A look now and then finds what was missed."""
        ours = self.labels + ",slurm-mio/role=job"
        changed = not self.nothing_there and self.kube.changed(ours)            # asked before the lists: what comes after it counts for the next round
        if changed or self.seen is None or self.now() - self.looked_at >= LOOK_EVERY:
            self.seen = None                                    # without an answer the next round asks again
            at = self.now()
            self.seen, self.looked_at = (self.kube.list_jobs(ours), self.kube.list_pods(ours)), at
        return self.seen

    def round(self):
        """Look at everything once and do what is next. Raises Away or Trouble
        when an answer is missing; then nothing was decided on half a view.
        Returns whether there is anything to wait for."""
        begun = self.now()
        found, theirs = self.look()                             # Kubernetes first, then Slurm
        self.nothing_there = False                              # until this round is through: it may make a gang, and fail after that
        gangs, pods = {k["metadata"]["name"]: k for k in found}, {}
        for p in theirs:
            of_gang = pods.setdefault(p["metadata"]["labels"].get("slurm-mio/gang"), {})
            # The reservation system can stop a gang and start it again. Then the old pods may still be ending beside the new ones
            if index_of(p) not in of_gang or not p["metadata"].get("deletionTimestamp"):
                of_gang[index_of(p)] = p
        everything = self.everything = [j for j in self.slurm.show("job") if j["partition"] in ("batch", "pods")]
        jobs = [j for j in everything if set(j["job_state"]) & LIVE]
        self.nodes = {n["name"]: n for n in self.slurm.show("node") if "DYNAMIC_NORM" in n["state"]}
        self.going = {k: g for k, g in gangs.items() if not g["metadata"].get("deletionTimestamp")}
        self.pods, self.live, self.in_array = pods, set(), {}
        waiting = []
        for job in jobs:
            gang = marks_of(job).get("gang", "-")
            if gang != "-":
                self.live.add(gang)
                array = number(job["array_job_id"])
                self.in_array[array] = self.in_array.get(array, 0) + 1
            if "PENDING" in job["job_state"] and "COMPLETING" not in job["job_state"]:
                waiting.append(job)
            else:
                self.running(job, gang)
        waiting.sort(key=lambda j: (-number(j["priority"]), j["job_id"]))
        self.used = self.share()
        self.ahead = ""
        for job in waiting:
            gang = marks_of(job).get("gang", "-")
            if gang != "-":
                self.arriving(job, gang)
            elif self.eligible(job):
                self.ask(job)
        names = {name_of(j) for j in waiting}
        self.reasons = {sid: r for sid, r in self.reasons.items() if sid in names}
        self.backoff.forget(begun, self.live)
        self.sweep(everything)
        self.alive = len(gangs) + len(self.nodes) + len(self.live)
        self.nothing_there = not self.alive and not theirs
        return bool(waiting or gangs)

    def share(self):
        """What the user has now, with the pods that Kubernetes still has to make. A gang that waits
        for a booking, perhaps until tomorrow, takes nothing yet. The number of those has a limit of its own."""
        used = {"pods": 0, "cpus": 0, "memory_mb": 0, "gpus": 0}
        self.booked = sum(map(galends.waits_for_booking, self.going.values()))
        for gang in self.going.values():
            if galends.waits_for_booking(gang):
                continue
            for k, v in podlib.shape_of(gang).items():
                used[k] += v
        return used

    # ------------------------------------------------------------ a job that runs
    def running(self, job, gang):
        """Tell Slurm what happened to the pods now, not after SlurmdTimeout.
        All of it is decided from one list of pods: when one dies Kubernetes
        deletes the others, and only this view shows which came first."""
        sid, mine, down, manifest = name_of(job), self.pods.get(gang, {}), [], self.going.get(gang)
        for node, n in self.nodes.items():
            base, _, index = node.rpartition("-")
            if base != gang or set(n["state"]) & BAD_NODE:
                continue
            pod = mine.get(int(index))
            if self.lasting("missing " + node, pod is None) > GONE_WAIT or pod and phase(pod) in ("Failed", "Succeeded"):
                down.append((node, last_words(pod)))
        if "RUNNING" in job["job_state"]:
            self.lower_deadline(job, mine.values())
            self.last_call(job, sid)
        leaving = [p for p in mine.values() if p["metadata"].get("deletionTimestamp") and phase(p) == "Running"]
        if down:                # the job ends as NODE_FAIL, or comes back if it was submitted with --requeue
            text = next((t for _, t in down if t.startswith(OOM)), down[0][1])
            if manifest and galends.asleep(manifest) and not text.startswith(OOM):
                text = self.stopped(manifest)
            hopeless, more = "DeadlineExceeded" in text, []                         # it would end the same way again and again
            if text.startswith(OOM) and job["requeue"] and job["batch_flag"]:       # Slurm never runs a typed command again
                if self.oom_before(job, gang):
                    hopeless, text = True, text + ". This was the second time, so it does not run again"
                else:                                       # perhaps it was the machine
                    marks = marks_of(job)
                    more = [marks_text(job, gang, marks.get("serial", 0), marks.get("bad", 0), marks.get("user", ""), oom=gang)]
                    text += ". It runs once more, because of --requeue"
            self.log(f"job {sid}: {text}")
            self.update(f"jobid={sid}", f"admincomment={text}", *(["requeue=0"] if hopeless else []), *more)
            self.tell(job, sid, text)
            for node, t in down:
                self.update(f"nodename={node}", "state=down", "reason=" + t[:200])
        elif leaving and "RUNNING" in job["job_state"]:
            self.notice(job, sid, gang, leaving, manifest)
        elif manifest and galends.mode(manifest) and "RUNNING" in job["job_state"]:
            self.at_risk(job, sid, gang, mine.values())

    def oom_before(self, job, gang):
        """Whether an earlier run of this job ran out of memory, too. The mark names the gang, so that one run does not count twice."""
        return marks_of(job).get("oom", gang) != gang

    def at_risk(self, job, sid, gang, pods):
        """A job that has run longer than it was promised may be stopped to make room for a booking.
        The reservation system says so before, to every job that it could be. When it is likely, the job
        gets its own --signal now, once, while there is time to save something: at the end there is little."""
        risk, text = galends.warning(pods)
        if not text:
            if job["admin_comment"].startswith("Warning: "):
                self.say(sid, job, "")
            return
        self.say(sid, job, "Warning: " + text)
        if risk < self.settings["warning_signal_risk"] or "warned" in marks_of(job) or "warned " + gang in self.true_since:
            return
        self.lasting("warned " + gang, True)
        if own := self.own_signal(job):
            self.log(f"job {sid}: may be stopped soon (risk {risk}); its own signal: {own}")
            self.slurm.command(*own, sid, tool="scancel")
            self.update(f"jobid={sid}", f"extra={job['extra']} warned=1")       # for the next head

    def notice(self, job, sid, gang, leaving, manifest):
        """Kubernetes ends a pod: preemption, a drained machine, a deletion.
        First the job's own --signal, if it has one. "notice_seconds" before the
        pod's grace period is over, TERM to the tasks on all its pods, which
        then have Slurm's KillWait."""
        why = next((c for p in leaving for c in p["status"].get("conditions") or [] if c["type"] == "DisruptionTarget"), None)
        text = f"Kubernetes ends pod {index_of(leaving[0])}: " + (f"{why.get('reason')}: {why.get('message')}" if why else "it was deleted")
        ours = bool(manifest and galends.mode(manifest))        # the reservation system stops a gang in the way of a plain deletion, without a condition
        if ours and galends.asleep(manifest):
            text = self.stopped(manifest)
        left = min(seconds_of(p["metadata"]["deletionTimestamp"]) for p in leaving) - self.now()
        own = self.own_signal(job) if why or ours else None
        if "leaving " + gang not in self.true_since:
            self.lasting("leaving " + gang, True)
            self.log(f"job {sid}: {text}; {left:.0f} s left; its own signal: {own}")
            self.update(f"jobid={sid}", f"admincomment={text}")
            self.tell(job, sid, text)
            if own:
                self.slurm.command(*own, sid, tool="scancel")
        if own and left > self.settings["notice_seconds"]:
            return
        if not job["batch_flag"] and left > LAST_WORDS:
            # Not its node: when that is down, a typed srun or salloc comes back at once, without the last words of its tasks
            self.slurm.command(sid, tool="scancel")
        elif job["requeue"]:
            self.slurm.command("requeue", sid)
        else:                   # Slurm sends the kill order to a node that is down, too, so the tasks there have their KillWait as well
            self.update(f"jobid={sid}", "requeue=0")
            for p in leaving:
                self.update(f"nodename={gang}-{index_of(p)}", "state=down", "reason=" + text[:200])

    def own_signal(self, job):
        """scancel's options for the job's --signal=[B:]SIG[@time]. Slurm does not show it, but job_submit.lua has noted it, also if it came from SBATCH_SIGNAL.
        A job from before that, or a Slurm without our patch 0006, has no such mark. Then look in the command line and the script."""
        text = marks_of(job).get("signal")
        if not text:
            found = re.search(r"--signal[= ](\S+)", job["submit_line"] or "") or re.search(r"^#SBATCH\s.*--signal[= ](\S+)", self.slurm.script(job["job_id"]), re.M)
            if not found:
                return None
            text = found.group(1)
        flags, _, name = text.rpartition(":")
        return ["--signal=" + name.partition("@")[0]] + (["--batch"] if "B" in flags else [])

    def lower_deadline(self, job, pods):
        """Pods are made with a long deadline, because its clock starts with the
        pod and a gang may wait for its last one. Once the job runs it is
        lowered, so that the pods end soon after the job's time limit, also
        without a head."""
        limit, start = number(job["time_limit"]), number(job["start_time"])
        if not limit or not start:
            return
        for pod in pods:
            if phase(pod) != "Running" or pod["metadata"].get("deletionTimestamp"):
                continue
            wanted = int(start + limit * 60 + self.settings["deadline_margin_seconds"] - seconds_of(pod["status"]["startTime"]))
            now = pod["spec"].get("activeDeadlineSeconds") or 10**9
            if 0 < wanted < now:
                self.seen = None
                trouble = self.kube.set_deadline(pod["metadata"]["name"], wanted)
                self.log(f"deadline of {pod['metadata']['name']}: {now} -> {wanted} s {trouble}")

    def last_call(self, job, sid):
        """Whoever works in a salloc hears nothing from Slurm before its time is up. So they are told, once, while they can still save something."""
        limit, start = number(job["time_limit"]), number(job["start_time"])
        end = start + limit * 60
        left = end - self.now()
        if job["batch_flag"] or not limit or not start or not 0 < left <= min(LAST_CALL, limit * 12) or "last call " + sid in self.true_since:
            return
        self.lasting("last call " + sid, True)
        words = f"in {left / 60:.0f} minutes" if left >= 90 else f"in {left:.0f} seconds"
        self.tell(job, sid, f"Your job ends {words}, at {time.strftime('%H:%M', time.localtime(end))}, when its time is up. Save your work now: a job that runs gets no more time")

    # ------------------------------------------------------------ a waiting job that has a gang
    def arriving(self, job, gang):
        """Let it go when all its pods are there, or give the pods back. They
        must never wait for anything but each other."""
        sid, marks, shape, mine = name_of(job), marks_of(job), self.shape(job), self.pods.get(gang, {})
        manifest, moved = self.going.get(gang), job["partition"] == "pods"
        terms, gpu_class = self.terms(job, shape, marks), galends.class_of(shape, marks, self.settings)
        ours, asleep = bool(manifest and galends.mode(manifest)), bool(manifest and galends.asleep(manifest))
        if ours:                                                # pods of an earlier start may still be ending
            mine = {} if asleep else {i: p for i, p in mine.items() if not p["metadata"].get("deletionTimestamp")}
        have = [f"{gang}-{i}" for i in range(shape.pods) if f"{gang}-{i}" in self.nodes and (not ours or i in mine and phase(mine[i]) == "Running")]
        dead = [p for p in mine.values() if phase(p) in ("Failed", "Succeeded")]
        oom = next((t for t in map(last_words, dead) if t.startswith(OOM)), "")
        broken = [n for n in have if set(self.nodes[n]["state"]) & BAD_NODE]
        if len(mine) == shape.pods:
            self.backoff.got_its_pods(gang)
        all_run = len(mine) == shape.pods and all(phase(p) == "Running" for p in mine.values())
        changed = manifest and manifest["metadata"]["annotations"]["slurm-mio/request"] != podlib.request(shape, re.findall(r"[\w.-]+", marks.get("user", "")), terms)
        awake = self.lasting("awake " + gang, manifest and not asleep)

        why, fault, final, text = "", False, False, ""          # why the pods are given back; whether that counts as a failure; whether it is hopeless
        if asleep:
            text = self.news(manifest, sid, f"Waiting for {terms.waits_for(gpu_class) if terms else 'the GPU reservation system'}")
            for node in [f"{gang}-{i}" for i in range(shape.pods) if not moved and f"{gang}-{i}" in self.nodes]:
                self.slurm.command("delete", "nodename=" + node)        # of pods that it has stopped. New ones will have the same names
        elif manifest and not moved:
            text, final = self.explain(manifest, mine, shape.pods, len(have), awake if ours else None)
        full = quota.is_full(text)                              # that is never the job's fault, and passes
        no_image = self.lasting("no image " + gang, ours and text.startswith("Waiting for the image"))
        if int(marks.get("restart", job["restart_cnt"])) != job["restart_cnt"]:
            final, text = bool(oom) and self.oom_before(job, gang), oom
            # Slurm may have seen it before us, and then the comment does not say it yet
            why = f"requeued. {oom + '. It runs once more' if oom and not job['admin_comment'].startswith(OOM) else job['admin_comment']}".strip()
        elif moved and job["state_reason"] == "BadConstraints":
            why, fault = "the pods do not fit the job", True
        elif job["hold"]:
            why = "held: the pods are given back, release the job to ask for new ones"
        elif not moved and not self.eligible(job):
            why = f"waits for something else now ({job['state_reason']})"
        elif self.lasting("no gang " + gang, not manifest) > GONE_WAIT:
            why, fault = "the Kubernetes Job is gone", True
        elif not manifest:
            return
        elif ours and galends.given_up(manifest):
            why, final, text = "given up", True, "The GPU reservation system has given up on this job, because something else has started or stopped its Kubernetes Job"
        elif asleep and moved:
            why = "stopped by the GPU reservation system before it could start"
        elif asleep and galends.attempts(manifest) >= ADMISSIONS:
            why, final, text = "given up", True, f"Given up after {ADMISSIONS} tries to start its pods. {text}"
        elif dead or manifest.get("status", {}).get("failed"):
            why, fault = last_words(dead[0]) if dead else "the Kubernetes Job failed", True
        elif broken:
            why, fault = f"Slurm rejects the pods: {self.nodes[broken[0]]['reason']}", True
        elif final:
            why = text
        elif self.lasting("changed " + gang, not moved and changed) > 1:
            why = f"the request was changed to {shape}" + (f", {terms.words(gpu_class)}" if terms else "")
        elif full and not ours:                                 # with a reservation it stays: it would lose its lease
            why = text
        elif self.lasting("mute " + gang, len(have) < shape.pods and all_run) > MUTE:
            why, fault = "the pods run but did not register with Slurm", True
        elif self.lasting("partial " + gang, 0 < len(have) < shape.pods and not moved) > self.settings["partial_wait_seconds"]:
            why, fault = f"only {len(have)} of {shape.pods} pods came within {self.settings['partial_wait_seconds']} s of the first. {text}", not full
        elif no_image > self.settings["image_wait_seconds"]:     # pods with a reservation are paid for while they wait
            why, fault = text, True
        elif ours and not asleep and not moved and awake > self.settings["admitted_wait_seconds"]:
            why, fault = f"its pods were not ready {self.settings['admitted_wait_seconds'] // 60} minutes after they got their reservation. {text}", not full
        elif self.lasting("moved " + gang, moved) > START_WAIT:
            why, fault = f"not started {START_WAIT} s after its pods were ready ({job['state_reason']})", True
        elif not moved and len(have) == shape.pods and all(self.ready(n) for n in have):
            own = marks.get("user", "")
            # With --ntasks-per-gpu the number of nodes alone would make Slurm count the tasks again
            tasks = [f"numtasks={number(job['tasks'])}"] if number(job["tasks_per_tres"]) else []
            trouble = self.update(f"jobid={sid}", "partition=pods", f"features={f'({own})&{gang}' if own else gang}", f"numnodes={shape.pods}", "admincomment= ", *tasks)
            if not trouble:
                self.log(f"job {sid} let go to {' '.join(have)}")
                return
            why, fault = "Slurm refused the move: " + trouble, True
        if not why:
            self.waits(job, sid, text.startswith("Pods starting") and self.backoff.tried_for(gang) or text)
            return

        bad = 0 if why.startswith("requeued") else int(marks.get("bad", 0)) + fault
        give_up = bad >= TRIES
        self.log(f"job {sid}: {why}; back to the queue")
        requeue = marks.get("rq", str(int(job["requeue"])))
        if self.update(f"jobid={sid}", "partition=batch", f"features={marks.get('user', '')}", f"requeue={requeue}",
                       marks_text(job, "-", int(marks.get("serial", 0)), 0 if give_up or final else bad, marks.get("user", ""),
                                  oom="" if give_up or final else gang if oom and why.startswith("requeued") else None), f"admincomment={why[0].upper() + why[1:]}"):
            return                                              # it has started, or is gone: the next round sees it
        self.live.discard(gang)
        if manifest:
            self.drop(gang, f"job {sid} gave it back")
            if quota.is_full(text):
                self.backoff.refused(gang, quota.size(manifest), text)
        if final or give_up:
            self.hold(job, sid, text if final else f"Given up after {bad} tries: {why}")
        elif fault and job["hold"]:
            self.slurm.command("release", sid)                  # Slurm itself holds a job whose constraints no node meets

    def ready(self, node):
        state = self.nodes[node]["state"]
        return state[0] == "IDLE" and "NOT_RESPONDING" not in state

    def explain(self, manifest, pods, wanted, registered, age=None):
        """What the gang waits for, in Kubernetes' own words, and whether it will never get it."""
        if age is None:
            age = self.now() - seconds_of(manifest["metadata"]["creationTimestamp"])
        if len(pods) < wanted and age > 2:
            if text := self.refused(manifest["metadata"].get("uid"), age):
                if found := quota.read(text):
                    return found
                text = quota.plain(text)
                if outage := re.search(r'failed calling webhook "([^"]*)": (?:failed to call webhook: )?(.*)', text):       # with the whole page of a web server, perhaps
                    page = re.search(r"<title>(.*?)</title>", outage[2])
                    return f"Waiting for the check of new pods: {outage[1]} fails ({page[1] if page else outage[2][:200]}). Kubernetes tries again by itself", False
                return "Kubernetes refuses the pods: " + text, age > REFUSED_WAIT and any(w in text for w in ("denied the request", "forbidden", "Invalid"))
        for pod in pods.values():
            for c in pod["status"].get("conditions") or []:
                if c["type"] == "PodScheduled" and c["status"] == "False":
                    wants, model = pod["spec"]["containers"][0]["resources"]["limits"].get("nvidia.com/gpu"), (pod["spec"].get("nodeSelector") or {}).get("gputype")
                    machine = f"no machine with GPU model {model}" if model else f"no machine of class {pod['metadata']['labels'].get('gpu-class', 'small')}"
                    if "Insufficient nvidia.com/gpu" in c.get("message", ""):
                        return f"Waiting for free GPUs: {machine} has {wants} free now", False
                    # Kubernetes counts all of its machines here, and nobody could see that it speaks of the job's model
                    return f"Waiting for Kubernetes: {machine + ' takes this job now. ' if wants else ''}" + re.sub(r"( no new claims.*| preemption: .*)", "", c.get("message", "")), False
            for c in (pod["status"].get("initContainerStatuses") or []) + (pod["status"].get("containerStatuses") or []):
                state = c["state"].get("waiting") or {}
                if state.get("reason") not in (None, "PodInitializing", "ContainerCreating"):
                    return f"Waiting for the image: {state['reason']}: {state.get('message', '')}", False
        if len(pods) == wanted and all(phase(p) == "Running" for p in pods.values()) and age > 30:
            return f"The pods run, but Slurm knows only {registered} of {wanted}", False
        return f"Pods starting: {registered} of {wanted} ready", False

    # ------------------------------------------------------------ a waiting job without a gang
    def ask(self, job):
        array, rest = number(job["array_job_id"]), re.sub(r"%\d+$", "", job["array_task_string"] or "")
        names = [f"{array}_{e}" for e in elements(rest)] if rest else [name_of(job)]
        whole = f"{array}_[{rest}]" if len(names) > 1 else names[0]
        shape, marks = self.shape(job), marks_of(job)
        terms = self.terms(job, shape, marks)
        booked = bool(terms and terms.mode != galends.ON_DEMAND)
        if text := self.too_big(job, shape, terms):
            self.hold(job, whole, "Refused: " + text)
            return
        serial = int(marks.get("serial", 0)) + 1
        own = marks.get("user", job["features"] or "")

        def gang_of(sid):
            return podlib.job_manifest(f"{self.cluster['job_prefix']}-{sid.replace('_', '-')}-t{serial}", sid, shape, marks, self.cluster, self.settings,
                                       re.findall(r"[\w.-]+", own), terms, job["time_limit"])
        sample = gang_of(names[0])                              # all elements of an array are alike
        size = quota.size(sample)
        if text := self.never_fits(sample):
            self.hold(job, whole, "Refused: " + text)
            return
        for i, sid in enumerate(names):
            if array and self.in_array.get(array, 0) >= (number(job["array_max_tasks"]) or 10**9):
                return
            # In strict order: a small job does not overtake. But one that waits for a booking takes nothing from the others, nor they from it
            most = self.settings["user_limit"]["pods"]
            if booked:
                text = f"Waiting for your {most} other jobs that wait for a GPU booking" if self.booked >= most else ""
            elif text := f"job {self.ahead}, which comes first" if self.ahead else self.no_room(shape):
                self.ahead = self.ahead or sid
                text = "Waiting for " + text
            else:                                               # a job that takes less of something may overtake here: what fills the quota may be no job of ours, and stay
                text = self.backoff.waits(size, self.live)
            if text:
                left = [n.split("_")[1] for n in names[i:]] if len(names) > 1 else []
                self.waits(job, f"{array}_[{','.join(left)}]" if left else sid, text)
                return
            manifest = gang_of(sid)
            gang = manifest["metadata"]["name"]
            # First the mark, then the gang. After a crash between them the job has a gang that does not exist, which repairs itself
            if self.update(f"jobid={sid}", marks_text(job, gang, serial, int(marks.get("bad", 0)), own)):
                continue
            self.seen = None
            if not terms:                                       # one that sleeps until it has a reservation tries nothing now, and nobody waits for it
                self.backoff.tries(gang, size)
            try:
                refusal = self.kube.create_job(manifest)
            except Trouble:                                     # not a verdict, and not the job's fault: the next round tries the same name again
                self.update(f"jobid={sid}", marks_text(job, "-", serial - 1, int(marks.get("bad", 0)), own))
                raise
            self.log(f"job {sid} [{(job['submit_line'] or '')[:110]}] -> {gang}: {shape} {refusal}")
            if refusal:
                text, final = quota.read(refusal) or ("Kubernetes refuses the job: " + refusal, True)
                self.update(f"jobid={sid}", marks_text(job, "-", serial, 0 if final else int(marks.get("bad", 0)), own))
                if final:
                    self.hold(job, sid, text)
                else:
                    self.backoff.refused(gang, size, text)
                    self.waits(job, sid, self.backoff.waits(size, self.live))
                continue
            self.live.add(gang)
            self.in_array[array] = self.in_array.get(array, 0) + 1
            if booked:
                self.booked += 1
                continue
            for k, v in podlib.shape_of(manifest).items():
                self.used[k] += v

    def too_big(self, job, shape, terms):
        most, limit = self.settings["largest_pod"], self.settings["job_limit"]
        kinds = self.settings["gpu_types"]
        if shape.gpu_type and shape.gpu_type not in kinds:
            return f"there is no GPU type {shape.gpu_type}; there are {', '.join(kinds)}"
        # How long a job may run is no concern of ours. But a lease, or the search for a booking that fits, needs a number
        if terms and terms.mode != galends.BOOKING and job["time_limit"].get("infinite") and number(job.get("time_minimum")) <= 1:
            return "a GPU reservation cannot be without an end. Say how long the job may run (--time), or how long nobody may stop it (--time-min)"
        for have, allowed, what in (
                (shape.cpus, most["cpus"], "CPUs in one pod"), (shape.memory_mb, most["memory_mb"], "MB of memory in one pod"), (shape.gpus, most["gpus"], "GPUs in one pod"),
                (shape.pods, limit["pods"], "pods (nodes) for one job"), (shape.pods * shape.cpus, limit["cpus"], "CPUs for one job"),
                (shape.pods * shape.memory_mb, limit["memory_mb"], "MB of memory for one job"), (shape.pods * shape.gpus, limit["gpus"], "GPUs for one job")):
            if have > allowed:
                return f"it asks for {have} {what}, and the limit is {allowed}"
        return ""

    def no_room(self, shape):
        adds = {"pods": shape.pods, "cpus": shape.pods * shape.cpus, "memory_mb": shape.pods * shape.memory_mb, "gpus": shape.pods * shape.gpus}
        names = {"pods": "pods", "cpus": "CPUs", "memory_mb": "MB of memory", "gpus": "GPUs"}
        for k, add in adds.items():
            if add and self.used[k] + add > self.settings["user_limit"][k]:
                return f"your limit of {self.settings['user_limit'][k]} {names[k]} (in use {self.used[k]}, this job needs {add})"
        return ""

    # ------------------------------------------------------------ what no live job owns
    def sweep(self, everything):
        """Delete the pods of jobs that have ended. Slurm keeps an ended job for
        a while, so it says itself that it has ended, or that it has other pods
        now. A job that is missing from its answer says nothing: perhaps
        slurmctld was just starting."""
        jobs = {name_of(j): j for j in everything}
        # By its mark, too: when an array is cancelled while its last pods start, its own record no longer says which element was the last
        ended = {marks_of(j).get("gang") for j in everything if not set(j["job_state"]) & LIVE}
        for gang, manifest in list(self.going.items()):
            sid = manifest["metadata"]["labels"]["slurm-mio/job"].replace("-", "_")
            known = gang in self.live or gang in ended or sid in jobs
            unknown_for = self.lasting("unknown " + gang, not known)
            if gang in self.live:
                continue
            if known:
                self.backoff.freed(quota.size(manifest)[-1])
                self.drop(gang, f"job {sid} has ended" if gang in ended or not set(jobs[sid]["job_state"]) & LIVE else f"job {sid} has other pods now")
            elif unknown_for > UNKNOWN_WAIT and everything_is_well(self.slurm, sid):
                self.drop(gang, f"Slurm has not known job {sid} for {unknown_for:.0f} s")
            else:
                self.live.add(gang)                             # in doubt: its nodes stay, too, and the head stays open
                if unknown_for == 0:
                    self.log(f"{gang}: job {sid} is not in Slurm's answer; asking again")
        for name, node in self.nodes.items():
            if name.rpartition("-")[0] not in self.live and not set(node["state"]) & {"ALLOCATED", "MIXED", "COMPLETING"}:
                if not self.slurm.command("delete", "nodename=" + name):
                    self.log("deleted node", name)


def everything_is_well(slurm_, sid):
    """Slurm answers for this one job, and says itself that there is none. It has other words if it still knows others of the same array."""
    answer = slurm_.command("show", "job", sid)
    return "Invalid job id" in answer or f"Job {sid} not found" in answer
