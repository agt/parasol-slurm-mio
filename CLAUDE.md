# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Each user of PARASOL (UCSD's Kubernetes platform, called DSMLP in older text) gets a small Slurm of their own. Users
type real Slurm commands in a pod of their own, such as a notebook's. A per-user *head pod* runs `slurmctld` and a
*broker*, which makes a Kubernetes Job of exactly the pods that each Slurm job needs. The head starts with the first
command and closes when the queue has been empty for a while. Nothing is released yet.

`docs/plan.md` is the design and the status: the decisions, the build order (C0 to C4), the four faults that could lose a
user's work, what has and has not been tried on the cluster, and what is still open. Read it before changing behaviour.
Numbers such as D8 or D21 point to `docs/slurm-roadmap.md` in the separate `launch-sh` repository, and t25, t34 or t42
to probe notes in `~/slurm-probes/` on the cluster. Neither is in this repository.

## Commands

```sh
test/run.sh                                                             # all unit tests (108), half a minute
test/run.sh test_options test_submit test_broker test_settings test_head # all but the client tests, under a second
test/run.sh test_client.Typed                                            # one class
test/run.sh test_client.Typed.test_sbatch                                # one test
test/run.sh -k workspace                                                 # by part of the name (case-sensitive)
```

`test/run.sh` sets `PYTHONPATH=head` and runs `python3 -m unittest` in `test/`. Only the standard library is used, so
there is nothing to install. `test_client.py` takes nearly all the time: it runs real processes on real clocks, and needs
`/run/lock` or another directory below `/run` that it can write to. The four tests of `test_settings.SameAsLaunchSh` are skipped unless a working copy of
`launch-sh` is at `../launch-sh` or `$LAUNCH_SH`. There is no CI and no linter or formatter configuration. Lines run to
about 200 characters; do not reformat.

The live checks run only on the real cluster: from a pod in the user's namespace, with `kubectl`, with built Slurm trees
in `HEAD_SLURM` and `JOB_SLURM`, and with `COURSE` set or `/etc/podinfo/labels` present.

```sh
SETTINGS='.job_limit.pods=2' test/live/cluster.sh TRACK DIR   # a private Slurm from this working copy; prints DIR/run
DIR/run sbatch ...                                           # any command, as it is typed in this pod
test/live/check.sh DIR/run [CASE ...]                        # everyday cases; gpu_* cases only when named
test/live/faults.sh DIR TRACK [FAULT ...]                    # export restart headloss sbatch srun gone, COUNT (100) times
test/live/remove.sh TRACK
```

A track's objects are named `probe-TRACK-...` and labelled `slurm-probe=TRACK`; its data is in
`~/private/slurm-probes/TRACK/data`. The faults `open` (ten first commands at once, and closing when idle) and `close`
(jobs that come while the head closes) run only when named, and need `IDLE=20` for `cluster.sh`.

Slurm itself (`recipe/README.md`, which also has the steps for a new Slurm version):

```sh
bash recipe/build-slurm.sh --work /scratch/w --out /scratch/out   # only on Ubuntu 20.04 (glibc 2.31); 3 GB local disk
docker build -t slurm-tree:26.11.1 recipe                          # job side
docker build -f recipe/Dockerfile.head -t slurm-head:26.11.1 .     # head, from the top of the repository
tools/slurm-options.py /path/to/slurm-26.11.1 > head/slurm_mio/option_table.py
```

Of the Dockerfiles only the last stage of `Dockerfile.head` has been run yet. `option_table.py` is generated; never edit
it by hand. After a new version, read its diff: a new option may need a decision in `submit.py`.

## Where the code runs

| Where | What | May use |
|---|---|---|
| Any pod of the user, where the commands are typed | `client/slurm-mio`, called by the name of a command (`client/bin/`: sbatch, squeue, scancel, scontrol, sinfo, srun, salloc, sattach, sstat), with `client.conf` and the manifest `head.json`. It only finds or starts the head | bash and kubectl. It knows no Slurm option |
| The same pods | `job/typed.sh`, and behind it `slurm_mio/typed.py` for sbatch, srun and salloc, from `$DATA/job/current/`, where the running head has put them. And `sackd`, which stays | bash and the usual small tools; python3 of 3.8 or newer, standard library only; Slurm's own commands from `/opt/k8s-support/slurm` or the image |
| Head pod, Job `slurm-mio-head` | `head/slurm_mio/` and the patched `slurmctld` | the Python standard library (python3 of Ubuntu 24.04 in the image). `kube.py` calls the API with the pod's service account, without kubectl |
| Job pods: one Kubernetes Job, a *gang*, per Slurm job | `job/*.sh` and a copy of the client | any image that the user names: bash and the usual small tools; python3 for `sbatch` in a job. Slurm comes from `/opt/k8s-support/slurm` or the image |

All scripts start with `#!/bin/bash -p`, so a user's `BASH_ENV` and exported functions do not reach them. The scripts on
the way of a command do their work in functions whose output is caught (`main`, `prepare`), so no variable of theirs takes
the place of one that the user has exported.

## How a command goes

1. `client/slurm-mio` runs only in a pod of the head's workspace (`check_place`). The head keeps the workspace that it
   started in, the one of the pod where the first command was typed, until it closes; `$DATA/workspace` names it. If
   slurmctld's port answers, the script goes on at once, without Kubernetes. Otherwise it starts a head: the name of the
   head's Job is the lock, so of many callers one creates it.
2. `job/typed.sh` finds Slurm, writes a `slurm.conf` for this pod (`/tmp/CLUSTER/`), and starts `sackd` if none runs
   here with the head's present key. `sackd` confirms to slurmctld who the user is. In a job pod slurmd does that. All
   commands but sbatch, srun and salloc then are Slurm's own, with arguments and environment as they were typed. Only
   `squeue` gets the broker's message as its last column, if the user names no format.
3. `submit.py` turns a typed sbatch, srun or salloc into what Slurm runs; `options.py` knows every option of Slurm
   26.11.1. PARASOL's own options (`--image`, `--course`, `--priority=low|normal`, and `-p` as a GPU class) are taken out,
   also from `#SBATCH` lines, which become `# (read by PARASOL)`, and stored with `--extra`. A script without them goes to
   Slurm as the file that it is. `--export` passes only named variables; names that would disturb sbatch itself travel as
   `PARASOL_SET_NAME`, and `task-prolog.sh` puts them back. A directory that only this pod has, such as `/tmp`, is refused.
4. `typed.py` waits until the partition `batch` is up, for a head that is closing or gone starts the next one, and then
   runs Slurm's command. srun and salloc take its place. sbatch runs below it: if slurmctld goes away under it, the
   job is looked for by `Extra=tok=TOKEN`, and submitted again only if it is not there.
5. The job waits in partition `batch`, whose nodes are `State=FUTURE` templates, one for each GPU type, that never exist
   (`conf.py`).
6. The broker is a thread in `head.py` and makes one `round()` every one or two seconds. It takes eligible jobs in strict
   order of priority (a smaller job does not overtake one that waits for room), sizes each with `shape.py`, and creates a
   gang from `pods.py`, named `slurm-SID-tSERIAL`. Each pod runs `node-entry.sh`: a dynamic slurmd named `GANG-INDEX`,
   with the gang's name as a feature. When all pods have registered, the broker moves the job to partition `pods`, with
   that feature as its constraint. When the job has ended, the gang and its nodes are deleted.
7. In a job, and in the shell of a salloc, `srun` talks to the step manager in the job's first pod (`enable_stepmgr`), so
   steps go on without the head. The other commands are Slurm's own and wait up to a minute for a new head. `sbatch` in a
   job is `typed.sh` again (`$DATA/job/VERSION/bin/sbatch`). A job pod that has heard no head for 20 s starts one with
   `slurm-mio start`.
8. `head.py` holds the lock `$DATA/lock` (Kubernetes alone cannot ensure one head), puts back missing state files from
   their `.new` or `.old` copies (without `job_state`, slurmctld would delete every batch script), writes `slurm.conf`,
   copies what the user's pods need to `$DATA/job/VERSION/`, runs `slurmctld` and restarts it up to 10 times, and closes
   after `idle_seconds` without a job. Exit 0 means closed when idle; any other exit (75) makes Kubernetes start a new pod.

## What must stay true

Much of the design is there to cure the faults in `docs/plan.md`, and these points hold it together. A fault that is
found is fixed together with the test that shows it.

- **The broker keeps no state of its own.** What it knows is in the Slurm job. `Extra` holds marks: `tok image course
  class prio` from `submit.py`, then `gang serial bad restart rq user` from the broker. `AdminComment` holds the message
  for the user, which `squeue` shows as its last column (`SQUEUE_FORMAT2` in `typed.sh`). The mark is written before the
  gang is made, so a crash between the two repairs itself. A new head carries on where the old one stopped.
- **Pods are deleted only on evidence that their job has ended**, never because a job is missing from an answer: a
  `slurmctld` that is starting can answer "no jobs" without an error. A missing job counts only after `UNKNOWN_WAIT`, and
  only if `scontrol show job ID` says "Invalid job id". A round with a missing answer raises `Away` or `Trouble` and
  decides nothing.
- **A submission counts once per token**: `typed.py` submits again only after a head has said that no job has the token.
  Only sbatch's own line "submission failed" is read for this, and nothing that the user's program prints.
- **A closing head loses no job** (`Head.close`). The state of the partition `batch` tells the commands: DOWN still takes
  a job that is on its way, DRAIN takes none, and the head looks for jobs after each of the two.
- **Files are written whole or not at all**: a new file, then a rename (`conf.write`, `create_head`).
- `sackd` must hold none of the caller's open files, and a command that is killed must leave nothing behind that holds
  its pipes. Programs such as Snakemake wait for the end of a pipe.
- The head reaches its own `slurmctld` by its pod's host name (`local_conf`). All other pods reach it by the Service, an
  ordinary one with an address of its own; a headless one was slower when a head was replaced. A waiting srun is called
  back by slurmctld, so pods must reach each other directly, and under their own addresses.
- `InactiveLimit` ends the job of an srun or salloc that is gone, perhaps with its pod. Without it the job would hold its
  GPUs until its time is up.
- `SchedulerType=sched/builtin`, not backfill: backfill does not save a start at once, so after a crash the job runs
  twice. Of the five patches in `recipe/patches/`, which only the head has, four make slurmctld save at once, so that a
  crash loses nothing; `0004` changes the reason shown for a job that waits for pods.
- The head's Slurm must be at least as new as the Slurm of every job image: a newer `slurmd` never registers, and
  `node-entry.sh` stops with a message. The patches change nothing in the protocol.
- What runs in the user's pods is kept in `$DATA/job/VERSION/`, where VERSION is a hash of `job/*`, the package, its
  settings and `client/slurm-mio`. Any edit makes a new directory, and `slurm.conf` and the link `job/current` point to
  it; running jobs keep theirs.
- `head.py` finds `job/` and `client/slurm-mio` at `../../` from the package, and `Dockerfile.head` copies the same layout
  to `/opt/slurm-mio/`. Keep the layout.
- `client/` is installed on its own, and may be older or newer than the head. All that it knows of the head is: the
  names in the manifest, `$DATA/workspace`, the line `SlurmctldHost=NAME(ADDRESS)` in `$DATA/slurm.conf`, and
  `$DATA/job/current/typed.sh NAME ARG...`. A change to one of these has to work with both sides as they were before.

## Paths and files

- The workspace is `/home/USER` in every pod that runs in it, so a path in it means the same where the command is typed
  and in the job. `/tmp`, `/scratch` and the like belong to one pod alone (`submit.check_directory`).
- `$DATA` is `$HOME/private/.slurm-mio`, in the personal home, which every workspace shows at that place. It has
  `slurm.key`, `slurm.conf`, `state/`, `log/` (`slurmctld.log`, `broker.log`, `pods.log`, `slurmd.NODE.log`),
  `job/VERSION/`, `job/current`, `head.json` (job pods start a lost head from this copy), and `workspace`, the name of the
  one that the head uses, or nothing when the head has closed. While a file `broker-off` is there, the broker does
  nothing (for tests and repairs).
- In a pod where commands are typed, `/tmp/slurm-mio/` has this pod's `slurm.conf`, the key that `sackd` was started
  with, `sackd.pid`, `sackd.log` and the pod's `workspace`. The socket of `sackd` has to lie below `/run`: `typed.sh` takes
  the first of `/run/lock`, `/run/slurm` and `/run` that it can write to.
- `head/slurm_mio/settings.json` has the limits and defaults, with the same values as `launch.sh` in the `launch-sh`
  repository; when a policy changes there, it has to change here. `job_limit.pods` is 1 until jobs of several pods
  (C3). `gpu_type_class` is a guess. `SLURM_MIO_SETTINGS` names another file; the live checks make one with jq.

## The tests

- `test_client.py` runs the real client, `typed.sh` and `typed.py`, with the files that `head.py` really makes, a kubectl
  that knows only the head's Job (`test/fake/kubectl`), and fake Slurm commands and `sackd` in `test/fake/slurm/`, which
  write what they were asked into `$FAKE`. What goes wrong is ordered with files there: `sbatch.away` (`before`, `after` or
  `closing`), `partition` (its states, one for each question), `no-kubernetes`, `refusal`, `next`, `event`.
- `test_head.py` tests what the head does besides the broker: the files for the user's pods, and closing.
- `test_broker.py` drives the `Broker` with a Slurm (modes `up`, `away`, `empty`) and a Kubernetes that live in the file,
  on a clock of its own: `rounds(count, seconds)`.
- The code reads environment variables so that the tests can run it unchanged: `SLURM_PREFIX`, `SLURMCTLD_PORT`,
  `SLURM_MIO_CLIENT_CONF`, `SLURM_MIO_PREFIX`, `SLURM_MIO_PATIENCE`, `START_LIMIT`.
- "Fault 1" and "Fault 2" in the tests have the numbers of `docs/plan.md`: pods deleted on an empty answer, and `--export`
  that breaks a submission.

## Names and words

- PARASOL is the platform. Lower-case `dsmlp` stays where it names the platform's own labels, files, mounts and hosts
  (`dsmlp/course`, `dsmlp/user`, `dsmlp-login`, `~/.dsmlp`). This project's own variables are `SLURM_MIO_*` inside it,
  and `PARASOL_*` where a job sees them (`PARASOL_SET_*`, `PARASOL_IN_JOB`, `PARASOL_PARTITION`).
- No Service with an address may have a name that begins with `slurm`: Kubernetes puts variables named after it into the
  user's other pods, and Slurm takes every variable that begins with `SLURM` into each job, whatever `--export` says.
  So the Service is `svc-CLUSTER` (`SVC_SLURM_MIO_SERVICE_HOST`, ...), and the manifest tells the head that name in
  `SLURM_MIO_SERVICE`; without it, as in older manifests, the name is the cluster's. Headless Services, Jobs and pods give
  no variables, so `CLUSTER-nodes`, `CLUSTER-head` and the gangs keep their names. `test_settings.Manifest` checks this.
  The head's and the jobs' own pods set `enableServiceLinks: false`.
- Comments, docstrings, documents, commit messages and messages to users are written in short, plain sentences with
  everyday words; keep to that. A message to a user says what happened and what to do: `TOOL: error: ...` or
  `TOOL: note: ...` from the client and `typed.py`, and a sentence that begins with a capital letter in `AdminComment`
  from the broker. Commit subjects are plain sentences, without prefixes.
