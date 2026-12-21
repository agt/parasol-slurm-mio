# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Each user of PARASOL (UCSD's Kubernetes platform, called DSMLP in older text) gets a small Slurm of their own. Users
type real Slurm commands on `dsmlp-login`. A per-user *head pod* runs `slurmctld` and a *broker*, which makes a Kubernetes
Job of exactly the pods that each Slurm job needs. The head starts with the first command and closes when the queue has
been empty for a while. Nothing is released yet.

`docs/plan.md` is the design and the status: the decisions, the build order (C0 to C4), the four faults that could lose a
user's work, what has and has not been tried on the cluster, and what is still open. Read it before changing behaviour.
Numbers such as D8 or D21 point to `docs/slurm-roadmap.md` in the separate `launch-sh` repository, and t25, t34 or t42
to probe notes in `~/slurm-probes/` on the cluster. Neither is in this repository.

## Commands

```sh
test/run.sh                                                      # all unit tests (126), about 5 minutes
test/run.sh test_options test_submit test_broker test_settings   # all but the client tests, under a second
test/run.sh test_client.Faults                                   # one class
test/run.sh test_client.Call.test_sbatch                         # one test
test/run.sh -k wrong_guess                                       # by part of the name (case-sensitive)
```

`test/run.sh` sets `PYTHONPATH=head` and runs `python3 -m unittest` in `test/`. Only the standard library is used, so
there is nothing to install. `test_client.py` takes nearly all the time: it runs real processes on real clocks, and some
tests wait 20 seconds or more. The four tests of `test_settings.SameAsLaunchSh` are skipped unless a working copy of
`launch-sh` is at `../launch-sh` or `$LAUNCH_SH`. There is no CI and no linter or formatter configuration. Lines run to
about 200 characters; do not reformat.

The live checks run only on the real cluster: from a pod in the user's namespace, with `kubectl`, with built Slurm trees
in `HEAD_SLURM` and `JOB_SLURM` (by default the newest `~/slurm-probes/t*/slurm-VERSION-patched` and `slurm-VERSION`),
and with the workspace in `COURSE` (by default the pod's own label `dsmlp/course`).

```sh
SETTINGS='.job_limit.pods=2' test/live/cluster.sh TRACK DIR   # a private Slurm from this working copy; prints DIR/login
DIR/login sbatch ...                                         # any command, as on the login node
test/live/check.sh DIR/login [CASE ...]                      # everyday cases; gpu_* cases only when named
test/live/faults.sh DIR TRACK [FAULT ...]                    # export send srun restart headloss, COUNT (100) times each
test/live/remove.sh TRACK
```

A track's objects are named `probe-TRACK-...` and labelled `slurm-probe=TRACK`; its data is in
`~/private/slurm-probes/TRACK/data`. The fault `open` (ten first commands at once, and closing when idle) runs only
when named, and needs `IDLE=20` for `cluster.sh`.

Slurm itself (`recipe/README.md`, which also has the steps for a new Slurm version):

```sh
bash recipe/build-slurm.sh --work /scratch/w --out /scratch/out   # only on Ubuntu 20.04 (glibc 2.31); 3 GB local disk
docker build -t slurm-tree:26.11.1 recipe                          # job side
docker build -f recipe/Dockerfile.head -t slurm-head:26.11.1 .     # head, from the top of the repository
tools/slurm-options.py /path/to/slurm-26.11.1 > head/slurm_mio/option_table.py
```

Neither Dockerfile has been run yet. `option_table.py` is generated; never edit it by hand. After a new version, read its
diff: a new option may need a decision in `submit.py`.

## Where the code runs

| Where | What | May use |
|---|---|---|
| Login node | `client/slurm-mio`, called by the name of a command (sbatch, squeue, scancel, scontrol, sinfo, srun, salloc, sattach, sstat), with `client.conf` and the manifest `head.json` | bash and kubectl. It knows no Slurm option |
| Head pod, Job `slurm-mio-head` | `head/slurm_mio/` and the patched `slurmctld` | the Python standard library (python3 of Ubuntu 24.04 in the image). `kube.py` calls the API with the pod's service account, without kubectl |
| Job pods: one Kubernetes Job, a *gang*, per Slurm job | `job/*.sh` and a copy of the client | any image that the user names: bash and the usual small tools. Slurm comes from `/opt/k8s-support/slurm` or the image |

The scripts for the login node and the job pods start with `#!/bin/bash -p`, so a user's `BASH_ENV` and exported
functions do not reach them.

## How a command goes

1. On the login node, `client/slurm-mio` runs only inside the head's workspace (`check_place`). The head keeps the
   workspace that it started in (`K8S_COURSE` or the user's default) until it closes. The client finds the head, or
   starts one: the name of the head's Job is the lock, so of many callers one creates it. Then it sends one framed
   request with `kubectl exec -i -c head POD -- slurm-mio-run call|control|attach`.
2. The frame is in `frames.py`, and again in bash in the client: parts `meta`, `args`, `env` and perhaps `script`, each
   with its length, then `end`; version 1. `env` is `/proc/$$/environ`, the environment as it was typed, not the
   client's own variables.
3. `run.py` gives each request a directory, `/run/slurm-mio/requests/TOKEN/`. A token that comes again gets the kept
   reply. A request that may have reached an earlier head (`sent-to` names another pod) is in doubt: `sbatch` finds its
   job by `Extra=tok=TOKEN`, and a command that is not safe to repeat is refused with "may or may not have taken effect".
   `call` is for commands that end by themselves; they are ended after 10 minutes or 128 MB of output. `control` and
   `attach` are for srun, salloc, sattach and the commands that ask questions or repeat: the command is on the user's
   terminal, and a second stream carries its exit status and the login side's heartbeat. When that stream breaks, or
   the login side is silent for 60 s, the command and its job are ended.
4. `submit.py` turns a typed sbatch, srun or salloc into what Slurm runs; `options.py` knows every option of Slurm
   26.11.1. PARASOL's own options (`--image`, `--course`, `--priority=low|normal`, and `-p` as a GPU class) are taken out,
   also from `#SBATCH` lines, which become `# (read by PARASOL)`, and stored with `--extra`. `--export` passes only named
   variables; names that would disturb sbatch itself travel as `PARASOL_SET_NAME`, and `task-prolog.sh` puts them back.
   From the login node, absolute paths are refused. `--oversubscribe` stays for Slurm, and leaves the mark `share`:
   a job without GPUs that has it gets pods whose requests are a part of their limits (`request_divisor`, as
   `launch.sh`). Every other job pod, and the head, has requests equal to its limits, and is Guaranteed.
5. The job waits in partition `batch`, whose nodes are `State=FUTURE` templates, one for each GPU type, that never exist
   (`conf.py`).
6. The broker is a thread in `head.py` and makes one `round()` every one or two seconds. It takes eligible jobs in strict
   order of priority (a smaller job does not overtake one that waits for room), sizes each with `shape.py`, and creates a
   gang from `pods.py`, named `slurm-SID-tSERIAL`. Each pod runs `node-entry.sh`: a dynamic slurmd named `GANG-INDEX`,
   with the gang's name as a feature. When all pods have registered, the broker moves the job to partition `pods`, with
   that feature as its constraint. When the job has ended, the gang and its nodes are deleted.
7. In a job, `srun` talks to the step manager in the job's first pod (`enable_stepmgr`), so steps go on without the
   head. The other commands are Slurm's own and wait up to a minute for a new head. `sbatch` in a job is the client
   again (`$DATA/job/VERSION/bin/sbatch`). A job pod that has heard no head for 20 s starts one with `slurm-mio start`.
8. `head.py` holds the lock `$DATA/lock` (Kubernetes alone cannot ensure one head), puts back missing state files from
   their `.new` or `.old` copies (without `job_state`, slurmctld would delete every batch script), writes `slurm.conf`,
   copies the job scripts, runs `slurmctld` and restarts it up to 10 times, and closes after `idle_seconds`. Exit 0
   means closed when idle; any other exit (75) makes Kubernetes start a new pod.

## What must stay true

Much of the design is there to cure the faults in `docs/plan.md`, and these points hold it together. A fault that is
found is fixed together with the test that shows it.

- **The broker keeps no state of its own.** What it knows is in the Slurm job. `Extra` holds marks: `tok image course
  class prio share` from `submit.py`, then `gang serial bad restart rq user` from the broker. `AdminComment` holds the message
  for the user, which `squeue` shows as its last column (`SQUEUE_FORMAT2` in `head.py`). The mark is written before the
  gang is made, so a crash between the two repairs itself. A new head carries on where the old one stopped.
- **Pods are deleted only on evidence that their job has ended**, never because a job is missing from an answer: a
  `slurmctld` that is starting can answer "no jobs" without an error. A missing job counts only after `UNKNOWN_WAIT`, and
  only if `scontrol show job ID` says "Invalid job id". A round with a missing answer raises `Away` or `Trouble` and
  decides nothing.
- **A command runs once per token**, however often it is sent. The exit status of `srun` comes over its own stream;
  nothing that the user's program prints is read.
- **Files are written whole or not at all**: a `.new` file, then a rename (`conf.write`, `Request.put`).
- The head reaches its own `slurmctld` by its pod's host name, not by the Service (`local_conf`), or the answer to a
  waiting srun never arrives. Job pods reach it by the Service, an ordinary one with an address of its own; a headless
  one was slower when a head was replaced.
- `SchedulerType=sched/builtin`, not backfill: backfill does not save a start at once, so after a crash the job runs
  twice. Of the five patches in `recipe/patches/`, which only the head has, four make slurmctld save at once, so that a
  crash loses nothing; `0004` changes the reason shown for a job that waits for pods.
- The head's Slurm must be at least as new as the Slurm of every job image: a newer `slurmd` never registers, and
  `node-entry.sh` stops with a message. The patches change nothing in the protocol.
- Job-side scripts are kept in `$DATA/job/VERSION/`, where VERSION is a hash of `job/*` and `client/slurm-mio`. Any edit
  makes a new directory, and `slurm.conf` points to it; running jobs keep theirs.
- `head.py` finds `job/` and `client/slurm-mio` at `../../` from the package, and `Dockerfile.head` copies the same layout
  to `/opt/slurm-mio/`. Keep the layout.
- Up to three versions of the client can be in use at once: on the login node (installed on its own), in the head's
  image, and in `$DATA/job/VERSION/` for job pods. A change to the frame, or to the states of a reply, has to keep
  working with the others. The version in the frame's first line is the only check.

## Paths and files

- The workspace is `/dsmlp/FS/WORKSPACE/home/USER` on the login node and `/home/USER` in pods. Only relative paths mean
  the same in both places. In a pod (`WHERE=pod`) every path is good.
- `$DATA` is `~/.slurm-mio` on the login node and `$HOME/private/.slurm-mio` in pods, the same directory; that this holds
  on `dsmlp-login` is still to be checked. It has `slurm.key`, `slurm.conf`, `state/`, `log/` (`slurmctld.log`,
  `broker.log`, `pods.log`, `slurmd.NODE.log`), `job/VERSION/`, `head.json` (job pods start a lost head from this copy),
  and the files `head`, `workspace` and `closed`, which the client reads. While a file `broker-off` is there, the
  broker does nothing (for tests and repairs).
- `/run/slurm-mio` in the head has `env.json` (there while the head takes commands), `use.lock` (each command holds it
  shared, and closing takes it whole), `used` (its time keeps the head open) and `requests/`.
- `head/slurm_mio/settings.json` has the limits and defaults, with the same values as `launch.sh` in the `launch-sh`
  repository; when a policy changes there, it has to change here. `job_limit.pods` is 1 until jobs of several pods
  (C3). `request_divisor` counts only for pods that share. `gpu_type_class` is a guess. `SLURM_MIO_SETTINGS` names another file; the live checks make one with jq.

## The tests

- `test_client.py` runs the real client and `run.py` through `test/fake/kubectl`, whose `exec` runs
  `python3 -m slurm_mio.run` here, and through fake Slurm commands in `test/fake/slurm/bin`, which write what they were
  asked into `$FAKE`. Faults are ordered in `$FAKE/faults` as words such as `call:cut-request=5000`; the next `exec`
  of that kind (`call`, `control` or `attach`) uses one up. Faults: `ok`, `refuse`, `cut-request=BYTES`,
  `cut-reply=BYTES`, `down=SECONDS`, `new-head=1`, `break=SECONDS`.
- `test_broker.py` drives the `Broker` with a Slurm (modes `up`, `away`, `empty`) and a Kubernetes that live in the file,
  on a clock of its own: `rounds(count, seconds)`.
- The code reads environment variables so that the tests can run it unchanged: `SLURM_MIO_RUN`, `SLURM_PREFIX`,
  `SLURMCTLD_PORT`, `SLURM_MIO_CLIENT_CONF`, `SLURM_MIO_SILENCE`, `SLURM_MIO_LONGEST`, `SLURM_MIO_LARGEST`,
  `START_LIMIT`.
- Tests named for a fault (`Fault1`, `test_2_...`, `test_3_...`, `test_4_...`) use the numbers of `docs/plan.md`: 1 pods
  deleted on an empty answer, 2 `--export` breaks a submission, 3 half a script submitted, 4 `srun` runs twice.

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
  `TOOL: note: ...` from the client and the head, and a sentence that begins with a capital letter in `AdminComment`
  from the broker. Commit subjects are plain sentences, without prefixes.
