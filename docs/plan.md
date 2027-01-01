# Per-user Slurm on PARASOL: plan

Status on 2026-12-22: adopted by Adam, building. This plan replaces stages 2 to
7 of the staged plan (`launch-sh`, `docs/slurm-roadmap.md`), which stays as the
record of how we got here and of what was measured. Numbers such as D8 or 3.7
point to that document.

Each user gets a small Slurm of their own: a *head pod* with two containers. One
runs Slurm's controller and a *broker*, which asks Kubernetes for exactly the pods
that each job needs. The other is the user's *shell*, where they type real Slurm
commands. `slurm-mio` on `dsmlp-login` starts the head and opens the shell. The head
closes when it has no jobs and nobody is in the shell.

## What was decided on 2026-12-20

| Question | Decision |
|---|---|
| Go ahead? | Yes. The checks as a student, from `dsmlp-login`, with GPUs and in a workspace hold back the release, not the building. The fallback (a private Slurm inside each job, D21) and the date of 29 January are dropped. |
| How pods are made | The broker creates Kubernetes objects itself. It does not use `launch.sh`, so that the two can change independently. |
| Workspaces | Every head and job pod runs in a workspace. Without one, or with another than the head's, the command is refused with a message that says what to do. |
| Paths | Only relative ones. *Changed on 22 December: see below* |
| Where the head keeps its data | Under `private/`, the personal home, so that jobs can span workspaces later. At first one workspace serves the head and all its jobs. |
| How job pods reach the head | A long-lived Service per user, which stays when the head closes or is replaced. |
| Slurm in the images | It comes from the head's image. An init container copies it into the head pod and each job pod (23 December). Before: from `/opt/k8s-support` |
| Version | Slurm 26.11.1 |
| The build | A recipe in this repository. Adam builds and publishes it. |
| The head's image | One of its own, under `ghcr.io/ucsd-ets`, but under `ghcr.io/agt` as long as the repository is there, with the patched Slurm for all pods. |
| `kubectl` in the shell and in job pods | Yes, from the head's image, beside Slurm's commands: the user's image may have none. One minor version before the newest at the time of the build, so it works with every API server that Kubernetes supports then (23 December) |
| Limits and defaults | The same values as `launch.sh`, in a settings file of the broker's own. `SETTINGS` in `client.conf` can change some of them without a new image (23 December). It is no lock: users can change their own Slurm. `~/.dsmlp` is not read. |
| GPU classes | `small`, `medium`, `large`, `xlarge`. *Added on 28 December:* `xsmall` |
| The finished wrappers | Not released. Of that branch only the `launch.sh` fix for small pods goes out. |
| Tests | `agt` has a student's rights. Several GPUs may be used until 15 January 2027. The development cluster is set up like production, without GPUs. |

Settled before and still in force: push, not cloud scale-up (D23); a broker in
the user's own pod (D24); the broker makes the `PodGroup` on v1.38 (D27); no
add-on scheduler or controller.

## What was decided on 2026-12-21

Adam decided this before there were two containers. Here is what still counts. Where the
words had to change because of the two containers, it says so.

**To be built.** All belongs to C1, except the NetworkPolicy. The two cures in `TaskProlog` and `slurm-mio --reset` are built since 29 December, and nothing else in this table yet.

| Question | Decision |
|---|---|
| A pod of class medium, which hands out MIG slices, asks for more than one GPU | One slice per pod. Such a job is refused, with a pointer to class large, unless it names a model of whole GPUs. One CUDA process sees only one slice, and slices cannot reach each other directly, so a second slice helps little. *Changed on 30 December:* nothing is refused, and nothing is built for it. The manual page says it instead. *Changed on 31 December:* Slurm rejected pods with two slices of one GPU, and now it takes them (`node-entry.sh`) |
| A step started with `--gres=none` sees the job's GPUs | `TaskProlog` sets `CUDA_VISIBLE_DEVICES` empty for a step without GPUs. That hides them from CUDA only: without cgroups, `nvidia-smi` and the devices still show them |
| `--gpus=MODEL:n`, then `srun --gpus-per-task=1` in the script | `TaskProlog` takes the model out of `SLURM_GPUS*` in the job script's environment. That covers a `salloc` without a command, whose shell is a step in the job's pod. *New:* it does not cover `salloc COMMAND`, which runs in the shell of the head. To be looked at again with each new Slurm. *Added on 29 December:* if `--gpus-per-task` names the model, too, nothing is taken out, because all fits together as it is. And now a script that says `srun --gpus-per-task=MODEL:1` after `--gpus=MODEL:n` is refused, as in any Slurm after `--gpus=n` |
| A head is lost while its workspace is gone | A command that the message names. After it, the next head cancels the jobs of the other workspace, with a message. Nothing is cancelled unless the user asks. *Changed:* it has to be an option, `slurm-mio --reset`, because `slurm-mio reset` runs a program of that name in the shell. No job needs a mark for its workspace: the file `workspace` says it for all of them. *Built on 29 December,* see "The workspace" below. It does not cancel the jobs one by one, but puts the whole state away, because the state may be what is wrong |
| Ports 6817 and 6818 are open to the whole cluster | A NetworkPolicy that lets in only the user's own namespace, before C2 |

**Nothing to build:**

| Question | Decision |
|---|---|
| PyTorch in `parasol-nvidia-dl` fails on class small | One GPU run finds out why. If the image does not suit the machines, the image's maintainers get the report, and nothing changes here: `launch.sh` has the same problem. *31 December:* the image has CUDA 13, which does not run on the GTX 1080 Ti of that class. The manual page says how a user sees it |
| A job names a model that has no class | Left as it is until Adam's table comes: the job waits, with Kubernetes' reason, up to the pods' deadline of 14 days |
| GPUs after 15 January | Adam asks for GPU use until the C1 checks have run from `dsmlp-login`, and for the GPU gang in production in March |
| The test that compares the settings with `launch.sh` | Run by hand before each release |
| How only volunteers get C1 | `slurm-mio` goes in a directory that is not on the default `PATH`, and a volunteer adds it to theirs |

One more is built: a head without jobs gives way when `slurm-mio` is typed in another
workspace. Since then the shell lives in the head, too, so on 22 December Adam added that
nobody may be in it, and that it is the same for another image (see "The workspace" below).

What was decided about the requests of the pods has changed on 22 December. Two others are
done by the way in which the head works now: `slurm-mio` keeps no files on the login node,
and a new head takes the workspace of the directory, and the default one only when the
directory is in none.

## What was decided on 2026-12-22

Adam decided on two containers and on a Deployment (*changed on 23 December: a bare pod, see below*), and that commands typed in the
pods of notebooks can wait. The rest of this section is what the branch proposes with
it: the rules in Lua, the environment and image of a job, one Slurm for all pods, and
the names of PARASOL's options.

**The commands are typed in the pod of the head**, in a container of their own
beside the one of `slurmctld`. This takes back D25 (`kubectl exec` for each command
from the login node), the rule that only relative paths are allowed, and a first
decision of the same day, that any pod of the user would do.

From the login node, each command had to be carried into the head: its words, the
job script, its input and output, its signals and its exit status, and after a
broken connection the answer to the question whether it had run. Two of the four
faults below came from that, and most of what a review found. From any other pod,
each command had to start `sackd`, write a `slurm.conf` and find or start the head.
In the head's pod nothing of this is left. Slurm's own commands run as they are:
`slurmctld` itself confirms who the user is, on a socket that both containers see.

**Two containers, not one**, because a user's program that takes too much memory
must not end `slurmctld`. Each container has its own limit, its own image and its
own processes. The shell has the image of the user's jobs, with their tools; the
controller has a small one.

**A Deployment keeps the head, not a Job.** *Changed on 23 December: see below.* If a container ends, Kubernetes starts it
again and the other one goes on. If the pod is lost, there is a new one. So job pods
need no `kubectl`, and no code to bring a head back. The Job had
`podReplacementPolicy: Failed`, which waits until the old pod is gone for certain. On
a machine that is lost that may be never. The lock on the state directory is what
keeps two heads apart, and it does so here, too.

**PARASOL's rules run in `slurmctld`**, as a job submit plugin in Lua. They see each
job after Slurm has read its options, whether it comes from `sbatch`, `srun` or
`salloc`, from the shell or from another job. The parser of ours, the table of all
of Slurm's options, and the program around `sbatch` are gone.

**A job gets the environment of the shell**, as with any Slurm, and by default the
image of the shell. So an environment that is active there is active in the job. This
takes back D5.

**The pods of jobs are Guaranteed, the pod of the head is not** (decided by Adam). The
requests of a job's pod equal its limits, so when a machine runs short of memory it goes
last. A job without GPUs that asks for `--oversubscribe` gets requests at half, as
`launch.sh` gives, and may start sooner; a job with GPUs stays Guaranteed whatever it asks
for. This is an exception to "the same values as `launch.sh`". The quota counts requests,
so where that is what limits a user, half as many jobs run at once. For the head it would
take both containers, 4 CPUs and 10 GB of the quota for as long as the shell is open. So
on a machine that runs short the head can go before the jobs, and each `srun` and `salloc`
in it ends. Jobs from `sbatch` go on, and there is a new head with the next `slurm-mio`.

**One Slurm for all pods**, with the patches. They change nothing in the protocol, so nothing
speaks against it, and there is one build and one place, `/opt/slurm-mio/slurm` in the
head's image. An init container copies it from there for the shell and into each job pod,
beside the init container of the webhook. So `/opt/k8s-support` needs no change, and the
other pods of PARASOL do not carry a Slurm. Each pod pays for it with a copy at its start.

| | 20 December | Now |
|---|---|---|
| Lines of code that run, without the table of options | 3,015 | 1,936 |
| Builds of Slurm | 2 | 1 |
| Patches | 5 | 5 |
| Paths | relative ones, inside the workspace | any that the job can see |

What it costs:

- Users cannot type `sbatch` in their notebook's pod. That is left out for now. It
  would need `sackd` in that pod, or a head beside the notebook.
- `srun` and `salloc` end when the pod of the head is lost. They go on when only
  `slurmctld` ends.
- The shell takes a part of the user's quota for as long as it is open.
- `sbatch` cannot always say whether a job was taken, if `slurmctld` ends in just that
  moment. That is so with any Slurm. The wrapper used to find out.
- PARASOL's own options have to look like Slurm's: `--container=IMAGE` instead of
  `--image`, and `--qos=low` instead of `--priority=low`, which `sbatch` ignores
  without a word. In an `#SBATCH` line `--priority=low` still works. `--course` is
  gone: a job runs in the workspace of the head.

### GPU reservations

Adam decided this on the same day. Galends, the GPU reservation system, keeps the machines of
some GPU classes for those who have a reservation. Before, this Slurm knew nothing of it: a job for
such a class would have waited for ever. Which classes these are is the list `galends_classes` in
`settings.json`. It was empty as delivered until 1 January, when Adam chose `medium`, `large` and `xlarge`. A site
with other classes, or none, says so with `SETTINGS` in `site.conf`. With an empty list nothing of this happens. Seen on 31 December, with an empty list: Galends lets a job of one pod in all the same (class xlarge), as
on demand and for 1 hour, although `--time` was 5 minutes. Without the list a job is safe for that hour only, whatever `--time`
says, each pod for itself, and `--reservation`, the note at submission, and the words and warnings of Galends are missing.

| Question | Decision |
|---|---|
| How a job says what it wants | `--reservation=res-42` (or `42`) for that booking, `on-demand` for a lease, `wait` for whichever booking of the user has room and time enough. Without the option: `on-demand` |
| What the reservation covers | The whole job. Its Kubernetes Job is made asleep, and the controller of Galends wakes it when one reservation covers all pods |
| How long nobody may stop the job | `--time-min`, else `--time`. On demand without either: a lease of 1 hour, and the job may run for 6 |
| Who is asked for the hours | The workspace. `--account` stays without effect |
| Longest job | No limit of ours. Galends says how long a reservation can be |
| A job may be stopped soon | `squeue` shows every warning of Galends. At a risk of a half or more the job gets its own `--signal`, once |
| A job cannot start as things are | It keeps waiting, and `squeue` shows why, in the words of Galends. Its advice to change labels and annotations of the Kubernetes Job is left out, and `scontrol update jobid=N reservation=...` stands there instead (`galends.news`) |

What follows from it, or was added:

- **A job runs on demand unless its user says otherwise.** The first choice was `wait`, for which a user without a booking
  waits until they do something. A note at submission says so, and how to use a booking.
  `scontrol update jobid=N reservation=wait` changes a job that has no pods yet.
- **Nothing that a user sees here speaks of charges** (decided by Adam on 31 December). Bookings are charged in Service Units, too, not only leases, so a warning about
  leases alone was wrong. PARASOL documents this outside of Slurm. What follows here about costs is only to explain the design.
- **A job without a time has a short lease**, because a lease that ends early costs more than the time used. After its first
  two hours Galends also charges a part of what is left of it within the next 24 hours. So a lease of 6 hours, our default
  time limit, would be dear for a job of 10 minutes. After the lease the job goes on without charge, but may
  be stopped. It comes back only with `--requeue`. `job_submit.lua` leaves the mark `untimed`, because later nobody
  can see whether the time limit was typed. A time that is given later takes the mark away.
- The controller of Galends adds 10 minutes to each lease for the start (`ONDEMAND_LEASE_BUFFER_MINUTES`), so
  the lease of 1 hour is one of 70 minutes there.
- **A job that names such a class but asks for no GPU is refused**, with the advice to add `--gpus=1`. In Adam's test of rc5 on PARASOL one with `-p xlarge` waited for ever: Galends looks only at pods with
  GPUs, and nobody else lets a pod onto these machines. There was only a note, which Nextflow does not show. In a class that needs no reservation it is still a note.
- **An on-demand job does not wait for a booking that opens soon.** It uses one that is open and fits. If one opens
  later, the job moves to it only after its lease.
- **The longest times of `launch.sh`, 12 hours or 48, are gone for all jobs**, also for those that need no reservation:
  jobs without GPUs, and those of classes that are not in `galends_classes`. Nothing here ends such a job but its own `--time`,
  and the user's limits on pods, CPUs and GPUs.
- Galends allows a reservation of 168 hours, unless the group has another number (`max_reservation_hours`), and the
  10 minutes for the start count. So `--time=7-0` on demand is just too long, and `squeue` shows the refusal. With
  `--time-min` the lease is shorter than the job.
- `--time=UNLIMITED` works for a job that names its booking or needs none. Otherwise it needs `--time-min`.
- A pod's deadline can only be lowered. So pods are made with 14 days and the job's time, and the deadline is lowered when the job runs.
- **A job that waits for a booking keeps the head open**, with its share of the quota, also if the
  booking never comes. It is the price of not holding such jobs.
- **Jobs without any guarantee, for free, were put off.** The controller of Galends can do that for a single pod, but not
  for a whole Job, and a job on demand does not push them out.
- With `wait`, 15 minutes less are asked for than the job may run (`booking_slack_minutes`). Galends
  compares the time with what is left of the booking, so a job of 4 hours would be too long for a booking of
  4 hours a second after it has opened. Seen with the code of its controller. In the last minutes such a job
  is past the end of its booking and may be stopped.
- Jobs that wait for a booking take nothing from the user's limits and are in nobody's way. 40 of them can wait
  at once in Kubernetes; the others wait in Slurm.
- GPUs with a reservation are paid for while the pods start. So a job gives them back after 5 minutes
  without its image (`image_wait_seconds`) or 30 without being ready (`admitted_wait_seconds`), and is held after
  5 starts in which not all pods got a place.

It has been tried with the unit tests, with the rules in a real `slurmctld`, and by giving what the broker makes to
the code of the controller that reads it. **The two have never run together.**

## What was decided on 2026-12-23

**The head is a bare pod, for now** (decided by Adam). The first runs of the head's image
on PARASOL showed that the webhook gives the home directory, `private/`,
`/opt/k8s-support` and `HOME` only to the first container of a pod, and that it gives a
pod without a deadline 6 hours. The controller's container can mount the volumes of the
webhook by their names, but Kubernetes refuses that in a Deployment, and a deadline as
well. A change of the webhook takes two weeks.

| | With the Deployment | With the bare pod |
|---|---|---|
| A container ends | Kubernetes starts it again | The same |
| The pod is lost: its machine fails or runs short, or somebody deletes it | A new one comes by itself | The next `slurm-mio` makes a new one. It also takes a pod off the list whose machine does not answer |
| Jobs that run then | They go on | They go on. A pod in which nothing runs any more leaves after 10 minutes without a head |
| Jobs that wait then | They start with the new head | They wait for the next `slurm-mio` |
| A job that comes while the head closes | A new head is asked for | Slurm refuses it |

When the webhook serves all containers and leaves a missing deadline alone, the
Deployment can come back. Pods of jobs could also start a new head, but that would not
help somebody whose jobs all wait, so it was left out.

**The head takes out a line of `/etc/passwd` itself.** Some machines add one for the uid of
the pod, with the group 0, and `slurmctld` then stops with "Failed to set GID to 0". When
`initenv-createhomedir.sh` does it, `one_name` in `head.py` can go.

## What was decided on 2026-12-29

**`salloc`** (the design was approved by Adam). It stays Slurm's own program, typed in the
shell of the head. Alone it opens its shell in the pod of the job. In `salloc COMMAND` the
command runs in the shell of the head, as it runs on the login node elsewhere, and only its
`srun` steps go to the pod. What was wrong lay around it:

| What went wrong | Decision |
|---|---|
| It waited for ever when its pod died | The cure of 22 December, in a pull request of its own |
| A session in which nobody types and nothing is shown is cut after four hours, and its job ends with it. The usual job may run for six | Every ten minutes the client lets `kubectl` send the size of the window again. The size is the same, so no program hears of it |
| It waited without a word, and only `squeue` said why | The terminal says it, too: each reason once, when it has lasted 10 seconds, or 30 if the pods just start |
| Its time was up without a warning, and `scontrol update timelimit=` seemed to give it more. Kubernetes ended the pod all the same | The terminal says it five minutes before. A job that runs gets no more time, and the refusal says why: the deadline of a pod can only be lowered |
| In its shell a step with `--gres=none` still found the GPUs, and `srun --gpus-per-task=1` was refused if the job had named a model | The two cures in `TaskProlog` of 21 December |
| `salloc python train.py` runs where there is no GPU, and nothing says so | The manual page says it, with an example. No message: Slurm means it so, and of the seven sites whose rules can be read none warns. `job_submit.lua` could not, because it cannot tell `salloc python` from `srun python`. If a warning is ever wanted, `cli_filter.lua` is the place, which runs inside `salloc` |

Left out on purpose: several pods (C3), jobs of unequal parts, X11, and a message for
`salloc --no-shell`, which listens to none. A `salloc` still ends when the pod of the head is
lost. After a broken connection only `tmux` in the shell of the head, or `--no-shell`, lets
somebody go on. One question is open: how the cluster marks a pod that it deletes because its
GPU was idle. Until that is known, the terminal says only "it was deleted".

An outage of the webhook was seen on the same day, and Kubernetes put the whole page of a web
server into its message. The reason now says in plain words that the check of new pods fails,
and that Kubernetes tries again by itself.

## What was decided on 2026-12-30

**"module" is a stand-in that looks into the job's own image** (decided by Adam). Scripts from other clusters
begin with `module load cuda/11.8`, and each cluster has names of its own. In a collection of 23,458 public job scripts 68 %
do so. There was to be a table of the software of each image. It would have had to follow every new image, so there is none:

| Question | Decision |
|---|---|
| What an image has | Each pod of a job looks for itself, when it starts (`job/modules/probe.sh`). That took 0.2 seconds in the new default image. Only this counts for the job |
| What a name means | A list (`job/modules/names`), which says nothing about any image. Without it `openmpi`, `anaconda3` or `foss` would mean nothing |
| Who can change that list | The user, in `~/.slurm-mio-names`, and the owners of the system, in `site.names`. The user's lines come first, then the site's, then ours |
| The image has it | The load succeeds without a word. If the version is another one, a note says which is here |
| The image has it not | The load fails, as elsewhere, and names images that have it |
| How it knows about other images | From the user's earlier jobs, which keep what they find in `$DATA/images`; from `site.images`, which the owners make with `slurm-mio-survey` for the images in `IMAGES`; and from a small job of the user's, `module probe IMAGE`. These are only hints: an image can change under the same name |
| Who does not want this | `PARASOL_MODULES=off` in the script or the shell: `module load` and the like look at nothing, say nothing and succeed. For good: the line `* \| nothing` in `~/.slurm-mio-names`. `conda` stays |
| `conda activate` | Works in a script. Where the image has only `micromamba`, as the coming default image, that does it |

What follows from it, or was added:

- **It says that something is there, and not that it works.** Nothing is tried on a GPU.
- **Any version will do.** Of the scripts that name a version of CUDA, three of four want 10 or 11, and the new default image has
  13.3. To fail there would stop nearly all of them.
- Another MPI stands in for the one that was asked for, and `micromamba` for `conda`, with a note.
- `BASH_ENV` brings it into every bash script. The file that the image itself names there is read after it. A `/bin/sh` that does not read
  `BASH_ENV` finds a program `module` at the end of the `PATH`. In `csh` there is nothing.
- An interactive shell has the functions from its environment. In the shell of a `salloc`, `ml` and `conda` were not found: `salloc` starts it through `/bin/sh`,
  and `dash` drops them. Now a bash that reads `BASH_ENV` comes before it (`InteractiveStepOptions`).
- With the coming default image (`ghcr.io/ucsd-ets/parasol-nvidia-dl`), 43 % of those scripts find all that they load, and 63 % of the single loads
  succeed. What is most often missing: Intel's compilers, Singularity, TensorFlow, MATLAB, Julia, R and GROMACS.
- **A job cannot start containers itself**, and `--container` helps only if the image is in a registry. Of the
  scripts that load Singularity and name an image, about one in seven takes it from there. The others have a `.sif` file.
- `source $(conda info --base)/etc/profile.d/conda.sh` says that there is no such file with `micromamba`, and the script goes on, unless it has `set -e`.

It has been tried with the files of the new default image, and since 29 December its cases of `test/live/check.sh` pass on PARASOL.

**Out of memory, and the number of threads** (asked for by Adam; the details were chosen while building):

| Question | Decision |
|---|---|
| Whose fault it is when a pod ends as `OOMKilled` | Nobody can tell: Kubernetes says the same when the job goes over its limit and when the whole machine has no memory left. The message names both, and `--mem` only for the first |
| A pod that ends as `Error` with exit code 137 | It counts as out of memory, too, and the message says "probably". Once in 96 times on PARASOL Kubernetes did not say `OOMKilled`, and the job had a third run. Nothing in a container can kill its first process, so the kernel did it. A pod that somebody has deleted does not count: it ends in the same way when its grace period is over |
| A job with `--requeue` | It runs once more. If it runs out of memory again, it ends, with a message that says so. Losses of another kind in between do not count. The mark `oom` in the job's Extra field names the gang that ran out first, so a new head knows it, too |
| How many threads a program starts (D16) | `OMP_NUM_THREADS` is the number of CPUs of the task: what `-c` says. Without `-c` a job's script has all CPUs of its pod, and each task of a step an equal part of the step's. Before, a program saw all cores of the machine and started a thread for each |
| Who has set it already | The user, in the shell or the script, or the image: that stays. `PARASOL_THREADS` has our number, so that a step can tell it from theirs. Only a script that sets by hand the very number that we had set is not told apart |
| Programs that do not read `OMP_NUM_THREADS` | By the same rules, and each by itself: `PYTHON_CPU_COUNT`, from which Python 3.13 and newer take the size of a `Pool()`, `NUMBA_NUM_THREADS` and `TF_NUM_INTRAOP_THREADS`. Python 3.12 and older read no variable, so there a script has to give `Pool()` a number |
| A hint like that for memory | None is set. There is no common one, and most programs that care read the limit of the container |
| `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and the like | Not set. These libraries read `OMP_NUM_THREADS`, too, and their own variable would go before it when a script changes it |

A script with `-n 8` that calls `mpirun` and not `srun` has 8 threads for each of its 8 processes, if these use OpenMP. `-c 1`, or
`OMP_NUM_THREADS=1` in the script, cures it. The other way round, a plain `python` in a job with `-n 8` would have had one thread.
Adam agreed to this on 30 December: the settings for `mpirun` are left to the user, and the manual page says so.
Both changes have unit tests, and the cases `memory_requeue`, `memory_dependency` and `threads` in `test/live/check.sh`.

**A dependency that can never be met** (decided by Adam): such a job is cancelled at once (`DependencyParameters=kill_invalid_depend`). An age
limit of seven days was proposed instead (D14). Until then the job would have waited for nothing, and kept the head open.

| Question | What happens |
|---|---|
| Who wants the job to stay | `--kill-on-invalid-dep=no`, for that job |
| The other job runs out of memory and has `--requeue` | What depends on it waits for the second run, whether with `afterok`, `afternotok` or `afterany`. Only the end of that run counts |
| The other job is held, because its pods could not start | It has not ended, so what depends on it goes on waiting |
| The user requeues a failed job by hand (`scontrol requeue`) | Too late: what waited for its success is cancelled already |
| What the user sees | The reason `DependencyNeverSatisfied` in `squeue -t all`. A typed `srun` says only that the job has been cancelled, and not why |

The second row and the cancelling were tried on 30 December with the real Slurm 26.11.1 and the real broker on one machine, with a stand-in for Kubernetes, and
pods that were killed as for a lack of memory. The rows about held and requeued jobs come from reading Slurm's source. The cases
`dependency_fails` and `memory_dependency` in `test/live/check.sh` have not been run on PARASOL yet.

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
`#!/bin/bash -l`; the
thread counts; and their tests. The `module` stand-in was made anew, without its table of software by image. The commands themselves do not.

## How it works

```
dsmlp-login                 the user's namespace
-----------                 ----------------------------------------------------
slurm-mio                   head pod slurm-mio-head
  1 start the head if        +- shell ---------+   +- slurmctld ----------------+
    none is running          | sbatch, srun .. |-->| slurmctld, with the rules  |
  2 open a shell  --exec---> | the user's tools|   | broker    state in private/|
                             +-----------------+   +----------------------------+
                                 socket and slurm.conf      | one Kubernetes Job
                                 in /run/slurmctld          v   per Slurm job
                             Service svc-slurm-mio <--- job pods: slurmd + the
                             Service slurm-mio-nodes    script and its steps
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
| Service `slurm-mio-head`, headless | The same, for the name of the head's pod. `salloc -N 2 mpirun` of MPICH needs it |
| Pod `slurm-mio-head` | Made by the first command. It deletes itself when nothing has been going on for half an hour. If it is lost, the next `slurm-mio` makes a new one |
| One Job per Slurm job | Made when the job is eligible to start, deleted when it ends |

**Where things are.** `$HOME/private/.slurm-mio` is readable only by the user, and
the same in every workspace. It holds the key, `slurm.conf`, Slurm's state, the
logs, and the scripts that run in the pods of jobs, in a directory for each version
of them. The head writes that directory, so that a job never runs with scripts of
another version than the head that started it. Slurm itself comes from the image of the
head. The login node needs `client/` and `kubectl`, and none of
these files.

**Paths.** The workspace is `/home/<user>` in every pod that runs in it: in the
shell and in the jobs. `slurm-mio` starts the shell in the directory where it was
typed, if that is in the workspace. A job from a directory that each pod has for
itself, such as `/tmp`, is refused, unless its output goes elsewhere. So is one from a
directory that is not the user's, because perhaps only the image of the shell has it.
The rules cannot look there: they run in the controller's container. A batch job that
names a file in `/tmp` or the like with `--output` or `--error` is refused from anywhere.

**The workspace** is the one that `--workspace` names, else the one of the directory
where `slurm-mio` was typed, else the user's default. The head keeps it until it closes.
`slurm-mio` with another workspace, named or by its directory, closes the head and starts
one there, if nothing ends with it: there are no jobs, nobody is in the shell, and no
program was left there with `nohup` or `tmux`. Else it stops, and says what is in the way.
The same goes for another image, `slurm-mio --image`, because both containers are in one
pod. The head then stays in its workspace, unless the user says another one, too.
`slurm-mio --stop` closes the head also when a shell is open, but not when there are jobs.
A head that was lost while it had jobs can only start again in the same workspace, or after
`slurm-mio --reset`.

**`slurm-mio --reset`** is for when nothing else helps. It asks nobody: it ends the head, deletes
the Jobs of all gangs, and the next head starts with an empty queue, in any workspace. The
queue is in files that the login node does not see, and the head may not answer. So the
command leaves a number at the Service `svc-slurm-mio`, and the next head puts Slurm's state
away when it finds a number that it does not know yet. The last state stays in
`state.before-reset`. The numbers of the jobs go on. On PARASOL on 29 December, with a job that
ran, one that waited and an `srun`, and once more after the head was lost: the command took 3 s
and 1 s, the pods were gone 18 s later at the most, and a new start of the container or four lost heads did
not empty the queue again. Not tried there: a machine that does not answer, and another workspace after the reset.
It needs a head's image from this version on. An older one does not know the number, and keeps the queue.

To see whether somebody is in the shell, `slurm-mio` looks for processes of another
session than the container's own. The file that the head uses for closing would be up to
ten seconds late. What is left is the instant between that look and the end of the head.

**The shell** ends as with `ssh`: when the connection is gone, its processes get a
HUP. `kubectl exec` alone does not do that, and would leave an `srun` running with
its job and its GPUs. So `slurm-mio` holds a second stream beside the first, which
says every 20 seconds that this side is still there. If only the first stream breaks,
the session ends, too, because nobody can get back to it. Who wants to come back to
something uses `tmux`, as elsewhere.

**Over SSH** the same shell can be reached from the user's own computer, for an editor or to
copy files. The `ProxyCommand` for that is `launch.sh -H -N pod/slurm-mio-head` on `dsmlp-login`,
as soon as the branch `feature/ssh-running-pod` of `launch-sh` is there. The keys are those
in the user's `~/.ssh`, as with other pods. It starts no head, so `slurm-mio` has to be called
before. Such a session has the environment of one of `slurm-mio`, so jobs can be
submitted from it, and it counts as somebody in the shell. Two things are different. Without a
terminal a program goes on when the connection is gone, as with any SSH, and so does an `srun`
with its job. And in a terminal `module` is only a program, which says the same but changes nothing.

**The first start on a machine** fetches the image of the shell, which can take many
minutes. `slurm-mio` says so, and waits up to half an hour for it. For all else it waits
five minutes.

**The environment of a job** is put together by `job/task-prolog.sh`. The variables
of the shell come along, except those that describe the machine, which are the pod's.
If the job has another image than the shell, the pod's variables count more, such as
`PATH`. With `--export=NAME` only what is named comes, and the pod gives the rest.
Slurm would ask for a login environment in this case, which only root can get, and
would hold the job. A line in the rules prevents that.

**Closing.** The head closes after half an hour in which there was no job and no
process in the shell besides its own. The shell's container touches a file every ten
seconds while there is one. A job can still come in the moment in which the head closes,
from somebody who has just opened the shell. Nobody would make another head for it. So the
head first stops taking jobs, then looks once more, and then deletes its own pod. In that
moment `sbatch` says "Required partition not available (inactive or drain)", and the next
`slurm-mio` starts a new head. If a job was there after all, the head goes on as before.

**When an `srun` or `salloc` is gone** together with the pod of the head, its job
would hold its GPUs until its time is up. So Slurm asks each of them now and then
whether it is still there (`InactiveLimit`), and ends the job after 80 to 120 minutes
without an answer. The clock starts with the next head, so somebody has to call `slurm-mio`. An `srun` that is stopped with Ctrl-Z gives no answer either, and Slurm cannot tell the two apart.
So the limit is an hour: within it, `fg` goes on with the job. It was 5 minutes before, and a break cost the job.
One case needs no limit: when `srun` still waits for its pods and is stopped at the moment when they are there, Slurm
ends the job (`FAILED`). Both are on the manual page. A patch to Slurm could tell them apart, but each new Slurm would need it again.

**In a job** all commands are Slurm's own, and talk to the head through its Service.
The rules for `sbatch` are the same there, because they are in `slurmctld`.

**GPU classes.** A pod's class is a label, `gpu-class`. The webhook makes the node
selector from it, and replaces a selector that the pod brings. Without the label it takes `small`, so a GPU job always
carries one, unless it names a model whose class we do not know.

**Versions.** A head and the pods of its jobs have the same Slurm, because it comes from
the image of the head. A new version comes with the next head. A `slurmd` that is newer
than the head would never register, and the job would be held with a message that says so (a typed `srun` ends with it).

**The build.** One build runs in every course image with glibc 2.31 or newer (14
of 14 tried), and in Docker jobs also ran with 2.27 (Ubuntu 18.04)
and 2.28 (Rocky 8). It is made on Ubuntu 20.04, and takes nothing but glibc from the image.
`slurmctld` writes each change at once and has five small patches; without two of them a
crash loses what was submitted or cancelled in the last seconds.

**Service and head.** `slurm.conf` names the head by the Service, and job pods
never need the address of a pod. The manifest also gives the head the Service's name,
in `SLURM_MIO_SERVICE`. It is an ordinary Service with an address of its own. With a
headless one, commands failed for some seconds when a head was replaced.

The Service leads to the head only while both containers are ready. When the shell
runs out of memory, jobs cannot reach `slurmctld` for the seconds until it is back.
They wait.

**Steps.** Those of a batch job do not need the head at all: a step manager in the
job's first pod starts them. A typed `srun` or `salloc` has none, and `slurmctld` starts
its steps. Of a job with a step manager, `slurmctld` tells nobody else that a pod is
lost, and if the step manager is in that pod, the command would never come back. Without
one it comes back as soon as its node is down. So when Kubernetes ends a pod and gives it
some time, the broker cancels the job of a typed command, and sets the node down only for
a batch job. In this way the last words of the program still come, and its status.

`slurmctld` and the shell do not go through the Service. Their `slurm.conf` has the
host name of the pod. A waiting `srun` is called back at the address of the head's
pod, so the user's pods must be able to reach each other directly, and must see each
other's own addresses.

## Build order

| Step | Delivers | Released to |
|---|---|---|
| **C0** | The base: the broker makes real workspace pods by itself; the Slurm 26.11.1 build; the cures for the four faults that can lose a user's work, each shown by the test that found it; everything that needs a GPU, tried once | Nobody |
| **C1** | Jobs of one pod: what C0 leaves open of the head, the broker, the client and the rules; limits, thread counts, `module`, the other open faults; what was decided on 21 December, except the NetworkPolicy | Volunteers, once the checks below have passed |
| **C2** | Arrays, chains, requeue with the preemption notice, `sacct`, `seff`, the out-of-memory message, `salloc`, `sinfo`, pruning; the NetworkPolicy | Everyone |
| **C3** | Jobs of several pods, as a plain Kubernetes Job. Since 1 January a job may have 8 pods (`job_limit.pods`), and nobody has to opt in (D11): Adam decided it | Everyone who has this Slurm |
| **C4** | All-or-nothing start for jobs of several pods, with a `PodGroup` (D27) | Everyone, once production has v1.38 |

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
| Until 15 January 2027 | GPUs may be used: one and two GPUs in a pod, steps with a GPU each, a GPU job over two pods, a pod without GPUs on a GPU node, and the whole chain from `sbatch` to a trained model. Adam asks for GPU use after this date |
| Late January 2027 | v1.38 on the development cluster: the first gangs on real machines, with CPU jobs (C4) |
| Late March 2027 | v1.38 in production. A GPU gang is tried there before C4 is released |

## Where the building stands

There are three kinds of results, and they are not worth the same.

**On the production cluster, on 20 and 21 December**, as a student, with Slurm
26.11.1 and with the commands still going through a script for the login node (it
was imitated from a pod). What these checks say about the broker, the pods, `slurmd`
and GPUs still holds, because that code has hardly changed since. What they say
about typed commands, and about how the head starts and comes back, does not.

| What | Result |
|---|---|
| `slurmctld` killed 100 times during one job of two pods | The job ended `COMPLETED`; no pod lost, no gap in its output |
| The whole head deleted 10 times | 10 of 10 jobs went on, and a new head took over |
| GPUs: one; two, one for each task; two pods with one each; none; a class; PyTorch computing on one | All pass |
| Lost pods: killed, killed with `--requeue`, removed gently, one of two killed | All pass |
| From a first command with no head to an accepted `sbatch` | About 18 seconds |
| From the making of the pods to the running job, image already there | About 4 seconds |

**On a small Kubernetes in a container, on 22 December**, with the head of two
containers. It was one machine with two nodes of v1.37.4, the real Slurm 26.11.1 with
the patches, and the real head, broker, rules and scripts. There were stand-ins for
the webhook, `/opt/k8s-support`, the images and DNS. It had no NFS and no GPU. Network
rules, quotas and the rights of a student were not those of PARASOL.

The faults (`test/live/faults.sh`), first the four that could lose work:

| Fault | What was done | Result |
|---|---|---|
| 1. Running pods deleted when `slurmctld` restarts | `slurmctld` killed 100 times during one job of two pods | The job ended `COMPLETED`; no pod lost, no gap in its output |
| | The whole head lost 10 times | The job went on each time |
| 2. `--export=NAME=value` breaks a submission | 12 names that the scripts or Slurm use themselves, such as `PATH`, `HOME` and `BASH_ENV`, set on the command line and in the environment | All reach the job as given, and no submission is disturbed |
| 3. Half a script is submitted | 60 submissions of a 3 MB script, while `slurmctld` was killed 20 times | No job twice, and none with a wrong script. `sbatch` ended with an error 2 times, and in none of these was there a job |
| 4. `srun` runs twice | 60 runs, `slurmctld` killed 17 times | All ran once and to the end, with their whole output and exit status |
| A program in the shell takes too much memory | One that takes all it can get | It is killed. `slurmctld` does not notice, a running job goes on, and the shell is back at once |
| The connection to the shell is gone | `slurm-mio` killed, with a terminal and without, while an `srun` ran | The `srun` and its job ended within 2 seconds |
| The pod of the head is gone with an `srun` in it | The pod deleted without notice | The job ended after 105 seconds, by `InactiveLimit`, which was 30 s for this |
| The machine of the head is lost | Its `kubelet` and `containerd` stopped, and its containers left running | Kubernetes made a new head after 5 minutes and a half. It waited for the lock until the old `slurmctld` was gone, and answered 4 seconds later. The job on the other machine went on |

The rest:

| What | Result |
|---|---|
| 53 everyday cases (`test/live/check.sh`): scripts, `--wrap`, standard input, steps, arrays, dependencies, `--wait`, `scancel`, `squeue` and `sinfo` formats, time limits, lost pods, commands inside a job, the environment and the image of a job, a terminal, messages for what is refused | 52 pass. `names` looks for a host at UCSD, which does not exist here |
| Ten first commands at once with no head running | One head; all ten answered |
| The head closes when idle, not under a shell that is in use, and opens again with its history | Passes |
| A workspace that the user is not in; an image that does not exist; a webhook that serves only one of the two containers; a head in another workspace while there are jobs | Each stops with a message that names the reason |
| From nothing to the end of a first `srun`, images already there | 4 to 6 seconds |

**On PARASOL, on 22 December**, as a student, with the head of two containers, as a pod made
by hand. Of the faults that a review of use cases found there, the first three are cured, and
each has tests that failed before:

| Fault | Why | Cure |
|---|---|---|
| A typed `srun` or `salloc` never came back when its pod died. It was enough that its program took too much memory | `slurmctld` told only the job's step manager, and that was in the same pod | Only batch jobs have a step manager. Now the command says why and ends with an error, about 2 seconds after the pod |
| `sbatch --output=/scratch/x` was taken, the file was lost with the pod, and the job was `COMPLETED` | The rules looked at the file only if the job's directory was not in the home | It is refused, with the reason |
| `scancel -u` or `-n` for an array whose pods were starting left a pod that no job owned, once with a GPU | Slurm's record of the array no longer said which element was the last one | The broker goes by the mark `gang` on that record, too |

What the first cure costs: the steps of a typed `srun` or `salloc` need `slurmctld` when
they start, and `srun --async`, new in 26.11, needs `salloc --stepmgr` and `--mpi=none`. It also makes
something quicker: in a `salloc COMMAND`, steps that wait for a CPU now start at once.
Twelve steps of one second on four CPUs took 130 seconds before, and take 3.5 now.

Everything was tried again with these cures on that day:

| What | Result |
|---|---|
| 64 everyday cases (`test/live/check.sh`) | 63 pass. `no_directory` fails as before: the note comes and the job runs in `/tmp`, but the case does not expect the errors that Slurm writes to its output |
| GPUs in class medium: one; two, one for each task; two pods with one each; none; a class; PyTorch computing on one | All pass, but four cases had to be changed for this class: `nvidia-smi -L` has two lines for each MIG slice, and the PyTorch of the default image does not run on its cards |
| `slurmctld` killed 100 times during one job of two pods | The job ended `COMPLETED`; no pod lost, no gap in its output |
| `slurmctld` stopped for 20 seconds under a batch job that starts 40 steps | At most 1 second from one step to the next |
| 120 submissions of a 3 MB script, `slurmctld` killed 67 times | None wrong |
| 200 typed `srun`, `slurmctld` killed 62 times | 199 ran once and to the end. One waited for ever, because `slurmctld` was killed when it had just given the job its number (see "Still open") |
| The pod of a typed `srun`, `srun --pty` or `salloc` deleted while its program ran. PARASOL gives a pod 600 seconds to end | The command says why, still shows what the program writes, and ends with its status. When the pod got only 3 seconds, it ended at once with status 1 |
| The shell out of memory; `srun` gone, its connection gone, the pod of the head gone | As in the table above |

**On PARASOL, on 23 December**, from a pod of `agt`, with the head as a bare pod. Slurm came from the
published image 26.11.1-rc1, and the head's own code from the branch, because the code in that image is older.

| What | Result |
|---|---|
| The webhook and our init container | It leaves it in the pods of the head and of the jobs, and adds its own after it. The pods of jobs are Guaranteed |
| From nothing to the end of a first `srun` | 16 and 21 seconds |
| The 56 everyday cases without GPUs, with pods of two | 54 pass. `no_directory` fails as it did before: the job does the right thing, but Slurm writes one more line than the case expects. `srun_interrupt` saw a job of another case that ran beside it, and passed three times when repeated |
| The faults of `test/live/faults.sh`, 30 times each instead of 100 | All pass. An `srun` whose head is deleted ends after 110 seconds, with `InactiveLimit` at 30 s for this |
| Kubernetes gives the pod of the head up while a job runs (by its deadline) | The job went on without a head, the next command made a new one in 13 seconds, and the job ended `COMPLETED` |
| `sbatch` typed with `slurm-mio` just as the head closes, twice | A new head, and the job ran |
| A workspace that does not exist; a controller without `HOME` | Each stops with a message that names the reason |

**With the finished image 26.11.1-rc2, on 24 December**, and the plain client: a first `srun`, `--stop`, closing when
idle and opening again all work, and 55 of the 56 everyday cases pass (not `no_directory`, as before). One fault was found.

**The first job of a new user could hang.** If a machine has looked for `private/.slurm-mio` before there was one, NFS says there for
half a minute or longer that it does not exist. A job's pod on that machine did not find its script and ended with 127. Three
pods ended so within 30 seconds, the job was held, and its `srun` waited without a word. Now the pod reads the directory
above it again, which helps at once, and waits for the script up to 90 seconds. Provoked three times each, with the head on
another machine: the old code lost two pods each time, and the new one none.

**A typed `srun` or `salloc` whose job was held waited without a word.** Only `squeue` showed the reason. That was so for each job that cannot
start: one that asks for more than the limits, one that Kubernetes refuses, and one whose pods fail three times. Now the
command prints the reason and ends with 1 after about 3 seconds, and its job is cancelled. An `sbatch` job is held as before.
Why a job *waits* (for free GPUs, for quota, or for an image that does not come) showed only in `squeue` until 29 December. Now the
terminal says it, too: each reason once, when it has lasted 10 seconds, or 30 if the pods just start.

**The quota of the namespace** (29 December). Since that day users may read their ResourceQuota, and the broker does two things with it.
A job that could not get its pods even if nothing else but the head ran is refused at once. That is so for each job of 128 CPUs with
a quota of 128, and for `--mem=640G`. Before, the first waited for ever and the second was refused by Kubernetes.
And a job that does not fit now gives its Kubernetes Job back and is tried again after 10 seconds, then 20, up to 160, or soon after
another job of ours has ended. One job tries for all that take as much. Before, each of them stood in Kubernetes with its own Job, all of
them tried once a minute, and any could be the first. A Job that Kubernetes itself refused for a quota was held for good.
Tried on PARASOL with a job of 127 CPUs, which waited 10, 20, 40, 80 and 160 seconds while a small one overtook it.
`slurm-mio --quota` shows the quota and the most that a job can get.

**SSH into the shell** (29 December). A session through `launch.sh` had no Slurm in its `PATH`. A job that was submitted there with the full
name of `sbatch` did not find `srun`, because it got that `PATH`, and with some images it had no `module`. Now the
container's first process has the right environment, from which such a session takes its own. The prolog takes out the variable
`IMPORT_TINI_ENV`, with which the `~/.bash_profile` that older versions of `launch.sh` have left to many users would take
Slurm away again from a script that begins with `#!/bin/bash -l`.
Tried on PARASOL from a pod of `agt`, with the current and the coming default image. Of the 63 everyday cases, all typed over SSH, 58
pass with each. `no_directory` fails as before. The others show what is different over SSH: `srun_killed` and `srun_interrupt` (the program goes on when
the `ssh` on the other side is killed), `module_shell` (`module` is only a program), and `pty` (`launch.sh` takes `TERM` from the pod, too, where it is `xterm`).
Not tried: `dsmlp-login`, another user, and an editor.

**`default_gpu_class` did not reach the pods.** A job with `--gpus=1` and no class got no label, and so the webhook's own default,
`small`, whatever our setting said. Nobody saw it, because our default is `small` too.

**On PARASOL, on 29 December**, from a pod of `agt`, for the two pull requests on `salloc`. Slurm came from the image
26.11.1-mio1.1, and the head's own code, the job scripts and the client from the branches. The first branch has only the cures
of 22 December, and the second also what was decided on 29 December. What the first three rows say was tried
three times: at first, with the change for the quota of the namespace, and with `module`. The numbers are the last ones.

| What | Result |
|---|---|
| The everyday cases without GPUs, with pods of two | First branch: 70 of 71. Second branch: 77 of 78, with seven new ones: the shell of a `salloc` on a terminal, in the pod, in an image of its own, and with `module` and `conda`; `--no-shell`; a pod that dies; the end of its time; the reason why it waits. `no_directory` fails as before. Two others met the moment in which the user is not in the list of users, and passed when repeated (see "What Adam provides") |
| The faults of `test/live/faults.sh` | First branch, 30 times each, then twice 10: all pass but one submission of the 30. `slurmctld` was killed when it had just given that job its number (see "Still open"). Second branch, three times 10: all pass |
| GPUs in class medium, second branch | All 8 cases pass. New are a step with `--gres=none`, which finds no GPU now, and `srun --gpus-per-task=1` in the shell of a `salloc`, without and with a model. With the old job scripts the first of them shows the fault |
| A typed `srun` and a `salloc` of 127 CPUs, while 4.5 of the 128 in the quota are in use | After 25 seconds the terminal says which quota is full, and says it only once. `squeue` shows the reason all the time, also while the broker tries again. An `srun` of 128 CPUs ends at once, because that can never fit |
| Four and a half hours in which nobody types and nothing is shown | A `salloc` with our client still answered, and ended with the status of its shell. Of four plain `kubectl exec` with a terminal, the two that were left alone ended with an error after 4 hours and 8 seconds. The one whose `kubectl` got a SIGWINCH every ten minutes still answered, and no signal had reached its shell. So did the one to whose terminal a NUL was written, but that is not needed |

**A way to try it on PARASOL without the image** is `test/live/install.sh`. It puts the code and
a Slurm into the user's workspace, and the head and the jobs take both from there. It has only been
run with a stand-in for Kubernetes.

**Not tried yet:** `slurm-mio` on `dsmlp-login` itself; the client taking a pod off the list whose machine does not
answer, but for a unit test; a head that gives way to another workspace on a real cluster (another image was tried);
Snakemake since the change; a second user; a course that `agt` is not in;
waits of hours, and jobs of hours but for a `salloc`; a real preemption; `recipe/build-slurm.sh` on Ubuntu 20.04
since Lua came in, on PARASOL. The
script was run from start to end on Ubuntu 24.04, and what it made was used in the last
runs, in images without Lua and without the other libraries. Three sources, of Slurm,
PMIx and oac, came from the git repositories there, because the usual addresses
could not be reached.

**The machine of the head is lost: why not a Job.** The same loss was tried with a Job
that has `podReplacementPolicy: Failed`, as before. A minute after Kubernetes had given
the pod up there was still no other one: it waits for the lost machine.

**To be found out on PARASOL:**

- What do the two containers count toward the quota? The numbers in `head.json` are a
  guess: 2 CPUs and 8 GB for the shell, with a quarter of that as its request.
- Can the pods of a user reach each other directly, under their own addresses? A
  waiting `srun` needs that.
- Are the pods of jobs Guaranteed there (`qosClass`; the cases `qos` and `gpu_class` of
  `check.sh`)? A check with a single pod on 21 December says that the webhook leaves it so.
- Does `kubectl exec` through `initenv-createhomedir.sh` give the user's name, as it
  does in the stand-in?

From the GPU checks of 20 and 21 December:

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

From a check of 21 December with Guaranteed pods, without GPUs
(`~/slurm-probes/qos-dec21/notes.md`):

- The webhook keeps a pod Guaranteed whose requests equal its limits, because its own init
  container has equal ones, too.
- In a Guaranteed pod `slurmd` and `slurmstepd` get an `oom_score_adj` of -997, and the
  job's tasks 0. In a Burstable pod everything has about 999.
- No machine tried gives a Guaranteed pod cores of its own, so `nproc` shows all of the
  machine's cores either way.

**Still open, for C1.** Where a cure was chosen on 21 December, it is in the table above:

- Class medium hands out MIG slices, and so does class xsmall, of an A30. The manual page says to
  ask for one GPU there, and nothing refuses more. Two slices of one GPU have one device file, and
  PyTorch takes numbers in `CUDA_VISIBLE_DEVICES` for whole GPUs. So `node-entry.sh` then gives Slurm the UUIDs. With those PyTorch starts CUDA when it counts
  the GPUs, and a Python program with vLLM fails ("Cannot re-initialize CUDA in forked subprocess") unless `VLLM_WORKER_MULTIPROC_METHOD` is `spawn`; the command `vllm` works. So it does that only
  then. NCCL joins two slices of one GPU only with `NCCL_MULTI_RANK_GPU_ENABLE=1` in all pods. `node-entry.sh` sets that, but the steps of a batch job of several pods
  have only what the first pod says, so there the script has to set it. Seen with driver 580, where a program sees all slices of the job; NVIDIA's older ones showed only one.
- `--gpus=MODEL:n` followed by `srun --gpus-per-task=1` fails in Slurm. That is cured for job
  scripts and for the shell of a `salloc`, but not for `salloc COMMAND`. The price: a step there
  that names the model again (`srun --gpus-per-task=MODEL:1`) is refused now. If the variables were
  taken away and not made a number, both would work, but not `srun --ntasks-per-gpu=1` in a job without `-n`,
  nor `torchrun --nproc_per_node=$SLURM_GPUS_PER_NODE`, which Mila recommends. Of 920 published files
  with `#SBATCH` lines none names the model in a step.
- A head that is lost while its workspace is gone leaves the user unable to start a new
  one. Cured: `slurm-mio --reset`.
- A typed `srun --jobid=N` that goes into a running batch job waits for ever if that job's
  pod dies, because a batch job has a step manager. Only a change in Slurm could cure it.
- A job that got its number some milliseconds before `slurmctld` was killed is lost: it was
  not saved yet. It takes longer the more jobs `slurmctld` remembers; with 400 it was once more than 10 ms. Then `sbatch` has named a job that is not there, and an `srun` waits for ever.
- The same for a step of a `salloc` that ended in such a moment: the next `srun` there says
  only "queued" and waits for ever. `srun --overlap` works, and so does a new `salloc`.
- The check of `--output` only compares names. It does not see a link that leads to `/tmp`,
  other spellings such as `//tmp/x`, or what `scontrol update StdOut=` sets later. Nor does
  it see the files of a typed `srun`. With `%t`, `%n` or `%N` in the name they are written in
  the pods, so `srun -o /tmp/x-%t` loses them.
- `sbcast` and `srun --bcast` fail with "Operation not permitted": `slurmd` runs as the user,
  and may not call `setgroups`. That takes a patch.
- A job that takes less can overtake one that waits for the quota of the namespace, and so a large job can wait for long.
  To let it wait at the head of the queue would be worse: what fills the quota may be a notebook that stays for days.
- The user's quota of GPUs is known only to the webhook. So a job that asks for more is refused only when it is tried, and
  `slurm-mio --quota` does not show it.
- At its time limit a typed `srun` also prints "--task-epilog failed status=15", because Slurm ends our
  `TaskEpilog` together with the program. It does no harm.

## Checks before a release

Before volunteers get it (C1):

- `test/live/check.sh` and `test/live/faults.sh` on PARASOL. This comes first: it
  answers the questions under "To be found out on PARASOL";
- `slurm-mio` on `dsmlp-login`: from the workspace, from the personal home, from another
  workspace while a shell is open and while none is, and with a connection that breaks;
- the same with a student's rights and quota, and two users side by side;
- a GPU job in the default image;
- `slurm-mio-survey` with the images of the site;
- because `galends_classes` has classes as delivered: the controller of Galends with `JOB_ADMISSION_ENABLED=true` (it is off as
  delivered, and nobody would wake the jobs), and with it a job of each of the three kinds, a booking that ends or is
  cancelled under a job, a warning, and a job of two pods of which one gets no place;
- a job that waits for hours, and a job and an `srun` that run for hours;
- each of the four faults above shown to be cured, 100 times where chance is
  involved;
- what waiting heads ask of the API server, for many users at once. Since
  27 December the broker watches its Jobs and pods, and asks for the two lists only when
  something has changed, or once a minute. On PARASOL that was 6 requests in 185 seconds
  for a job that runs, where it was two each second before. Two watches stay open for each head;
- `test_settings.SameAsLaunchSh`, beside a current copy of `launch-sh`.

Before everyone gets it (C2): the "Done when" lists of stages 3, 4 and 5 of the
old plan, and the published recipes for Lightning, submitit, Snakemake and
Nextflow, run as written; `test_settings.SameAsLaunchSh` again; and the NetworkPolicy,
tried from another namespace.

## What Adam provides

| What | For | When |
|---|---|---|
| Push `fix/small-pod-requests` in `launch-sh` and open the pull request | The small-pod fix; nothing here depends on it | Any time |
| The branch `feature/ssh-running-pod` of `launch-sh`, merged and on `dsmlp-login` | SSH into the shell | Any time |
| A repository for this code, on a server | Review | Any time |
| The head's image, built from `recipe/Dockerfile.head` and published | Volunteers | Before C1 is tried |
| `client/` on `dsmlp-login`, in a directory that is not on the default `PATH`: the Debian package of the same build as the image, which puts it into `/opt/slurm-mio/client` | Volunteers, and only they | The same |
| `site.images` beside the client, made with `slurm-mio-survey` and again for each new image, and `site.names` if the site needs it | Hints that name an image | When the client is there |
| The passwd fix in `initenv-createhomedir.sh`: write the list of users to a new file that then takes the place of the old one, and leave out other lines with the user's number | Each new session in a pod writes the list anew, and for a moment the user is not in it. On 27 December four commands failed with "Invalid user for SlurmUser", most likely for this, and four more on 29 December. In a copy of these steps 85 of 949 look-ups did not find the user, and with a rename none of 920. It also saves `one_name` in `head.py` | Before C1 |
| The webhook keeps the grace period that a job asks for | Time to save at preemption | C2 |
| One try with a course that `agt` is not in | Shows whether the webhook refuses it. The check could not tell | Before C1 |
| A rule for `podgroups` in `expanded-student-perms` | C4 | With v1.38 |
| The table of GPU models and their classes, and which models are cut into MIG slices. The labels of the machines on 29 December: small has `1080ti` and `a30`; medium `a5000`, `a30`, `h100` and `b24gb` (n03, n53); large `l40s`; xlarge `b96gb`. Some machines with `1080`, `2080ti`, `a30` and `h100` have no class. The settings do not know `b24gb` and `b96gb` | A job that names a model gets a machine that has it | Before C1 |
| The fix on the GPU machines for pods that take GPUs they did not ask for (`~/slurm-probes/t42.md`) | No pod uses the GPUs of others | Any time |
| GPU use after 15 January | The C1 checks from `dsmlp-login`, and the GPU gang in production in March | Before 15 January |
| Done on 29 December: a rule that lets the head read the quota of its namespace. Still open: whether the quotas grow, now that job pods count in full | The broker refuses what can never fit | Before C1 |
| A NetworkPolicy in each user's namespace, or a rule in `expanded-student-perms` that lets users make one, so that only the namespace itself reaches ports 6817 and 6818 | No pod of another user talks to a user's Slurm | Before C2 |

## Rules from the old plan that the new code must keep

Slurm does not know these, so the rules or the broker keep them.

| Rule | Where |
|---|---|
| 2 GB for each CPU when nothing is said (D3) | `slurm.conf` |
| Unknown partitions are ignored with a warning; a GPU class stays, also on a job without a GPU, with a notice (D4) | Rules |
| `--nodes` above 8 is refused (`job_limit.pods`). It was 1 until 1 January, and the opt-in that was planned until C4 is gone (D6, D11) | Broker |
| Requeue after a loss only with `--requeue` (D8) | `slurm.conf`, broker |
| At preemption the job's own signal first, `SIGTERM` later (D9). Also one from `SBATCH_SIGNAL`, `SALLOC_SIGNAL` or `SLURM_SIGNAL` | Rules, broker |
| The pod's deadline is the job's limit plus two minutes (D13) | Broker |
| A job whose dependency can never be met is cancelled. There was to be an age limit (D14); see 2026-12-30 | `slurm.conf` |
| Thread counts are set to the number of CPUs, unless set (D16) | `TaskProlog` |
| A GPU array above the user's quota is refused, with a hint (D17) | Rules, broker |
| Records 30 days, at most 1000 array elements, a default `%N` (D18) | Head, `slurm.conf` |
| A job that loses a pod fails whole (D19) | Broker |

## Records of jobs: `sacct` and `seff`

A design of 30 December, for C2. Adam agreed to records that the head writes, one for each job, kept for 30 days, with
`sacct` and `seff` reading them, and then asked for SQLite as the place for them, with Slurm's own queries for MySQL. That was tried and works (see
"Who reads them"). On the same day he chose this: `sacct` stays Slurm's own program and gets a plugin
that reads SQLite with Slurm's queries, instead of a script of ours that imitates it. **It was built on that day, and Adam ran it on PARASOL** (see "What the cluster showed"): `head/slurm_mio/records.py`, `recipe/sacct/`, and
`used` and what follows in `job/common.sh`.

**What happened before.** Slurm 26.11.1 was built with our four patches in a container and run there with one `slurmctld` and one
`slurmd`:

| What | Result |
|---|---|
| `sacct` | "Slurm accounting storage is disabled", and it ends with 1 |
| `sacct -c`, which reads our `jobcomp.txt` | It works for simple jobs only. A job whose name has a blank loses its state and half its name. Each element of an array gives two errors, and shows its own number instead of `1001_2`. From the source: of the filters only `-j` and `-r` count, so `--name`, `-s`, `-S` and `-E` are ignored without a word. There is no memory, no CPU time, and no job that waits or runs |
| submitit 1.5.4 | It takes the error for "state unknown". A job that fails without a result file is never seen to end |
| The Snakemake plugin 2.8.0 | It prefers `sacct` if that is in the `PATH`. After the error it reports no job as ended. Without `sacct` it uses `squeue`, and our `MinJobAge` of four hours is long enough for that |
| Nextflow | It asks only `squeue`, and does not need any of this |
| Parsl 2026.12.14 | It tries `sacct -X` first, and takes `squeue` after an error. Then a job that `squeue` no longer shows counts as completed, also if it failed |
| Toil 9.6.0 | It asks `scontrol` first, which knows a job for four hours here, and `sacct` only for the rest |
| pysqa 1.2.0 and executorlib 1.11.2 | The other way round: `squeue` first, and `sacct` when a job has left it. After an error executorlib calls the job unknown |
| TorchX 0.7.0, NeMo Run 0.13.0, reportseff 3.0.0 | They have only `sacct`. TorchX and reportseff stop with an error, and NeMo Run cancels the job after some failures |

All rows but the first two are from the source of these programs (Nextflow's as of 30 December); none of them was run. So a `sacct` that fails is worse for
Snakemake than none, and an image without the plugin should have none.

### Who writes the records

The broker does. It sees each job in every round, and Slurm keeps a job for four hours after its end, so a head that is replaced in between finds it still there.

- **An SQLite file, `$DATA/jobs.db`, with the tables of Slurm's own database**, under the same names: jobs, their steps, the user's one account, reservations. Slurm's code
  then reads them unchanged. The tables are made from the lists in the source of the Slurm that the image has. Python has SQLite, so the broker needs nothing new.
- **SQLite's locks are not used on NFS.** Its authors warn of databases there that break when two machines use them at once, and its mode for many readers (WAL) does not work
  over a network at all. So the broker works on a copy of its own, on the disk of the head's pod, and puts it into `$DATA` whole: a new file, then a rename, as for all files here.
  A reader takes the whole file into its memory first, without any lock, and reads it again if it was replaced in between. Only the head that has the lock writes there.
- A job gets its row when the broker first sees it, and the row changes when the job starts and when it has ended. So `sacct` also shows jobs that wait or run, and needs no `slurmctld`.
  The file is put into `$DATA` when something has changed, but only every few seconds. What is shown is that much behind, as with `slurmdbd`.
- What a row has: the numbers of the job and its array, name, comment, state, exit code, reason, the four times, the time limit, what was asked for and
  given, nodes, partition, directory, the names of the output files, the command line, how often it was started again, our `AdminComment`, and what the job used. A `'` in a name
  is stored as a backquote, because `sacct --name` asks for it so. A job that was started again gets a new row for each run, and `sacct -D` shows them all.
- **Nothing depends on the head's own copy.** A new head starts with the file in `$DATA` and compares it with what `slurmctld` still has. What was not yet put there is written again.
  After an upgrade of Slurm it makes the new tables and copies the columns that both have. A file that SQLite cannot read is put aside, and a new one begun.
- If the file cannot be written, the broker says so in its log and tries again. Nothing else waits for it: pods are deleted as before.
- **30 days** (D18): when a head starts, and once a day, older rows go.
- After `slurm-mio --reset` the record stays. A job that was lost by it becomes `NODE_FAIL` some minutes later. The next head takes the highest number of a job from here, too.
- `jobcomp.txt` is no longer written. It has less, nobody shortens it, and it has the fault with names.
- A pod that Kubernetes ended for lack of memory makes the job `NODE_FAIL` in Slurm. The row says `OUT_OF_MEMORY`, because Snakemake
  takes the first for a bad machine and avoids it from then on, and the second tells the user to look at the memory. So `sacct` and `squeue` differ there.

### What a job has used

Each pod belongs to one job, so the pod can count for itself.

- `node-entry.sh` looks every 5 seconds, as it does already for the head, and writes a small file for its pod in `$DATA/usage` every half minute, and when Kubernetes ends the pod. `TaskEpilog` writes it
  once more when the job's script has ended, which is before Slurm says that the job has. When a pod is killed, what was written last counts, so up to half a minute is missing.
- CPU time: `cpu.stat` of the pod's cgroup.
- **Memory: the highest sum of `anon` and `shmem` in `memory.stat` that was seen, and not `memory.peak`.** The limit of the pod also counts the files that the kernel keeps in
  memory, and by the documentation of the kernel `memory.peak` most likely does, too. A job that reads a large data set would seem to need all of its memory, and `seff`
  would tell the user the opposite of what is right. The price: a peak shorter than 5 seconds can be missed. Slurm's own way, for the steps, has the same fault, every 2 seconds here.
- A machine with cgroup v1 has the same numbers under other names. If neither can be read, the fields stay empty and `seff` says so. It never shows 0 for "not known".
- The broker takes the files of all pods of a job into its row, and deletes them a minute after its end. It reads the directory first, because of NFS.
- A job that is shorter than some seconds shows less memory than it had, because nobody looked in time.
- What the pod did before the job began does not count: `TaskProlog` notes the CPU time of that moment.
- `slurmd` is in the same pod and counts, too. That is some megabytes.

### Who reads them

A script of ours as `sacct` was the first idea. Two things speak against it. It would run in the shell and in the jobs, so in
any image that the user names, and there we may not count on Python: it would have to be bash and `awk`. And it would have to imitate a program with
about 130 columns and 60 options, where a small difference is not seen by a person but breaks a workflow.

**Slurm's `sacct` gets its jobs from a plugin, and that plugin can be Slurm's own code for MySQL, with SQLite under it.** The options, columns, units and `--json` are in `sacct` itself. The filters
and their odd rules are in one file of the MySQL plugin, `as_mysql_jobacct_process.c`, with 1,969 lines. It asks the database through three functions only, and needs nothing else of MySQL.

That file is compiled **unchanged** (`recipe/sacct/build.sh`), against some 250 lines of ours (`jobs.c`) that take the place of those three functions and of what the file wants from `slurmdbd`, and Slurm's empty plugin
(`ctld_relay`) for the rest. Two things in the queries are not SQLite's, and are changed on the way:

| MySQL | SQLite |
|---|---|
| `(a, b) in ((1, 2))` | `in (values (1, 2))` |
| `CONVERT(..., UNSIGNED INTEGER)` and `SUBSTRING_INDEX` | `cast(... as integer)`, and a function that the plugin adds |

**A wrong translation can be silent.** In the first try `-I 1` found no job and gave no error, because SQLite does not compare a calculated number with the text `'1'` as MySQL does. So
`test/test_sacct.py` has a case for each filter, with jobs to find and jobs to leave out, on a file that the broker's own code has written. The build of the image runs it, and stops if one goes wrong.
It found a fault of Slurm's own, too: with GPUs `-I` counted the GPUs instead of the CPUs, and here it does not.

It was tried in a container with a real `slurmctld` and `slurmd`: a batch job, an array, a typed `srun`, a `salloc`, a job that was started again, and one that was cancelled. With 30,000 jobs, which is 30 days of 1,000 each, the file has
13 MB on a local disk. `sacct -X` takes 0.3 seconds for all of them, `sacct` with the rows of steps 2.5, and one job 0.02. A new head reads it in 0.2 seconds.

The image was also built as `Dockerfile.head` says, with Slurm made on Ubuntu 20.04, and `sacct` and `seff` ran from it as an ordinary user in plain Ubuntu 20.04 and 24.04. That showed that `sacct` stopped in an image without
time zone files, which is cured.

**What the cluster showed.** Adam's first test on PARASOL, on 30 December, found two faults, both cured. Neither cure has run there yet:

- **GPUs were missing from `ReqTRES` and `AllocTRES`.** Without `slurmdbd` Slurm does not count them, and with `AccountingStorageTRES=gres/gpu` `slurmctld` refuses to start. Our tests had GPUs in the text that Slurm should give, so they saw nothing.
  Now `records.py` adds them: to `ReqTRES` from the options (`tres_per_job` and its siblings), and to `AllocTRES` what `gres_detail` names, with the model, also if the job named none. Slurm says that only while the job runs. A job that has come and
  gone before the broker saw it run shows what it asked for. The rows of each `srun` have their own GPUs from `steps.c`, which asks Slurm what the step has.
- **`sacct --json` named no resource and no QOS**, and warned that it could not look them up. Slurm's writer of JSON asks our plugin for the names only if the plugin has given it a connection, and ours gave none, because it needs none. Now it gives one that means nothing.

A real `slurmctld` and `slurmd` with four pretended GPUs showed both faults, and that they are gone.

The rest was right in that test, which ran 26.11.1-rc4: the states of jobs that failed, ran out of time or memory, or were cancelled; three jobs with a booking of GPUs; the filters `-S`, `-E`, `-s`, `-r`, `--name` and `-X`; and the six `sacct_*`
cases that `check.sh` had then. A PyTorch job had 553 MB, and the counters of its pod said 552. So a pod there can read its own cgroup. Another PyTorch job ran for less than five seconds and showed 10 MB, and `seff` said 0.06% without a word of
warning. Now `seff` says each time that a short peak may be missing.

Not tried there: `sacct` in a job on a GPU machine, a large record over NFS, a head that is replaced while a job runs, and Snakemake.

**submitit 1.5.4 worked as it is**, without GPUs: a result, an exception, a process that dies without a result (which it never noticed before), a lack of memory, `scancel`, an array of four with two at a time, and the time limit with and without checkpoints.
With checkpoints the job needs `slurm_additional_parameters={"requeue": True}` (D8), and more than two and a half minutes: submitit asks for its signal 90 seconds before the end, and Slurm may send it a minute earlier. Both are on the manual page.

It showed one more fault, in one of four requeues: `sacct -D` gave the first run the start `Unknown` and no time. After a requeue Slurm says `PENDING` and `COMPLETING` until the pods of the old run are gone, with the old time of submission, so the
broker took it for the same run, and one that waits. A real `slurmctld` showed it for as long as a program did not end at its signal. Now the row stays as it is, and its end is the moment at which that began. That cure has not run on PARASOL yet.

An earlier plugin with some 60 lines, which read a text file and did the filtering itself, gave the right answers to the calls of submitit and Snakemake. It knew four filters, and each further one would have been ours to write.

How it is put in:

- **Only `sacct` loads this plugin**, so a fault in it can break `sacct` and nothing else (for the steps there is another one, see below). `bin/sacct` is a script of a few
  lines that starts the real one with another file, `sacct.conf`, beside `slurm.conf`. It has the same lines and `AccountingStorageType=accounting_storage/sqlite`.
- SQLite is built into the plugin, in a fixed version, so the user's image needs nothing. The plugin had 1.7 MB.
- `-N`, `--env-vars` and `-B` end with an error, because we do not keep what they need. `-N` would be of little use: each job has nodes of its own.
- `Reason` is always `None`. For a job that waits, `squeue` says it.
- A batch job has the rows `N` and `N.batch`, a typed `srun` `N.0`, and a `salloc` `N.interactive`. Each `srun` in them has one more (next section). `MaxRSS` is in the second row, where Slurm has it and where scripts look for it.
  The numbers are those of the whole job.
- It is built with Slurm, in the same tree, and is under Slurm's licence like the patches. SQLite is in the public domain.

**Only the reading is taken from Slurm, not the whole database.** The other 35,000 lines of the MySQL plugin write the rows, keep accounts and limits, and add up the usage. They are full of what only MySQL has:
`on duplicate key` in 41 places, stored procedures, variables in queries. To translate that would be a port, and `slurmdbd` would have to run in each head for it. We have one user and need no accounts. So `sreport` and `sacctmgr` only say that there are no accounts (`recipe/sacct/no-accounts`).

**`seff`** is a small bash script of ours, which calls `sacct` and prints what the usual `seff` prints. That one needs Perl and Slurm's library for it, which the tree does not have. For a job
that runs it says that the numbers are not the last ones.

What the plugin costs: some 350 lines of C of our own, which use the inside of Slurm and have to be looked at with each new version, and the tables that the broker fills have to follow Slurm's. If a new version breaks it, `sacct`
is missing for a while, and jobs are not touched.

| | Plugin for Slurm's `sacct` | A `sacct` of our own |
|---|---|---|
| Options, columns, `--json` | Slurm's | Those that we write, and an error for the rest |
| Needs in the user's image | Nothing | bash, `awk` and `date` |
| A new version of Slurm | Build and test, perhaps change | Look for what `sacct` prints differently |
| Written in | C | bash and `awk` |

The database `slurmdbd` with MariaDB stays out. It would be one more server in each head, with files on NFS, to be upgraded and repaired for each user.

### Left out at first

- What the GPUs did. Slurm shows that only with NVIDIA's library, which the tree does not have.
- Jobs that ended before the head with this was started, unless Slurm still has them.

### To be found out on PARASOL

1. Can a pod read its own `memory.stat` and `cpu.stat`, on a machine of each GPU class, and is it cgroup v1 or v2?
2. Is `MaxRSS` right for a job that takes 2 GB, and for one that reads a file of 20 GB with little memory of its own?
3. Does the last file of a pod reach the broker in time: at a normal end, at the time limit, after `scancel`, and when the pod is killed for memory?
4. A job that ends while there is no head: is its time of end right, and does the next head still see it if it comes more than four hours later?
5. Snakemake, run as it is (submitit was), with jobs that succeed, fail, run out of time and run out of memory, and with an array. Nextflow as well: it adds `-p` with
   the name of its queue to `squeue`. If a pipeline names a GPU class there, it should find no jobs, because here they are in the partitions `batch` and `pods`. That has nothing to do with `sacct`, but belongs to C2.
6. `sacct` with 30 days of 1,000 jobs each: how long does it take over NFS, and how long does the head need to put such a file there?
7. How long after a job has ended does `sacct` say so in a pod on another machine? NFS may show the old file for a while. And does a reader get over it when the file is replaced again and again?

### The steps

On 30 December Adam asked for a row for each `srun`, too, as other clusters have it. In a batch job `slurmctld` does not know these steps, because the step manager in the job's first pod does its work. But Slurm tells
its plugin for the accounting of each step at its beginning and at its end, with all numbers, also in the step manager. So there is a second plugin, `accounting_storage/steps` (`recipe/sacct/steps.c`):

- It writes a line for each beginning and each end to a file on the pod's own disk, and does nothing else. So no `srun` waits for NFS. `node-entry.sh` copies the file to `$DATA/usage/POD.steps` every five seconds when it has grown,
  and `TaskEpilog` does so when the script has ended.
- The broker reads the new lines, finds the job by its number and its time of submission, and writes the rows (`read_steps` to `change_srun` in `records.py`).
- `slurmctld` loads it, too, for the steps in the shell of a `salloc` and in a typed `srun bash`. Its file is in the controller's container. **So unlike the plugin of `sacct` this one is in the process that matters most.** That is why it is
  so small: a fault in writing is only logged.
- CPU time and memory of a step are Slurm's own (`jobacct_gather/linux`). `sacct` adds up the CPU time of all rows, so in the row `batch` stands only what the pod has used beside its steps. The memory there stays
  that of the whole pod, which `seff` needs.
- A step that is cut off by the end of its pod gets the end and the state of its job. `DerivedExitCode` is the highest exit code of the steps, as in Slurm.
- When a pod is killed at once, what its steps did in the last five seconds is missing.
- **Slurm looks at the memory of a step every 2 seconds** (`STEP_LOOK` in `conf.py`). It was 10, and in Adam's test of rc5 on PARASOL steps of less than about 10 seconds had no `MaxRSS`: the first look comes only after
  that time, and the one at the end finds the program gone. Tried on 31 December with a real `slurmd` in a container, four steps of 200 MB for each length. With 10 seconds those of 8 had nothing and those of 12 all of it, with 5 seconds those of 4 nothing
  and those of 6 all, with 2 seconds those of 1 nothing and those of 2 all.
  What it costs is the CPU time of all `slurmstepd` in the pod: 0.2% of one CPU for one step, also with 100 programs in it, and 2.8% for 32 steps at once with 4 programs each (0.3% with 10 seconds, 7.8% with 1). A step looks through
  all programs of the pod, so it grows with the square of the number of steps, and that is why it is not 1.
- Slurm refuses a job with a larger `--acctg-freq` than ours. So `job_submit.lua` makes it 2 for a batch job, with a note. A typed `srun` or `salloc`, or an `srun` in a script that names a larger number itself, still gets Slurm's error.

Tried in a container with a real `slurmctld`, `slurmd` and step manager: steps that succeed, fail and are cancelled, two tasks, an array, a job that was started again, a `salloc` and an `srun` in a typed `srun`. Not tried on PARASOL.

### What is left

1. The checks above, on PARASOL. `sacct_states`, `sacct_memory`, `sacct_files` and `sacct_array` in `test/live/check.sh` are for the first three. `sacct_json` and, with a GPU, `gpu_sacct` are for the two faults that the cluster showed.
2. Snakemake as it is (5 above), before everyone gets it.
3. The rows for each `srun`: `sacct_steps`, `sacct_steps_memory`, `sacct_steps_lost` and `sacct_steps_salloc` in `test/live/check.sh`.
4. The use of the GPUs. Slurm's own way needs NVIDIA's library in the build, and it has no numbers for MIG slices. `nvidia-smi` in the pod is the other way.

## Later: jobs in other workspaces

The data is under `private/`, which every workspace shows at the same path. The head
works in one workspace at a time, and that makes much of this simple: the shell, the
head and the jobs see the same files. A user who wants to work in two at once would
need two heads. For that each would have the name of its workspace, and its state
there and not under `private/`.

## Risks

- **Two sets of rules.** `launch.sh` and the broker can drift apart. The
  comparing test is the guard. It compares the GPU models, the default time limit, the time zone
  and the request divisor, not the limits on jobs and users, and it runs only beside a copy
  of `launch-sh`. So it is run by hand before each release.
- **Private patches to Slurm.** Five, about twenty lines, carried to each
  version. The tests that show why they are needed are run at each upgrade.
- **Running Slurm in a way that SchedMD does not support:** not as root, without
  cgroups.
- **A listening daemon in each pod.** Until C2 the key, readable only by the user, is the
  only guard. Then a NetworkPolicy keeps other namespaces out. What Slurm sends is not encrypted,
  and who can read it on the way could send it again for a week (`AuthInfo`), not only for a minute.
- **The head is one more thing that can fail.** The steps of batch jobs go on without it, and
  jobs are not lost. An `srun` or `salloc` goes on when `slurmctld` ends, but not when the pod
  does.
- **The shell invites work that belongs into a job.** Its limits are small, and it has
  no GPU.
- **The API server carries what is typed and shown in the shell**, as it does today for
  the shells of `launch.sh`, and a second, nearly silent stream for each.
