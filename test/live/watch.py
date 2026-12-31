#!/usr/bin/env python3
"""What the pods of slurm-mio's jobs do, seen from Kubernetes and not from Slurm.

  watch.py watch FILE [-n NAMESPACE] [-l SELECTOR] [-e SECONDS]    one line of JSON for each look, until Ctrl-C. Without -n: all namespaces, which needs the right to read them
  watch.py report FILE [--gpus N] [--partial SECONDS]              what it comes to. --gpus: the GPUs that should have been busy at once
"""
import argparse
import collections
import json
import subprocess
import sys
import time

HELD = ("Succeeded", "Failed")


def gpus_of(pod):
    return sum(int((c.get("resources", {}).get("limits") or {}).get("nvidia.com/gpu", 0)) for c in pod["spec"]["containers"])


def cpus_of(pod):
    total = 0.0
    for c in pod["spec"]["containers"]:
        text = str((c.get("resources", {}).get("requests") or {}).get("cpu", 0))
        total += float(text[:-1]) / 1000 if text.endswith("m") else float(text)
    return total


def look(items, now):
    """One line: what runs and waits, for each class and user, and the state of each gang of several pods."""
    jobs = {(i["metadata"]["namespace"], i["metadata"]["name"]): i for i in items if i["kind"] == "Job"}
    pods = [i for i in items if i["kind"] == "Pod"]
    line = {"time": round(now), "pods": 0, "waiting": 0, "asleep": 0, "cpus": 0.0, "gpus": collections.Counter(), "gpus_waiting": collections.Counter(), "users": 0, "gangs": {}}
    started, users = collections.Counter(), set()
    for p in pods:
        phase, labels = p["status"].get("phase"), p["metadata"].get("labels", {})
        key = (p["metadata"]["namespace"], labels.get("slurm-mio/gang"))
        gone = "deletionTimestamp" in p["metadata"]
        started[key] += phase == "Running" and not gone or phase in HELD
        if gone or phase in HELD:
            continue
        name, amount = labels.get("gpu-class", "none"), gpus_of(p)
        if phase == "Running":
            line["pods"] += 1
            line["cpus"] += cpus_of(p)
            users.add(key[0])
        else:
            line["waiting"] += 1
        if amount:
            line["gpus" if phase == "Running" else "gpus_waiting"][name] += amount
    for (space, name), j in jobs.items():
        spec = j["spec"]
        if any(c["type"] in ("Complete", "Failed") and c["status"] == "True" for c in j["status"].get("conditions") or []) or "deletionTimestamp" in j["metadata"]:
            continue
        if spec.get("suspend"):
            line["asleep"] += 1
        if spec["parallelism"] > 1:
            by = "galends" if "galends/admission-mode" in j["metadata"].get("labels", {}) else "kubernetes"
            line["gangs"][f"{space}/{name}"] = [min(started[(space, name)], spec["parallelism"]), spec["parallelism"], by]
    line["users"] = len(users)
    return line


def watch(a):
    where = ["-n", a.namespace] if a.namespace else ["-A"]
    with open(a.file, "a", buffering=1) as f:
        while True:
            began = time.time()
            got = subprocess.run(["kubectl", "get", "jobs,pods", *where, "-l", a.selector, "-o", "json"], capture_output=True, text=True)
            if got.returncode:
                print(got.stderr.strip(), file=sys.stderr)
            else:
                line = look(json.loads(got.stdout)["items"], began)
                f.write(json.dumps(line) + "\n")
                print(time.strftime("%T"), f"{line['pods']} pods run, {line['waiting']} wait, {line['asleep']} asleep; {line['cpus']:.0f} CPUs; GPUs", dict(line["gpus"]), flush=True)
            time.sleep(max(1, a.every - (time.time() - began)))


def summary(lines):
    """The most at once, the use of the GPUs while more were asked for, and how long gangs stood there in part."""
    most = {k: max((n[k] for n in lines), default=0) for k in ("pods", "waiting", "asleep", "cpus", "users")}
    gpus = {c: max(n["gpus"].get(c, 0) for n in lines) for c in sorted({c for n in lines for c in n["gpus"]})}
    use = {}
    for c, top in gpus.items():
        busy = [n["gpus"].get(c, 0) for n in lines if n["gpus_waiting"].get(c)]
        if busy:
            use[c] = sum(busy) / len(busy) / top
    partial, since = {}, {}
    for n in lines:
        for name, (have, want, by) in n["gangs"].items():
            if 0 < have < want:
                since.setdefault(name, n["time"])
                partial[name] = max(partial.get(name, (0,)), (n["time"] - since[name], have, want, by))
            else:
                since.pop(name, None)
    return {"most": most, "gpus": gpus, "use": use, "partial": partial, "gangs": len({g for n in lines for g in n["gangs"]})}


def report(a):
    with open(a.file) as f:
        lines = [json.loads(line) for line in f if line.endswith("\n")]
    if not lines:
        sys.exit("nothing was seen")
    s, bad = summary(lines), 0
    m = s["most"]
    print(f"        {len(lines)} looks in {(lines[-1]['time'] - lines[0]['time']) / 60:.0f} minutes. At once at most: {m['pods']} pods of {m['users']} users, {m['cpus']:.0f} CPUs, {m['waiting']} pods waiting, {m['asleep']} jobs asleep")
    for c, n in s["gpus"].items():
        print(f"        class {c}: at most {n} GPUs at once" + (f"; while more were wanted, {100 * s['use'][c]:.0f}% of that on average" if c in s["use"] else ""))
    if a.gpus:
        got = sum(s["gpus"].values()) if not a.gpu_class else s["gpus"].get(a.gpu_class, 0)
        bad += got < a.gpus
        print(("ok      " if got >= a.gpus else "NOT OK  ") + f"{got} GPUs at once, of {a.gpus}")
    long = {g: p for g, p in s["partial"].items() if p[0] > a.partial}
    for g, (seconds, have, want, by) in sorted(long.items()):
        print(f"        {g}: only {have} of {want} pods for {seconds} s, released by {by}")
    ours = [g for g, p in long.items() if p[3] == "galends"]
    bad += bool(ours)
    print(("NOT OK  " if ours else "ok      ") + f"{s['gangs']} jobs of several pods; in part for more than {a.partial} s: {len(ours)} of Galends, {len(long) - len(ours)} others")
    sys.exit(bool(bad))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="what", required=True)
    w, r = sub.add_parser("watch"), sub.add_parser("report")
    w.add_argument("file"), r.add_argument("file")
    w.add_argument("-n", "--namespace")
    w.add_argument("-l", "--selector", default="slurm-mio/role=job")
    w.add_argument("-e", "--every", type=float, default=5)
    r.add_argument("--gpus", type=int, default=0)
    r.add_argument("--gpu-class", default="")
    r.add_argument("--partial", type=int, default=90)
    a = p.parse_args()
    try:
        {"watch": watch, "report": report}[a.what](a)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
