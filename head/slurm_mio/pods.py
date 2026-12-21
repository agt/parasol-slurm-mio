"""The Kubernetes Job for one Slurm job.

PARASOL's admission webhook does most of the work. The label dsmlp/course gives a
pod the workspace as its home, the personal home under private/, the data sets,
the user's groups and /opt/k8s-support. The label gpu-class chooses the GPU
class; a nodeSelector for it would be replaced by "small". So a job that names a
model must also name the class that has it, or its pods wait for ever.
"""

DNS = "cluster.local"


def job_manifest(name, sid, shape, marks, cluster, settings, features):
    """"sid" is the Slurm job, "marks" what submit.py stored with it."""
    labels = {**settings["labels"], "dsmlp/user": cluster["user"], "dsmlp/course": cluster["workspace"],
              "slurm-mio/cluster": cluster["name"], "slurm-mio/role": "job", "slurm-mio/job": sid.replace("_", "-"), "slurm-mio/gang": name}
    if gpu_class := marks.get("class") or settings["gpu_type_class"].get(shape.gpu_type):
        labels["gpu-class"] = gpu_class
    gres = f"Gres=gpu:{shape.gpu_type + ':' if shape.gpu_type else ''}{shape.gpus} " if shape.gpus else ""
    node = f"CPUs={shape.cpus} RealMemory={shape.memory_mb} {gres}Feature={','.join(['pod', name, *features])}"
    memory = shape.memory_mb + settings["overhead_mb"]          # for slurmd, which shares the pod with the job
    limits = {"cpu": str(shape.cpus), "memory": f"{memory}Mi"}
    # Requests equal to the limits make the pod Guaranteed: when a machine runs short of memory, kubelet evicts it last,
    # and the kernel's OOM killer takes the processes of Burstable pods first. A job without GPUs that asks for
    # --oversubscribe gets requests as launch.sh makes them, a part of the limits, and starts sooner
    divisor = settings["request_divisor"] if marks.get("share") and not shape.gpus else 1
    requests = {"cpu": f"{shape.cpus * 1000 // divisor}m", "memory": f"{memory // divisor}Mi"} if divisor > 1 else dict(limits)
    if shape.gpus:
        limits["nvidia.com/gpu"] = requests["nvidia.com/gpu"] = str(shape.gpus)
    scripts = f"{cluster['data']}/job/{cluster['version']}"
    env = {"USER": cluster["user"], "SHELL": "/bin/bash", "SLURM_MIO_DATA": cluster["data"], "SLURM_MIO_NODE": node,
           "SLURM_MIO_PODS": shape.pods, "SLURM_MIO_GPUS": shape.gpus, "SLURM_MIO_GPU_TYPE": shape.gpu_type, "SLURM_MIO_JOB": sid,
           **settings["job_env"]}
    if not shape.gpus:          # some images ask for all GPUs of the machine, and get them, also those of others
        env["NVIDIA_VISIBLE_DEVICES"] = "void"
    container = {
        "name": "job",
        "image": marks.get("image") or settings["default_image"],
        "imagePullPolicy": "IfNotPresent",
        "command": ["/opt/k8s-support/bin/tini", "--", "/opt/k8s-support/bin/initenv-createhomedir.sh", "/bin/bash", "-p", f"{scripts}/node-entry.sh"],
        "env": [{"name": k, "value": str(v)} for k, v in env.items()],
        "resources": {"limits": limits, "requests": requests},
        "volumeMounts": [{"name": "run-slurm", "mountPath": "/run/slurm"}, {"name": "scratch", "mountPath": "/scratch"}],
    }
    spec = {
        "restartPolicy": "Never",
        "priorityClassName": marks.get("prio") or "normal",
        "activeDeadlineSeconds": settings["waiting_deadline_seconds"],
        "enableServiceLinks": False,                            # no variables for every Service of the namespace
        "affinity": {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [     # special machines only if nothing else is free
            {"weight": 10, "preference": {"matchExpressions": [{"key": "dsmlp/unique-node", "operator": "DoesNotExist"}]}}]}},
        "subdomain": cluster["name"] + "-nodes",
        "dnsConfig": {"searches": [f"{cluster['name']}-nodes.{cluster['namespace']}.svc.{DNS}"]},
        "containers": [container],
        "volumes": [{"name": "run-slurm", "emptyDir": {}}, {"name": "scratch", "emptyDir": {}}],
    }
    if shape.gpu_type:
        spec["nodeSelector"] = {"gputype": shape.gpu_type}
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": name, "namespace": cluster["namespace"], "labels": labels,
                     "annotations": {"slurm-mio/shape": str(shape), "slurm-mio/request": " ".join([str(shape), *features])}},
        "spec": {
            "completionMode": "Indexed", "completions": shape.pods, "parallelism": shape.pods,
            "backoffLimit": 0,                                  # a job that loses a pod fails whole
            "ttlSecondsAfterFinished": 600,
            "template": {"metadata": {"labels": labels}, "spec": spec},
        },
    }


def shape_of(manifest):
    """Pods, CPUs, memory and GPUs that a Job of ours takes from the user's share."""
    pods, limits = manifest["spec"]["completions"], manifest["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]
    return {"pods": pods, "cpus": pods * int(limits["cpu"]), "memory_mb": pods * mebibytes(limits["memory"]), "gpus": pods * int(limits.get("nvidia.com/gpu", 0))}


def mebibytes(text):
    for unit, factor in (("Ki", 1 / 1024), ("Mi", 1), ("Gi", 1024), ("Ti", 1 << 20)):
        if text.endswith(unit):
            return int(float(text[:-2]) * factor)
    return int(text) >> 20
