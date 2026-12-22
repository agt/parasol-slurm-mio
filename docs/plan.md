# Per-user Slurm on PARASOL: plan

Status on 2026-12-22: adopted by Adam, building. This plan replaces stages 2 to
7 of the staged plan (`launch-sh`, `docs/slurm-roadmap.md`), which stays as the
record of how we got here and of what was measured. Numbers such as D8 or 3.7
point to that document.

Each user gets a small Slurm of their own. They type real Slurm commands in a pod
of their own, such as the one of their notebook. A small *head pod* runs Slurm's
controller and a *broker*, which asks Kubernetes for exactly the pods that each
job needs. The head starts when it is needed and closes when the queue is empty.

## What was decided on 2026-12-20

| Question | Decision |
|---|---|
| Go ahead? | Yes. The checks as a student, from `dsmlp-login`, with GPUs and in a workspace hold back the release, not the building. The fallback (a private Slurm inside each job, D21) and the date of 29 January are dropped. |
| How pods are made | The broker creates Kubernetes objects itself. It does not use `launch.sh`, so that the two can change independently. |
| Workspaces | Every head and job pod runs in a workspace. Without one, or with another than the head's, the command is refused with a message that says what to do. |
| Paths | Only relative ones. *Changed on 22 December: see below* |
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
the user's own pod (D24); the broker makes the `PodGroup` on v1.38 (D27); no
add-on scheduler or controller.

## What was decided on 2026-12-22

**The commands are typed in a pod of the user, and not on `dsmlp-login`.** Any pod
will do that runs in the workspace: the one of a notebook, or one that
`launch.sh` made. This takes back D25 (`kubectl exec` from the login node) and the
rule that only relative paths are allowed.

From the login node, each command had to be carried into the head: its words, the
job script, its input and output, its signals and its exit status, and after a
broken connection the answer to the question whether it had run. Two of the four
faults below came from that, and most of what a review found. In a pod of the
user, Slurm's own commands talk to `slurmctld` themselves. All that is left to do
there is to start the head, to say who the user is (`sackd`, a program of Slurm),
and to apply PARASOL's rules to `sbatch`, `srun` and `salloc`.

| | Before | Now |
|---|---|---|
| Lines of code that run, without the table of options | 3,015 | 2,369 |
| The script that users call | 406 | 140 |
| `squeue`, with a head running | a `kubectl exec` | Slurm's own command, below 0.1 s |
| Paths | relative ones, inside the workspace | any that the job can see |
| `srun` and `salloc`, when the head is lost | end | go on |

What it costs:

- The user needs a pod to type in. It counts toward their quota, and when it
  ends, an `srun`, a `salloc` or a waiting `sbatch --wait` in it ends too. Jobs
  from `sbatch` go on.
- Programs that submit jobs, such as Snakemake or submitit, run in such a pod for
  as long as they work.
- That pod needs `kubectl`, a Slurm, python3, a name for the user, and a
  directory below `/run` that the user can write to. See "Where the building
  stands".

## What this changes

**Simpler than the old plan:**

- No switch from old commands to new. The wrappers never reach users, so there
  is nothing to migrate, no second set of job numbers, and no guide to rewrite.
- No path through `launch.sh`. Both ways that gate 3 left open are gone, and so
  is the need to merge `feature/launch-in-container` first.
- No call to AWSEd, and no token handled. The webhook reads two labels,
  `dsmlp/course` and `dsmlp/user`, and adds the rest by itself: the mounts, the
  groups, `/opt/k8s-support`, the priority and the deadline.
- One kind of home: the workspace is the home directory in all the pods, so a path
  means the same where the command is typed and in the job.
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
a pod of the user               the user's namespace
-----------------               ------------------------------------------------
sbatch, squeue, ...             Service svc-slurm-mio  (stays)
  one thin script                        |
   1 start a head if         head pod    v
     none is running            slurmctld <-> state in private/
   2 PARASOL's rules, for           |
     sbatch, srun, salloc       broker <- waiting jobs
   3 Slurm's own command            | one Kubernetes Job per Slurm job
     ----> to slurmctld             v
sackd, which stays:             job pods: slurmd + the script and its steps
  says who the user is          Service slurm-mio-nodes  (stays): their names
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

**Where things are.** `$HOME/private/.slurm-mio` is readable only by the user, and
the same in every workspace. It holds the key, `slurm.conf`, Slurm's state, the
logs, and what runs in the user's pods, in a directory for each version of it.
The head writes that directory, so that a job never runs with scripts of another
version than the head that started it, and a typed command follows the rules of
the head that runs. From the image or `/opt/k8s-support` a pod needs only Slurm
and `kubectl`, and the thin script that finds or starts the head.

**Paths.** The workspace is `/home/<user>` in every pod that runs in it.

| Typed | What happens |
|---|---|
| in the home directory, or below it | the job runs in the same directory |
| in a directory that only this pod has, such as `/tmp` | refused, with the directory to go to |
| in a pod of another workspace than the head's | refused, with the name of the head's |
| `--chdir`, `--output`, `--error` and the like, relative or absolute | used as they are |

The head takes the workspace of the pod where the first command was typed, and
keeps it until it closes.

**A submission counts once.** Slurm's commands wait up to a minute for a head that
is being replaced. But when `slurmctld` goes away just while it takes a job,
`sbatch` cannot tell whether the job is there. So each submission has a mark of
its own in the job. After such an error the next head is asked for a job with that
mark, and the job is submitted again only if there is none. An `srun` or `salloc`
that is hit in this moment ends with Slurm's own error, and has run nothing.

**Closing.** A head that has had no job for half an hour closes. It says so first,
by the state of the partition in which jobs wait: "down" for five seconds, in
which it still takes a job that is on its way, and then "drain", in which it takes
none. After each of the two it looks for jobs, and stays if there is one. A
command that sees one of these states starts the next head and waits for it.

**When an `srun` or `salloc` is gone**, with its pod or without, its job would hold
its GPUs until its time is up. So Slurm asks each of them now and then whether it
is still there (`InactiveLimit`), and ends the job after 7 to 11 minutes without an
answer. An `srun` that is stopped with Ctrl-Z gives no answer either.

**In a job** `squeue`, `srun`, `scancel` and the others are Slurm's own, and talk
to the head through its Service. `sbatch` goes through the same rules as in the
user's other pods, so that the same job script is accepted in both places. The
pods use the thin script also to bring a lost head back.

**GPU classes.** A pod's class is a label, `gpu-class`. The webhook makes the node
selector from it, and replaces a selector that the pod brings.

**Versions.** The head must be at least as new as the Slurm of any job image, and
as the commands in the user's pods; Slurm does not allow the reverse: a newer
`slurmd` never registers, and a newer command is refused. So the head's image is
upgraded first, and heads that run from before have to close before the new Slurm
goes into `/opt/k8s-support`, because that reaches new pods at once. If an image
has no Slurm, or a newer one than the head, the job is held with a message that
says so.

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
commands failed meanwhile. A job's own steps do not need the head at all.

The head itself does not go through the Service, which leads nowhere until
Kubernetes has seen that `slurmctld` answers. Its copy of `slurm.conf` has its own
host name. A waiting `srun` is called back by `slurmctld` at the address of its pod.
So the user's pods must be able to reach each other directly, and must see each
other's own addresses.

## Build order

| Step | Delivers | Released to |
|---|---|---|
| **C0** | The base: the broker makes real workspace pods by itself; the Slurm 26.11.1 build; the cures for the four faults that can lose a user's work, each shown by the test that found it; everything that needs a GPU, tried once | Nobody |
| **C1** | Jobs of one pod: what C0 leaves open of the head, the broker, the client and the parser; limits, thread counts, `module`, the other open faults | Volunteers, once the checks below have passed |
| **C2** | Arrays, chains, requeue with the preemption notice, `sacct`, `seff`, the out-of-memory message, `salloc`, `sinfo`, pruning | Everyone |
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
| Until 15 January 2027 | GPUs may be used: one and two GPUs in a pod, steps with a GPU each, a GPU job over two pods, a pod without GPUs on a GPU node, and the whole chain from `sbatch` to a trained model |
| Late January 2027 | v1.38 on the development cluster: the first gangs on real machines, with CPU jobs (C4) |
| Late March 2027 | v1.38 in production. A GPU gang is tried there before C4 is released |

## Where the building stands

There are two kinds of results, and they are not worth the same.

**On the production cluster, on 20 and 21 December**, as a student, with Slurm
26.11.1 and with the commands still going through a script for the login node (it
was imitated from a pod). What these checks say about the broker, the pods, `slurmd`
and GPUs still holds, because that code has hardly changed since. What they say
about typed commands does not.

| What | Result |
|---|---|
| `slurmctld` killed 100 times during one job of two pods | The job ended `COMPLETED`; no pod lost, no gap in its output |
| The whole head deleted 10 times | 10 of 10 jobs went on, and a new head took over |
| GPUs: one; two, one for each task; two pods with one each; none; a class; PyTorch computing on one | All pass |
| Lost pods: killed, killed with `--requeue`, removed gently, one of two killed | All pass |
| From a first command with no head to an accepted `sbatch` | About 18 seconds |
| From the making of the pods to the running job, image already there | About 4 seconds |

**On a small Kubernetes in a container, on 22 December**, with the commands typed in
the user's pods. It was one machine with v1.37.4, the real Slurm 26.11.1 with the
patches, and the real head, broker and scripts. There were stand-ins for the
webhook, `/opt/k8s-support` and the images. It had no NFS and no GPU. Network
rules, quotas and the rights of a student were not those of PARASOL.

The faults (`test/live/faults.sh`), first the four that could lose work:

| Fault | What was done | Result |
|---|---|---|
| 1. Running pods deleted when `slurmctld` restarts | `slurmctld` killed 100 times during one job of two pods | The job ended `COMPLETED`; no pod lost, no gap in its output |
| | The whole head lost 10 times | The job went on each time |
| 2. `--export=NAME=value` breaks a submission | 12 names that the scripts or Slurm use themselves, such as `PATH`, `HOME` and `BASH_ENV`, set on the command line and in the environment | All reach the job as given, and no submission is disturbed |
| 3. Half a script is submitted | 100 submissions of a 3 MB script, while `slurmctld` was killed 47 times and the head was lost 5 times | Each job exists once, with its whole script |
| 4. `srun` runs twice | 100 runs, 31 heads lost | All ran once and to the end, with their whole output and exit status. On 21 December, with 83 cut connections instead, 72 of 100 had ended early with a message |
| A job comes while the head closes | 48 jobs, one in each half second around three closings | All ran |
| Kubernetes does not answer | The API server stopped for 43 s while an `srun`, a `salloc` and an `sbatch --wait` ran | All three went on to their end. An `sbatch` and an `srun` typed meanwhile were accepted at once, and ran when Kubernetes was back |
| The pod of an `srun` or `salloc` is gone | The pod deleted without notice, with one of each running in it | Both jobs ended after 9 minutes and 44 seconds, by `InactiveLimit` |

The rest:

| What | Result |
|---|---|
| 46 everyday cases (`test/live/check.sh`): scripts, `--wrap`, standard input, steps, arrays, dependencies, `--wait`, `scancel`, `squeue` and `sinfo` formats, time limits, lost pods, commands inside a job, messages for what is refused | All pass |
| At a terminal: Ctrl-C while `srun` waits and while it runs, the window size with `--pty`, the shell of `salloc` and a step in it | All pass |
| Ten first commands at once with no head running | One head; all ten answered |
| The head closes when idle, and opens again with its history, also in another workspace | Passes |
| submitit 1.5.4: a job, an array, a job that fails, a cancel | Passes, with warnings that there is no `sacct` |
| Snakemake 9.27 with its Slurm plugin | Stops, because there is no `sacct` (C2). With an empty stand-in for it a workflow of five jobs runs through |
| A pod without `/etc/podinfo`; an image without python3; one without a directory below `/run` to write to | The first works. The others get a message; without python3 only `sbatch`, `srun` and `salloc` are refused |
| `squeue` with a head running | 0.07 s; `sbatch` 0.15 s |

**Not tried yet:** the commands typed in a pod on PARASOL itself, which comes
first now; a second user; a course that `agt` is not in; jobs and waits of hours; a
real preemption or a lost node; the stage of the Dockerfiles that builds Slurm,
because there is no Docker here (its script was run by hand). The last stage of
`Dockerfile.head` was built and used on the small Kubernetes.

**To be found out on PARASOL**, for the pods in which commands are typed:

- Do the pods of notebooks and of `launch.sh` carry a token with which `kubectl` may
  make Jobs and Services? Those that the broker makes do.
- Do they all have the label `dsmlp/course`? `/etc/podinfo/labels` is missing in some
  pods. There the commands ask Kubernetes for the label.
- Does a shell that is opened with `kubesh` or `kubectl exec` know the user's name?
  If not, the commands say so and do nothing. A terminal in Jupyter should know it.
- Is there a directory below `/run` to write to? Images of Ubuntu have `/run/lock`.
- Do their shells keep the `PATH`? A login shell of a Debian image sets it anew.
- Can the pods of a user reach each other directly, under their own addresses? A
  waiting `srun` needs that.

**Faults that a review found** on 21 December in the login node's script and the
head. Most of the 14 went away with the code that they were in: Slurm's own
commands now read their own input, write their own files, and end as they should.
These cures are kept, each with a test:

- Ctrl-C and `kill` count while the head is starting, and leave nothing behind.
- A head for another workspace can start between the check and the command, so
  the place is checked again after a start.
- When nobody can tell whether a job was submitted, the message says so.
- `sbatch -D DIR job.sh`, and a script in `PATH`, are looked for where Slurm does.
- `#SBATCH --mem=0` is refused only if the command line does not replace it.
- `sbatch`, `srun` and `salloc` wait for the next head while one closes.

Seen on 22 December, and left as it is: when the head is lost just as an `srun`
says that it is done, nobody ends its job. The job keeps its pod until
`InactiveLimit` ends it, and is then shown as `TIMEOUT`, although the program ran to
its end and `srun` gave its exit status. This was so in 4 of the 100 runs, in which a
head was lost every 20 seconds.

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

**Still open, for C1:**

- Class medium hands out MIG slices. With two slices on one GPU, CUDA counts
  them wrongly, so `CUDA_VISIBLE_DEVICES` must hold their UUIDs (from
  `nvidia-smi -L`), and `gres.conf` should name them the same way.
- A step started with `--gres=none` still sees the job's GPUs; `TaskProlog`
  should set `CUDA_VISIBLE_DEVICES` empty for it.
- `--gpus=MODEL:n` followed by `srun --gpus-per-task=1` fails in Slurm; the
  model would have to be removed from `SLURM_GPUS*` in `TaskProlog`.
- PyTorch in `parasol-nvidia-dl` fails on class small.
- A head that is lost while its workspace is gone leaves the user unable to
  start a new one.

## Checks before a release

Before volunteers get it (C1):

- `test/live/check.sh` and `test/live/faults.sh` on PARASOL, from the pod of a
  notebook and from one of `launch.sh`. This comes first: it answers the questions
  under "To be found out on PARASOL";
- the same with a student's rights and quota, and two users side by side;
- the message for a pod of another workspace;
- a GPU job in the default image;
- a job that waits for hours, and a job and an `srun` that run for hours;
- each of the four faults above shown to be cured, 100 times where chance is
  involved;
- what waiting heads ask of the API server, for many users at once.

Before everyone gets it (C2): the "Done when" lists of stages 3, 4 and 5 of the
old plan, and the published recipes for Lightning, submitit, Snakemake and
Nextflow, run as written.

## What Adam provides

| What | For | When |
|---|---|---|
| Push `fix/small-pod-requests` in `launch-sh` and open the pull request | The small-pod fix; nothing here depends on it | Any time |
| A repository for this code, on a server | Review | Any time |
| The head's image, built from `recipe/Dockerfile.head` and published | Volunteers | Before C1 is tried |
| Slurm and `kubectl` in the `k8s-support` image | Volunteers | The same |
| `client/` in the same image, as `/opt/k8s-support/slurm-mio` (`recipe/README.md`). It is not on the default `PATH`: volunteers add its `bin` to theirs | Volunteers, and only they | The same |
| Its `bin` in the `PATH` of all the users' pods, for example in `initenv-createhomedir.sh` | Everyone | C2 |
| A small `emptyDir` at `/run/slurm` in the users' pods | Images in which a user can write nowhere below `/run`. Ubuntu's need nothing | When such an image turns up |
| The passwd fix in `initenv-createhomedir.sh` | Saves a workaround | No hurry |
| The webhook keeps the grace period that a job asks for | Time to save at preemption | C2 |
| One try with a course that `agt` is not in | Shows whether the webhook refuses it. The check could not tell | Before C1 |
| A rule for `podgroups` in `expanded-student-perms` | C4 | With v1.38 |
| The table of GPU models and their classes, with the `gputype` labels of n03 and of the xlarge machines | A job that names a model gets a machine that has it | Before C1 |
| The fix on the GPU machines for pods that take GPUs they did not ask for (`~/slurm-probes/t42.md`) | No pod uses the GPUs of others | Any time |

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
shows at the same path, and the rule "only in a pod of the head's workspace" is one
function in the client (`check_place`). Still to solve then: the job has to say in
which workspace it was typed, so that the broker makes its pods there; and the same
path means another directory in each workspace, which messages must say. The head
cannot see the directories of another workspace, but it does not have to: the pod
where the command is typed looks at them.

## Risks

- **Two sets of rules.** `launch.sh` and the broker can drift apart. The
  comparing test is the guard.
- **Private patches to `slurmctld`.** Five, about fifteen lines, carried to each
  version. The tests that show why they are needed are run at each upgrade.
- **Running Slurm in a way that SchedMD does not support:** not as root, without
  cgroups.
- **A listening daemon in each pod.** The key, readable only by the user, is the
  only guard.
- **The head is one more thing that can fail.** Steps and running `srun`s go on
  without it, and jobs are not lost. An `srun` or `salloc` that is typed in the
  second in which `slurmctld` goes away ends with Slurm's error.
- **Users do not have a pod at hand.** Who works on `dsmlp-login` only has to open
  one first, and it counts toward the quota while it waits. If that keeps people
  away, a small pod for this purpose alone could be made for them, or a command on
  the login node that opens one.
- **Every pod of the user can take part**, also one with an old or a strange image.
  What it lacks it says, but only when a command is typed.
