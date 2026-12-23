"""The controller's container in the head pod: one slurmctld on the user's state
directory behind a lock, the broker beside it, and an end when there is nothing
to do. The user types in the other container of the pod, the shell.

When this program ends, Kubernetes starts the container again, and the shell
goes on. To close, it asks Kubernetes to have no head pod any more.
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
import subprocess
import sys
import threading
import time

from . import conf, kube, pods, settings, slurm
from .broker import LIVE, Broker, Slurm

LOCAL = "/tmp/slurm"
SHARED = "/run/slurmctld"               # both containers of the pod have it: the socket on which slurmctld says who a user is, slurm.conf, and the sign that the shell is in use
PACKAGE = os.path.dirname(os.path.abspath(__file__))
JOB_SCRIPTS = os.environ.get("SLURM_MIO_JOB_SCRIPTS", os.path.join(PACKAGE, "../../job"))
AGAIN = 75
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
        self.closing = False            # whether this head has asked for its own end

    # ------------------------------------------------------------ the state directory
    def lock(self):
        """Kubernetes alone cannot guarantee one head: the pod of a deleted Job
        may still be running. So the lock is where the state is."""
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
            return f"the controller's container has no directory {os.path.dirname(self.data)}. The webhook has to give both containers of the pod the user's directories"
        if not os.access(slurm.PREFIX + "/sbin/slurmctld", os.X_OK):
            return f"the controller's container has no Slurm in {slurm.PREFIX}"
        return ""

    def other_workspace(self):
        """The last head may have been taken away before its jobs had ended. They know only their own workspace."""
        theirs, ours = self.read("workspace"), self.cluster["workspace"]
        if theirs and theirs != ours:
            return f"your Slurm still has jobs in the workspace {theirs}. Start it there: slurm-mio --workspace {theirs}"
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

    # ------------------------------------------------------------ slurmctld
    def local_conf(self):
        """What slurmctld reads, and the commands in the shell."""
        os.makedirs(SHARED + "/conf", mode=0o700, exist_ok=True)
        for name in ("slurm.key", "cgroup.conf"):
            shutil.copy2(f"{self.data}/{name}", f"{SHARED}/conf/{name}")
        conf.write(SHARED + "/conf/job_submit.lua", conf.submit_rules(self.settings, self.home))
        # This pod's own name, not the Service's, which leads nowhere until Kubernetes has seen that slurmctld answers
        text = re.sub(r"^SlurmctldHost=.*", "SlurmctldHost=" + socket.gethostname(), self.read("slurm.conf") + "\n", flags=re.M)
        conf.write(SHARED + "/conf/slurm.conf", text + conf.plugin_dir(slurm.PREFIX))
        os.environ["SLURM_CONF"] = SHARED + "/conf/slurm.conf"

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
        """Ask for the end of this pod. A job can still come until slurmctld ends: see leave()."""
        log("idle: closing")
        self.closing = True
        try:
            trouble = self.kube.scale(self.cluster["name"] + "-head", 0)
            self.closing = not trouble
        except kube.Trouble as e:                       # perhaps it was done all the same
            trouble = str(e)
        if trouble:
            log("cannot close:", trouble)
        self.busy = time.time()                         # do not ask again at once

    def leave(self):
        """Kubernetes ends this pod. If nothing is left to do, the next head may take another workspace.
        If a job has come after this head asked for its end, there has to be a next one, or the job
        would wait until the user comes back. When somebody else wanted the end, it stays at that."""
        time.sleep(max(0, self.started + SURE - time.monotonic()))      # a slurmctld that has just started may wrongly say that there are no jobs
        done = False
        with contextlib.suppress(slurm.Away):
            done = not any(set(j["job_state"]) & LIVE - {"COMPLETING"} for j in slurm.show("job"))
        if done:
            conf.write(self.data + "/workspace", "")
        self.stop_slurmctld()
        if self.closing and not done:
            log("a job has come while this head was closing: asking for another head")
            try:
                trouble = self.kube.scale(self.cluster["name"] + "-head", 1)
            except kube.Trouble as e:
                trouble = str(e)
            if trouble:
                log("cannot ask for another head:", trouble)

    # ------------------------------------------------------------ the broker, in a thread of its own
    def broke(self):
        out = open(self.data + "/log/broker.log", "a")

        def tell(*words):
            log(*words, file=out)
        broker = Broker(self.cluster, self.settings, Slurm(), kube.Kube(self.cluster["namespace"]), tell)
        tell("broker start")
        while not self.stopping.is_set():
            waits = True
            try:
                if not os.path.exists(self.data + "/broker-off"):       # for tests and repairs
                    waits = broker.round()
                    if waits or broker.alive:
                        self.busy = time.time()
                    self.seen = time.time()
            except (slurm.Away, kube.Trouble) as e:
                tell("no answer:", e)
            except Exception as e:                      # one strange job must not stop the others' pods
                tell("ERROR", type(e).__name__, e, "line", e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else "?")
            self.stopping.wait(1 if waits else 2)

    # ------------------------------------------------------------
    def run(self):
        signal.signal(signal.SIGTERM, lambda *_: self.stopping.set())
        os.umask(0o077)
        os.makedirs(LOCAL + "/spool", exist_ok=True)
        if trouble := self.right_place():
            return give_up(trouble)
        os.makedirs(self.data, mode=0o700, exist_ok=True)
        self.lock()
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
        threading.Thread(target=self.broke, daemon=True).start()
        while not self.stopping.wait(1):
            if self.ctld.poll() is not None:
                log("slurmctld ended with", self.ctld.returncode)
                self.quick_ends = self.quick_ends + 1 if time.monotonic() - self.started < 5 else 0
                if self.quick_ends > 20 or not self.start():
                    return AGAIN
            if self.idle() > self.settings["idle_seconds"]:
                self.close()                            # and then TERM comes
        log("TERM from Kubernetes")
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
    for path in sorted(glob.glob(JOB_SCRIPTS + "/*")):
        with open(path, "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()[:12]


if __name__ == "__main__":
    sys.exit(main())
