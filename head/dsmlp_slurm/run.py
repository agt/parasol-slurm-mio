"""The head's side of every command that a user types.

The script on the login node (client/dsmlp-slurm) starts this with
"kubectl exec", in one of three ways:

    call            The command, its environment and the job script come as one
                    framed request, and its output goes back as one framed
                    reply. For everything that ends by itself.
    control         The same request for srun, salloc and the like. The stream
                    stays open beside the command. It says when the command has
                    ended, and with what status. When it breaks, or the login
                    side is silent for a minute, the command is ended.
    attach TOKEN    Run the command whose request came by "control", on the
                    user's terminal or pipes. Nothing but the command's own
                    output passes here.

A request has a token. However often it is sent, it runs once: a later copy
gets the reply of the first.
"""
import contextlib
import fcntl
import json
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time

from . import frames, settings, slurm, submit

RUN = os.environ.get("DSMLP_SLURM_RUN", "/run/dsmlp-slurm")
LIVE = ("srun", "salloc", "sattach")
COMMANDS = LIVE + ("sbatch", "squeue", "scancel", "scontrol", "sinfo", "sstat")
LOOKING = ("squeue", "sinfo", "sstat")          # does not keep an idle head open
SILENCE = 60                                    # seconds without a word from the login node before a live command is ended
CONTROLLER = 60                                 # seconds to wait for slurmctld, which may be starting again


class Closing(Exception):
    """The head is not ready, or is about to close. Nothing was done."""


def die(tool, text):
    return f"{tool}: error: {text}\n".encode("utf-8", "surrogateescape")


class Request:
    """One typed command, with a directory of its own in the head."""

    def __init__(self, token):
        if not re.fullmatch(r"[\w.-]{8,80}", token):
            raise frames.Broken("the token is not valid")
        self.token, self.dir = token, f"{RUN}/requests/{token}"
        os.makedirs(self.dir, mode=0o700, exist_ok=True)

    def path(self, name):
        return f"{self.dir}/{name}"

    def has(self, name):
        return os.path.exists(self.path(name))

    def get(self, name):
        with open(self.path(name), "rb") as f:
            return f.read()

    def put(self, name, data=b""):
        """Whole or not at all."""
        with open(self.path(name + ".new"), "wb") as f:
            f.write(data)
        os.rename(self.path(name + ".new"), self.path(name))

    @contextlib.contextmanager
    def lock(self):
        with open(self.path("lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def load(self, parts):
        self.meta = frames.pairs(parts["meta"])
        self.tool = self.meta.get("tool", "")
        self.args = frames.words(parts["args"])
        self.env = frames.pairs(parts["env"])
        self.script = parts.get("script")
        if self.tool not in COMMANDS + ("waitjob",):
            raise frames.Broken(f"{self.tool} is not one of the commands")

    def prepare(self, base):
        """What to run; raises submit.Refused or submit.NeedScript."""
        place = submit.Place(base["HOME"], self.meta.get("directory", ""), in_pod=self.meta.get("where") == "pod",
                             login_root=self.meta.get("root", ""))
        if self.tool in ("sbatch", "srun", "salloc"):
            typed = submit.Typed(self.tool, self.args, place, self.env, self.token, self.script, self.meta.get("script-word", ""))
            return submit.prepare(typed, settings.load()["gpu_classes"], is_dir)
        return submit.Ready(self.args, submit.slurm_input(self.tool, self.env), base["HOME"])


def is_dir(path):
    with contextlib.suppress(OSError):
        os.listdir(os.path.dirname(path))       # or NFS goes on saying for a while that a new name does not exist
    return os.path.isdir(path)


@contextlib.contextmanager
def in_use():
    """Hold the head open, or raise Closing. Gives the environment that Slurm's
    commands need, which head.py writes when slurmctld is ready."""
    with open(f"{RUN}/use.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            with open(f"{RUN}/env.json") as e:
                base = json.load(e)
        except (BlockingIOError, FileNotFoundError):
            raise Closing from None
        yield base


def used():
    with open(f"{RUN}/used", "w"):
        pass


# ---------------------------------------------------------------- call

def repeatable(tool, args):
    """May it run twice? Only what reads, or what does nothing new the second time."""
    words = [a for a in args if not a.startswith("-")]
    if tool == "scancel":
        return not any(re.match(r"--?s", a) and not a.startswith("--state") for a in args)
    if tool == "scontrol":
        return bool(words) and (words[0] in ("show", "ping", "write", "hold", "uhold", "release")
                                or words[0] == "update" and not re.search(r"[+-]=", " ".join(words)))
    return tool in LOOKING + ("waitjob",)


def reply(**values):
    out, err = values.pop("out", b""), values.pop("err", b"")
    meta = b"".join(f"{k.replace('_', '-')}={v}\0".encode() for k, v in values.items())
    return frames.pack("reply", {"meta": meta, "out": out, "err": err})


def call():
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        parts = frames.read(0, "request")
        request = Request(frames.pairs(parts["meta"]).get("token", ""))
        request.load(parts)
        with in_use() as base:
            answer = once(request, base)
    except frames.Broken as e:                  # nothing was done with it
        answer = reply(state="broken", reason=e)
    except Closing:
        answer = reply(state="closing")
    with contextlib.suppress(BrokenPipeError):
        sys.stdout.buffer.write(answer)
        sys.stdout.buffer.flush()


def once(request, base):
    """Run the request, or return the reply that it got before."""
    with request.lock():                        # a copy waits here for the first one
        if request.has("reply"):
            return request.get("reply")
        # Did it perhaps run already: in a head before this one, or in a process that died here?
        doubt = request.has("started") or request.meta.get("sent-to", "") not in ("", base["POD_NAME"])
        if request.tool not in LOOKING:
            used()
        try:
            ready = None if request.tool == "waitjob" else request.prepare(base)
        except submit.NeedScript as e:
            return reply(state="need", word=e.word)
        except submit.Refused as e:
            return reply(state="done", rc=1, err=die(request.tool, e))
        request.put("started")
        answer = waitjob(request, base) if request.tool == "waitjob" else execute(request, ready, base, doubt)
        request.put("reply", answer)
        return answer


def execute(request, ready, base, doubt):
    tool, env = request.tool, {**base, **ready.env}
    os.umask(int(request.meta.get("umask", "022"), 8))
    command, data = [slurm.program(tool), *ready.args], None
    if ready.script is not None and ready.script_name:
        os.makedirs(request.path("script"), mode=0o700, exist_ok=True)
        command.append(request.path("script/" + ready.script_name))
        with open(command[-1], "wb") as f:
            f.write(ready.script)
    elif ready.script is not None:
        data = ready.script
    command += ready.rest
    notes = b"".join(f"{tool}: note: {n}\n".encode("utf-8", "surrogateescape") for n in ready.notes)
    until = time.monotonic() + CONTROLLER
    while True:
        slurm.answers(max(0, until - time.monotonic()))
        if doubt and tool == "sbatch":
            try:
                if found := slurm.jobs_of(request.token, base):
                    line = found[0] if any(a.startswith("--parsable") for a in ready.args) else f"Submitted batch job {found[0]}"
                    return submitted(ready, 0, (line + "\n").encode(), notes)
                doubt = False
            except slurm.Away as e:
                if time.monotonic() < until:
                    time.sleep(1)
                    continue
                return reply(state="done", rc=1, err=notes + die(tool, f"Slurm does not answer ({e}). The job may have been submitted; "
                                                                        "look with squeue before you submit it again"))
        if doubt and not repeatable(tool, request.args):
            return reply(state="done", rc=1, err=notes + die(tool, "the connection broke while this ran, and it may or may not have "
                                                                   "taken effect. Look before you repeat it"))
        r = subprocess.run(command, cwd=ready.cwd, env=env, capture_output=True, **({"input": data} if data is not None else {"stdin": subprocess.DEVNULL}))
        if r.returncode and slurm.LOST.search(r.stderr.decode("utf-8", "replace")) and time.monotonic() < until:
            doubt = True                        # slurmctld went away under it, and nobody knows whether it got through
            time.sleep(1)
            continue
        out = r.stdout
        if tool == "squeue" and env.get("SQUEUE_FORMAT2", "") == base.get("SQUEUE_FORMAT2") and not any(a.startswith(("-o", "-O", "--format", "--Format", "--json", "--yaml")) for a in ready.args):
            out = re.sub(rb" \(null\) *$", b"", out, flags=re.M)     # our own format, and a job without a message
        return submitted(ready, r.returncode, out, notes + r.stderr)


def submitted(ready, rc, out, err):
    """The reply to a command that ran. After "sbatch --wait" the login side asks again and again instead of holding a silent stream open."""
    more = {}
    if ready.batch and ready.wait and rc == 0 and (job := re.search(rb"\d+", out)):
        more["wait"] = job.group().decode()
    return reply(state="done", rc=rc if rc >= 0 else 128 - rc, out=out, err=err, **more)


def waitjob(request, base):
    """Wait a few minutes for a job to end. Its exit status is the highest of
    all its elements, as with "sbatch --wait"."""
    until = time.monotonic() + float(request.meta.get("seconds", 240))
    while time.monotonic() < until:
        rc, out, err = slurm.run("scontrol", "-o", "show", "job", request.args[0], env=base)
        if rc and "Invalid job id" in err:
            return reply(state="done", rc=1, err=die("sbatch", f"Slurm no longer knows job {request.args[0]}"))
        if not rc and out and not re.search(r"JobState=(PENDING|RUNNING|CONFIGURING|COMPLETING|SUSPENDED|STOPPED|REQUEUED)", out):
            codes = [1 if int(s) else int(c) for c, s in re.findall(r" ExitCode=(\d+):(\d+)", out)]
            failed = 0 if re.search(r"JobState=COMPLETED", out) else 1
            return reply(state="done", rc=max(codes + [failed]))
        time.sleep(2)
    return reply(state="again")


# ---------------------------------------------------------------- control and attach

def say(text):
    """One line to the login node. False if nobody is there."""
    try:
        os.write(1, (text + "\n").encode())
        return True
    except OSError:
        return False


def control():
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    try:
        parts = frames.read(0, "request")
        request = Request(frames.pairs(parts["meta"]).get("token", ""))
        request.load(parts)
        with in_use() as base:
            if request.tool not in LIVE + ("squeue",):
                raise frames.Broken(f"{request.tool} does not run this way")
            if running() >= settings.load()["live_commands"]:
                say("refused too many srun and salloc commands are open at once; use sbatch")
                return
            used()
            request.put("request", frames.pack("request", parts))
            if say("ready"):
                watch(request, base)
    except frames.Broken as e:
        say(f"broken {e}")
    except Closing:
        say("closing")


def running():
    count = 0
    for token in os.listdir(f"{RUN}/requests"):
        d = f"{RUN}/requests/{token}/"
        count += os.path.exists(d + "request") and not os.path.exists(d + "exit")
    return count


def watch(request, base):
    """Stay beside the command until it ends, or end it when the user's side is gone."""
    heard = time.monotonic()
    while True:
        if request.has("exit"):
            say("exit " + request.get("exit").decode())
            return
        if select.select([0], [], [], 0.1)[0]:
            data = os.read(0, 4096)
            if not data or b"end" in data:
                break
            heard = time.monotonic()
        if time.monotonic() - heard > SILENCE:
            break
    say("ended " + ("started" if end(request, base) else "unstarted"))


def end(request, base):
    """End the command and its job. Returns whether it had started."""
    with request.lock():                        # it either has its pid file by now, or will never start
        request.put("cancelled")
        pid = int(request.get("pid")) if request.has("pid") else 0
    if not pid:
        request.put("exit", b"130")
        return False
    for number, seconds in ((signal.SIGHUP, 3), (signal.SIGTERM, 5), (signal.SIGKILL, 2)):
        if request.has("exit"):
            break
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, number)
        until = time.monotonic() + seconds
        while time.monotonic() < until and not request.has("exit"):
            time.sleep(0.05)
    # Its job, if it left one: a srun that was killed tells slurmctld nothing
    for _ in range(30):
        with contextlib.suppress(slurm.Away):
            for job in slurm.jobs_of(request.token, base):
                slurm.run("scancel", "--quiet", job, env=base)
            break
        time.sleep(2)
    if not request.has("exit"):
        request.put("exit", b"137")
    return True


def attach(token):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    request = Request(token)
    with request.lock():
        if request.has("cancelled") or request.has("started") or not request.has("request"):
            return
        request.put("started")
        fd = os.open(request.path("request"), os.O_RDONLY)
        request.load(frames.read(fd, "request"))
        os.close(fd)
        tool = request.tool
        try:
            with open(f"{RUN}/env.json") as f:
                base = json.load(f)
            ready = request.prepare(base)
        except submit.Refused as e:
            write(2, die(tool, e))
            request.put("exit", b"1")
            return
        for note in ready.notes:
            write(2, f"{tool}: note: {note}\n".encode("utf-8", "surrogateescape"))
        slurm.answers(CONTROLLER)
        if request.meta.get("term"):
            ready.env["TERM"] = request.meta["term"]
        for number in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
            signal.signal(number, lambda *_: None)          # they are for the command; a handler is not inherited, "ignore" would be
        os.umask(int(request.meta.get("umask", "022"), 8))
        child = subprocess.Popen(command_line(tool, ready), cwd=ready.cwd, env={**base, **ready.env},
                                 preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
        request.put("pid", str(child.pid).encode())
    threading.Thread(target=keep_alive, daemon=True).start()
    rc = child.wait()
    request.put("exit", str(rc if rc >= 0 else 128 - rc).encode())


def command_line(tool, ready):
    """The command of "salloc COMMAND" would run in the head. It runs where
    salloc alone puts its shell, on the first node of the job."""
    if tool == "squeue" and not os.isatty(1):           # squeue -i, which would keep its lists until it has 4 KB of them
        return ["stdbuf", "-oL", slurm.program(tool), *ready.args]
    if tool == "salloc" and ready.rest:
        return [slurm.program(tool), *ready.args, slurm.program("srun"), "--interactive", "--preserve-env", *(["--pty"] if os.isatty(0) else []), *ready.rest]
    return [slurm.program(tool), *ready.args, *ready.rest]


def keep_alive():
    """A stream that is silent for four hours is cut. A NUL does not show on a
    terminal, and the login side takes it out of standard error elsewhere."""
    while True:
        time.sleep(float(os.environ.get("DSMLP_SLURM_NUL", 1800)))
        write(2, b"\0")


def write(fd, data):
    with contextlib.suppress(OSError):
        os.write(fd, data)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "attach" and len(sys.argv) == 3:
        attach(sys.argv[2])
    elif mode in ("call", "control"):
        {"call": call, "control": control}[mode]()
    else:
        sys.exit("usage: run call | run control | run attach TOKEN")


if __name__ == "__main__":
    main()
