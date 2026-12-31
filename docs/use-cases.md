# What the use cases do on PARASOL

**The answer.** Of the 60 cases 25 work as published, 19 work with a change that a user can make, and 4 work with another program in place of the published one. 7 give a wrong result, 4
fail, and 1 was not run. A case has the word of its worst part, so most of the 11 bad ones have parts that work. What stops most of them is one thing: `srun` without the right `--mpi`
starts N separate programs in place of one MPI job, and the job ends as `COMPLETED`. That is behind 5 of the 7 wrong results (U08, U10, E06, T03, X02), and a default of `--mpi=pmix`
would cure or at least show it. The other two wrong results (T06, X09) are GPU programs that do not fit the driver or the GPU, and hide it. The four failures are Ctrl-Z in an `srun`
(U06), and three things that PARASOL does not have: `--constraint`, `sacctmgr`, `--res=tpx`. Class `large` cannot be used at all at the moment: the jobs wait without end.

## What was tested

- 31 December 2026, `main` at b34211e, with the image `ghcr.io/agt/slurm-head:26.11.1-rc6`. `recipe/` did not change between that tag and this commit.
- A bare-pod head from `test/live/cluster.sh`, on a track of its own. Different from the settings as delivered: `job_limit.pods` is 4, `galends_classes` is `["xlarge"]`, the head stays
  for an hour, and a job whose `srun` is gone ends after 30 seconds (`inactive_seconds`, delivered: 300).
- GPUs: `small` (GTX 1080 Ti), `medium` (slices of 24 GB of RTX PRO 6000), `xlarge` once, on demand. `large` was asked for, and never given.
- Jobs 1000 to 1315. Images: the default one (PyTorch 2, CUDA 12), and `ghcr.io/ucsd-ets/parasol-nvidia-dl:latest` (CUDA 13, Open MPI 5), called the deep learning image below.
- Scripts and outputs are in `~/slurm-probes/use-cases-2026-12-31/`.

## Faults, the worst first

### Wrong results that nobody notices

1. **Plain `srun` splits an MPI program** (U08, U10, E06, T03; X02 with Open MPI and the printed `--mpi=pmi2`). Each task says "rank 0 of 1", the job is `COMPLETED`, the exit code is 0,
   and there is no message. Every time, in 11 jobs, with Open MPI and MPICH. `head/slurm_mio/conf.py` writes no `MpiDefault`, and the manual page does not have the word `--mpi`. I tried
   a default through `SLURM_MPI_TYPE=pmix`: Open MPI is right with plain `srun` (1313), programs without MPI run as before, and MPICH stops with "Runtime environment uses unsupported
   PMI version PMIx" (1314) instead of a wrong result. MPICH needs `--mpi=pmi2` (1315). So `MpiDefault=pmix` looks right, with a paragraph in the manual page. A script that says
   `--mpi=pmi2` and runs Open MPI stays wrong.
2. **GPU programs that do not fit, and hide it** (X09, T06). A program compiled for CUDA 13 does nothing on the GTX 1080 Ti of `small`, and SDSC's example ends with exit code 0, 3 of 3
   (1291, 1296, 1303). TensorFlow 2.17 computes on the CPU on one of the two machines of `small`, 2 of 2 there, and on the GPU on the other, 1 of 1. The first has driver 535, the second
   580. Neither is a fault of this project. But `sbatch` knows the class and the image, and says nothing. The same driver on both machines would cure T06.

### Jobs and commands that hang

3. **Class `large` waits without end** (U04, E08, E09, E13). 2 of 2 jobs waited 15 minutes, until I cancelled them (1027, 1028). Its machines have the taint
   `gpu-class-reservation=large`, so only Galends lets pods in. But `large` is not in `galends_classes`; as delivered that list is empty. The user reads "Waiting for free GPUs: no
   machine of class large has 2 free now", which is not the reason, and at other times "0/42 nodes are available", with "untolerated taint(s)". Until the class is in the list, `sbatch
   -p large` should be refused with a reason. As delivered, `xlarge` has to be in the same state; that is a guess.
4. **Open MPI hangs if two pods of a job are on one machine** (U10, C04, X02). 6 of 6, until the time limit or `scancel` (1079, 1093, 1095, 1278, 1279, 1301), with `srun --mpi=pmix` and
   with `mpirun`. The output has "TL_SHM ERROR Child failed to attach to shmseg". With `export OMPI_MCA_coll_ucc_enable=0` it was right each time. Nobody has to ask for it: 8 of 46 jobs
   with two pods and no class came to one machine by themselves. The deep learning image sets `OMPI_MCA_coll_hcoll_enable=0` already. The scripts in `job/` could add this one.
5. **Several GPUs of class `medium`: Slurm refuses the pods** (E08). "Slurm rejects the pods: gres/gpu count reported lower than configured (3 < 4)". With 4 GPUs 3 of 3 pods, and then
   the job was held (1246). With 2 GPUs 1 of 7, and the second try went well (1248). `medium` has slices of GPUs now, and two slices of one card have the same `/dev/nvidia1`.
   `job/node-entry.sh:39` counts these files, so it finds too few. It should count what `nvidia-smi -L` lists.
6. **MPICH's `mpirun`, typed after `salloc -N 2`, hangs** (U10), 1 of 1, until I stopped it after 90 seconds: "unable to get host address for probe-t108-head" (1092). `srun --mpi=pmi2`
   is right there.

### Lost work

7. **Ctrl-Z in an `srun` loses the job** (U06), 1 of 1 (1073). As in any Slurm, it stops `srun`, not the job. Then `inactive_seconds` ends the job, here after 30 seconds, as delivered
   after 300. The message is "DUE TO TIME LIMIT", though the limit was far away. It should say that `srun` did not answer.
8. **Rare: a step cannot find the second pod** (U10), 1 of 76 jobs with several pods (1094). "_fwd_tree_get_addr: can't find address for host ...-1, check slurm.conf". The first step
   was killed with status 244, and the job went on with the next one. A guess: the name of the second pod was not in the cluster's DNS yet. `job/task-prolog.sh` waits for the names, but
   runs too late for this.

### An error without a cause, and misleading messages

9. **`srun --mpi=pmix` fails after `salloc --container=IMAGE`, and with `srun --container=IMAGE`** (U08, X03). "task 0 launch failed: Unspecified error", 4 of 4 typed lines and 4 of 4
   sessions of `salloc`. The cause: Slurm puts the option into `SRUN_CONTAINER`, so each step asks for a container of Slurm's own kind. That the PMIx plugin cannot start a task in one is a guess, the rest is tested.
   `head/slurm_mio/job_submit.lua:109` takes the option away from the job, but not from its steps. After `unset SRUN_CONTAINER` the same line is right (1311).
10. **`--gpus=h100:1`** (E13): "0/42 nodes are available: 15 node(s) were unschedulable, 22 node(s) had untolerated taint(s), 5 node(s) didn't match Pod's node affinity/selector". It
   should say that no machine with an H100 is to be had.
11. **`--constraint=`** (E10): "Invalid feature specification", and nothing about PARASOL. A partition that does not exist is ignored with a note, and a constraint could be, too.
12. **`sacctmgr` and `sreport`** (T10): "You are not running a supported accounting_storage plugin". It should say that no account is needed here.
13. **`--exclusive`** (C01): 1 CPU and 2 GB, and no word about it.
14. **A checkpoint without `--requeue`** (U13, U16): "Requested operation is presently disabled for job 1136". The manual page has the answer for submitit, and it is the same for
   Lightning.
15. **"Batch job submission failed: Unspecified error"** is the last line after each refusal of ours (E03, C05). The good reason stands above it.
16. **Out of memory** is `NODE_FAIL` in `squeue` and `scontrol` (U21). The manual page says so, and the last column has the right reason, but with a limit that is 100 MB higher than
   what the user asked for.

## What has changed since December 23

Better:

- An interactive job that runs out of memory gives the prompt back, with a reason. It hung before (U06).
- There is `sacct` and `seff`, and they were right in all cases that I looked at, also after the head had started again (U21, T10). Snakemake, Parsl and submitit use `sacct`.
- `module load` does not fail any more. It says what the image has, and which image has the rest (U01, E03, T05, T06).
- Threads follow `-c`. There were 128 of them (U02).
- The job behind a failed one is cancelled with `DependencyNeverSatisfied`. It waited for ever (U14).
- Jobs that are too large are refused at once, with the number and the limit. They waited for ever or were held (T04).
- `whoami` says the user's name (X01).
- Lightning goes on from its checkpoint, twice in one job. That had never been tried (U13).
- The pod of TensorFlow 2.9.1 starts (T06).

Worse, and by the look of it all from changes of the cluster, not of this project:

- Class `large` is closed to jobs without Galends (U04, E09).
- Class `medium` has slices, so jobs with several GPUs can be refused (E08).
- TensorFlow 2.17 on `small` depends on the machine (T06).
- Ray wants a token now (U12, U20).

As before: plain `srun` with MPI, Open MPI with two pods on one machine, Ctrl-Z, MPICH's `mpirun` after `salloc`, the typed `srun --container=IMAGE --mpi=pmix`, `--constraint`, and
`sacctmgr`.

## May a job have several pods?

| Jobs | How many | Seconds between the first pod that ran and the last | Longest time from the first pod's creation to the last pod that ran |
|---|---|---|---|
| U10, MPI | 10 | 2 to 10 | 14 |
| U11, PyTorch | 5 | 2 to 4 | 11 |
| U12, Ray and Dask | 4 | 2 to 4 | 7 |
| E03 | 2 | 3 and 4 | 8 |
| T04, 60 CPUs in each pod | 1 | 2 | 6 |
| C04 | 8 | 2 to 6 | 11 |
| X02, 3 pods | 6 | 3 to 9 | 12 |
| X03 | 2 | 2 and 3 | 7 |
| `-N 4` without GPUs | 10 | 5 to 7 | 11 |
| `torchrun -N 4`, `medium` | 1 | 7 | 15 |
| `torchrun -N 4`, `xlarge` through Galends | 1 | 3 | 9 |

- With the 26 other jobs of several pods that I ran, 76 in all. The broker never gave one back because some of its pods found no room, and no job started only in part. The only jobs
  that it gave back, but for those that asked for a requeue, had one pod (1246, 1248).
- `-N 4` without GPUs, ten times: it always started, and `srun hostname` always named four pods (1099 to 1108).
- `torchrun` with `-N 4` on `medium`: world size 4 (1109).
- The same through Galends (1110): released 2 seconds after `sbatch`, with a lease of 20 minutes for `-t 10`. The first pod was made 3 seconds later, and none before. All four ran 15
  seconds after `sbatch`. World size 4. `squeue` said only "Pods starting: 0 of 4 ready". The events of the Job were Suspended, JobAdmitted, SuccessfulCreate, Resumed. After the end its
  Kubernetes Job was gone.
- I did not see a start in part, so I cannot say what the user reads then. The cluster had room on that day.

This speaks for more than one pod: starts were quick and complete, with and without Galends. For a class in `galends_classes` I see nothing against it. For the rest two things should
come first. The first is the MPI default and the variable for Open MPI (faults 1 and 4), because each user of several pods will meet them. The second is a test on a full cluster, which
this was not.

## All 60 cases

### Common uses, one pod

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| U01 Serial script | `works` | Nothing. For MATLAB there is no image | Python and R ran, also with `set -e` (1002 to 1005). `module load R/4.3.1`: "note: R/4.3.1: this image has R 4.3.3". In the image without R: "error: R/4.3.1: this image does not have it", the image that has it, and the option for it (1006). MATLAB: "no other image is known here that has it" (1007) |
| U02 Several threads | `works` | Nothing | numpy and PyTorch start 4 threads with `-c 4` and `--mem-per-cpu=2G`, in the script and in `srun`, in both images (1010, 1011). Four busy processes with `-c 2` got 2.00 CPUs (1012) |
| U03 One GPU | `works with changes` | The class and, for `medium`, the image. `--gpus-per-task=1` needs `-n 1`, as with any Slurm | One GPU each, and the loss went from 62.6 to 0.004 (`small`: 1013 to 1016, 1021) and from 69.7 to 0.004 (`medium`: 1017, 1018, 1022). `--gpus-per-task=1` alone: "used without either --gpus or -n/--ntasks is not allowed". The wrong image ends as `FAILED` with "no kernel image is available for execution on the device" (1019, 1020). Nothing is said at submission |
| U04 Several GPUs on one node | `works with changes` | Another class than `large`, and a venv for Lightning | On `large` both jobs waited for 15 minutes and were cancelled (1027, 1028): see the faults. On `small` and on two slices of `medium` there were two ranks with a GPU each and the same falling loss, with Lightning (1076, 1066) and with `torchrun` (1077, 1068) |
| U05 Arrays | `works` | Nothing | Never more than 3 ran at once. The merge job started 7 seconds after the last element and found 10 files (1029, 1030). A cancelled element does not disturb the others (1040). The merge job behind such an array is cancelled (1044, 1045) |
| U06 Interactive | `fails` | Do not press Ctrl-Z in an `srun` | The part that fails is Ctrl-Z: `TIMEOUT` after 90 seconds, see the faults (1073). All else is right: the status comes back from `srun --pty bash` (7), `salloc` (5), `salloc COMMAND` (9) and `srun` (3). One Ctrl-C shows the state, two within a second end the job and the program's handler runs (1070). Out of memory: "Out of memory: the job used more than its 612Mi", and the prompt comes back, with `srun`, `srun --pty bash` and `salloc` (1071, 1069, 1072) |
| U07 Several runs in one job | `works` | Nothing. `--mem-per-cpu` instead of `--mem`, or the runs go one after another | 4 runs of 5 s took 5 s with 4 CPUs (1023), 10 s with 2 (1025) and 20 s with `--mem` for the whole job (1024). With two GPUs each run had one in `CUDA_VISIBLE_DEVICES`, but `nvidia-smi` shows both (1026) |
| U08 MPI on one node | `wrong result` | `--mpi=pmix` with each `srun`, and `salloc` or a script instead of the typed line | The part that is wrong is plain `srun`: four times "rank 0/1", `COMPLETED`, status 0 (1051, 1054). `mpirun` and `srun --mpi=pmix` in a script are right (1051), also in `salloc --container=IMAGE` (1057). Typed `srun --container=IMAGE --mpi=pmix` fails: "task 0 launch failed: Unspecified error", 4 of 4 (1050, 1055, 1056, 1059). The cause is in the faults above |
| U09 Server and clients in one job | `works` | Nothing | vLLM with Qwen2.5-0.5B on `medium`. The server answered after 64 s, three answers came, and the job ended by itself (1053) |

### Common uses, several pods

All of these need several pods, so `job_limit.pods` above 1.

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| U10 MPI across nodes | `wrong result` | `--mpi=pmix` (Open MPI) or `--mpi=pmi2` (MPICH) with each `srun`, and `export OMPI_MCA_coll_ucc_enable=0` for Open MPI | Plain `srun` is the part that is wrong: "rank 0/1" from each task, `COMPLETED` (1078, 1080, 1089, 1090). `srun --mpi=pmix`, `mpirun` and MPICH's `--mpi=pmi2` give 4 ranks on 2 hosts (1078, 1080). With both pods on one machine Open MPI hangs, 3 of 3, in `srun` and in `mpirun` (1079, 1093, 1095); with the variable it runs (1094, 1096). MPICH's `mpirun` typed after `salloc -N 2` hung until I stopped it after 90 s: "unable to get host address for probe-t108-head" (1092) |
| U11 PyTorch on several nodes | `works with changes` | Class, image and a venv. Accelerate with one GPU in each pod needs `--multi_gpu` and `--machine_rank` | World size 2 and a falling loss with `torchrun` (1084) and Lightning (1086). Accelerate's script with one GPU for each node ran as two separate trainings, "rank 0/1", and ended as `COMPLETED` (1085). That is Accelerate's own rule: it goes distributed by itself only if it sees more than one GPU on a machine. With two GPUs in each pod it stops without `--machine_rank` (1133). With both options it is right (1098) |
| U12 Ray and Dask | `works with changes` | `export RAY_AUTH_MODE=disabled` for Ray | Ray without the variable: "Token authentication is enabled on this client, but it has no token" (1081). With it 2 nodes and tasks on both (1082). dask-mpi: 2 workers, with `mpirun` and with `srun --mpi=pmix`, and errors only while it ends (1083, 1097). dask-jobqueue from the shell of the head: 2 workers after 14 s, and no job left after it closed (1115, 1116) |

### Common uses, workflow tools and finished jobs

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| U13 Checkpoint and requeue | `works` | Nothing. Without `--requeue` the job ends at its limit, so a user must give it | a) Three runs, each went on at the step where the one before stopped (1134). b) Lightning, 30 epochs: the second run began at epoch 10, the third at 21, and it ended as `COMPLETED` (1135; 1137 without append, so its file holds only the last run). Without `--requeue` Lightning writes its checkpoint, says "Requested operation is presently disabled for job 1136" and "Requeuing SLURM job 1136 failed with error code 1", works on, and ends as `TIMEOUT` (1136). Nothing names `--requeue` |
| U14 Pipelines | `works` | Nothing | pre, train (exit 3), eval, clean: eval was cancelled at once, clean ran (1138 to 1141). The same from a job (1142 to 1145), where `sbatch --wait` gave the exit code 4. Three `singleton` jobs ran one after the other (1146 to 1148) |
| U15 Jobs that submit themselves again | `works` | Nothing | Three generations, 10 s apart (1149 to 1151) |
| U16 submitit and Hydra | `works` | `slurm_additional_parameters={"requeue": True}` for a checkpoint, as the manual page says | Result after 13 s, `map_array` of 4 after 18 s, the exception came back (1156 to 1161). Cancelled and out of memory: `done()` within 10 s (1153, 1155). Checkpoint: went on in a second run (1154); without the option `FailedJobError` at the first signal (1152). Hydra: three values, exit 0 (1162). `job.state` may still say PENDING when the result is there |
| U17 Snakemake | `works` | Nothing | 4 steps and a sum, 131 s (1172 to 1181). As an array with `--slurm-array-jobs=all`, 122 s (1182 to 1186). It names `OUT_OF_MEMORY`, `FAILED` and `TIMEOUT`, and the retries with more memory and time worked (1165 to 1171). Its efficiency report has 0 MB for the job that ran out of memory |
| U18 Parsl | `works` | Nothing | Six results after 48 s, a bash app and an exception (1169). It asks `sacct` now, not `squeue` |
| U19 Nextflow | `works` | `nextflow.config` from the manual page | Seven tasks, four in an array, right sum, 119 s. The failing workflow: exit 3 and the time limit (140) were named, and the retry had 4 min. Out of memory was noticed 3 min 19 s after the submission as "terminated for an unknown reason", then the retry with 3 GB worked (1178, 1187). The task itself had ended after some seconds |
| U20 Server job and client jobs | `works with changes` | A token for Ray, or `RAY_AUTH_MODE=disabled` | MLflow server and client, by host name (1189, 1191). One Optuna study, three jobs, 24 trials (1192). Ray stopped at once: "Token authentication is enabled but no authentication token was found" (1188). With a token file that both jobs read, 4 CPUs on 2 hosts (1204, 1205). That is Ray's own new rule. Switched off, any other pod of the cluster that reaches the port can run code as the user |
| U21 Looking at finished jobs | `works` | Nothing | State, exit code, time and memory are right for jobs that succeeded, failed, ran out of time or memory, or were cancelled (1206 to 1211), and word for word the same after I had removed the pod of the head and it had started again. Out of memory: `sacct` and `seff` say `OUT_OF_MEMORY`, `squeue` and `scontrol` say `NODE_FAIL`, with the right comment. The manual page knows that. The comment speaks of "400Mi" for `--mem=300M` |

### SDSC: Expanse

`<<project*>>` stayed in the account line, and names of partitions stayed as printed; both are accepted. `module` is a command of ours by now. For `mvapich2` it says
"this image does not have it", and names the image that has Open MPI. I took MPICH 5, which speaks PMI-2 like MVAPICH2, and Open MPI from the deep learning image.
I submitted the printed sizes only with `--hold`, and ran smaller ones.


| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| E01 Interactive session | `works` | Nothing | A prompt after some seconds, 4 tasks, 4 CPUs in the control group (1239, 1245). `nproc` says 1, because it follows `OMP_NUM_THREADS`, and that is 1 for each task. Four lines "groups: cannot find name for group ID" before the prompt |
| E02 Interactive session with a GPU | `works` | Nothing | With 4 tasks and 8 GB instead of 10 and 96 GB: a GTX 1080 Ti of class `small` computes with the default image's PyTorch (1243) |
| E03 MPI on 2 nodes | `works with changes` | `--mem=8G` instead of `--mem=0`, fewer tasks. With MPICH the printed `--mpi=pmi2` stays; with Open MPI it is `--mpi=pmix` | As printed it is refused, with a good reason: "--mem=0 (all the memory of a node) means nothing here: a pod is made as large as the job asks. Say how much the job needs". But the last line is "Batch job submission failed: Unspecified error". With 2 x 4: 8 ranks of 8 with MPICH (1228) and Open MPI (1229) |
| E04 OpenMP | `works` | Nothing. With 8 GB instead of 249 GB here | 24 threads (1230). The printed size was accepted on hold (1215) |
| E05 MPI and OpenMP | `works with changes` | Fewer tasks, and no `-genv` of Intel MPI | The printed size, 128 x 16 = 2,048 CPUs, is accepted without a word while it is on hold (1216). By the code, and as T04 shows for 129 CPUs, it is then cancelled with "Refused: it asks for 2048 CPUs in one pod, and the limit is 128". With 2 x 4: 2 ranks of 2 with 4 threads each, with `mpirun` (1231) and with `srun --mpi=pmix` (1232). `module load intel-mpi` says that Open MPI takes its place |
| E06 Shared node, 8 tasks | `wrong result` | `--mpi=pmi2` for MPICH, `--mpi=pmix` for Open MPI | As printed, without `--mpi`: eight times "Number of MPI tasks is: 1", `COMPLETED`, exit code 0, no message. With MPICH (1233) and with Open MPI (1234). With the option 8 of 8 (1235, 1236) |
| E07 Large memory | `works with changes` | `#!/bin/bash` in the first line, and less than 640 GB | Without that line: "This does not look like a batch script". The printed example is only the header. By the code 2 TB are cancelled with "Refused: it asks for 2055638 MB of memory in one pod, and the limit is 655360". With 4 tasks and 16 GB it ran (1237) |
| E08 AMBER on 4 GPUs | `works with a substitute` | OpenMM for AMBER, and class `small` instead of `large` | On `medium` Slurm refused the pods, 3 of 3: "Slurm rejects the pods: gres/gpu count reported lower than configured (3 < 4)", and the job was held (1246). See the faults. `large` cannot be used at all, see U04. On four GTX 1080 Ti: 478 ns/day, energy steady (1254) |
| E09 AMBER on shared GPUs | `works with a substitute` | OpenMM for AMBER, and class `medium` instead of `large` | Two slices: 582 ns/day, energy steady (1253) |
| E10 `--constraint=` | `fails` | Leave the line out | All four forms: "Batch job submission failed: Invalid feature specification". Nothing says that PARASOL has no features, as it does for partitions |
| E11 `--no-requeue` | `works` | Nothing | Ran, `Requeue=0` (1238) |
| E12 `--dependency=afterok` | `works` | Nothing | The second job started 9 s after the end of the first (1240, 1241) |
| E13 `--gpus=h100:1` | `works with changes` | `--gpus=1 -p medium` | It waits, and the user reads only "Waiting for Kubernetes: 0/42 nodes are available: 15 node(s) were unschedulable, 22 node(s) had untolerated taint(s), 5 node(s) didn't match Pod's node affinity/selector" (1242, cancelled after 5 minutes). Nothing says that there is no H100 to be had. With `-p medium` it started at once (1244); `-p large` waits without end, see U04 |
| E14 PyTorch sample | `not run` | | Still only under `/cm/shared/examples` on Expanse. The guide and SDSC's public repositories do not have it |

### SDSC: TSCC

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| T01 Header of a batch script | `works with changes` | `--qos` for `--QOS`, a fault of the guide | "unrecognized option '--QOS=hotel'". With small letters it ran; the QOS is ignored without a word (1255) |
| T02 Interactive job on `hotel` | `works` | Nothing | A prompt (1266) |
| T03 `srun --overlap -n 8` inside it | `wrong result` | `--ntasks-per-node=8` for the session, a fault of the guide, and `--mpi=pmi2` (MPICH) or `--mpi=pmix` (Open MPI) | In the session of T02: "More processors requested than permitted". With 8 tasks, plain `srun` gives eight times "Number of MPI tasks is: 1". With `--mpi=pmi2` 8 of 8 (1267). Without `--overlap` it waits, as the guide says |
| T04 Two nodes, interactive | `works` | Nothing for the first | I gave `--mem=4G`. `-n 2 -c 60`: a prompt, 60 CPUs in each of two pods (1268). The other two end at once with a reason. `-n 128`: "Refused: it takes 128 CPUs, your Slurm itself takes 0.5, and your quota is 128" (1269). `-n 129`: "Refused: it asks for 130 CPUs for one job, and the limit is 128" (1270) |
| T05 Python hello | `works` | Nothing | "Hello, World!", and "python/3.8: this image has python3 3.11.9" (1256) |
| T06 TensorFlow with Singularity | `wrong result` | `--container=` instead of `singularity exec`, and an image that fits the driver | As printed: "singularity: command not found", and `module` names the way: "let the whole job run in it: sbatch --container=IMAGE" (1257). On the GPU: 2.9.1-gpu on `small` (1264), NVIDIA's image on `medium` (1260), 2.17.0-gpu on one of the two machines of `small` (1262). The part that is wrong: on the other machine 2.17.0-gpu computed on the CPU, 2 of 2, and ended as `COMPLETED` (1258, 1263). In its output: "forward compatibility was attempted on non supported HW". That machine has driver 535, the other 580 |
| T07 OpenMP pi | `works with changes` | `#!`, the job's name on a line of its own, `--account` for `--allocation`. All three are faults of the guide | 8 threads, pi = 3.1368 (1259) |
| T08 AMBER on a GPU | `works with a substitute` | OpenMM for AMBER, class `medium` | 1,048 ns/day on one slice, energy steady; `--mpi=pmi2` may stay (1265) |
| T09 Commands for jobs | `works` | Nothing. `squeue -w` with TSCC's nodes and `sinfo -p hotel` find nothing | `squeue` with all options and with `SQUEUE_FORMAT2`, `sinfo`, `scancel`, `scontrol show job` and `show partitions`, `top` in a running job (1272) |
| T10 `sacct` and `sacctmgr` | `fails` | Leave `sacctmgr` and `sreport` out | `sacct` answers as the guide shows. `sacctmgr` and `sreport`, in all five forms: "You are not running a supported accounting_storage plugin. Only 'accounting_storage/slurmdbd' is supported". Nothing says that PARASOL needs no account |

### SDSC: Cosmos

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| C01 Interactive, `--exclusive` | `works with changes` | `-c` and `--mem`, for more than one CPU | A prompt, but 1 CPU and 2 GB, and nothing says so (1274). `scontrol` even shows `Exclusive=NODE` |
| C02 Basic job | `works` | Nothing | "Hello world" (1275) |
| C03 vLLM benchmark | `works with a substitute` | `--container=vllm/vllm-openai`, NVIDIA instead of AMD, vLLM's own benchmark, and an open model | As printed "singularity: command not found", with the same advice as in T06 (1276). Qwen2.5-0.5B on one slice of `medium`: 113 requests/s, 29,015 tokens/s (1281) |
| C04 OSU, 2 nodes | `works with changes` | `--mpi=pmix`, and `export OMPI_MCA_coll_ucc_enable=0` | As printed: "This test requires exactly two processes" (1277). With `--mpi=pmix` between two machines 72 to 83 µs, and about 250 MB/s (1304 to 1306; 1304 reached its time limit in the last lines). Both pods on one machine: hung until the time limit, 2 of 2 (1278, 1279), the first of them without any wish for a machine. With the variable 11 µs and 2,577 MB/s (1280) |
| C05 `--res=tpx` | `fails` | Leave the line out | "option '--res=tpx' is ambiguous; possibilities: '--resources' '--reservation' '--resv-ports'". With `--reservation=tpx`: "say res-42 for the GPU booking of that number, on-demand to run without one, or wait for whichever of your bookings fits". That is clear |

### SDSC: Expanse 101

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| X00 First batch script | `works with changes` | Take "Simple Hello (GPU-CUDA)" out of the line `--output`, a fault of the page | "Invalid directive found in batch script: Hello". Then it ran (1282) |
| X01 Environment check | `works` | Nothing | Host, directory, 163 variables, and `whoami` says the user's name now (1283). `expanse-client` is not here |
| X02 MPI hello, 3 nodes | `wrong result` | MPICH: nothing. Open MPI: `--mpi=pmix`, and the variable of C04 | With 3 x 4 tasks. With Open MPI, which the script loads, `--mpi=pmi2` gives 12 separate programs, `COMPLETED`, no message (1286). With MPICH 12 of 12 as printed, also with all pods on one machine (1284, 1285). Open MPI with `--mpi=pmix`: 12 of 12 on several machines (1287), hung until the time limit with the three pods on one (1301), right with the variable (1302) |
| X03 MPI in a `salloc` | `works with changes` | `--mpi=pmix`, and first `unset SRUN_CONTAINER`, which nobody can know. Or `mpirun` | `mpirun` 8 of 8. `srun --mpi=pmi2` 8 separate programs. `srun --mpi=pmix` in the shell after `salloc --container=IMAGE`: "task 0 launch failed: Unspecified error", 4 of 4 sessions (1298, 1308, 1309, 1311). After `unset SRUN_CONTAINER` 8 of 8 (1311) |
| X04 OpenMP hello | `works` | Nothing. With 4 GB instead of 32 GB here | 16 threads (1288) |
| X05 MPI and OpenMP, `-B 2:16:1` | `works with changes` | Leave `-B` and Intel's `-genv` out | On hold it is accepted (1299). Not on hold, also as small as `-B 2:2:1`: "Socket, core and/or thread specification can not be satisfied", "Requested node configuration is not available". Without `-B` 2 ranks x 4 threads (1300) |
| X07 Matrix product with MKL | `works with changes` | Fewer tasks | 128 tasks were accepted on hold (1226). By T04 they are refused at once with a reason, because the head's own half CPU is one too many. With 4 tasks four right products (1289) |
| X08 CUDA hello | `works with changes` | The last line, `./hello_world`, which the page lacks; class `medium`, less memory | The greeting (1290). `module` says that the image has CUDA 12 and not 11 |
| X09 CUDA vector addition | `wrong result` | Compile it in the image that the job runs in, and do not use the deep learning image on `small` | Compiled in the default image: all elements match on `small` and `medium` (1294, 1295). Compiled in the deep learning image (CUDA 13): right on `medium` in that image (1297). The part that is wrong: on `small` "1044480 elements do not match", `COMPLETED`, exit code 0 (1291, 1296, 1303), and the same in the default image on `medium` (1292). CUDA says "no kernel image is available for execution on the device", but the program does not look, and its count of errors is a multiple of 256, so the exit code is 0. `sbatch -p small` with that image gives no warning |
| X10 Laplace solver with OpenACC | `works with changes` | `--account` for `--acount`, a fault of the page; NVIDIA's HPC image, class `medium` | The residuals of the page, 1.7 s (1293) |

## What was not run

- **E14**, SDSC's PyTorch sample. It is only on Expanse, under `/cm/shared/examples`.
- **AMBER itself** (E08, E09, T08). It needs a licence. OpenMM read the same input files.
- **MATLAB** (U01). There is no image with it.
- **AMD GPUs** (C03). PARASOL has none.
- **The printed sizes** of E02, E03, E04, E05, E07, E08, E09, X02, X04, X07 and X08. I submitted the scripts with `--hold` to see what `sbatch` says, and ran smaller ones. What such a
  job says after its release I know from the code and from T04.
- **Class `large`** beyond 15 minutes of waiting, and `xlarge` with a booking or with `--reservation=wait`. The instructions leave those out. Of three jobs allowed on `xlarge` I used
  one.
- **A start in part** of a job with several pods. It would have needed a full cluster.
