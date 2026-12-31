"""The controller's container in the head pod: one slurmctld on the user's state
directory behind a lock, the broker beside it, and an end when there is nothing
to do. The user types in the other container of the pod, the shell.

When this program ends, Kubernetes starts the container again, and the shell
goes on. To close, it deletes its own pod. Nothing brings a pod back that is
deleted or lost: client/slurm-mio makes the next one.
"""
import contextlib
import fcntl
import glob
import hashlib
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

from . import conf, kube, pods, records, settings, slurm
from .broker import LIVE, Broker, Slurm

LOCAL = "/tmp/slurm"
SHARED = "/run/slurmctld"               # both containers of the pod have it: the socket on which slurmctld says who a user is, slurm.conf, and the sign that the shell is in use
PACKAGE = os.path.dirname(os.path.abspath(__file__))
JOB_SCRIPTS = os.environ.get("SLURM_MIO_JOB_SCRIPTS", os.path.join(PACKAGE, "../../job"))
AGAIN = 75
MOST_JOBS = 0x03ff0000  # Slurm begins again before this number (MaxJobId)
SURE = 8                # seconds after its start in which slurmctld may give a wrong answer
STATE = ("job_state", "node_state", "part_state", "resv_state", "trigger_state", "last_tres", "assoc_mgr_state", "assoc_usage", "qos_usage", "fed_mgr_state")


def log(*words, file=None):
    t = time.time()
    line = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) + ".%03d " % (t % 1 * 1000) + " ".join(str(w) for w in words)
    print(line, file=file or sys.stdout, flush=True)


class Head:
    def __init__(self):
        env = os.environ
        self.settings = settings.load(log)
        self.home = env["HOME"]
        self.cluster = {
            "name": env["SLURM_MIO_CLUSTER"], "workspace": env["SLURM_MIO_WORKSPACE"], "namespace": env["SLURM_MIO_NAMESPACE"],
            "user": env["USER"], "data": env.get("SLURM_MIO_DATA", self.home + "/private/.slurm-mio"),
            "job_prefix": env.get("SLURM_MIO_JOB_PREFIX", "slurm"), "version": script_version(),
            "service": env["SLURM_MIO_SERVICE"],
            "slurm": slurm.PREFIX,                      # the jobs look for it in the same place first
            # The image of this container, if its Slurm is in use: the pods of jobs copy it from there. Else they see it where it is, as in a workspace
            "slurm_image": env.get("SLURM_MIO_HEAD_IMAGE", "") if slurm.PREFIX == pods.SLURM else "",
            "image": env["SLURM_MIO_IMAGE"],            # of the shell. A job that names no other gets the same, so that what is set up there works in the job
        }
        self.data = self.cluster["data"]
        self.kube = kube.Kube(self.cluster["namespace"])        # the broker has one of its own: a connection is not for two threads
        self.stopping = threading.Event()
        self.ctld = None
        self.started = 0
        self.quick_ends = 0
        self.seen = 0                   # when the broker last had a complete look, and found nothing
        self.busy = time.time()
        self.closing = False            # whether this head wants to end, and takes no new jobs

    # ------------------------------------------------------------ the state directory
    def lock(self):
        """Kubernetes alone cannot guarantee one head: on a machine that does not answer, a pod
        that is deleted may still be running. So the lock is where the state is."""
        self.lock_file = open(self.data + "/lock", "a")
        told = False
        while not self.stopping.is_set():
            try:
                fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if not told:
                    log("another head holds the lock:", self.read("owner"))
                    told = True
                time.sleep(0.5)
        sys.exit(AGAIN)

    def read(self, name):
        try:
            with open(f"{self.data}/{name}") as f:
                return f.read().strip()
        except FileNotFoundError:
            return ""

    def right_place(self):
        """Is this a pod in which a head can work? Returns what is wrong, for the user."""
        if not os.path.isdir(os.path.dirname(self.data)):
            return f"the controller's container has no directory {os.path.dirname(self.data)}. The manifest has to mount the user's directories, because the webhook gives them only to the first container"
        if not os.access(slurm.PREFIX + "/sbin/slurmctld", os.X_OK):
            return f"the controller's container has no Slurm in {slurm.PREFIX}"
        return ""

    def other_workspace(self):
        """The last head may have been taken away before its jobs had ended. They know only their own workspace."""
        theirs, ours = self.read("workspace"), self.cluster["workspace"]
        if theirs and theirs != ours:
            return f"your Slurm still has jobs in the workspace {theirs}. Start it there: slurm-mio --workspace {theirs}. Or give them up: slurm-mio --reset"
        return ""

    def job_scripts(self):
        """What runs in the pods of jobs, in a directory for each version: a job
        never runs with other scripts than those of the head that made its pods."""
        to = f"{self.data}/job/{self.cluster['version']}"
        if not os.path.isdir(to):
            shutil.rmtree(to + ".new", ignore_errors=True)
            shutil.copytree(JOB_SCRIPTS, to + ".new")
            os.rename(to + ".new", to)

    def whole_state(self):
        """slurmctld does not read its *.old files by itself. Without job_state
        it would start with an empty job table and delete every batch script."""
        for name in STATE:
            path = f"{self.data}/state/{name}"
            if os.path.exists(path) and os.path.getsize(path):
                continue
            for other in (path + ".new", path + ".old"):
                if os.path.exists(other) and os.path.getsize(other):
                    shutil.copy2(other, path)
                    log("state:", name, "was missing, took", other)
                    break

    def reset(self):
        """slurm-mio --reset: begin with an empty queue. The client leaves a number at the Service, and the manifest brings it here. It is
        still there when this container starts again, so the last one that was obeyed is kept with the data. A lower one is that of an old
        pod, which a lost machine has brought back. Only with the lock: the last head may still be writing."""
        wanted, done = int(os.environ.get("SLURM_MIO_RESET") or 0), int(self.read("reset") or 0)
        if wanted <= done:
            return
        self.whole_state()
        conf.write(self.data + "/first-job", f"{self.next_job()}\n")
        state, old = self.data + "/state", self.data + "/state.before-reset"
        if os.path.isdir(state):                        # not if the last try got this far
            if os.path.isdir(old):
                shutil.rmtree(old)
            os.rename(state, old)
        conf.write(self.data + "/workspace", "")
        conf.write(self.data + "/reset", f"{wanted}\n")
        log("reset: the queue is empty. The old one is in", old)

    def next_job(self):
        """The number for the next job. After a reset they go on: with old numbers new jobs would write over the output of old ones, slurm-1000.out,
        and their gangs would have the names of some whose pods are perhaps still ending. slurmctld keeps it at the beginning of
        job_state, after a text and the version and time of the file. That may be unreadable, so look also at what else has the numbers of jobs."""
        found = [conf.FIRST_JOB, int(self.read("first-job") or 0)]
        found += [int(n) + 1 for n in re.findall(r"/job\.(\d+)$", "\n".join(glob.glob(self.data + "/state/hash.*/job.*")), re.M)]
        with contextlib.suppress(OSError), open(self.data + "/jobcomp.txt", errors="replace") as f:
            found += [int(n) + 1 for n in re.findall(r"^JobId=(\d+)", f.read(), re.M)]
        found.append(records.last_job(self.data + "/jobs.db") + 1)
        with contextlib.suppress(OSError, struct.error), open(self.data + "/state/job_state", "rb") as f:
            begin, name = f.read(64), b"PROTOCOL_VERSION\0"
            if begin[4:4 + len(name)] == name:
                found.append(struct.unpack_from(">HQI", begin, 4 + len(name))[2])
        return max(n for n in found if n < MOST_JOBS)

    def one_name(self):
        """Some machines put a line for the pod's uid into /etc/passwd, with the group 0, and initenv-createhomedir.sh keeps it before
        the user's own. slurmctld would take that group, and stop: "Failed to set GID to 0". Not needed when initenv takes it out."""
        path, uid = os.environ.get("NSS_WRAPPER_PASSWD"), str(os.getuid())
        if not path or uid == "0":
            return
        with contextlib.suppress(OSError), open(path) as f:
            lines = f.readlines()
            ours = [line for line in lines if line.split(":")[2:3] == [uid]]
            wrong = [line for line in ours if line.split(":")[3:4] == ["0"]]
            if wrong and len(wrong) < len(ours):
                conf.write(path, "".join(line for line in lines if line not in wrong), 0o644)

    # ------------------------------------------------------------ slurmctld
    def local_conf(self):
        """What slurmctld reads, and the commands in the shell."""
        os.makedirs(SHARED + "/conf", mode=0o700, exist_ok=True)
        for name in ("slurm.key", "cgroup.conf"):
            shutil.copy2(f"{self.data}/{name}", f"{SHARED}/conf/{name}")
        conf.write(SHARED + "/conf/job_submit.lua", conf.submit_rules(self.settings, self.home))
        # This pod's own name, not the Service's, which leads nowhere until Kubernetes has seen that slurmctld answers
        text = re.sub(r"^SlurmctldHost=.*", "SlurmctldHost=" + socket.gethostname(), self.read("slurm.conf") + "\n", flags=re.M)
        text += conf.plugin_dir(slurm.PREFIX) + conf.steps_conf(slurm.PREFIX, LOCAL + "/steps")
        conf.write(SHARED + "/conf/slurm.conf", text)
        conf.write(SHARED + "/conf/sacct.conf", conf.sacct_conf(text, self.cluster))
        os.environ["SLURM_CONF"] = SHARED + "/conf/slurm.conf"
        self.modules()

    def modules(self):
        """"module" for the shell, as the pods of jobs have it (job/modules). Each file is replaced as a whole, because somebody
        may be in the shell when this container starts again."""
        here, there = JOB_SCRIPTS + "/modules", SHARED + "/modules"
        for directory, _, names in os.walk(here):
            to = os.path.join(there, os.path.relpath(directory, here))
            os.makedirs(to, mode=0o700, exist_ok=True)
            for name in names:
                with open(f"{directory}/{name}", "rb") as f:
                    conf.write(f"{to}/{name}", f.read(), 0o700)
        for name, to in (("images", self.data + "/images"), ("my-names", self.home + "/private/.slurm-mio-names")):
            if not os.path.lexists(f"{there}/{name}"):
                os.symlink(to, f"{there}/{name}")

    def start_slurmctld(self):
        self.whole_state()
        with open(self.data + "/log/slurmctld.log", "a") as out:
            self.ctld = subprocess.Popen([slurm.PREFIX + "/sbin/slurmctld", "-D"], stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True)
        self.started = time.monotonic()
        while not slurm.answers():
            if self.ctld.poll() is not None:
                last = "".join(open(self.data + "/log/slurmctld.log").readlines()[-5:])
                log("slurmctld ended at its start:", last)
                tell_user(last)
                return False
            time.sleep(0.1)
        log("slurmctld answers")
        return True

    def start(self):
        """Start slurmctld until it runs. If it ends by itself with a reason, or is killed again and again, it is left to
        Kubernetes, which starts this container again, and waits longer each time."""
        for _ in range(20):
            if self.start_slurmctld():
                return True
            if self.ctld.returncode > 0 or self.stopping.is_set():
                break
        return False

    def stop_slurmctld(self):
        if self.ctld and self.ctld.poll() is None:
            self.ctld.terminate()
            try:
                self.ctld.wait(25)
            except subprocess.TimeoutExpired:
                self.ctld.kill()
                self.ctld.wait()
        log("slurmctld ended with", self.ctld.returncode if self.ctld else None)

    # ------------------------------------------------------------ close
    def idle(self):
        """Seconds for which nothing was alive, and nobody was in the shell."""
        if time.time() - self.seen > 30 or time.monotonic() - self.started < 60:
            self.busy = time.time()
        with contextlib.suppress(FileNotFoundError):
            self.busy = max(self.busy, os.path.getmtime(SHARED + "/in-use"))        # head.json has the loop that touches it
        return time.time() - self.busy

    def close(self):
        """Delete this pod, if still nothing is going on. Nobody would make another one for a job that comes after the look.
        So from before the look no job is taken, and sbatch says so. Called again until TERM comes, or until it is given up."""
        if not self.closing:
            log("idle: closing")
        self.closing = True
        try:
            slurm.open_partition("batch", False)
            if self.idle() > self.settings["idle_seconds"] and not self.live_jobs():
                trouble = self.kube.delete_pod(os.environ["POD_NAME"], os.environ["POD_UID"])
                if not trouble:
                    self.stopping.wait(60)
                    return
                log("cannot close:", trouble)
            else:
                log("not closing: somebody is here again")
            slurm.open_partition("batch")
            self.closing = False
        except (slurm.Away, kube.Trouble) as e:         # the pod may be deleted all the same, so no job is taken yet
            log("closing, no answer:", e)
            return
        self.busy = time.time()                         # do not ask again at once

    def live_jobs(self):
        return any(set(j["job_state"]) & LIVE - {"COMPLETING"} for j in slurm.show("job"))

    def leave(self):
        """Kubernetes ends this pod. If nothing is left to do, the next head may take another workspace."""
        time.sleep(max(0, self.started + SURE - time.monotonic()))      # a slurmctld that has just started may wrongly say that there are no jobs
        done = False
        with contextlib.suppress(slurm.Away):
            done = not self.live_jobs()
        if done:
            conf.write(self.data + "/workspace", "")
        self.stop_slurmctld()

    # ------------------------------------------------------------ the broker, in a thread of its own
    def broke(self):
        out = open(self.data + "/log/broker.log", "a")

        def tell(*words):
            log(*words, file=out)
        broker = Broker(self.cluster, self.settings, Slurm(), kube.Kube(self.cluster["namespace"], tell), tell)
        record = records.Records(self.cluster, tell, LOCAL + "/jobs.db", steps=LOCAL + "/steps")
        tell("broker start")
        while not self.stopping.is_set():
            waits = True
            try:
                if not os.path.exists(self.data + "/broker-off"):       # for tests and repairs
                    waits = broker.round()
                    record.round(broker.everything, broker.going)
                    if waits or broker.alive:
                        self.busy = time.time()
                    self.seen = time.time()
            except (slurm.Away, kube.Trouble) as e:
                tell("no answer:", e)
            except Exception as e:                      # one strange job must not stop the others' pods
                tell("ERROR", type(e).__name__, e, "line", e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else "?")
            self.stopping.wait(1 if waits else 2)
        record.finish()

    # ------------------------------------------------------------
    def run(self):
        signal.signal(signal.SIGTERM, lambda *_: self.stopping.set())
        os.umask(0o077)
        os.makedirs(LOCAL + "/spool", exist_ok=True)
        if trouble := self.right_place():
            return give_up(trouble)
        os.makedirs(self.data, mode=0o700, exist_ok=True)
        self.lock()
        self.one_name()
        self.reset()
        self.cluster["first_job"] = int(self.read("first-job") or conf.FIRST_JOB)
        if trouble := self.other_workspace():
            return give_up(trouble)
        conf.write(self.data + "/owner", f"{os.environ['POD_NAME']} {time.strftime('%FT%TZ', time.gmtime())}\n")
        conf.write(self.data + "/workspace", self.cluster["workspace"] + "\n")
        conf.prepare(self.cluster, self.settings)
        conf.write(self.data + "/version", subprocess.run([slurm.PREFIX + "/sbin/slurmctld", "-V"], capture_output=True, text=True).stdout)     # for node-entry.sh
        self.job_scripts()
        self.local_conf()
        if not self.start():
            return AGAIN
        broker = threading.Thread(target=self.broke, daemon=True)
        broker.start()
        while not self.stopping.wait(1):
            if self.ctld.poll() is not None:
                log("slurmctld ended with", self.ctld.returncode)
                self.quick_ends = self.quick_ends + 1 if time.monotonic() - self.started < 5 else 0
                if self.quick_ends > 20 or not self.start():
                    return AGAIN
            if self.closing or self.idle() > self.settings["idle_seconds"]:
                self.close()                            # and then TERM comes
        log("TERM from Kubernetes")
        broker.join(5)
        self.leave()
        return 0


def main():
    try:
        return Head().run()
    except settings.Wrong as e:
        return give_up(str(e))


def give_up(text):
    log(text)
    tell_user(text)
    return AGAIN


def tell_user(text):
    """Leave the reason for the end where client/slurm-mio finds it."""
    with contextlib.suppress(OSError), open("/dev/termination-log", "w") as f:
        f.write(text)


def script_version():
    """Changes with every change of the scripts, so that nobody has to think of it."""
    digest = hashlib.sha256()
    for path in sorted(glob.glob(JOB_SCRIPTS + "/**", recursive=True)):
        if os.path.isfile(path):
            with open(path, "rb") as f:
                digest.update(f.read())
    return digest.hexdigest()[:12]


if __name__ == "__main__":
    sys.exit(main())
