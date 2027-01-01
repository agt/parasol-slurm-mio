"""slurm.conf and the other files of a user's private Slurm."""
import json
import os
import re
import secrets

# Directories that each pod has for itself
POD_ONLY = ("/tmp", "/var/tmp", "/dev/shm", "/run", "/scratch")
STEP_LOOK = 2           # seconds between two looks of Slurm at the memory of a step. A step that ends before the first look has no MaxRSS
FIRST_JOB = 1000        # the number of the first job, until slurm-mio --reset


def slurm_conf(cluster, settings):
    """The same file for the head and for all pods. Each of them works on a copy:
    the head puts its own host name in, a job pod the names of its gang."""
    name, data, user = cluster["name"], cluster["data"], cluster["user"]
    service = f"{cluster['service']}.{cluster['namespace']}.svc.cluster.local"
    scripts = f"{data}/job/{cluster['version']}"
    most = settings["largest_pod"]
    lines = [
        f"ClusterName={name}",
        f"SlurmctldHost={name}-head({service})",
        f"SlurmUser={user}",
        f"SlurmdUser={user}",
        "AuthType=auth/slurm",
        # An srun that Ctrl-Z has stopped reads its messages when it goes on. Slurm would refuse those that are older than 60 s, and srun never hear that its program has ended
        "AuthInfo=ttl=604800",
        "CredType=cred/slurm",
        f"StateSaveLocation={data}/state",
        "SlurmdSpoolDir=/tmp/slurm/spool",
        "SlurmctldPidFile=/tmp/slurm/slurmctld.pid",
        "SlurmdPidFile=/tmp/slurm/slurmd.pid",
        "ProctrackType=proctrack/linuxproc",
        "TaskPlugin=task/none",
        # Plain srun of an MPI program: right with Open MPI, and an error with MPICH 5. Without a default each task is a program of its own, "rank 0 of 1", and the job ends as COMPLETED
        "MpiDefault=pmix",
        f"TaskProlog={scripts}/task-prolog.sh",
        f"TaskEpilog={scripts}/task-epilog.sh",
        "SelectType=select/cons_tres",
        "SelectTypeParameters=CR_CPU_Memory",
        f"DefMemPerCPU={settings['default_mb_per_cpu']}",
        "GresTypes=gpu",
        "SlurmdParameters=config_overrides",            # the node is as large as the pod says, not as the machine
        "JobAcctGatherType=jobacct_gather/linux",
        f"JobAcctGatherFrequency={STEP_LOOK}",
        "JobRequeue=0",                                 # requeue after a loss only with --requeue
        # A job whose dependency can never be met is cancelled, unless it has --kill-on-invalid-dep=no. It would wait for ever, and the head with it
        "DependencyParameters=kill_invalid_depend",
        "LaunchParameters=use_interactive_step",
        # The shell of a salloc. salloc starts it through /bin/sh, and dash takes the functions of bash out of the environment. So a bash in the pod
        # reads BASH_ENV first, which gives it "module" and "conda" (job/modules), and then becomes the user's shell
        """InteractiveStepOptions="--interactive --preserve-env --pty /bin/bash -c 'exec $SHELL'\"""",
        # For the step managers. Not SlurmctldParameters=enable_stepmgr, which gives one to every job: job_submit.lua says which jobs get one, and why
        "PrologFlags=Contain",
        # Not backfill: it does not save a job's start at once, so the job runs twice if slurmctld crashes. Each job has nodes of its own, so there is nothing to fill
        "SchedulerType=sched/builtin",
        "SchedulerParameters=sched_interval=5,requeue_delay=5",
        "PropagateResourceLimits=NONE",
        "ReturnToService=2",
        "MailProg=None",
        "JobSubmitPlugins=lua",                         # PARASOL's rules: job_submit.lua
        "SlurmdTimeout=30",
        "KillWait=10",
        # A job ends when its srun or salloc has been gone for about one and a third to two times as long, perhaps with its pod. One that Ctrl-Z has stopped looks the same, so not too soon
        f"InactiveLimit={settings['inactive_seconds']}",
        "MinJobAge=14400",
        f"FirstJobId={cluster.get('first_job', FIRST_JOB)}",
        "MaxNodeCount=500",
        "SlurmctldDebug=info",
        "SlurmdDebug=info",
        "DebugFlags=NO_CONF_HASH",                      # the copies may differ
    ]
    # Jobs wait in "batch", whose nodes are templates (State=FUTURE: never real, not shown). sbatch accepts what fits one of them.
    # They run in "pods", on nodes that register themselves.
    templates = []
    for kind in ["any", *settings["gpu_types"]]:
        count = settings["job_limit"]["pods"]
        nodes = f"template-{kind}-[1-{count}]" if count > 1 else f"template-{kind}-1"
        gres = f"gpu:{kind}:{most['gpus']}" if kind != "any" else f"gpu:{most['gpus']}"
        lines.append(f"NodeName={nodes} NodeAddr=127.0.0.1 CPUs={most['cpus']} RealMemory={most['memory_mb']} Gres={gres} State=FUTURE")
        templates.append(nodes)
    lines += [
        "NodeSet=podset Feature=pod",
        f"PartitionName=batch Nodes={','.join(templates)} Default=YES DefaultTime={settings['default_minutes']} MaxTime=INFINITE State=UP",
        "PartitionName=pods Nodes=podset MaxTime=INFINITE State=UP",
    ]
    return "\n".join(lines) + "\n"


def steps_conf(prefix, path):
    """slurmctld, and in a batch job the step manager, write the steps of jobs into this file, for records.py. The commands of Slurm do not load the plugin."""
    if not os.path.exists(prefix + "/lib/slurm/accounting_storage_steps.so"):       # an older Slurm
        return ""
    return f"AccountingStorageType=accounting_storage/steps\nAccountingStorageParameters=steps={path}\n"


def sacct_conf(text, cluster):
    """What Slurm's sacct reads in the place of slurm.conf: the same, with the plugin that reads the record of the jobs (records.py). Nothing else loads it."""
    text = re.sub(r"^AccountingStorage.*\n", "", text, flags=re.M)
    return f"{text}AccountingStorageType=accounting_storage/sqlite\nAccountingStorageParameters=jobs={cluster['data']}/jobs.db\n"


def submit_rules(settings, home):
    """job_submit.lua, with the names that it needs to know."""
    names = {"classes": settings["gpu_classes"], "models": settings["gpu_types"], "pod_only": POD_ONLY}
    names["galends"] = settings["galends_classes"]
    table = ", ".join(f"{k} = {{{', '.join(json.dumps(n) for n in v)}}}" for k, v in names.items())
    table += ", model_class = {" + ", ".join(f"[{json.dumps(k)}] = {json.dumps(v)}" for k, v in settings["gpu_type_class"].items()) + "}"
    table += f", default_class = {json.dumps(settings['default_gpu_class'])}"
    table += f", default_minutes = {settings['default_minutes']}, lease_minutes = {settings['default_lease_minutes']}, step_look = {STEP_LOOK}"
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "job_submit.lua")) as f:
        return f"PARASOL = {{{table}, home = {json.dumps(home)}}}\n" + f.read()


def plugin_dir(prefix):
    """Slurm looks for its plugins where it was built to be. Ours may be elsewhere."""
    return f"PluginDir={prefix}/lib/slurm\n" if os.path.isdir(prefix + "/lib/slurm") else ""


def write(path, text, mode=0o600):
    """Whole or not at all."""
    data = text if isinstance(text, bytes) else text.encode()
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        os.fchmod(f.fileno(), mode)
    os.rename(path + ".new", path)


def prepare(cluster, settings):
    """Make the directory of a private Slurm, or bring it up to date."""
    data = cluster["data"]
    for d in ("", "/state", "/log", "/job", "/images", "/usage"):
        os.makedirs(data + d, mode=0o700, exist_ok=True)
    os.chmod(data, 0o700)
    if not os.path.exists(data + "/slurm.key") or os.path.getsize(data + "/slurm.key") < 1024:
        write(data + "/slurm.key", secrets.token_bytes(1024))
    write(data + "/cgroup.conf", "CgroupPlugin=disabled\n")
    write(data + "/slurm.conf", slurm_conf(cluster, settings))
