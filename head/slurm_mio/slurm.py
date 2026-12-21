"""Slurm's own commands, as the head uses them."""
import json
import os
import re
import socket
import subprocess
import time

PREFIX = os.environ.get("SLURM_PREFIX", "/opt/slurm")
PORT = int(os.environ.get("SLURMCTLD_PORT", 6817))
# What Slurm's commands say when slurmctld went away under them
LOST = re.compile(r"Connection reset by peer|Unable to contact slurm controller|Socket timed out|Zero Bytes were transmitted|Connection refused")


class Away(Exception):
    """slurmctld did not give an answer that can be trusted."""


def program(tool):
    return f"{PREFIX}/bin/{tool}"


def run(tool, *args, env=None, timeout=60):
    """Run one command and return (exit status, stdout, stderr)."""
    try:
        r = subprocess.run([program(tool), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                           env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, "", f"{tool}: no answer in {timeout} seconds (Socket timed out)"
    return r.returncode, r.stdout, r.stderr


def answers(seconds=0.0):
    """Does slurmctld accept connections? Wait for it up to that long."""
    until = time.monotonic() + seconds
    while True:
        try:
            socket.create_connection((socket.gethostname(), PORT), timeout=1).close()
            return True
        except OSError:
            if time.monotonic() >= until:
                return False
            time.sleep(0.2)


def show(what, name=None, env=None):
    """The jobs or nodes, from "scontrol show ... --json". Raises Away without
    a proper answer. An empty list can still be wrong: see broker.py."""
    rc, out, err = run("scontrol", "show", what, *([name] if name else []), "--json", env=env)
    if rc:
        raise Away(f"scontrol show {what}: {(err or out).strip()[:300]}")
    try:
        answer = json.loads(out)
        if answer.get("errors"):
            raise Away(f"scontrol show {what}: {answer['errors']}")
        return answer[what + "s"]
    except (ValueError, KeyError) as e:
        raise Away(f"scontrol show {what}: not a proper answer ({e})") from None


def jobs_of(token, env=None):
    """The IDs of the jobs that the request with this token made, an array as
    one ID. Raises Away if nobody can tell."""
    rc, out, err = run("scontrol", "-o", "show", "jobs", env=env)
    if rc:
        raise Away(err.strip())
    found = []
    for line in out.splitlines():
        if re.search(rf"\bExtra=tok={re.escape(token)}\b", line):
            job = (re.search(r"\bArrayJobId=(\d+)", line) or re.match(r"JobId=(\d+)", line)).group(1)
            if job not in found:
                found.append(job)
    return found
