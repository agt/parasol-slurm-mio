# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Each user of PARASOL (UCSD's Kubernetes platform, called DSMLP in older text) gets a small Slurm of their own. A per-user
*head pod* has two containers: `slurmctld` runs Slurm's controller and a *broker*, which makes a Kubernetes Job of exactly
the pods that each Slurm job needs; `shell` is where the user types real Slurm commands. `slurm-mio` on `dsmlp-login`
starts the head and opens the shell. The head closes when there have been no jobs and nobody in the shell for a while.
Nothing is released yet.

`docs/plan.md` is the design and the status: the decisions, the build order (C0 to C4), the four faults that could lose a
user's work, what has and has not been tried on the cluster, and what is still open. Read it before changing behaviour.
Numbers such as D8 or D21 point to `docs/slurm-roadmap.md` in the separate `launch-sh` repository, and t25, t34 or t42
to probe notes in `~/slurm-probes/` on the cluster. Neither is in this repository.

## Commands

```sh
test/run.sh                                                             # all unit tests (414), a minute
test/run.sh test_rules test_prolog test_modules test_survey test_steps test_broker test_settings test_head test_kube test_records test_watch  # all but those of the client and of install.sh, some seconds
test/run.sh test_install                                                # test/live/install.sh
test/run.sh test_package                                                # the packages of the client, and its manual page
SLURM_TREE=... test/run.sh test_sacct                                   # the real sacct on our record of jobs, with a tree that build-slurm.sh has made
test/run.sh test_client.Session                                         # one class
test/run.sh test_client.Session.test_status_and_streams                 # one test
test/run.sh -k workspace                                                # by part of the name (case-sensitive)
```

`test/run.sh` sets `PYTHONPATH=head` and runs `python3 -m unittest` in `test/`. Only the standard library is used.
`test_rules.py` needs a `lua5.4` or `lua5.3` and is skipped without one. `test_client.py` takes nearly all the time: it
runs real processes on real clocks. The four tests of `test_settings.SameAsLaunchSh` are skipped unless a working copy of
`launch-sh` is at `../launch-sh` or `$LAUNCH_SH`. No CI runs the tests, and there is no linter or formatter configuration. Lines run to
about 200 characters; do not reformat.

To use it on the real cluster as a user would, from `dsmlp-login`, but without the image, with the repository checked out in a workspace:

```sh
test/live/install.sh [--slurm TREE | --build] [DIR]    # DIR: slurm-mio-runtime in the home directory of the workspace
slurm-mio-runtime/client/slurm-mio                     # then, on dsmlp-login, in that home directory
```

It copies `client/`, `head/` and `job/` to DIR, and builds Slurm there in a pod of Ubuntu 20.04 if there is none. `DIR/data` takes the
place of `~/private/.slurm-mio`. The cluster has a name of its own, made from the workspace and DIR, and its gangs begin with that name:
two heads with the same name but other data would delete each other's pods. `ONLY_WORKSPACE` in its `client.conf` refuses other
workspaces, whose pods would not see DIR. After a change call it again, then `slurm-mio --stop`. After one in `recipe/` call it with `--build`, or the old Slurm stays. It has not been run on the cluster yet.

The live checks run only on a real cluster: from a pod in the user's namespace, or from any machine that shows the
workspace at the same path as the pods, with `kubectl` and `jq`, with a built Slurm in `SLURM_TREE`, and with `COURSE` set
or `/etc/podinfo/labels` present.

```sh
SETTINGS='.job_limit.pods=2' test/live/cluster.sh TRACK DIR   # a private Slurm from this working copy; prints DIR/run
DIR/run sbatch ...                                           # any command, as it is typed in the shell of the head
OTHER_IMAGE=... test/live/check.sh DIR/run [CASE ...]        # everyday cases; gpu_* and long_* only when named, and GPU_CLASS=medium for that class
test/live/faults.sh DIR TRACK [FAULT ...]                    # export restart steps headloss sbatch srun gone memory, COUNT (100) times
test/live/remove.sh TRACK
```

`test/live/use-cases.md` has the instructions for a run of 60 use cases, among them the examples of SDSC's guides, before a release. Its results go to `docs/use-cases.md`.
`test/live/film.md` and `test/live/night.md` are two tests with the whole cluster: one user who renders a film on all GPUs (`film/`), and many users at once (`night/`). `watch.py` looks at the pods of both. Neither has run on the cluster yet.

A track's objects are named `probe-TRACK-...` and labelled `slurm-probe=TRACK`; its data is in
`~/private/slurm-probes/TRACK/data`, and the code that it runs beside it, in `code`: after a change call `cluster.sh`
again. The fault `open` (ten first commands at once, closing when idle, and changing the image) runs only when named, and needs `IDLE=20` for
`cluster.sh`. `reset` (`slurm-mio --reset`) runs only when named, too, because it loses all jobs of the track.

Slurm itself (`recipe/README.md`, which also has the steps for a new Slurm version):

```sh
bash recipe/build-slurm.sh --work /scratch/w --out /scratch/out   # only on Ubuntu 20.04 (glibc 2.31); 3 GB local disk
docker build -f recipe/Dockerfile.head -t slurm-head:26.11.1 .     # the controller's image, with that Slurm, from the top of the repository
recipe/build-client.sh --image ghcr.io/agt/slurm-head:26.11.1      # the client for the login node, as dist/*.deb and dist/*.zip, in a second
```

The image has run in a head pod on PARASOL (26.11.1-rc2, 24 December).
`.github/workflows/docker.yml` builds and publishes the controller's image when a tag is pushed, and then a release with the client, whose `client.conf` names that image (`recipe/client.sh`,
and `recipe/build-client.sh` for the Debian package and the zip file). The release also has the sources of the image's Slurm, from the stage `sources` of `Dockerfile.head`.

## Where the code runs

| Where | What | May use |
|---|---|---|
| Login node | `client/slurm-mio`, with `client.conf` and the manifest `head.json`; and `client/slurm-mio-survey` | bash, the usual small tools and kubectl |
| Head pod, container `shell` | Slurm's own commands; nothing of ours but the container's command in `head.json`: the environment for sessions over SSH, and a small loop that says whether anybody is there | the image that the user names, which may lack `ps`, `pgrep` and `pkill`, with `/opt/slurm-mio/slurm` from the init container: Slurm, and `kubectl` in its `bin` |
| Head pod, container `slurmctld` | `head/slurm_mio/`, and the `slurmctld` of `/opt/slurm-mio/slurm`, both in the image, which runs `job_submit.lua` | the Python standard library (python3 of Ubuntu 24.04 in the image). `kube.py` calls the API with the pod's service account, without kubectl |
| Job pods: one Kubernetes Job, a *gang*, per Slurm job | `job/*.sh`, and `job/modules/`, which the shell has, too | any image that the user names: bash and the usual small tools, but not `ps`, `pgrep`, `pkill`, `hostname` and `env --default-signal`, which some images lack. Slurm comes from the init container `slurm`, at the same place as in the head (`SLURM_MIO_PREFIX`) |

The scripts start with `#!/bin/bash -p`, so a user's `BASH_ENV` and exported functions do not reach them.

## How a job goes

1. `client/slurm-mio` finds the workspace, and makes the head's pod if there is none, or in the place of one that Kubernetes has given up. A head with
   another workspace or image is closed first, but only if it has no jobs and nobody is in its shell (`give_way`). It waits
   until the pod is ready, or says why it never will be (`explain`). Then it is one `kubectl exec` into the shell. A second
   stream beside it (`run_while_here`) makes the session end when this side or the first stream is gone, as with ssh. The
   first one would be cut after four hours in which nobody types and nothing is shown, so its `kubectl` gets a SIGWINCH now and then.
2. Slurm's own commands run in the shell. `SLURM_CONF` points into `/run/slurmctld`, a volume that both containers have.
   There is also the socket on which `slurmctld` confirms who the user is, so no `sackd` is needed.
3. `slurmctld` calls `job_submit.lua` for each sbatch, srun and salloc, from the shell or from a job, after Slurm has read
   the options. `conf.submit_rules` puts the GPU classes and models before its text. It takes PARASOL's own meanings out
   (`-p` as a GPU class, `--container` as the image, `--qos=low`, `--reservation` as a GPU booking), stores them in the job's Extra field, puts the job into
   partition `batch`, and refuses what would go wrong without a message. `--oversubscribe` leaves the mark `share`, because
   Slurm does not show it to the broker.
4. The job waits in partition `batch`, whose nodes are `State=FUTURE` templates, one for each GPU type, that never exist
   (`conf.py`).
5. The broker is a thread in `head.py` and makes one `round()` every one or two seconds. It asks Kubernetes for its lists only when
   the watches of Jobs and pods (`kube.Watch`) have heard of a change, or after `LOOK_EVERY`, and one list of Events says for all gangs why they have no pods (`refused`). It takes eligible jobs in strict
   order of priority (a smaller job does not overtake one that waits for room within `user_limit`), sizes each with `shape.py`, refuses what can never fit (`quota.py`), and creates a
   gang from `pods.py`, named `slurm-SID-tSERIAL`. Each pod runs `node-entry.sh`: a dynamic slurmd named `GANG-INDEX`,
   with the gang's name as a feature. When all pods have registered, the broker moves the job to partition `pods`, with
   that feature as its constraint. When the job has ended, the gang and its nodes are deleted. The pods are Guaranteed
   (requests equal to the limits), but for a job without GPUs that has the mark `share`. The head's pod is not, on purpose:
   it would take both containers and much of the user's quota.
   For a GPU class in `galends_classes` the gang is made asleep (`suspend: true`), and the controller of the GPU reservation system
   wakes it when a booking or a lease covers all its pods (`galends.py`; `docs/SLURM-INTEGRATION.md` in the repository
   `gpu-reservation-controller` is the other side). `--reservation` says which: `res-42`, `on-demand`, which is also the default, or
   `wait` for whichever booking of the user fits. The list has `medium`, `large` and `xlarge`. For a class that is not in it nothing of this happens; that controller then treats each pod alone, as on demand for an hour.
6. `task-prolog.sh` puts the environment of the job together: that of the shell, with the machine's part from the pod.
   `PARASOL_IMAGE`, which each pod sets, tells it whether the whole environment has come or only what `--export` names, and
   whether the shell has another image than the job. It also takes the model out of `SLURM_GPUS=MODEL:n`, which `srun` would read as an option of its own,
   and hides the pod's GPUs from CUDA in a step that has none. It sets `OMP_NUM_THREADS`, `PYTHON_CPU_COUNT`,
   `NUMBA_NUM_THREADS` and `TF_NUM_INTRAOP_THREADS` to the CPUs of the task, each unless the user or the image has set it.
   `BASH_ENV` leads to `job/modules/bash-env.sh`, which defines `module`, `ml` and `conda` for the script (see "module" below).
7. In a batch job `srun` talks to a step manager in the job's first pod, so steps go on without the head. The steps of a
   typed srun or salloc go through `slurmctld`. The other commands in a job wait up to a minute for a new head.
8. `head.py` holds the lock `$DATA/lock` (Kubernetes alone cannot ensure one head), puts back missing state files from
   their `.new` or `.old` copies (without `job_state`, slurmctld would delete every batch script), writes `slurm.conf` and
   the rules, copies the job scripts to `$DATA/job/VERSION/`, runs `slurmctld` and restarts it. When nothing has been going
   on for `idle_seconds`, it deletes its own pod.

## What must stay true

Much of the design is there to cure the faults in `docs/plan.md`, and these points hold it together. A fault that is
found is fixed together with the test that shows it.

- **The broker keeps no state of its own.** What it knows is in the Slurm job. `Extra` holds marks: `image class prio share resv untimed signal` from
  `job_submit.lua` (`untimed`: no `--time` was given, which nobody can see later; `signal`: what `--signal` or `SBATCH_SIGNAL` said, as a number, with `B:` before it if only the script gets it), then `gang serial bad restart rq user` from the broker, `oom`, the gang that ran out of memory first (with `--requeue` a job gets one more run after that), and `warned` when it has sent a job its own signal early. `AdminComment` holds the message for the user,
  which `squeue` shows as its last column (`SQUEUE_FORMAT2` in `head.json`). It is never empty, or squeue would print
  "(null)". The mark is written before the gang is made, so a crash between the two repairs itself. A new head carries on
  where the old one stopped.
- **A job that cannot start is held only if nobody waits for it.** A typed `srun` or `salloc` (`batch_flag` is false) prints nothing about a hold and would wait
  for ever, so `hold()` in `broker.py` sends it the reason (`scontrol notify`) and cancels the job. While its job only waits, it gets the reason that
  `squeue` shows, each one once and only when it lasts (`waits()`). A gang that tries again for a full quota says so until it has its pods.
- **A quota that is used up is never the job's fault.** The gang is given back without counting as a failure, and `quota.Backoff` says when to try again: later each
  time, and soon after a job of ours has ended. One job tries for all that take as much of everything; one that takes less of something may overtake, because what
  fills the quota may be a pod that is not ours and stays. Only a gang with a reservation stays, or it would lose its lease. All this is only in memory: a new head just tries.
- **A job is refused for the quota only if it could not fit beside the head alone** (`never_fits()`), by the ResourceQuotas (requests and limits) and the
  LimitRanges, and only on an answer that is fresh. If they cannot be read, Kubernetes decides. `limits.py` shows the same to the user (`slurm-mio --quota`); it asks these functions and
  calculates nothing itself.
- **A job that runs gets no more time.** Kubernetes moves the end of a pod only to an earlier time (`lower_deadline()`), so `job_submit.lua` refuses what Slurm
  itself would accept. A typed `srun` or `salloc` is told five minutes before its end (`last_call()`).
- **Pods are deleted only on evidence that their job has ended**, never because a job is missing from an answer: a
  `slurmctld` that is starting can answer "no jobs" without an error. A missing job counts only after `UNKNOWN_WAIT`, and
  only if `scontrol show job ID` says "Invalid job id", or "Job ID_N not found" for one element of an array. A round with
  a missing answer raises `Away` or `Trouble` and decides nothing. A record that has ended says with its mark `gang` which
  pods were its own: the record of an array that was cancelled while it waited has no element number any more.
- **A watch only says that something has changed.** The broker then asks for the Jobs and after them the pods, and decides everything on these two
  whole answers: when a pod dies Kubernetes deletes the others of its gang, and two streams could tell it in the wrong order. After it has written something itself
  it asks again, too (`seen = None`), so every new request that writes needs this. While a watch does not run, it asks in each round. Events may be listed in
  a user's pod, but not watched.
- **Only the controller of the reservations writes `suspend`, the toleration, and `galends/` on pods.** The broker writes `galends/` once,
  when it makes the Job, and decides by `suspend` and the annotations of the Job. Events are only shown. Somebody else who
  writes `suspend` makes that controller give up on the job. A gang can be woken and put to sleep again under the same name, so
  a node counts only if its pod of now is running.
- **The two containers fail apart.** A program in the shell that takes too much memory must not end `slurmctld`, and the
  shell goes on when `slurmctld` ends. So nothing of ours that jobs need may run in the shell's container, and the pod has
  no `shareProcessNamespace`: `pkill -u $USER` in the shell would reach `slurmctld`.
- **Nothing brings the head's pod back but the next `slurm-mio`.** It is a bare pod, because a change of the webhook takes time: as
  long as that serves only the first container, `slurmctld` has to mount the webhook's volumes by their names, and Kubernetes
  allows that only in a bare pod. The manifest gives it a `HOME` and a deadline, too. `create`, not `apply`, makes it, so of
  several clients at once one wins. The name is always the same, so `make_room` first sees to it that the old pod is gone.
- **`slurm-mio --reset` empties the queue once, and only the next head can do it.** The login node does not see `$DATA`, and the head of now may not
  answer. So `start_over` writes a number to the Service (annotation `slurm-mio/reset`), which stays when the pod goes, then ends the pod, and
  then deletes the gangs: a broker that still runs would take them for lost and make new ones. `create` gives the number to each new head
  (`SLURM_MIO_RESET`). `reset` in `head.py` obeys it only with the lock, and only if it is higher than the one in `$DATA/reset`, because the container may start again
  and an old pod may come back. If the head becomes a Deployment, `start_over` has to delete that in the place of the pod.
- **The numbers of jobs never begin again.** A new job 1000 would write over the old `slurm-1000.out`, and its gang would have the name of one whose
  pods are perhaps still ending. So `reset` reads the next number from the old state, and `FirstJobId` gets it from `$DATA/first-job`. A new Slurm version may change
  the beginning of `job_state` (`next_job`).
- **No job is accepted by a head that closes.** Nobody would make another head for it. So `close` sets partition `batch` to `DRAIN`
  before it looks for the last time, and Slurm refuses the job with a message. After an answer that did not come it stays so,
  because the pod may be deleted all the same.
- **The rules see only the controller's container.** It has the user's directories, but not the image of the shell or the
  job. So `job_submit.lua` can say that a directory is missing only for the home directory.
- **The shell has no variable `SLURM_MIO_*`.** Jobs get its environment, and there these names are the job pod's own.
- **The first process of the shell's container has the environment of a session.** `launch.sh -H -N pod/CLUSTER-head`, in the repository `launch-sh`, gives
  it to sessions over SSH (`/proc/1/environ`), and a job gets the environment in which it is submitted: without Slurm in that `PATH` the job
  finds no `srun`, either. So the command in `head.json` sets what `run` in the client and `shell.sh` set for a session of `slurm-mio`. A change in one place
  needs the same in the other. Its shells have `-p`, because `launch.sh` takes the environment line by line, and a function from
  the image's `BASH_ENV` has several. `initenv-createhomedir.sh` stays the third word, where `kubesh` looks for it.
- **Files are written whole or not at all**: a new file, then a rename (`conf.write`).
- `slurmctld` and the shell use the pod's host name (`local_conf`). All other pods reach the head by the Service, an
  ordinary one with an address of its own; a headless one was slower when a head was replaced. The headless `CLUSTER-head` only makes the
  name of its pod known, which MPICH's `mpirun` gives to its helpers. A waiting srun is called
  back by slurmctld, so pods must reach each other directly, and under their own addresses.
- `InactiveLimit` ends the job of an srun or salloc that is gone, perhaps with its pod. Without it the job would hold its
  GPUs until its time is up. It cannot tell one that Ctrl-Z has stopped from one that is gone, so it is an hour
  (`inactive_seconds`), and the manual page says so. After `fg` a stopped srun reads what came meanwhile, so `AuthInfo` lets messages be old.
- **Only batch jobs have a step manager** (`job_submit.lua`; not `enable_stepmgr` in `slurm.conf`, which gives one to every
  job). If a job has one, `slurmctld` tells nobody else that a pod is lost. If that is the pod of the step manager itself, a
  typed srun or salloc would wait for ever, and it is enough that its program takes too much memory. Without one the command
  comes back as soon as its node is down. So when Kubernetes ends a pod and there is time, the broker does not set the node
  down but cancels the job (`notice`): then the last words of the program still come, and its status.
- `SchedulerType=sched/builtin`, not backfill: backfill does not save a start at once, so after a crash the job runs
  twice. `SAVE_MAX_WAIT=0` and two of the patches in `recipe/patches/` make slurmctld save at once, so that a crash
  loses nothing; `0004` changes the reason shown for a job that waits for pods, `0006` lets `job_submit.lua` see `--signal`,
  and `0007` is for `MpiDefault=pmix`: without it a typed `srun --container` fails. What else the default breaks is under MPI on
  the manual page: version 5 of MPICH and MVAPICH, `--async`, and programs with MPI in a job that a step has submitted. None of it is silent, so there is no patch for it.
- **The pods get Slurm from the image of their own head.** An init container `slurm` in that image copies `/opt/slurm-mio/slurm` into a volume, for
  the shell (`head.json`) and for each job pod (`pods.bring_slurm`); the two must stay the same. The webhook adds an init container of its own, for
  `/opt/k8s-support`. The command must work as the user, on a volume of root's, and twice: try it in Docker after a change. In a job pod ours has the resources of the job's container without the GPUs, or the pod would not be Guaranteed. If `SLURM` in
  `client.conf` names another place, such as a workspace, the pods see it there, and nothing is copied (`slurm_image` in `head.py`).
- A head must be at least as new as the Slurm of every job pod: a newer `slurmd` never registers, and `node-entry.sh` stops with a
  message. That can happen only with a Slurm that does not come from the image of the head. The patches change nothing in the protocol.
- **A machine may not see what the head has just written.** NFS goes on saying for up to a minute that a file does not exist, if the
  machine has looked for it before; `ls` of the directory above it helps at once. So the command of a job's pod (`pods.START`)
  waits for `node-entry.sh`, and what is written in one pod and read in another needs the same care.
- What runs in the pods of jobs is kept in `$DATA/job/VERSION/`, where VERSION is a hash of all files in `job/`. Any edit makes a new
  directory, and `slurm.conf` points to it; running jobs keep theirs.
- `head.py` finds `job/` at `../../` from the package, and `Dockerfile.head` copies the same layout to `/opt/slurm-mio/`.
  Keep the layout.
- `client/` is installed on its own, and may be older or newer than the controller's image. What they share is the
  manifest: the names of the variables there, `/run/slurmctld/in-use`, and `/run/slurmctld/conf`. `--quota` also runs `slurm_mio.limits` in the controller's
  container, with the environment of the process `slurm_mio.head`, and says so if the image does not have it.

- **Nothing depends on the record of the jobs** (`records.py`, for `sacct` and `seff`). An error there is logged and tried again, and never stops a round of the broker. It is an SQLite file with the tables of Slurm's own database,
  which `recipe/sacct/tables.sh` takes from Slurm's source. The broker changes a copy on the pod's disk, and puts it into `$DATA/jobs.db` whole, because SQLite's locks do not work on every NFS. Readers take the whole file into memory.
- **Only `sacct` loads the plugin for that file.** `bin/sacct` starts the real one with `sacct.conf`, which `conf.sacct_conf` and `node-entry.sh` write beside `slurm.conf`. The queries are Slurm's own for MySQL, compiled unchanged (`recipe/sacct`).
  SQLite can understand one in another way without an error, and then jobs are missing: so each option of `sacct` has a case in `test_sacct.py`, which the build of the image runs.
- **A step that `srun` starts comes from a plugin of our own in the process that starts it** (`recipe/sacct/steps.c`, `AccountingStorageType` in `slurm.conf`): in a batch job that is the step manager in the first pod, else `slurmctld`. It appends lines
  to a file on the pod's own disk, never on NFS, or each `srun` would wait for it. The pod copies it to `$DATA/usage/POD.steps` (`tell_steps`), and `records.py` reads both. Reading a line twice must change nothing: a new head begins at the front.
  `slurmctld` runs this code, so keep it small, and let nothing in it be fatal. A new Slurm needs a run with a real step manager, because no unit test loads this plugin.
- `sacct` adds up the CPU time of the rows of a job. So `write_usage` takes the CPU time of the steps out of the row `batch`. The memory there stays that of the whole pod.
- Slurm counts no GPUs in `tres_req_str` and `tres_alloc_str` without slurmdbd, and `AccountingStorageTRES=gres/gpu` stops `slurmctld`. So `records.py` adds them (`with_gpus`): what was asked for from
  `tres_per_*`, and what the job got from `gres_detail`, which is there only while it runs. Tests must not have GPUs in those two texts, or they hide this.
- After a requeue Slurm says `PENDING` with the old time of submission until the old pods are gone. That is still the run before, so `job()` in `records.py` leaves its row alone until the new time comes.
- What a job has used comes from the cgroup of its pod (`used` in `common.sh`, called by the prolog, the epilog and `node-entry.sh`), through a file for each pod in `$DATA/usage`. The memory is `anon` and `shmem`, not `memory.peak`, which counts the kernel's cache of files, too.

## "module"

There are no modules: `module load NAME` looks whether the image has what the name means, and fails with images that have it if not.

- `bash-env.sh` gives the functions to every bash script. It runs before each of them, also under `set -eu`, so it must be quick and leave no
  trace. It reads the image's own `BASH_ENV` last (`PARASOL_BASH_ENV`), and does not replace a `module` that is there. The work is done in `module.sh`,
  a process of its own, whose stdout the function runs and whose messages go to stderr.
- An interactive shell does not read `BASH_ENV`, and has the functions from its environment. `salloc` starts its shell through `/bin/sh`, and dash drops them there.
  So `InteractiveStepOptions` in `slurm.conf` starts a bash in the pod first, which reads `BASH_ENV` and then becomes the user's shell.
- It is at `/tmp/slurm/modules` in the shell and in the jobs, because a job gets the shell's functions and `PATH`: `node-entry.sh` copies it there, and in the
  shell `head.json` and `shell.sh` make a link to `/run/slurmctld/modules`, where `head.py` puts it (`modules`). `client/slurm-mio` reads `shell.sh` for each session, if there is one.
- In a terminal over SSH, and in `ssh HOST COMMAND`, bash does not read `BASH_ENV`. There `module` is the program in `bin`, which says the same but sets no `LOADEDMODULES`.
- What an image has, only `probe.sh` says, in the pod itself (`/tmp/slurm/image`). Never write into the repository what an image has. `$DATA/images` has what the user's
  jobs have found, a file for each image, and `.site`, the site's `site.names` and `site.images`, which the client sends when it has made a head. Those are only for hints.
- What names mean is in `~/private/.slurm-mio-names`, `site.names` and `job/modules/names`, in this order. The first line that fits counts. A line that is wrong is left out, and the user hears it.
- With `PARASOL_MODULES=off` all that a script calls does nothing and succeeds (`main` in `module.sh`), before any file is read, so that it also helps when those are broken. The line `* | nothing` in the user's
  list does nearly the same for good. Both are promised in `module help` and on the manual page.
- `slurm-mio-survey` runs the text of `probe.sh` in images in which nothing of ours is, so that file must stand alone. `recipe/client.sh` puts it beside the client.

## Paths and files

- The workspace is `/home/USER` in every pod that runs in it, so a path in it means the same in the shell and in the job.
  `/tmp`, `/scratch` and the like belong to one pod alone (`conf.POD_ONLY`). On the login node it is
  `/dsmlp/FS/WORKSPACE/home/USER` (`WORKSPACES` in the client).
- `$DATA` is `$HOME/private/.slurm-mio`, in the personal home, which every workspace shows at that place. It has
  `slurm.key`, `slurm.conf`, `state/`, `log/` (`slurmctld.log`, `broker.log`, `pods.log`, `slurmd.NODE.log`),
  `job/VERSION/`, `jobs.db`, `usage/`, and `workspace`, the name of the one that the head uses, or nothing when it has ended without jobs. After a `--reset` there are also
  `reset`, `first-job`, and `state.before-reset/`, the state that the last one has put away. While a
  file `broker-off` is there, the broker does nothing (for tests and repairs).
- `/run/slurmctld` in the head pod has the socket, `conf/` with what `slurmctld` and the shell read, and `in-use`, whose time
  says when somebody was last in the shell.
- `head/slurm_mio/settings.json` has the limits and defaults, with the same values as `launch.sh` in the `launch-sh`
  repository; when a policy changes there, it has to change here. But a job may run for any time: the longest times of `launch.sh`
  were left out on purpose, because the reservation system decides that. `job_limit.pods` is 8, and the other numbers of `job_limit`
  count for all pods of a job together. `request_divisor` counts only for pods with the mark `share`. `gpu_type_class` is a guess.
  `job_env` goes into each job pod. `OMPI_MCA_coll_ucc_enable=0` there keeps Open MPI from using UCC, which takes two pods on one machine
  for one. To turn off only its shared memory was not enough: when two programs had the same process number, it still hung.
  `galends_classes` are the classes that need a reservation; `default_lease_minutes` is the lease of a job without `--time`.
  `SLURM_MIO_SETTINGS` names another file; the live checks make one with jq.
- An upgrade of the Debian package replaces `client.conf`, so that `HEAD_IMAGE` is always that of the same build. So it is no conffile, and what a site
  changes belongs in `site.conf` beside it, which `client.conf` reads at its end.
- `SETTINGS` in `client.conf` or `site.conf` changes some of these without a new image, for heads that start from then on. It is JSON with only what differs, and
  the client puts it into `SLURM_MIO_OVERRIDES` of the controller's container. `settings.py` merges it. A name that the image does not know does nothing,
  because the client may be newer; a value of the wrong kind stops the head with a message. The `SETTINGS` of `test/live/cluster.sh` is another one: a jq filter.

## The tests

- `test_client.py` runs the real client with a kubectl that knows only the head's Services and its pod
  (`test/fake/kubectl`). What is typed "in the shell" runs here, and `proc` in the test's
  directory stands for its `/proc`. What goes wrong is ordered with files in `$FAKE`: `pods`
  (what it says of them, one line for each question), `refusal`, `other`, `closes`, `stays`, `trouble`, `away`, `jobs`, `reset`.
- `test_rules.py` runs `job_submit.lua` in a plain Lua, with the job as a table. The fields were taken from what Slurm
  26.11.1 gives to the plugin; look at them again with a new version (`src/plugins/job_submit/lua/job_submit_lua.c`).
- `test_install.py` runs `test/live/install.sh` on a copy of the repository in a made-up workspace, with a stand-in for `build-slurm.sh`. The fake
  kubectl runs the command of the build's pod here.
- `test_package.py` runs `recipe/build-client.sh`, looks into both packages, and runs the client from there. It also compares the manual page
  `client/slurm-mio.1` with the options and settings that `client/slurm-mio` names, so a new one needs a line there.
- `test_prolog.py` runs `job/task-prolog.sh` with an environment and a pod's variables, and looks at what the job gets.
- `test_modules.py` runs scripts with `job/modules` as slurmd starts them, with a directory in the place of `/tmp/slurm` and images that are lists of facts.
- `test_survey.py` runs `client/slurm-mio-survey` with the kubectl of `test_client.py`. An image is a directory with programs there.
- `test_steps.py` runs `job/common.sh` with processes that are named like those of Slurm, and without the tools that some images lack. It also runs the lines of `node-entry.sh` that tell Slurm which GPUs the pod has.
- `test_head.py` tests what the controller's container does besides the broker: its files, what stops it, and its end.
- `test_records.py` tests the record of the jobs, with tables that stand in the file, and what a pod says of its use. `test_sacct.py` is skipped without a `SLURM_TREE` that has our `sacct`.
- `test_watch.py` tests `test/live/watch.py`, with lists of pods and Jobs that stand in the file.
- `test_kube.py` tests the watches, with a small server in the file.
- `test_broker.py` drives the `Broker` with a Slurm (modes `up`, `away`, `empty`) and a Kubernetes that live in the file,
  on a clock of its own: `rounds(count, seconds)`. With `kube.others` it enforces the quota. This Kubernetes says as the watches do whether something has changed; `watched = False` is one without them.
- The code reads environment variables so that the tests can run it unchanged: `SLURM_PREFIX`, `SLURMCTLD_PORT`,
  `SLURM_MIO_CLIENT_CONF`, `SLURM_MIO_PREFIX`, `SLURM_MIO_PROC`, `SLURM_MIO_JOB_SCRIPTS`, `SLURM_MIO_CGROUP`, `SLURM_MIO_USED`, `SLURM_MIO_STEPS`, `START_LIMIT`, `PULL_LIMIT`, `START_QUIET`, `BEAT`.
- "Fault 1" in `test_broker.py` has the number of `docs/plan.md`: pods deleted on an empty answer.

## Names and words

- PARASOL is the platform. Lower-case `dsmlp` stays where it names the platform's own labels, files, mounts and hosts
  (`dsmlp/course`, `dsmlp/user`, `dsmlp-login`, `~/.dsmlp`). This project's own variables are `SLURM_MIO_*` inside it,
  and `PARASOL_*` where a job sees them (`PARASOL_IMAGE`, `PARASOL_IN_JOB`, `PARASOL_THREADS`).
- No Service with an address may have a name that begins with `slurm`: Kubernetes puts variables named after it into the
  user's other pods, and Slurm takes every variable that begins with `SLURM` into each job, whatever `--export` says.
  So the Service is `svc-CLUSTER` (`SVC_SLURM_MIO_SERVICE_HOST`, ...), and the manifest tells the head that name in
  `SLURM_MIO_SERVICE`. Headless Services, Jobs and pods give
  no variables, so `CLUSTER-nodes`, `CLUSTER-head` and the gangs keep their names. `test_settings.Manifest` checks this.
  The head's and the jobs' own pods set `enableServiceLinks: false`.
- Comments, docstrings, documents, commit messages and messages to users are written in short, plain sentences with
  everyday words; keep to that. A message to a user says what happened and what to do: `slurm-mio: error: ...` from the
  client, a plain reason or `note: ...` from `job_submit.lua` (sbatch puts its own name before it), and a sentence that
  begins with a capital letter in `AdminComment` from the broker. Commit subjects are plain sentences, without prefixes.
