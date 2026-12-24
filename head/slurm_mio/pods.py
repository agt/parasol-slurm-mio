"""The Kubernetes Job for one Slurm job.

PARASOL's admission webhook does most of the work. The label dsmlp/course gives a
pod the workspace as its home, the personal home under private/, the data sets,
the user's groups and /opt/k8s-support, by an init container of its own. The label gpu-class chooses the GPU
class; a nodeSelector for it would be replaced by "small". So a job that names a
model must also name the class that has it, or its pods wait for ever.
"""
from . import galends
from .shape import number

DNS = "cluster.local"
SLURM = "/opt/slurm-mio/slurm"   # where the controller's image has Slurm. The pods of jobs get it at the same place
LONGEST = 2**31 - 1             # seconds: the most that Kubernetes takes as a deadline
# How the script of a pod starts. The head may have made its directory just now, on another machine. A machine that has looked for it
# before says for half a minute or longer that there is none (NFS), unless the directory above it is read again
START = """data=$SLURM_MIO_DATA
until [[ -r $0 ]]; do
    if (( SECONDS >= 90 )); then
        why="this machine does not see $0, which the head of your Slurm has written"
        echo "$why" >&2; echo "$why" > /dev/termination-log; exit 1
    fi
    ls "${data%/*}" "$data" "$data/job" "${0%/*}" > /dev/null 2>&1
    [[ -r $0 ]] || sleep 1
done
exec /bin/bash -p "$0"
"""


def request(shape, features, terms=None):
    """What a gang was made for, to see whether the job has been changed since."""
    return " ".join([str(shape), *features, *([str(terms)] if terms else [])])


def deadline(time_limit, settings):
    """In seconds from the start of a pod. It must be long enough from the beginning, because Kubernetes only lets us lower it.
    The broker does so when the job runs, but not for a job without an end."""
    if (time_limit or {}).get("infinite"):
        return LONGEST
    return min(settings["waiting_deadline_seconds"] + 60 * number(time_limit), LONGEST)


def bring_slurm(image, resources):
    """The init container that copies Slurm from the controller's image into a volume. client/head.json has the same one for the shell.
    It copies what is in the directory and not the directory itself: the volume belongs to root, and cp would fail at its time.
    With the resources of the job's container, but for the GPUs, it adds nothing to those of the pod, and a Guaranteed pod stays so."""
    return {
        "name": "slurm",
        "image": image,
        "imagePullPolicy": "IfNotPresent",
        "command": ["/bin/bash", "-c", f"[[ ! -d {SLURM} ]] || cp -dRf --preserve=mode,timestamps {SLURM}/* /slurm/"],
        "resources": {kind: {k: v for k, v in amounts.items() if k in ("cpu", "memory")} for kind, amounts in resources.items()},
        "terminationMessagePolicy": "FallbackToLogsOnError",
        "volumeMounts": [{"name": "slurm", "mountPath": "/slurm"}],
    }


def job_manifest(name, sid, shape, marks, cluster, settings, features, terms=None, time_limit=None):
    """"sid" is the Slurm job, "marks" what job_submit.lua stored with it, "terms" what to ask the reservation system for, if it is needed."""
    labels = {**settings["labels"], "dsmlp/user": cluster["user"], "dsmlp/course": cluster["workspace"],
              "slurm-mio/cluster": cluster["name"], "slurm-mio/role": "job", "slurm-mio/job": sid.replace("_", "-"), "slurm-mio/gang": name}
    # Without the label the webhook takes its own default, which knows nothing of default_gpu_class. The reservation system has to see it on the pods
    if gpu_class := galends.class_of(shape, marks, settings) if shape.gpus else marks.get("class"):
        labels["gpu-class"] = gpu_class
    gres = f"Gres=gpu:{shape.gpu_type + ':' if shape.gpu_type else ''}{shape.gpus} " if shape.gpus else ""
    node = f"CPUs={shape.cpus} RealMemory={shape.memory_mb} {gres}Feature={','.join(['pod', name, *features])}"
    memory = shape.memory_mb + settings["overhead_mb"]          # for slurmd, which shares the pod with the job
    limits = {"cpu": str(shape.cpus), "memory": f"{memory}Mi"}
    # Requests equal to the limits make the pod Guaranteed: when a machine runs short of memory, its pods go last. A job without
    # GPUs that asks for --oversubscribe gets a part of the limits, as launch.sh gives, and starts sooner
    divisor = settings["request_divisor"] if marks.get("share") and not shape.gpus else 1
    requests = {"cpu": f"{shape.cpus * 1000 // divisor}m", "memory": f"{memory // divisor}Mi"} if divisor > 1 else dict(limits)
    if shape.gpus:
        limits["nvidia.com/gpu"] = requests["nvidia.com/gpu"] = str(shape.gpus)
    scripts = f"{cluster['data']}/job/{cluster['version']}"
    image = marks.get("image") or cluster["image"]
    env = {"USER": cluster["user"], "SHELL": "/bin/bash", "SLURM_MIO_DATA": cluster["data"], "SLURM_MIO_NODE": node,
           "SLURM_MIO_PODS": shape.pods, "SLURM_MIO_GPUS": shape.gpus, "SLURM_MIO_GPU_TYPE": shape.gpu_type, "SLURM_MIO_JOB": sid,
           "PARASOL_IMAGE": image, "SLURM_MIO_PREFIX": cluster["slurm"],
           **settings["job_env"]}
    if not shape.gpus:          # some images ask for all GPUs of the machine, and get them, also those of others
        env["NVIDIA_VISIBLE_DEVICES"] = "void"
    container = {
        "name": "job",
        "image": image,
        "imagePullPolicy": "IfNotPresent",
        "command": ["/opt/k8s-support/bin/tini", "--", "/opt/k8s-support/bin/initenv-createhomedir.sh", "/bin/bash", "-p", "-c", START, f"{scripts}/node-entry.sh"],
        "env": [{"name": k, "value": str(v)} for k, v in env.items()],
        "resources": {"limits": limits, "requests": requests},
        "volumeMounts": [{"name": "run-slurm", "mountPath": "/run/slurm"}, {"name": "scratch", "mountPath": "/scratch"}],
    }
    spec = {
        "restartPolicy": "Never",
        "priorityClassName": marks.get("prio") or "normal",
        "activeDeadlineSeconds": deadline(time_limit, settings),
        "enableServiceLinks": False,                            # no variables for every Service of the namespace
        "affinity": {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [     # special machines only if nothing else is free
            {"weight": 10, "preference": {"matchExpressions": [{"key": "dsmlp/unique-node", "operator": "DoesNotExist"}]}}]}},
        "subdomain": cluster["name"] + "-nodes",
        "dnsConfig": {"searches": [f"{cluster['name']}-nodes.{cluster['namespace']}.svc.{DNS}"]},
        "containers": [container],
        "volumes": [{"name": "run-slurm", "emptyDir": {}}, {"name": "scratch", "emptyDir": {}}],
    }
    if cluster["slurm_image"]:
        spec["initContainers"] = [bring_slurm(cluster["slurm_image"], container["resources"])]
        spec["volumes"].append({"name": "slurm", "emptyDir": {}})
        container["volumeMounts"].append({"name": "slurm", "mountPath": SLURM, "readOnly": True})
    if shape.gpu_type:
        spec["nodeSelector"] = {"gputype": shape.gpu_type}
    manifest = {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": name, "namespace": cluster["namespace"], "labels": labels,
                     "annotations": {"slurm-mio/shape": str(shape), "slurm-mio/request": request(shape, features, terms)}},
        "spec": {
            "completionMode": "Indexed", "completions": shape.pods, "parallelism": shape.pods,
            "backoffLimit": 0,                                  # a job that loses a pod fails whole
            "ttlSecondsAfterFinished": 600,
            "template": {"metadata": {"labels": labels}, "spec": spec},
        },
    }
    if terms:
        galends.write(manifest, terms, cluster["workspace"])
    return manifest


def shape_of(manifest):
    """Pods, CPUs, memory and GPUs that a Job of ours takes from the user's share."""
    pods, limits = manifest["spec"]["completions"], manifest["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]
    return {"pods": pods, "cpus": pods * int(limits["cpu"]), "memory_mb": pods * mebibytes(limits["memory"]), "gpus": pods * int(limits.get("nvidia.com/gpu", 0))}


def mebibytes(text):
    for unit, factor in (("Ki", 1 / 1024), ("Mi", 1), ("Gi", 1024), ("Ti", 1 << 20)):
        if text.endswith(unit):
            return int(float(text[:-2]) * factor)
    return int(text) >> 20
