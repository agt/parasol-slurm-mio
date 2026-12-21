"""The life of the head pod: one slurmctld on the user's state directory behind
a lock, the broker beside it, and a safe close when there is nothing to do.

Exit status 0: closed because idle, and the Kubernetes Job is complete.
Anything else: Kubernetes makes a new pod.
"""
import contextlib
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

from . import conf, kube, settings, slurm
from .broker import LIVE, Broker, Slurm

RUN = os.environ.get("SLURM_MIO_RUN", "/run/slurm-mio")
LOCAL = "/tmp/slurm"
JOB_SCRIPTS = os.environ.get("SLURM_MIO_JOB_SCRIPTS", os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../job"))
CLIENT = os.environ.get("SLURM_MIO_CLIENT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../client/slurm-mio"))
AGAIN = 75
STATE = ("job_state", "node_state", "part_state", "resv_state", "trigger_state", "last_tres", "assoc_mgr_state", "assoc_usage", "qos_usage", "fed_mgr_state")


def log(*words, file=None):
    t = time.time()
    line = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) + ".%03d " % (t % 1 * 1000) + " ".join(str(w) for w in words)
    print(line, file=file or sys.stdout, flush=True)


class Head:
    def __init__(self):
        env = os.environ
        self.settings = settings.load()
        self.home = env["HOME"]
        self.cluster = {
            "name": env["SLURM_MIO_CLUSTER"], "workspace": env["SLURM_MIO_WORKSPACE"], "namespace": env["SLURM_MIO_NAMESPACE"],
            "user": env["USER"], "data": env.get("SLURM_MIO_DATA", self.home + "/private/.slurm-mio"),
            "job_prefix": env.get("SLURM_MIO_JOB_PREFIX", "slurm"), "version": script_version(),
            # The manifest that made the Service gives its name. One older than SLURM_MIO_SERVICE gave it the cluster's name.
            "service": env.get("SLURM_MIO_SERVICE", env["SLURM_MIO_CLUSTER"]),
        }
        self.data = self.cluster["data"]
        self.stopping = threading.Event()
        self.ctld = None
        self.started = 0
        self.restarts = 0
        self.seen = 0                   # when the broker last had a complete look, and found nothing
        self.busy = time.time()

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

    def job_scripts(self):
        """The scripts for job pods, in a directory for each version: a job never
        runs with other scripts than those of the head that made its pods."""
        to = f"{self.data}/job/{self.cluster['version']}"
        if not os.path.isdir(to):
            shutil.rmtree(to + ".new", ignore_errors=True)
            shutil.copytree(JOB_SCRIPTS, to + ".new")
            shutil.copy2(CLIENT, to + ".new/slurm-mio")
            os.mkdir(to + ".new/bin")                       # before Slurm's commands in a job's PATH: sbatch there has the same rules as on the login node
            os.symlink("../slurm-mio", to + ".new/bin/sbatch")
            os.rename(to + ".new", to)
        c = self.cluster
        conf.write(to + "/client.conf", f"WHERE=pod user={c['user']} CLUSTER={c['name']} NAMESPACE={c['namespace']} DATA={self.data} MANIFEST={self.data}/head.json IMAGE=\n"
                   f"RUN=({os.environ.get('SLURM_MIO_RUN_COMMAND', 'slurm-mio-run')})\n")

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
        os.makedirs(LOCAL + "/conf", mode=0o700, exist_ok=True)
        for name in ("slurm.key", "cgroup.conf"):
            shutil.copy2(f"{self.data}/{name}", f"{LOCAL}/conf/{name}")
        # This pod's own name, not the Service's, or slurmctld could not call back a srun or salloc that waits in this pod
        text = re.sub(r"^SlurmctldHost=.*", "SlurmctldHost=" + socket.gethostname(), self.read("slurm.conf") + "\n", flags=re.M)
        conf.write(LOCAL + "/conf/slurm.conf", text + conf.plugin_dir(slurm.PREFIX))
        os.environ["SLURM_CONF"] = LOCAL + "/conf/slurm.conf"

    def start_slurmctld(self):
        self.whole_state()
        with open(self.data + "/log/slurmctld.log", "a") as out:
            self.ctld = subprocess.Popen([slurm.PREFIX + "/sbin/slurmctld", "-D"], stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True)
        self.started = time.monotonic()
        while not slurm.answers():
            if self.ctld.poll() is not None:
                last = "".join(open(self.data + "/log/slurmctld.log").readlines()[-5:])
                log("slurmctld ended at its start:", last)
                with contextlib.suppress(OSError), open("/dev/termination-log", "w") as f:     # where the login script finds it
                    f.write(last)
                return False
            time.sleep(0.1)
        log("slurmctld answers")
        return True

    def stop_slurmctld(self):
        if self.ctld and self.ctld.poll() is None:
            self.ctld.terminate()
            try:
                self.ctld.wait(25)
            except subprocess.TimeoutExpired:
                self.ctld.kill()
                self.ctld.wait()
        log("slurmctld ended with", self.ctld.returncode if self.ctld else None)

    def cancel_orphans(self):
        """srun and salloc live in the head. This head is new, so those of the
        one before are dead, and pods would run for nobody."""
        for job in slurm.show("job", env=self.env):
            if job.get("batch_flag") or not set(job["job_state"]) & LIVE or "--no-shell" in (job["submit_line"] or ""):
                continue
            log(f"job {job['job_id']}: its srun or salloc ended with the head before")
            slurm.run("scontrol", "update", f"jobid={job['job_id']}", "admincomment=Its srun or salloc ended together with the head pod", env=self.env)
            slurm.run("scancel", str(job["job_id"]), env=self.env)

    # ------------------------------------------------------------ open and close
    def open(self):
        """From here on commands are taken."""
        keep = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TZ", "LD_PRELOAD", "SLURM_CONF", "POD_NAME")
        self.env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("NSS_WRAPPER_")}
        # The last column is the broker's message: why the job waits, or why it failed
        self.env["SQUEUE_FORMAT2"] = ("JobArrayID:.14 ,Partition:.6 ,Name:.10 ,StateCompact:.3 ,TimeUsed:.9 ,NumNodes:.6 ,NodeList:.20 ,Reason:16 ,admin_comment:-1")
        self.cancel_orphans()
        conf.write(f"{RUN}/env.json", json.dumps(self.env))
        conf.write(self.data + "/workspace", self.cluster["workspace"] + "\n")
        conf.write(self.data + "/head", os.environ["POD_NAME"] + "\n")
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.data + "/closed")

    def idle(self):
        """Seconds for which nothing was alive and nobody used the head."""
        if time.time() - self.seen > 30 or time.monotonic() - self.started < 60:
            self.busy = time.time()
        with contextlib.suppress(FileNotFoundError):
            self.busy = max(self.busy, os.path.getmtime(f"{RUN}/used"))
        return time.time() - self.busy

    def close(self):
        """Close, unless a command is running. While the lock is held every new
        command is turned away, and starts the next head."""
        with open(f"{RUN}/use.lock", "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.busy = time.time()
                return False
            try:
                if any(set(j["job_state"]) & LIVE for j in slurm.show("job", env=self.env)) or self.ctld.poll() is not None:
                    self.busy = time.time()
                    return False
            except slurm.Away:
                return False
            log("idle: closing")
            os.remove(f"{RUN}/env.json")
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.data + "/head")
        self.stopping.set()
        self.stop_slurmctld()
        conf.write(self.data + "/closed", time.strftime("%Y-%m-%dT%H:%M:%SZ\n", time.gmtime()))
        return True

    # ------------------------------------------------------------ the broker, in a thread of its own
    def broke(self):
        out = open(self.data + "/log/broker.log", "a")

        def tell(*words):
            log(*words, file=out)
        broker = Broker(self.cluster, self.settings, Slurm(self.env), kube.Kube(self.cluster["namespace"]), tell)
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
        os.makedirs(f"{RUN}/requests", exist_ok=True)
        os.makedirs(LOCAL + "/spool", exist_ok=True)
        os.makedirs(self.data, mode=0o700, exist_ok=True)
        self.lock()
        conf.write(self.data + "/owner", f"{os.environ['POD_NAME']} {time.strftime('%FT%TZ', time.gmtime())}\n")
        conf.prepare(self.cluster, self.settings)
        conf.write(self.data + "/version", subprocess.run([slurm.PREFIX + "/sbin/slurmctld", "-V"], capture_output=True, text=True).stdout)     # for node-entry.sh
        self.job_scripts()
        self.local_conf()
        if not self.start_slurmctld():
            return AGAIN
        self.open()
        threading.Thread(target=self.broke, daemon=True).start()
        while not self.stopping.wait(1):
            if self.ctld.poll() is not None:
                self.restarts += 1
                log("slurmctld ended with", self.ctld.returncode, "- start", self.restarts)
                if self.restarts > 10 or not self.start_slurmctld():
                    return AGAIN
            if self.idle() > self.settings["idle_seconds"] and self.close():
                return 0
        log("TERM from Kubernetes")
        self.stop_slurmctld()
        return AGAIN


def script_version():
    """Changes with every change of the scripts, so that nobody has to think of it."""
    digest = hashlib.sha256()
    for path in sorted(glob.glob(JOB_SCRIPTS + "/*")) + [CLIENT]:
        with open(path, "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()[:12]


if __name__ == "__main__":
    sys.exit(Head().run())
