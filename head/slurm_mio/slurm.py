"""Slurm's own commands, as the head uses them."""
import json
import os
import socket
import subprocess
import time

PREFIX = os.environ.get("SLURM_PREFIX", "/opt/slurm")
PORT = int(os.environ.get("SLURMCTLD_PORT", 6817))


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


def open_partition(name, is_open=True):
    """A closed one refuses new jobs, with a message. It is open again when slurmctld starts anew."""
    rc, out, err = run("scontrol", "update", f"PartitionName={name}", "State=" + ("UP" if is_open else "DRAIN"))
    if rc:
        raise Away(f"scontrol update {name}: {(err or out).strip()[:300]}")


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
