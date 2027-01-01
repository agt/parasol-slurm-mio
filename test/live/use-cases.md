# Running the use cases on PARASOL

Instructions for whoever tests a new version on the cluster, a person or an agent. There are 60 cases: 21 common uses of Slurm (U01 to U21), and the 39 examples from
the guides of SDSC (E, T, C and X). Run all of them, and write what happened into a new file, `docs/use-cases.md`.

The question is what a user gets who brings a script from another cluster. So run each script first as it was published, and only then with changes.
The cases ran before, from 21 to 23 December 2026, on older code. "Before" below says what came out then. It is not what has to come out now: `sacct`, `module`, thread counts,
messages at submission and much else are new since. Write down what you see, also where it is worse.

## Limits

- **Change nothing in the code.** A fault that you find goes into the results, not into a fix. The only file that you commit is `docs/use-cases.md`.
- **Use a track of your own**, with a number that is not taken, and leave all other tracks, heads and jobs alone.
- **GPUs:** class `medium` for most cases, `small` where a case says so, and `large` for U04, E08, E09 and E13. At most 4 GPUs at once, in all jobs together. Several GPUs may be used until 15 January 2027 (`docs/plan.md`);
  after that ask Adam first.
- **Class `xlarge`, only on demand:** Galends takes out a lease for each such job. Use it for the job with four pods in "May a job have several pods?", always with `--reservation=on-demand` and `-t 10`, and at most three
  times. Never name a booking, and never use `--reservation=wait`: that could take a booking of somebody's real work.
- **Size:** 8 GB and a few tasks for each job, unless its size is the point of the case. For a size that is too large to run, submit it with `--hold`, note what Slurm says, and cancel it.
- **At most 6 jobs at a time.** The test namespace has a quota of 8 Kubernetes Jobs. If somebody else's jobs fill it, wait.
- **Nothing waits for ever.** Give each job a `-t` of 10 minutes or less, where the case does not need more, and each command a `timeout`. If a job has not started after 15 minutes, note the last column of `squeue`, cancel it, and go on.
- **Install software in a directory of this run**, not in the home directory itself, and keep its caches in `/scratch`. Do not use an account, a licence or a token of anybody.
- If one case takes more than 45 minutes of work, write down how far you came and go on. The rest is worth more.

## Setting up

Work in a pod of the namespace, in a clean checkout of `main` in a worktree of its own. Set `COURSE` as for the tracks before.

```sh
unset BASH_ENV ENV
git fetch --tags origin && git switch -c claude/use-case-results origin/main
W=~/slurm-probes/use-cases-$(date +%F); mkdir -p $W
SLURM_TREE=/opt/slurm-mio/slurm HEAD_IMAGE=ghcr.io/agt/slurm-head:TAG IDLE=3600 \
    test/live/cluster.sh TRACK $W/TRACK
$W/TRACK/run sinfo
```

- `TAG` is the newest tag whose image is published. `cluster.sh` takes `client/`, `head/` and `job/` from the checkout and only Slurm itself from the image. If `git diff TAG origin/main -- recipe` shows a change, say so in the results.
- `$W/TRACK/run COMMAND` runs a command as it is typed in the shell of the head. Several `sbatch` belong into one script: `run bash submit.sh`.
- The settings are those as delivered: a job may have 8 pods, and `medium`, `large` and `xlarge` go through Galends, on demand if the job says nothing. In this run use at most 4 pods, with a GPU in each if the case needs it.
- Two images: the default one, `ghcr.io/ucsd-ets/scipy-ml-notebook:stable`, and `ghcr.io/ucsd-ets/parasol-nvidia-dl:latest` through `--container`, which has CUDA 13 and Open MPI 5. Class `small` needs the default one, `medium` the other.

Scripts and results of the runs before are on the cluster. Copy what you use into `$W`, and do not write into the old directories:

| Where | What |
|---|---|
| `~/slurm-probes/usecases-2026-12-21/`, `~/slurm-probes/usecases-2026-12-22/` | U01 to U21: `t50.md` to `t54.md` and `t56.md` to `t59.md`, with the scripts beside them |
| `~/slurm-probes/sdsc-2026-12-22/published/` | SDSC's scripts, word for word |
| `~/slurm-probes/sdsc-2026-12-22/run/`, `setup/`, `bin/`, `env/`, `hpctr/`, `osu/` | The scripts with changes, the programs that were built for them, and the sources from the tutorial |
| `run/4-interactive/type.py` there | Types lines into an interactive command through a real terminal |

If something is missing, take it from the page that the case links to. `www.sdsc.edu` did not answer from the cluster; the Internet Archive did.

## For each case

1. Run it as published. Note the job number, the state and exit code from `sacct`, and every line that `sbatch`, `srun` or `squeue` said.
2. **Look at the output, not only at the state.** Some of these jobs ended as `COMPLETED` with a wrong result. Each case says what shows that it is right.
3. If it did not work, find the smallest change that a user could make, and run it again. The manual page (`client/slurm-mio.1`) may know the answer: say whether it does.
4. If the message was missing, wrong or misleading, write it down word for word.
5. If it fails and you do not know why, look into `slurmctld.log`, `broker.log` and `pods.log` in `~/private/slurm-probes/TRACK/data/log/`, and run it once more, to see whether it always happens.
6. Write the row of the results at once, before the next case.

Each case gets one of these words:

| Word | When |
|---|---|
| `works` | As published, and the output is right |
| `works with changes` | The user has to change the script or the command. Say what. A model or class of GPU that is replaced by one of PARASOL is a change, too |
| `works with a substitute` | Only with another program than the published one |
| `wrong result` | It ends without an error, but the output is wrong. The worst of all, because nobody notices |
| `fails` | It cannot be made to work, or only with a change to PARASOL or to this project |
| `not run` | Say why |

A case with several parts gets the word of its worst part, and says which part that is.

## Common uses (U01 to U21)

Needs one pod:

| Case | What to run | It is right if | Before |
|---|---|---|---|
| U01 Serial script | One script each in Python and R, with `module load` at its top, once with `set -e`. MATLAB if an image has it | The output is there, and `module` says something useful or nothing | Worked. `module` was "command not found". Rscript only in the default image, MATLAB in none |
| U02 Several threads | `-c 4` with numpy and with PyTorch, and with `--mem-per-cpu` | The programs start 4 threads, and four busy processes in a job with `-c 2` get 2 CPUs | Ran, but with 128 threads |
| U03 One GPU | Training with `--gres=gpu:1`, `--gpus=1`, `-G 1`, `--gpus-per-node=1` and `--gpus-per-task=1`; class `small` with the default image and `medium` with the other. Then each class with the wrong image | One GPU each, and the loss gets smaller. With the wrong image: what the user sees | All five gave one GPU. The wrong image fails, and nothing says so at submission |
| U04 Several GPUs on one node | Lightning's recipe on class `large`: `--ntasks-per-node=2 --gpus=2`, `srun python train.py`, with `devices=2, strategy="ddp"`. The same with `torchrun --standalone --nproc-per-node=2` | Two ranks, each with a GPU of its own | Worked. Lightning is in no image, so it needs a venv |
| U05 Arrays | `-a 0-9%3` with `%A_%a` in `--output`; cancel one element; a merge job with `--dependency=afterok` | At most 3 run at once, and the merge job comes last | Worked |
| U06 Interactive | `srun --pty bash`, `salloc`, `salloc COMMAND`, and one command with a status other than 0; one press of Ctrl-C and two; a program that takes too much memory; Ctrl-Z | The status comes back, and no command hangs | It hung when the memory ran out. Ctrl-Z lost the job after about 10 minutes |
| U07 Several runs in one job | 4 times `srun --exact ... &` and `wait`, without GPUs, and with two GPUs of class `medium` | The steps wait for room, and each sees only its own GPU | Worked. `--mem` for the whole job makes them run one after another |
| U08 MPI on one node | `-n 4` with the image that has Open MPI: `mpirun`, `srun --mpi=pmix` and plain `srun`. Typed in one line, too: `srun --container=IMAGE --mpi=pmix` | 4 ranks of 4, not 4 times rank 0 of 1 | Plain `srun` gave four separate programs and status 0. The typed line failed |
| U09 Server and clients in one job | A model server on one GPU with a small open model, a loop that waits for its port, then some requests | The answers come, and the job ends when the clients are done | Worked |

Needs several pods:

| Case | What to run | It is right if | Before |
|---|---|---|---|
| U10 MPI across nodes | `-N 2 -n 4`: Open MPI with `srun --mpi=pmix`, MPICH with `srun --mpi=pmi2`, `mpirun` for both, plain `srun`. Once with both pods on one machine and once on two, if it comes to that | 4 ranks on 2 hosts | Worked, but Open MPI hung with both pods on one machine without `OMPI_MCA_coll_ucc_enable=0`. MPICH's `mpirun` typed after `salloc -N 2` hung |
| U11 PyTorch on several nodes | `-N 2` with a GPU each: PyTorch's `torchrun` recipe, Accelerate's, and Lightning's with `num_nodes=2` | World size 2, and the loss gets smaller | All three worked |
| U12 Ray and Dask | Ray's Slurm recipe and dask-mpi on 2 pods; dask-jobqueue from the shell of the head, with jobs of one pod | All workers register, and a small task runs on each | Worked. Ray needed `RAY_AUTH_MODE=disabled` |

Workflow tools and patterns:

| Case | What to run | It is right if | Before |
|---|---|---|---|
| U13 Checkpoint and requeue | **a)** A bash script with `--requeue --signal=B:USR1@30` whose trap calls `scontrol requeue`. **b)** Lightning with `SLURMEnvironment(auto_requeue=True)`, `#SBATCH --signal=SIGUSR1@90`, `-t 4` and more epochs than fit, once with `--requeue` and once without | The second run goes on from the checkpoint and does not begin again at epoch 0. Without `--requeue`: what the user sees | a) worked. **b) was never run. Take the most care with it** |
| U14 Pipelines | `--parsable`, `--wait`, `afterok`, `afterany`, `singleton`, from the shell and from a job; one chain whose first job fails | The order is right, and the job behind the failed one is cancelled with a reason | Worked, but the job behind the failed one waited for ever |
| U15 Jobs that submit themselves again | `sbatch` of itself inside the job, three generations | Three jobs in `sacct` | Worked |
| U16 submitit and Hydra | A function, `map_array`, an exception, a job that is cancelled, one that runs out of memory; a Hydra sweep with its submitit launcher; a checkpoint with `slurm_additional_parameters={"requeue": True}` and at least 3 minutes | Each result or error comes back to Python, and no `result()` waits for ever | submitit worked with rc4. Hydra worked, before there was `sacct` |
| U17 Snakemake | Its Slurm plugin as documented, with 4 steps; one that fails, one over its time, one over its memory; an array | It finishes by itself, and names the right reason for each failure | Worked with rc5 |
| U18 Parsl | Its `SlurmProvider` as documented, one block and two workers | The apps return their results. Does it ask `sacct` or `squeue` now? | Worked, without `sacct` |
| U19 Nextflow | The settings from the manual page; 6 tasks; one that fails and one that runs out of memory, with a retry that asks for more | The retry runs with more memory. How long does it take to notice the failure? | Worked with rc5 |
| U20 Server job and client jobs | A model server or MLflow in one job and a client in another; an Optuna study shared by three jobs; a Ray head that a second job joins | The clients reach the server by its host name | Worked for HTTP. Optuna, MLflow and Ray were not named one by one |
| U21 Looking at finished jobs | `sacct`, `seff`, `scontrol show job` and `squeue -t all` for jobs that succeeded, failed, ran out of time or memory and were cancelled, also after the head has closed and started again | State, exit code, time and memory are right | There was no `sacct` |

### May a job have several pods?

Since 1 January a job may have 8 (`job_limit.pods`). What these cases show says whether that stays right, so give it a part of its own in the results. For a class in `galends_classes`
there is little to fear: Galends releases a gang as a whole, and only when there are GPUs for all its pods. In the other classes, and without GPUs, some pods can run while the others find no
room, and the first ones keep their CPUs and GPUs for nothing. The broker gives them all back after 10 minutes (`partial_wait_seconds`) and holds the job after 3 such tries.

- For each job of U10 to U12, E03, T04, C04, X02 and X03: the seconds between the first pod that ran and the last one, from `kubectl get pods`, and whether the broker ever gave a job back.
- One job with `-N 4` and small pods without GPUs, ten times: does it always start, and does `srun hostname` always name four pods?
- PyTorch's `torchrun` recipe of U11 with `-N 4` and one GPU of class `medium` in each pod, once: is the world size 4? If 4 GPUs are not free within 15 minutes, note what `squeue` says, and go on.
- The same recipe through Galends: `-N 4 -p xlarge --gpus-per-node=1 --reservation=on-demand -t 10`, with the image `parasol-nvidia-dl`. Watch the Kubernetes Job (`kubectl get job NAME -o yaml`) and its pods
  every few seconds from the start. While `suspend` is `true` there must be no pods; after that all four must come, and the world size must be 4. Note the time from `sbatch` to the release, the seconds between the
  first pod that ran and the last one, each text in the last column of `squeue`, and the events of the Job. When the job has ended, its Kubernetes Job must be gone. If it waits for more than 15 minutes, or Galends refuses it, note the words, cancel it, and try once with `-N 2`.
- If a job starts only in part: what the user sees in `squeue`, how long the pods wait, and what becomes of the job. Do not fill the cluster to bring this about.

## SDSC's examples

The guides: [Expanse](https://expanse-docs.sdsc.edu/running-jobs), [TSCC](https://www.sdsc.edu/systems/tscc/user_guide.html), [Cosmos](https://www.sdsc.edu/systems/cosmos/user_guide.html)
and the tutorial [Expanse 101](https://hpc-training.sdsc.edu/expanse-101/), whose sources are in [hpctr-examples](https://github.com/sdsc-hpc-training-org/hpctr-examples).
The numbers are those of the scripts in `published/`. X06 is missing because it is the same as E02.
AMBER is licensed, and SDSC's own copy cannot be used here. `bin/amber_on_openmm.py` takes its place, with OpenMM's build for CUDA 12.

### Expanse

| Case | Example | It is right if | Before |
|---|---|---|---|
| E01 | Interactive session, 4 tasks, 8 GB | A prompt in the job's pod, with 4 CPUs | Worked |
| E02 | Interactive session with a GPU, 10 tasks, 96 GB | A CUDA program computes | Worked on class `small`; programs for CUDA 13 need `-p medium` |
| E03 | MPI, 2 nodes with 128 tasks each, `--mem=0`, `srun --mpi=pmi2` | All ranks in one program | `--mem=0` refused; too many CPUs; `--mpi=pmix` needed. Ran with 2 x 4 |
| E04 | OpenMP, 24 threads, 249 GB | 24 threads | Worked with 8 GB |
| E05 | MPI and OpenMP | Ranks and threads as in the comment of the script, but smaller | Refused as printed (2,048 CPUs, a fault of the guide). Ran with 2 x 4 |
| E06 | 8 tasks on a shared node, `srun -n 8` without `--mpi` | 8 ranks of 8 | **`COMPLETED`, but 8 separate programs** |
| E07 | Large memory, 128 tasks, 2 TB | The message for the printed size; a run with 4 tasks and 16 GB | Refused as printed |
| E08 | AMBER on 4 GPUs | Energy and speed on 4 GPUs of class `large`. If none are free within 15 minutes, use 2 and say so | Ran only on `xlarge`, with OpenMM |
| E09 | AMBER on shared GPUs | The same on 2 GPUs of class `large` | Ran with OpenMM |
| E10 | `--constraint=` `exclusive`, `persistenceoff`, `lustre`, and all three | What the user is told | Refused: "Invalid feature specification" |
| E11 | `--no-requeue` | The job runs | Worked |
| E12 | `--dependency=afterok` | The second job waits. After a failure see U14 | Worked |
| E13 | `--gpus=h100:1` (Expanse AI) | What the user is told while it waits. Then with `--gpus=1 -p large` | Waited for ever |
| E14 | PyTorch sample under `/cm/shared/examples` | Look whether it is published by now | Not run: only on Expanse |

### TSCC

| Case | Example | It is right if | Before |
|---|---|---|---|
| T01 | Header of a batch script | It runs | Needs `--qos` for `--QOS`, a fault of the guide |
| T02 | Interactive job on `hotel` | A prompt | Worked |
| T03 | `srun --overlap -n 8` inside it | 8 ranks of 8 | 8 separate programs without `--mpi=pmix` |
| T04 | Two nodes, interactive: `-n 2 -c 60`, `-n 128`, `-n 129` | The first runs. What does the user see for the others? They must not hang without a word | `-n 128` waited for ever, `-n 129` was held |
| T05 | Python hello on `hotel` | The output | Worked |
| T06 | TensorFlow with `singularity exec` | A matrix product on the GPU, with `--container`: `tensorflow/tensorflow:2.17.0-gpu` on `small`, `nvcr.io/nvidia/tensorflow:25.02-tf2-py3` on `medium`, and 2.9.1-gpu, which has an older Ubuntu | The first two worked. The pod of 2.9.1-gpu did not start |
| T07 | OpenMP pi, 8 threads | Pi, with 8 threads | Three faults of the guide |
| T08 | AMBER on a GPU, `srun --mpi=pmi2` | Energy and speed on class `medium` | Ran with OpenMM |
| T09 | `squeue`, `sinfo`, `scancel`, `scontrol show job`, `top` | Each says something true | Worked |
| T10 | `sacct` and `sacctmgr` | `sacct` answers as the guide shows. What does `sacctmgr` say? | Both failed |

### Cosmos

| Case | Example | It is right if | Before |
|---|---|---|---|
| C01 | Interactive, `--exclusive` | What the job gets, and whether the user is told that it is not a whole node | 1 CPU, 2 GB, and no word |
| C02 | Basic job | The output | Worked |
| C03 | vLLM with Singularity on AMD GPUs | The benchmark with `--container=vllm/vllm-openai` and a small open model, on `medium` | Ran with Qwen2.5-0.5B |
| C04 | OSU latency and bandwidth, 2 nodes | Two ranks on two pods, and the numbers | Needs `--mpi=pmix`. About 70 µs, 250 MB/s |
| C05 | `--res=tpx` | What the user is told, for `--reservation=tpx`, too | Refused as ambiguous |

### Expanse 101

| Case | Example | It is right if | Before |
|---|---|---|---|
| X00 | First batch script | It runs | Text pasted into `--output`, a fault of the page |
| X01 | Environment check | User, host and environment are right | `whoami` said 108 |
| X02 | MPI hello, 3 nodes, `srun --mpi=pmi2 -n 12` | 12 ranks of 12, with two pods on one machine, too | **`COMPLETED`, but 12 separate programs.** With `--mpi=pmix` it hung without `OMPI_MCA_coll_ucc_enable=0` |
| X03 | MPI in a `salloc` of 2 nodes x 4 | 8 ranks with `srun --mpi=pmix` and with `mpirun` | Worked with that variable |
| X04 | OpenMP hello, 16 threads | 16 threads | Worked |
| X05 | MPI and OpenMP, `-B 2:16:1` | What the user is told; then 2 x 4 without `-B` | Refused |
| X07 | Matrix product with MKL, 128 tasks | The message for the printed size; then 4 tasks | Waited for ever |
| X08 | CUDA hello, 377 GB | The output from the GPU, on `medium` | The page lacks the last line of the script |
| X09 | CUDA vector addition | All elements match, on `small` and on `medium` | **On `small`: "1044480 elements do not match", and `COMPLETED`** |
| X10 | Laplace solver with OpenACC | The residuals of the page, with NVIDIA's HPC image on `medium` | Worked after a typing fault was cured |

## The results

`docs/use-cases.md` has these parts, in the style of `docs/plan.md`: short, plain sentences, lines of up to about 200 characters.

1. **The answer, in one paragraph**: how many of the 60 cases have each word, and what stops most of the others.
2. **What was tested**: the date, the commit of `main`, the tag of the image, the settings that differ from those delivered, and the classes of GPU.
3. **Faults**, the worst first: `wrong result`, then jobs or commands that hang, then lost work, then misleading messages. For each: the case, what the user does, what happens, what should happen,
   how often it happened (`3 of 3`), and the place in the code if you know it. Say when a cause is only a guess.
4. **What has changed since December 23**: better, and worse.
5. **May a job have several pods?** The numbers from the section with that name, and what they speak for.
6. **All 60 cases**, in the four groups of this file, as tables with the columns *Case*, *Result* (one of the words above), *What a user has to change*, and *What happened*, with the job number.
7. **What was not run**, and why.

Give the numbers that you measured, and none that you did not. Leave out tokens, the names of other users, and the names of machines, unless a fault depends on the machine.
Scripts and outputs stay in `$W`; name that directory in part 2.

Commit after each group and push the branch, so that nothing is lost if you are stopped:

```sh
git add docs/use-cases.md && git commit -m "What the use cases do on PARASOL" && git push -u origin claude/use-case-results
```

At the end run `test/live/remove.sh TRACK`, which deletes the data of the track. Copy its `log/` and `jobs.db` to `$W` first. Check that no pod or job of the track is left. Then tell Adam the paragraph of part 1,
the three worst faults, and the name of the branch. If you cannot open a pull request, say so.
