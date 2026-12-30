"""What "slurm-mio --quota" shows: the user's quota, and the most that a job can get.

The client runs this in the controller's container, with the environment of the
controller, so that the settings are the same. Nothing is calculated anew here:
the largest job is the largest one that the broker itself does not refuse.
"""
import os
import sys

from . import pods, quota, settings
from .broker import Broker
from .kube import Kube, Trouble
from .shape import Shape

GB = 2**30


def shown(what, value):
    return f"{value:g}" if what == "cpu" else f"{value / GB:.1f}".removesuffix(".0")


def largest(broker):
    """CPUs and GB of memory: each the most that one pod of a job may ask for. 0 if not even the least is possible."""
    ours, most = broker.settings, broker.settings["largest_pod"]

    def fits(cpus, memory_mb):
        shape = Shape(1, cpus, memory_mb, 0)
        return not broker.too_big(None, shape, None) and not broker.never_fits(pods.job_manifest("x", "0", shape, {}, broker.cluster, ours, []))
    return (next((n for n in range(most["cpus"], 0, -1) if fits(n, ours["default_mb_per_cpu"])), 0),
            next((n for n in range(most["memory_mb"] // 1024, 0, -1) if fits(1, n * 1024)), 0))


def text(broker):
    if broker.limits is None:
        raise Trouble(broker.limits_trouble)
    quotas, _, heads = broker.limits
    rows = [("", "quota", "in use", "free")]
    for one in quotas:
        if one["spec"].get("scopes") or one["spec"].get("scopeSelector"):
            continue                                            # as in never_fits
        used = (one.get("status") or {}).get("used") or {}
        for name, hard in sorted((one["spec"].get("hard") or {}).items()):
            if name in quota.COUNTS:
                kind, what = quota.COUNTS[name]
                most, now = quota.amount(hard), quota.amount(used.get(name, 0))
                rows.append((("CPUs" if what == "cpu" else "Memory in GB") + (" (limits)" if kind == "limits" else ""), shown(what, most), shown(what, now), shown(what, max(most - now, 0))))
    lines = ["You have no quota for CPUs and memory."]
    if len(rows) > 1:
        lines = ["Your quota, and what all your pods take of it now:", ""] + [f"{a:22}{b:>10}{c:>10}{d:>10}" for a, b, c, d in rows]
        heads = quota.alive(heads)
        cpus, memory = (sum(quota.of_pod(s, "requests", what) for s in heads) for what in ("cpu", "memory"))
        lines += ["", f"Your Slurm itself takes {shown('cpu', cpus)} CPUs and {shown('memory', memory)} GB of it while it runs."]
    cpus, memory = largest(broker)
    return "\n".join(lines + [f"With nothing else of yours running, a job can have up to {cpus} CPUs and {memory} GB of memory in one pod.",
                              "GPUs have a quota of their own, which cannot be read here. A job that has to wait for it says so in squeue."])


def main():
    env = os.environ
    cluster = {"name": env["SLURM_MIO_CLUSTER"], "workspace": env["SLURM_MIO_WORKSPACE"], "namespace": env["SLURM_MIO_NAMESPACE"], "user": env["USER"],
               "data": "", "version": "", "image": "", "slurm": "", "slurm_image": "x"}         # for sizes, the rest does not matter
    broker = Broker(cluster, settings.load(lambda *_: None), None, Kube(cluster["namespace"]), lambda *_: None)
    try:
        broker.read_limits()
        print(text(broker))
    except Trouble as e:
        return f"cannot read your quota: {e}"


if __name__ == "__main__":
    sys.exit(main())
