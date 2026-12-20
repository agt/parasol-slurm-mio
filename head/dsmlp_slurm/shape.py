"""The pods that a job needs, from what Slurm understood of its request."""
import dataclasses
import math
import re


@dataclasses.dataclass(frozen=True)
class Shape:
    pods: int
    cpus: int                   # of each pod
    memory_mb: int
    gpus: int
    gpu_type: str = ""

    def __str__(self):
        return f"{self.pods} x {self.cpus} CPU, {self.memory_mb} MB, {self.gpus} GPU{' ' + self.gpu_type if self.gpu_type else ''}"


def number(x, default=0):
    """Slurm writes many numbers as {"set": true, "infinite": false, "number": 5}."""
    if isinstance(x, dict):
        return x["number"] if x.get("set") and not x.get("infinite") else default
    return x or default


# A model may begin with a digit (2080ti), or be a number if a count follows (1080:1)
MODEL = r"(?:\w*[A-Za-z]\w*|\d+(?=[:=]\d))"


def gpus(tres):
    """GPUs in a string such as gres/gpu:a100:2 or gres:gpu=1."""
    return sum(int(m.group(1) or 1) for m in re.finditer(rf"gres[/:]gpu(?::{MODEL})?(?:[:=](\d+))?(?=,|$)", tres or ""))


def of(job, largest, default_mb_per_cpu):
    """The shape of one job (or array element) in "scontrol show jobs --json"."""
    tasks, per_task = max(1, number(job["tasks"], 1)), number(job["cpus_per_task"], 1) or 1
    asked = {k: job.get("tres_per_" + k) or "" for k in ("task", "node", "job", "socket")}
    by_task, by_node, by_job, by_socket = (gpus(asked[k]) for k in ("task", "node", "job", "socket"))
    all_gpus = by_job or by_task * tasks
    kind = re.search(rf"gpu:({MODEL})", " ".join(asked.values()))
    cpus = max(tasks * per_task, number(job["cpus"]))
    mb_per_cpu, per_node = number(job["memory_per_cpu"]), number(job["tasks_per_node"])

    if "JOB_IMPLICIT_MAX_NODES" not in job["flags"]:            # --nodes was given. Not max_nodes: it reads 0 after a restart of slurmctld
        pods = max(1, number(job["node_count"]))
    elif per_node:
        pods = max(number(job["node_count"]), math.ceil(tasks / per_node))
    else:                                                       # ours to choose: as few as it fits into
        pods = max(1, math.ceil(tasks / (largest["cpus"] // per_task or 1)), math.ceil(cpus / largest["cpus"]),
                   math.ceil(cpus * mb_per_cpu / largest["memory_mb"]), math.ceil(all_gpus / largest["gpus"]))
    per_node = per_node or math.ceil(tasks / pods)
    g = max(by_node, by_task * per_node, math.ceil(by_job / pods), by_socket)
    c = max(per_node * per_task, number(job["minimum_cpus_per_node"]), math.ceil(number(job["cpus"]) / pods), gpus(job["cpus_per_tres"]) * g)
    if mb_per_gpu := gpus(job["memory_per_tres"]):
        memory = mb_per_gpu * g
    elif job["memory_per_node"].get("set"):
        memory = number(job["memory_per_node"])
    else:
        memory = mb_per_cpu * c
    return Shape(pods, c, max(int(memory or default_mb_per_cpu * c), 64), g, kind.group(1).lower() if kind else "")
