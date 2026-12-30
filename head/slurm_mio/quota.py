"""The quota and the limits of the user's namespace, as far as the broker needs them.

Two questions are answered here. Can a job ever get its pods, if the user has
nothing else but the head of this Slurm? If not, it is refused at once. And when
Kubernetes says that a quota is used up, when is it worth asking again?
"""
import dataclasses
import re
import time

FIRST = 10              # seconds until the next try after a quota was used up. Then twice as long each time
LONGEST = 160           # but no longer than this
FREED = 5               # seconds from the end of a job of ours until its pods are gone and their quota is free, mostly

UNITS = {**{u: 1000**i for i, u in enumerate("num", -3)}, **{u: 1000**i for i, u in enumerate("kMGTPE", 1)}, **{u + "i": 1024**i for i, u in enumerate("KMGTPE", 1)}}
GPU = "nvidia.com/gpu"
# What the names in a ResourceQuota count
COUNTS = {"cpu": ("requests", "cpu"), "memory": ("requests", "memory"), **{f"{kind}.{what}": (kind, what) for kind in ("requests", "limits") for what in ("cpu", "memory")}}


def amount(text):
    """A quantity as Kubernetes writes it: 2, 500m, 640Gi."""
    number, unit = re.fullmatch(r"([-+.\d]+(?:[eE][-+]?\d+)?)([A-Za-z]*)", str(text)).groups()
    return float(number) * (UNITS[unit] if unit else 1)


def number(what, value):
    return f"{value:g}" if what == "cpu" else f"{value / 2**20:.0f}"


def words(what, value):
    return number(what, value) + (" CPUs" if what == "cpu" else " MB of memory")


def of_container(container, kind, what):
    resources = container.get("resources") or {}
    text = (resources.get(kind) or {}).get(what) or kind == "requests" and (resources.get("limits") or {}).get(what)       # without a request the limit counts
    return amount(text) if text else 0


def of_pod(spec, kind, what):
    """What a quota counts: the init containers run one after the other, before the others."""
    return max([sum(of_container(c, kind, what) for c in spec["containers"])] + [of_container(c, kind, what) for c in spec.get("initContainers") or []])


# ---------------------------------------------------------------- can it ever fit?
def alive(pods):
    """The specs of those that take something, and will go on doing so."""
    return [p["spec"] for p in pods if not p["metadata"].get("deletionTimestamp") and p["status"].get("phase") not in ("Failed", "Succeeded")]


def never_fits(manifest, limits):
    """Why this Kubernetes Job cannot get its pods even if the user has no others but the head's, or "". "limits" is Kube.limits()."""
    quotas, ranges, heads = limits
    count, spec = manifest["spec"]["completions"], manifest["spec"]["template"]["spec"]
    heads = alive(heads)
    for one in (r for each in ranges for r in each["spec"]["limits"]):
        if text := out_of_range(one, spec):
            return text
    for quota in quotas:
        if quota["spec"].get("scopes") or quota["spec"].get("scopeSelector"):
            continue                                            # it may not be for our pods. If it is, Kubernetes will say so
        for name, hard in (quota["spec"].get("hard") or {}).items():
            if name not in COUNTS:
                continue
            kind, what = COUNTS[name]
            job, head, most = count * of_pod(spec, kind, what), sum(of_pod(s, kind, what) for s in heads), amount(hard)
            if job + head > most:
                return (f"it takes {words(what, job)}{', your Slurm itself takes ' + number(what, head) if head else ''}, and your quota is {number(what, most)}"
                        + (" (counted by the limits of the pods)" if kind == "limits" else ""))
    return ""


def out_of_range(one, spec):
    """One entry of a LimitRange. It is for each container, or for each pod as a whole."""
    if one["type"] == "Container":
        takes = [lambda kind, what, c=c: of_container(c, kind, what) for c in spec["containers"] + (spec.get("initContainers") or [])]
    elif one["type"] == "Pod":
        takes = [lambda kind, what: of_pod(spec, kind, what)]
    else:
        return ""
    for take in takes:
        for what in ("cpu", "memory"):
            request, limit = take("requests", what), take("limits", what)
            most, least, ratio = ((one.get(k) or {}).get(what) for k in ("max", "min", "maxLimitRequestRatio"))
            if most and max(request, limit) > amount(most):
                return f"one pod takes {words(what, max(request, limit))}, and the most that you may have in one is {number(what, amount(most))}"
            if least and request < amount(least):
                return f"one pod takes {words(what, request)}, and the least that it may ask for is {number(what, amount(least))}"
            if ratio and request and limit / request > amount(ratio):
                return f"a pod may use at most {amount(ratio):g} times the {'CPUs' if what == 'cpu' else 'memory'} that it reserves, and this one would use {limit / request:g} times as much. Leave out --oversubscribe"
    return ""


# ---------------------------------------------------------------- it does not fit now
def plain(text):
    return re.sub(r'^Error creating: |(?:pods|jobs\.batch) "[^"]*" is forbidden: ', "", text)


def read(text):
    """What a refusal by Kubernetes means if it is about a quota: a text for the user, and whether the job can never get its pods. Else None."""
    if gpus := re.search(r"GPU quota exceeded\. Wanted (\d+) but with (\d+) already in use, the quota of (\d+)", text):     # the webhook's own words
        asked, used, most = map(int, gpus.groups())
        return (f"Refused: one pod asks for {asked} GPUs, and your quota is {most}", True) if asked > most else (f"Waiting for your GPU quota: {used} of {most} in use", False)
    if re.search(r"exceeded quota|quota exceeded|status unknown for quota", text, re.I):
        return "Waiting for quota: " + plain(text), False
    return None


def is_full(text):
    """Whether a text of read() says that the job has to wait."""
    return text.startswith(("Waiting for quota", "Waiting for your GPU quota"))


def size(manifest):
    """All that a quota may count of a Kubernetes Job."""
    count, spec = manifest["spec"]["completions"], manifest["spec"]["template"]["spec"]
    return tuple(count * of_pod(spec, kind, what) for kind, what in (("requests", "cpu"), ("requests", "memory"), ("limits", "cpu"), ("limits", "memory"), ("limits", GPU)))


def covers(one, other):
    return all(a >= b for a, b in zip(one, other))


@dataclasses.dataclass
class Full:
    """A size that did not fit. Whatever takes as much of everything does not fit either, so only one job at a time tries again."""
    size: tuple
    text: str
    at: float                   # when to try again
    wanted: float               # when a job last asked for it
    tries: int = 0
    trying: str = ""            # the gang that tries again


class Backoff:
    """When to ask Kubernetes again after a quota was used up. A new head knows nothing of this, and just asks."""

    def __init__(self, now):
        self.now, self.full = now, []

    def refused(self, gang, size_, text):
        """This says nothing about jobs that take less, for which this one may have tried, too: they are free to try themselves."""
        now, known = self.now(), False
        for f in self.full:
            if f.size == size_:
                known = True
                if f.trying == gang or f.at <= now:             # else it was made before we knew
                    f.tries, f.text, f.wanted = f.tries + 1, text, now
                    f.at = now + min(FIRST * 2**f.tries, LONGEST)
            if f.trying == gang:
                f.trying = ""
        if not known:
            self.full.append(Full(size_, text, now + FIRST, now))

    def waits(self, size_, live):
        """Why a job of this size is not tried now, or "". "live" are the gangs that there are."""
        why = ""
        for f in self.full:
            if covers(size_, f.size):
                f.wanted = self.now()
                if f.trying in live:
                    why = why or f.text
                elif self.now() < f.at:
                    why = why or f"{f.text}. Next try at {time.strftime('%H:%M:%S', time.localtime(f.at))}"
        return why

    def tries(self, gang, size_):
        for f in self.full:
            if covers(size_, f.size):
                f.trying = gang

    def tried_for(self, gang):
        """Why a job still waits whose gang tries again and has no pods yet, or "" if the gang does not try for a full quota."""
        return next((f.text for f in self.full if f.trying == gang), "")

    def got_its_pods(self, gang):
        self.full = [f for f in self.full if f.trying != gang]

    def freed(self, gpus):
        """A job of ours has ended, so it is worth trying soon. Without GPUs it has freed nothing for those who wait for GPUs alone."""
        for f in self.full:
            if gpus or not f.text.startswith("Waiting for your GPU quota"):
                f.tries, f.at = 0, min(f.at, self.now() + FREED)

    def forget(self, since, live):
        """What no job has asked for since then. A job that comes later is tried at once."""
        self.full = [f for f in self.full if f.wanted >= since or f.trying in live]
