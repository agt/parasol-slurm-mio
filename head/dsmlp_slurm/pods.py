"""The Kubernetes Job for one Slurm job.

DSMLP's admission webhook does most of the work. The label dsmlp/course gives a
pod the workspace as its home, the personal home under private/, the data sets,
the user's groups and /opt/k8s-support. The label gpu-class chooses the GPU
class; a nodeSelector for it would be replaced by "small". So a job that names a
model must also name the class that has it, or its pods wait for ever.
"""

DNS = "cluster.local"
# Longer than any wait for the other pods of a job. It is lowered when the job starts, since only that is allowed.
WAITING_DEADLINE = 14 * 24 * 3600


def job_manifest(name, sid, shape, marks, cluster, settings, features):
    """"sid" is the Slurm job, "marks" what submit.py stored with it."""
    labels = {**settings["labels"], "dsmlp/user": cluster["user"], "dsmlp/course": cluster["workspace"],
              "dsmlp-slurm/cluster": cluster["name"], "dsmlp-slurm/role": "job", "dsmlp-slurm/job": sid.replace("_", "-"), "dsmlp-slurm/gang": name}
    if gpu_class := marks.get("class") or settings["gpu_type_class"].get(shape.gpu_type):
        labels["gpu-class"] = gpu_class
    gres = f"Gres=gpu:{shape.gpu_type + ':' if shape.gpu_type else ''}{shape.gpus} " if shape.gpus else ""
    node = f"CPUs={shape.cpus} RealMemory={shape.memory_mb} {gres}Feature={','.join(['pod', name, *features])}"
    memory = shape.memory_mb + settings["overhead_mb"]          # for slurmd, which shares the pod with the job
    divisor = settings["request_divisor"]
    limits = {"cpu": str(shape.cpus), "memory": f"{memory}Mi"}
    requests = {"cpu": f"{shape.cpus * 1000 // divisor}m", "memory": f"{memory // divisor}Mi"}
    if shape.gpus:
        limits["nvidia.com/gpu"] = requests["nvidia.com/gpu"] = str(shape.gpus)
    scripts = f"{cluster['data']}/job/{cluster['version']}"
    env = {"USER": cluster["user"], "SHELL": "/bin/bash", "DSMLP_SLURM_DATA": cluster["data"], "DSMLP_SLURM_NODE": node,
           "DSMLP_SLURM_PODS": shape.pods, "DSMLP_SLURM_GPUS": shape.gpus, "DSMLP_SLURM_GPU_TYPE": shape.gpu_type, "DSMLP_SLURM_JOB": sid,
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
        "activeDeadlineSeconds": WAITING_DEADLINE,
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
                     "annotations": {"dsmlp-slurm/shape": str(shape), "dsmlp-slurm/request": " ".join([str(shape), *features])}},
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
