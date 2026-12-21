# Per-user Slurm on PARASOL: plan

Status on 2026-12-20: adopted by Adam, building. This plan replaces stages 2 to
7 of the staged plan (`launch-sh`, `docs/slurm-roadmap.md`), which stays as the
record of how we got here and of what was measured. Numbers such as D8 or 3.7
point to that document.

Each user gets a small Slurm of their own. They type real Slurm commands on
`dsmlp-login`. A small *head pod* runs Slurm's controller and a *broker*, which
asks Kubernetes for exactly the pods that each job needs. The head starts when
it is needed and closes when the queue is empty.

## What was decided on 2026-12-20

| Question | Decision |
|---|---|
| Go ahead? | Yes. The checks as a student, from `dsmlp-login`, with GPUs and in a workspace hold back the release, not the building. The fallback (a private Slurm inside each job, D21) and the date of 29 January are dropped. |
| How pods are made | The broker creates Kubernetes objects itself. It does not use `launch.sh`, so that the two can change independently. |
| Workspaces | Every head and job pod runs in a workspace. Without one, or with another than the head's, the command is refused with a message that says what to do. |
| Paths | Only relative ones. The login node shows a workspace at another place than the pods do, so an absolute path means nothing on the other side. While there is one workspace, the commands run only inside its directory, and say how to get there. |
| Where the head keeps its data | Under `private/`, the personal home, so that jobs can span workspaces later. At first one workspace serves the head and all its jobs. |
| How job pods reach the head | A long-lived Service per user, which stays when the head closes or is replaced. |
| Slurm in the images | Any image that a user names can be assumed to have it, from `/opt/k8s-support` or in the image itself. |
| Version | Slurm 26.11.1 |
| The build | A recipe in this repository. Adam builds and publishes it. |
| The head's image | A small one of its own, under `ghcr.io/ucsd-ets`. Only this one has the patched `slurmctld`. |
| `kubectl` in job pods | Yes, in `/opt/k8s-support`. A job's pods use it to bring back a lost head. |
| Limits and defaults | The same values as `launch.sh`, in a settings file of the broker's own. `~/.dsmlp` is not read. |
| GPU classes | `small`, `medium`, `large`, `xlarge` |
| The finished wrappers | Not released. Of that branch only the `launch.sh` fix for small pods goes out. |
| Tests | `agt` has a student's rights. Several GPUs may be used until 15 January 2027. The development cluster is set up like production, without GPUs. |

Settled before and still in force: push, not cloud scale-up (D23); a broker in
the user's own pod (D24); `kubectl exec` from the login node (D25); the broker
makes the `PodGroup` on v1.38 (D27); no add-on scheduler or controller.

## What was decided on 2026-12-21

A review of what the plan still left open. Where these differ from what was
decided on 20 December, these count; the text below has been changed to match.
Of these, the requests of the head pod and of the job pods are built; the rest is not yet.

| Question | Decision |
|---|---|
| A pod of class medium, which hands out MIG slices, asks for more than one GPU | One slice per pod. Such a job is refused, with a pointer to class large, unless it names a model of whole GPUs. One CUDA process sees only one slice, and slices cannot reach each other directly, so a second slice helps little |
| A step started with `--gres=none` sees the job's GPUs | `TaskProlog` sets `CUDA_VISIBLE_DEVICES` empty for a step without GPUs. That hides them from CUDA only: without cgroups, `nvidia-smi` and the devices still show them |
| `--gpus=MODEL:n`, then `srun --gpus-per-task=1` in the script | `TaskProlog` takes the model out of `SLURM_GPUS*` in the job script's environment. That covers `salloc` too, whose shell is a step. To be looked at again with each new Slurm |
| PyTorch in `parasol-nvidia-dl` fails on class small | One GPU run finds out why. If the image does not suit the machines, the image's maintainers get the report, and nothing changes here: `launch.sh` has the same problem |
| A job names a model that has no class | Left as it is until Adam's table comes: the job waits, with Kubernetes' reason, up to the pods' deadline of 14 days |
| A head is lost while its workspace is gone | Each job keeps its workspace as a mark from its submission. The message names a command, `slurm-mio reset`; after it, the next head cancels the jobs of any other workspace, with a message. Nothing is cancelled unless the user asks |
| A user in two workspaces | A head without jobs gives way: a command typed in another workspace closes it at once and starts a head there. Only a head with jobs refuses. This replaces the rule that a new head takes the default workspace. Jobs in other workspaces stay for later |
| GPUs after 15 January | Adam asks for GPU use until the C1 checks have run from `dsmlp-login`, and for the GPU gang in production in March |
| Ports 6817 and 6818 are open to the whole cluster | A NetworkPolicy that lets in only the user's own namespace, before C2 |
| The test that compares the settings with `launch.sh` | Run by hand before each release |
| `~/.slurm-mio` on `dsmlp-login` | The login script keeps nothing there. The head writes the copy of its manifest that job pods use, and the login script learns the head's workspace from the head pod's label `dsmlp/course`. A new head that finds jobs of another workspace closes again and says where they are |
| How only volunteers get C1 | The commands go in a directory that is not on the default PATH, and a volunteer adds it to theirs |
| The requests of a job's pods | Equal to the limits, so that each pod is Guaranteed: kubelet evicts it last when a machine runs short of memory, and the kernel's OOM killer takes the processes of Burstable pods first. A job that asks for `--oversubscribe` gets requests at half, as `launch.sh` gives, and starts sooner; GPU jobs stay Guaranteed whatever they ask, and `--exclusive` changes nothing. An exception to "the same values as `launch.sh`". The quota of a namespace counts requests, so where the quota is what limits a user, half as many jobs run at once as with requests at half. Done in `pods.py`, with the mark `share` that `submit.py` leaves for `--oversubscribe`; not yet seen on the cluster |
| The requests of the head pod | Equal to its limits, 2 CPUs and 2Gi, so that it is Guaranteed too: when a machine runs short of memory, the head no longer goes before the job pods, with every `srun` and `salloc` typed on the login node. It takes 1.5 CPUs and 1Gi more of the quota while a head runs. Done in `client/head.json`, and the live checks start their heads the same way; not yet seen on the cluster |

## What this changes

**Simpler than the old plan:**

- No switch from old commands to new. The wrappers never reach users, so there
  is nothing to migrate, no second set of job numbers, and no guide to rewrite.
- No path through `launch.sh`. Both ways that gate 3 left open are gone, and so
  is the need to merge `feature/launch-in-container` first.
- No call to AWSEd, and no token handled. The webhook reads two labels,
  `dsmlp/course` and `dsmlp/user`, and adds the rest by itself: the mounts, the
  groups, `/opt/k8s-support`, the priority and the deadline.
- One kind of home and one rule for paths: relative to the directory that the
  command is typed in, which is inside the workspace.
- Job images need no patch, and the build has to work in the images, not be
  built for each.
- Most of stages 2 to 6 and all of D21 fall away.

**New work, or work that moves forward:**

- The broker must know what `launch.sh` knows: labels, limits, defaults, GPU
  classes, priorities. When a policy changes in `launch.sh`, somebody has to
  change it here too. A test compares the two, so that a difference is seen.
- The 12-hour limit at normal priority is enforced by the broker alone.
  Admission does not check it. A user who edits their own broker can get round
  it, as they can today by calling `kubectl` directly.
- Until this is released, users have no Slurm commands at all. Arrays, requeue
  and `sacct` are common in published scripts, so the first version is for
  volunteers, and everyone gets it one step later.
- Whatever needs a GPU has to be tried before 15 January.

**What carries over from the wrappers** (branch `feature/slurm-indexed-jobs` of
`launch-sh`, kept locally): the option parser; the rules for GPU requests, GPU
classes and unknown partitions; the notes about `--export=ALL` and
`#!/bin/bash -l`; the `module` stand-in and the table of software by image; the
thread counts; and their tests. The commands themselves do not.

## How it works

```
dsmlp-login                     the user's namespace
-----------                     ------------------------------------------------
sbatch, squeue, ...             Service svc-slurm-mio  (stays)
  one thin script                        |
   1 start a head if         head pod    v
     none is running   --exec-->  option parser -> Slurm's own commands
   2 run the command                                     |
     in it                                          slurmctld <-> state in
                                  broker <- waiting jobs-+        private/
                                    | one Kubernetes Job per Slurm job
                                    v
                                job pods: slurmd + the script and its steps
                                Service slurm-mio-nodes  (stays): their names
```

**Objects in the namespace.** No Service with an address has a name that begins
with `slurm`. Kubernetes puts variables for each such Service, named after it,
into the user's other pods: a Service `slurm-mio` would give
`SLURM_MIO_SERVICE_HOST`, `SLURM_MIO_PORT` and more. Slurm takes every variable
that begins with `SLURM` into each job, whatever `--export` says, and
`SLURM_MIO_` is this project's own. Headless Services, Jobs and pods give no
variables, so their names may begin with `slurm`. The head and job pods take no
such variables at all (`enableServiceLinks: false`).

| Object | Life |
|---|---|
| Service `svc-slurm-mio`, port 6817 | Made once, by the first command. Never removed by us |
| Service `slurm-mio-nodes`, headless | The same. It gives job pods names that resolve |
| Job `slurm-mio-head`, one pod | From the first command until the queue has been empty for a while |
| One Job per Slurm job | Made when the job is eligible to start, deleted when it ends |

**Where things are.** `$HOME/private/.slurm-mio` in the pods, readable only by
the user, holds the key, `slurm.conf`, Slurm's state, the logs, and the
job-side scripts, in a directory for each version of them. The head writes those scripts
there, so that a job never runs with scripts of another version than the head
that started it. From the image or `/opt/k8s-support` a job pod needs only Slurm
and `kubectl`. The login node is to need none of it (decided on 21 December).
Until that is built, the login script reads and writes `~/.slurm-mio`, which
has to be the same directory.

**Paths.** The workspace is `/dsmlp/<file system>/<workspace>/home/<user>` on the
login node and `/home/<user>` in a pod. The commands run only from inside the
workspace that the head uses. The login script sends the place relative to the
top of the workspace, and the job starts there.

| Typed | What happens |
|---|---|
| in the workspace's directory, or below it | the job runs in the same directory |
| anywhere else, also in the personal home | refused, with the directory to go to |
| `--chdir`, `--output`, `--error` and the like with a relative path | used as they are |
| the same with an absolute path | refused. In a job, where the paths are the right ones, it is allowed |
| an absolute path inside the job script | cannot be seen reliably, so the guide has to say it |

The directory to go to is taken from the list that the `workspace` command keeps
(`~/.dsmlp/courses.json`). If that has no path, the message says
`workspace --cd <workspace>`.

A head keeps its workspace while it has jobs. A head without jobs gives way: a
command typed in another workspace closes it at once and starts a head there
(decided on 21 December). Until that is built, the head takes the user's
default workspace when it starts, and keeps it until it closes, so somebody in
another workspace, with no head running, is sent to the default one.

The login script sends the text of the job script with the command, so the head
never has to find it. Which of the words is the script depends on the options
before it. The login script guesses, and the parser in the head, which knows all
options, asks for another word if the guess was wrong.

**A command is run once.** Each request has a number of its own, its length is
checked, and the reply is kept. When a connection breaks, the login script asks
again with the same number and gets the kept reply. A new head that finds a
request sent to the one before it looks for the job with that number; for the few
commands that cannot be looked up it says that it does not know. The exit status
of `srun` comes over a connection of its own, and nothing that the user's program
prints is read.

**In a job** `squeue`, `srun`, `scancel` and the others are Slurm's own, and talk
to the head through its Service. `sbatch` is the same script as on the login
node, so that the same job script is accepted in both places; absolute paths are
right there and allowed. The pods use that script also to bring a lost head back.

**GPU classes.** A pod's class is a label, `gpu-class`. The webhook makes the node
selector from it, and replaces a selector that the pod brings.

**Versions.** The head must be at least as new as the Slurm of any job image;
Slurm does not allow the reverse: a newer `slurmd` never registers. So the head's
image is upgraded first, and heads that run from before have to close before the
new Slurm goes into `/opt/k8s-support`, because that reaches new job pods at
once. If an image has no Slurm, or a newer one than the head, the job is held
with a message that says so.

**The build.** One build runs in every course image with glibc 2.31 or newer (14
of 14 tried). It is made on Ubuntu 20.04, is 25 MB, and takes nothing but glibc
from the image. The head's copy has five small patches; without them a crash of
`slurmctld` loses what was submitted or cancelled in the last seconds, or runs a
job a second time.

**Service and head.** `slurm.conf` names the head by the Service, and job pods
never need the address of a pod. The manifest that makes the head and the
Service also gives the head the Service's name, in `SLURM_MIO_SERVICE`. Older
manifests named the Service like the cluster, and the head falls back to that.
It is an ordinary Service with an address of its own. Measured: a new head
answers 7 to 10 seconds after the old one is lost, and job pods reach it 0.3 to
3.9 seconds later. With a headless Service it took 4 to 5.5 seconds, and
commands failed meanwhile. Commands in a job wait up to a minute for a head. A
job's own steps do not need the head at all.

The head itself must not go through the Service: the answer to a waiting `srun`
would never arrive. Its copy of `slurm.conf` has its own host name.

## Build order

| Step | Delivers | Released to |
|---|---|---|
| **C0** | The base: the broker makes real workspace pods by itself; the Slurm 26.11.1 build; the cures for the four faults that can lose a user's work, each shown by the test that found it; everything that needs a GPU, tried once | Nobody |
| **C1** | Jobs of one pod: what C0 leaves open of the head, the broker, the login script and the parser; limits, thread counts, `module`, the other open faults; what was decided on 21 December, except the NetworkPolicy | Volunteers, once the checks below have passed |
| **C2** | Arrays, chains, requeue with the preemption notice, `sacct`, `seff`, the out-of-memory message, `salloc`, `sinfo`, pruning; the NetworkPolicy | Everyone |
| **C3** | Jobs of several pods, as a plain Kubernetes Job, for users who opt in (D11) | Those who opt in |
| **C4** | All-or-nothing start for jobs of several pods, with a `PodGroup` (D27). The opt-in is no longer needed | Everyone, once production has v1.38 |

**The four faults that come first:**

1. The broker can delete the pods of running jobs, when a restarting
   `slurmctld` answers "no jobs" without an error.
2. `--export=NAME=value` can break a submission if the script in the head uses a
   variable of that name itself.
3. A connection that breaks while a large script is sent submits half of it.
4. `srun` can run a second time beside the first, if the connection breaks and
   the program had printed certain words.

The other faults of the prototype, with their proposed cures, are in the old
plan under "Faults still open". They belong to C1, except those of arrays and
`salloc`, which belong to C2.

**Dates.**

| When | What |
|---|---|
| Until 15 January 2027 | GPUs may be used: one and two GPUs in a pod, steps with a GPU each, a GPU job over two pods, a pod without GPUs on a GPU node, and the whole chain from `sbatch` to a trained model, all tried. Still to try: the GPU cures of 21 December, and why PyTorch fails on class small. Adam asks for GPU use after this date |
| Late January 2027 | v1.38 on the development cluster: the first gangs on real machines, with CPU jobs (C4) |
| Late March 2027 | v1.38 in production. A GPU gang is tried there before C4 is released |

## Where the building stands

As of 21 December 2026, on the production cluster, as a student, with Slurm
26.11.1. Every check below was run on 20 December and again on 21 December,
after the changes listed under "Since the first live checks", with the same
results; the figures are those of 21 December. The login node was imitated from
a pod; nothing has run on `dsmlp-login` itself yet.

**The four faults that could lose work** (`test/live/faults.sh`):

| Fault | What was done | Result |
|---|---|---|
| 1. Running pods deleted when `slurmctld` restarts | `slurmctld` killed 100 times during one job of two pods | The job ended `COMPLETED`; no pod lost, no gap in its output |
| | The whole head deleted 10 times | 10 of 10 jobs went on, and a new head took over |
| 2. `--export=NAME=value` breaks a submission | 12 names that the scripts or Slurm use themselves, such as `PATH`, `HOME` and `BASH_ENV`, set on the command line and in the environment | All reach the job as given, and no submission is disturbed |
| 3. Half a script is submitted | A script of 3 MB sent 100 times; 61 connections cut on the way | Each job exists once, with its whole script |
| 4. `srun` runs twice | 100 runs, 83 cuts | None ran twice. 28 were not disturbed; 72 ended with a message that the connection was lost |

**The rest:**

| What | Result |
|---|---|
| 41 everyday cases: scripts, `--wrap`, standard input, steps, arrays, dependencies, `--wait`, `scancel`, `squeue` and `sinfo` formats, time limits, commands inside a job, messages for what is refused | All pass |
| GPUs: one; two, one for each task; two pods with one each; none; a class; PyTorch computing on one | All pass |
| Lost pods: killed, killed with `--requeue`, removed gently, one of two killed | All pass |
| Ten first commands at once with no head running | One head; all ten answered |
| The head closes when idle, and opens again with its history | Passes |
| From a first command with no head to an accepted `sbatch` | About 18 seconds |
| From the making of the pods to the running job, image already there | About 4 seconds |

**Not tried yet:** `dsmlp-login` itself; a second user; a course that `agt` is
not in; jobs and waits of hours; a real preemption or a lost node; the two
Dockerfiles, because there is no Docker here (their script was run by hand).

**Since the first live checks.** The changes below were made after the run of
20 December; the run of 21 December covers them, and the 115 unit tests pass.
During the 100 kills of `slurmctld` the head pod was also replaced about every
tenth kill, as it is built to do after 10 restarts; the job did not notice.

A review of the login script and the head found 14 faults. All are cured, each
with a test:

- Ctrl-C or `kill` while the head was starting was swallowed.
- `scancel -i`, `scontrol` reading its standard input, and `squeue -i` or
  `sinfo -i` ran inside the head and filled it with output. They now run live,
  as `srun` does. Any other command is ended after 128 MB of output or 10
  minutes.
- `srun ... &` was stopped by the terminal, and killed a minute later.
- A head for another workspace could start between the check and the command.
- When the reply to `sbatch` was lost and Kubernetes was away, nothing said that
  the job might exist.
- `2> err.txt` at a terminal sent the errors to the screen.
- `sbatch --wait -Q` returned at once; `--wait` gave up after a short outage.
- `scontrol write batch_script` wrote into the head's directory.
- `sbatch -D DIR job.sh`, and a script found in `PATH`, were looked for in the
  wrong place.
- `scontrol update TimeLimit=+10` could be applied twice after a lost reply.
- `#SBATCH --mem=0` was refused even when the command line replaced it.
- `srun` gave up after 7 seconds while the head was closing.

From the GPU checks:

- A pod without GPUs on a GPU machine got all of the machine's GPUs, when its
  image asks for all (`NVIDIA_VISIBLE_DEVICES=all`), also those that others use.
  The job's pods now say `void`. Other pods on PARASOL have the same hole, and
  a pod spec that says `all` gets them too: reproduced in
  `~/slurm-probes/t42.md`, with what NVIDIA documents as the fix, which is on
  the GPU machines; admission alone would not close it.
- A job that names a model gets the class that has it, from the table
  `gpu_type_class` in `settings.json`. **That table is a guess** from what the
  checks saw (a5000 and h100 medium, l40s large); 2080ti, a100 and rtxtitan
  matched no machine, and 1080 one without a class.
- The webhook's "GPU quota exceeded" is a wait, not a refusal, unless one pod
  asks for more than the whole quota. "Insufficient nvidia.com/gpu" says which
  class has no free GPUs.
- Models are accepted in capital letters; an unknown model is refused with the
  list of known ones, which Slurm itself would not give.

**Still open, for C1.** The cures were chosen on 21 December (above):

- Class medium hands out MIG slices. With two slices on one GPU, CUDA counts
  them wrongly, and `gres.conf` cannot tell them apart. Cure: one slice per
  pod; more than one GPU per pod on medium is refused, unless the job names a
  model of whole GPUs.
- A step started with `--gres=none` still sees the job's GPUs. Cure:
  `TaskProlog` sets `CUDA_VISIBLE_DEVICES` empty for it.
- `--gpus=MODEL:n` followed by `srun --gpus-per-task=1` fails in Slurm. Cure:
  `TaskProlog` takes the model out of `SLURM_GPUS*`.
- PyTorch in `parasol-nvidia-dl` fails on class small. Next: one GPU run to see
  why.
- A head that is lost while its workspace is gone leaves the user unable to
  start a new one. Cure: `slurm-mio reset`, and each job's workspace as a mark.
- `--course` is stored with the job and then ignored: the pods take the head's
  workspace, so a job for another workspace runs in the head's without a word.
  It has to be refused, as the decision on workspaces says.
- Requests at half the limits, as in `launch.sh`, let Kubernetes promise a
  machine's memory twice over. A batch job that uses all of its `--mem` is the
  first that kubelet evicts when a machine runs short, and among the first that
  the kernel kills, with its whole container. Cure, built: Guaranteed job pods
  (above). `request_divisor` now applies only to a job without GPUs that asks
  for `--oversubscribe`.
- Checked on 21 December, without GPUs (`~/slurm-probes/qos-dec21/notes.md`):
  the webhook keeps a pod with requests equal to its limits Guaranteed, as its
  own init container has requests equal to its limits too, and with
  `request_divisor=1` the cases `wait_code`, `srun_code`, `steps` and `memory`
  pass. In a Guaranteed pod slurmd and slurmstepd get an `oom_score_adj` of
  -997 and the job's tasks 0; in a Burstable pod everything has about 999. No
  machine tried gives a Guaranteed pod cores of its own, so `nproc` shows all of
  the machine's cores either way. Slurm's JSON does not show `--oversubscribe`
  (`shared` is always empty), so `submit.py` leaves the mark `share` for it.
- The quota of a namespace counts requests, and the head cannot read it. The
  broker checks only `user_limit`, so it may make gangs that the quota then
  holds back: they wait in no fixed order, each until Kubernetes tries again.
  `user_limit` has to fit within the quota.
- A pod whose machine ran out of memory most likely ends as `OOMKilled`, as
  when the job goes over its own limit. The broker then tells the user to ask
  for more `--mem`, and sets `requeue=0`, so a job submitted with `--requeue`
  is not run again. The message has to allow for both causes, and such a job
  should get at least one more run.

## Checks before a release

Before volunteers get it (C1):

- a job from `dsmlp-login`, in the workspace; and from the personal home the
  message that says where to go;
- the same with a student's rights and quota, and two users side by side;
- a GPU job in the default image;
- the head pod and the job pods Guaranteed (`qosClass`), and job pods Burstable
  with `--oversubscribe` (the cases `qos` and `gpu_class` of `check.sh`);
- a job that waits for hours, and a job and an `srun` that run for hours;
- each of the four faults above shown to be cured, 100 times where chance is
  involved;
- what waiting heads ask of the API server, for many users at once;
- `test_settings.SameAsLaunchSh`, beside a current copy of `launch-sh`.

Before everyone gets it (C2): the "Done when" lists of stages 3, 4 and 5 of the
old plan, and the published recipes for Lightning, submitit, Snakemake and
Nextflow, run as written; `test_settings.SameAsLaunchSh` again; and the
NetworkPolicy, tried from another namespace.

## What Adam provides

| What | For | When |
|---|---|---|
| Push `fix/small-pod-requests` in `launch-sh` and open the pull request | The small-pod fix; nothing here depends on it | Any time |
| A repository for this code, on a server | Review | Any time |
| The head's image, built from `recipe/Dockerfile.head` and published | Volunteers | Before C1 is tried from `dsmlp-login` |
| Slurm and `kubectl` in the `k8s-support` image | Volunteers | The same |
| The login script on `dsmlp-login`, in a directory that is not on the default PATH, and one run of a check script there | Volunteers, and only they | The same |
| The passwd fix in `initenv-createhomedir.sh` | Saves a workaround | No hurry |
| The webhook keeps the grace period that a job asks for | Time to save at preemption | C2 |
| One try with a course that `agt` is not in | Shows whether the webhook refuses it. The check could not tell | Before C1 |
| A look at what `$HOME` is on `dsmlp-login` | `~/.slurm-mio` there has to be `~/private/.slurm-mio` in the pods. Not needed once the login script keeps no files there (decided on 21 December) | Before C1, unless that is built by then |
| A rule for `podgroups` in `expanded-student-perms` | C4 | With v1.38 |
| The table of GPU models and their classes, with the `gputype` labels of n03 and of the xlarge machines, and which models are cut into MIG slices | A job that names a model gets a machine that has it; one slice per pod on medium | Before C1 |
| The fix on the GPU machines for pods that take GPUs they did not ask for (`~/slurm-probes/t42.md`) | No pod uses the GPUs of others | Any time |
| GPU use after 15 January | The C1 checks from `dsmlp-login`, and the GPU gang in production in March | Before 15 January |
| The quota of the users' namespaces: its values, or a rule that lets the head read it; and whether it grows, now that job pods count in full | `user_limit` within the quota | Before C1 |
| A NetworkPolicy in each user's namespace, or a rule in `expanded-student-perms` that lets users make one, so that only the namespace itself reaches ports 6817 and 6818 | No pod of another user talks to a user's Slurm | Before C2 |

## Rules from the old plan that the new code must keep

Slurm does not know these, so the parser or the broker keeps them.

| Rule | Where |
|---|---|
| 2 GB for each CPU when nothing is said (D3) | `slurm.conf` |
| Unknown partitions are ignored with a warning; a GPU class stays, also on a job without a GPU, with a notice (D4) | Parser |
| Only named variables go to the job (D5) | Parser |
| `--nodes` above 1 is refused until C3, and then needs the opt-in until C4 (D6, D11) | Parser |
| Requeue after a loss only with `--requeue` (D8) | `slurm.conf`, broker |
| At preemption the job's own signal first, `SIGTERM` later (D9) | Broker |
| The pod's deadline is the job's limit plus two minutes (D13) | Broker |
| A dependency that can never be met stays, until an age limit (D14) | Head |
| Thread counts are set to the number of CPUs, unless set (D16) | `TaskProlog` |
| A GPU array above the user's quota is refused, with a hint (D17) | Parser, broker |
| Records 30 days, at most 1000 array elements, a default `%N` (D18) | Head, `slurm.conf` |
| A job that loses a pod fails whole (D19) | Broker |

## Later: jobs in other workspaces

Prepared from the start: the data is under `private/`, which every workspace
shows at the same path; the place is sent relative to the workspace, whose name
is known; the login script sends the script's text; from C1 each job keeps its
workspace as a mark. The rule "only inside the
head's workspace" is one function in the login script (`check_place`). Still to
solve then: the head cannot see the directories of another workspace, so checks
of `--chdir` and `--output` move into the job's pod, and the same path means
another directory in each workspace, which messages must say.

## Risks

- **Two sets of rules.** `launch.sh` and the broker can drift apart. The
  comparing test is the guard. It compares the GPU models, the time limits, the
  time zone and the request divisor, not the limits on jobs and users, and it
  runs only beside a copy of `launch-sh`, so it is run by hand before each
  release.
- **Private patches to `slurmctld`.** Five, about fifteen lines, carried to each
  version. The tests that show why they are needed are run at each upgrade.
- **Running Slurm in a way that SchedMD does not support:** not as root, without
  cgroups.
- **A listening daemon in each pod.** Until C2 the key, readable only by the
  user, is the only guard. Then a NetworkPolicy keeps other namespaces out.
- **The head is one more thing that can fail.** Steps go on without it, and jobs
  are not lost; `srun` and `salloc` typed at the login node end with it.
- **The API server carries every command** typed on the login node, with all
  output of an `srun`.
