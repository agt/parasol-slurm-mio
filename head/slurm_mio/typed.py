"""sbatch, srun and salloc as they are typed in one of the user's pods: first
PARASOL's own options and rules (submit.py), then Slurm's own command.
job/typed.sh starts this, and has seen to it that Slurm's commands work here.

srun and salloc take the place of this program. sbatch runs below it: when
slurmctld goes away under it, somebody has to find out whether the job got
through, and submit it again only if not.
"""
import contextlib
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time

from . import settings, slurm, submit

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What Slurm's own commands need of the environment. The rest stays here: the job's software comes from its image
KEEP = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TZ", "LD_PRELOAD", "SLURM_CONF", "SLURM_SACK_SOCKET")
# It is not known whether the job got through, or it did not because the head is closing (see head.py)
AGAIN = re.compile(rf"submission failed: .*({slurm.LOST.pattern}|Required partition not available)")
PATIENCE = float(os.environ.get("SLURM_MIO_PATIENCE", 180))         # seconds to wait for a head


def say(text):
    print(f"{sys.argv[1]}: {text}", file=sys.stderr, flush=True)


def read_script(name, directory):
    """The job script: its path and its text."""
    if name is None:
        if sys.stdin.isatty():
            say("reading the job script from the terminal; end it with Ctrl-D")
        return "", sys.stdin.buffer.read()
    if name[:1] not in "./":                    # where Slurm's sbatch looks: the job's directory, PATH, here
        places = (f"{d}/{name}" for d in (directory or ".", *os.environ.get("PATH", "").split(":")))
        name = next((p for p in places if os.path.isfile(p)), name)
    try:
        with open(name, "rb") as f:
            return os.path.abspath(name), f.read()
    except OSError as e:
        raise submit.Refused(f"cannot read the job script {name}: {e.strerror}") from None


def wait_for_head(env):
    """Return when a head takes jobs. One that is about to close says so by the
    state of its partition, and when it has gone the next one is started."""
    until = time.monotonic() + PATIENCE
    while time.monotonic() < until:
        rc, out, err = slurm.run("scontrol", "-o", "show", "partition", "batch", env=env, timeout=5)
        if "State=UP" in out:
            return
        if rc and not slurm.LOST.search(err):
            raise slurm.Away(err.strip())
        if subprocess.run([HERE + "/slurm-mio", "start"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode:
            raise slurm.Away("your Slurm does not start")
        time.sleep(0.5)
    raise slurm.Away(f"your Slurm has taken no jobs for {PATIENCE:.0f} seconds")


def end_with_us():
    """sbatch --wait stays for hours. It must not go on without this program, and hold the user's pipes open."""
    with contextlib.suppress(ImportError):
        import ctypes
        ctypes.CDLL(None).prctl(1, signal.SIGTERM)                  # PR_SET_PDEATHSIG


def attempt(command, env, given, wait):
    """Slurm's sbatch. Returns its exit status, and what it said about a lost connection, which is not for the user if all ends well."""
    lost = []
    with open(given, "rb") if given else contextlib.nullcontext() as stdin:
        child = subprocess.Popen(command, env=env, stdin=stdin, stderr=subprocess.PIPE, preexec_fn=end_with_us if wait else None)
    for line in child.stderr:
        text = line.decode("utf-8", "replace")
        if slurm.LOST.search(text) and "retrying" not in text or AGAIN.search(text):
            lost.append(text)
        else:
            sys.stderr.buffer.write(line)
            sys.stderr.flush()
    return child.wait(), "".join(lost)


def sbatch(ready, env, token):
    with tempfile.TemporaryDirectory(prefix="sbatch.") as d:
        command, given = [slurm.program("sbatch"), *ready.args], None
        if ready.script is not None:
            path = f"{d}/{ready.script_name or 'stdin'}"            # its name becomes the job's
            with open(path, "wb") as f:
                f.write(ready.script)
            if ready.script_name:
                command.append(path)
            else:
                given = path
        elif ready.path:
            command.append(ready.path)
        until = time.monotonic() + PATIENCE
        while True:
            rc, lost = attempt(command + ready.rest, env, given, "wait" in ready.found)
            if rc and AGAIN.search(lost):
                try:
                    wait_for_head(env)
                    if found := slurm.jobs_of(token, env):
                        return got_through(ready.found, found[0])
                except slurm.Away as e:
                    sys.stderr.write(lost)
                    say(f"error: {e}. The job may have been submitted; look with squeue before you submit it again")
                    return 1
                if time.monotonic() < until:
                    time.sleep(0.5)
                    continue
            sys.stderr.write(lost if rc else "")
            return rc


def got_through(options, job):
    """The job is there, and only the answer was lost."""
    if "quiet" not in options:
        print(job if "parsable" in options else f"Submitted batch job {job}", flush=True)
    if "wait" in options:
        say(f"error: job {job} is submitted, but the connection to your Slurm was lost, and this command cannot wait for its end")
        return 1
    return 0


def main():
    tool, args, token = sys.argv[1], sys.argv[2:], secrets.token_hex(8)
    for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        if signal.getsignal(number) != signal.SIG_IGN:              # as in a script's background, where it has to stay so
            signal.signal(number, lambda n, _: sys.exit(128 + n))
    env = {k: v for k, v in os.environ.items() if k in KEEP or k.startswith("NSS_WRAPPER_")}
    try:
        ready = submit.prepare(submit.Typed(tool, args, dict(os.environ), token), settings.load(), read_script)
        for note in ready.notes:
            say(f"note: {note}")
        wait_for_head(env)
    except (submit.Refused, slurm.Away) as e:
        say(f"error: {e}")
        sys.exit(1)
    if tool == "sbatch":
        rc = sbatch(ready, {**env, **ready.env}, token)
        if "wait" in ready.found:               # the job's files are there, but NFS may say for some seconds that they are not
            with contextlib.suppress(OSError):
                os.listdir(".")
        sys.exit(rc)
    if tool == "salloc" and ready.rest:         # its command runs in this pod, with all that is set here
        env = {k: v for k, v in os.environ.items() if not k.startswith("SALLOC_")}
    elif "TERM" in os.environ:
        env["TERM"] = os.environ["TERM"]
    for number in (signal.SIGPIPE, signal.SIGXFSZ):                 # Python ignores them, and the next program would, too
        signal.signal(number, signal.SIG_DFL)
    # With its whole path as its name: there salloc looks for the srun that opens the shell
    os.execve(slurm.program(tool), [slurm.program(tool), *ready.args, *ready.rest], {**env, **ready.env})


if __name__ == "__main__":
    main()
