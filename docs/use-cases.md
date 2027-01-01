# What the use cases do on PARASOL

**The answer.** Of the 60 cases 29 work as published, 20 work with a change that a user can make, and 4 work with another program in place of the published one. 5 give a wrong
result, 1 fails, and 1 was not run. A case has the word of its worst part, and with MPI that of the library which its page loads. The first run, on the morning of 31 December, had
25, 19, 4, 7, 4 and 1. Then its faults were cured on the branch `claude/use-case-faults`, and the cases that they touch were run again. The cures need a new image of the head.

What is left: a script that says `--mpi=pmi2` and runs Open MPI still starts N separate programs in place of one (X02, X03), and so does plain `srun` with an older MPICH or MVAPICH
(E06). GPU programs that do not fit the driver or the GPU hide it (T06, X09). `--res=tpx` asks for a mode of AMD's GPUs, which PARASOL does not have (C05). And class `large` gives
a job one GPU, no more (U04, E08).

Two things are left to the manual page on purpose, in place of a patch to Slurm each: version 5 of MPICH and MVAPICH needs a variable before `mpirun`, and Ctrl-Z keeps a job for
an hour.

## What was tested

**The first run**, on the morning of 31 December 2026:

- `main` at b34211e, with the image `ghcr.io/agt/slurm-head:26.11.1-rc6`. `recipe/` did not change between that tag and this commit.
- A bare-pod head from `test/live/cluster.sh`, on a track of its own (t108). Different from the settings as delivered: `job_limit.pods` is 4, `galends_classes` is `["xlarge"]`, the
  head stays for an hour, and a job whose `srun` is gone ends after 30 seconds (`inactive_seconds`; 300 were delivered then, and 3600 are now).
- GPUs: `small` (GTX 1080 Ti), `medium` (slices of 24 GB of RTX PRO 6000), `xlarge` once, on demand. `large` was asked for, and never given.
- Jobs 1000 to 1315. Images: the default one (PyTorch 2, CUDA 12), and `ghcr.io/ucsd-ets/parasol-nvidia-dl:latest` (CUDA 13, Open MPI 5), called the deep learning image below.
- Scripts and outputs are in `~/slurm-probes/use-cases-2026-12-31/`.

**The second run**, on the afternoon of the same day, with the cures:

- The branch on `main` at b2401d9, and Slurm built with the seven patches that it had then. No image was built: the head was rc6, with the new Slurm beside it. `galends_classes` was `["large",
  "xlarge"]`, the rest as in the first run.
- U04, U06, U08, U10, U13, U16 (only its checkpoint), U21, E03, E05, E06, E08, E09, E10, E13, T03, T10, C01, C04, C05, X02, X03 and X05. The other rows are those of the first run.
- Its jobs have the name of their cluster before the number, as in t143/1001. Scripts and outputs are in `~/slurm-probes/fault-fixes-2026-12-31/all/cases/`, those of t147 in
  `all/final/`.
- It found that the first cure for Open MPI's hang was not enough. So the jobs up to t144/1035 and all of t143 had that one, and the later ones of t144 and all of t147 the final
  one.
- Three jobs on class `large` came last, when Adam had allowed them (t148/1000 to 1002, in `all/large/`).
- **In the evening** two of the patches went again, for MPICH with `MpiDefault=pmix` and for Ctrl-Z. What they touch was tried once more without them: seven MPIs in scripts and in
  shells (t149, t151, t152), and Ctrl-Z with a limit of an hour (t150). `check.sh` passes on the final code, 97 of 97, and so do 11 cases with GPUs. Outputs are in `all/b/`.
- The report of the first run, with its faults as they were, is in the history of this file.

## Faults that are left, the worst first

1. **`--mpi=pmi2` with Open MPI splits the program** (X02, X03; E03). Each task says "rank 0 of 1", and the job is `COMPLETED`. Only Open MPI itself says something: "No PMIx server
   was reachable", and "12 singletons will be started". It is a matter of translation: X02 and X03 were written for Expanse's Open MPI 4, which takes `--mpi=pmi2`, and E03 for
   MVAPICH2. The Open MPI 5 here knows only PMIx, so the option has to go. The manual page says so, and names "singletons will be started".
2. **Plain `srun` splits a program with an older MPICH or MVAPICH** (E06; seen for U10 and T03, too). MPICH 3.4.3 and 4.1.2 and MVAPICH 3.0 do not notice that Slurm offers them
   PMIx: eight times "rank 0/1", `COMPLETED`, no message (t143/1027, 1028, 1162). Version 5 of both stops with an error. MPICH and MVAPICH are right with `--mpi=pmi2` (t143/1020,
   1029, 1030, 1161, 1163). A default of `pmi2` would do the same harm to Open MPI, which the deep learning image has. MVAPICH2 2.3, which SDSC has, was not to be had. Intel MPI
   from pip splits as well, and says only that there is no `libpmix.so`. It needs `mpirun`. `--mpi=pmi2` was right with one installation (t149/1012, 1013), and an error with
   another.
3. **GPU programs that do not fit, and hide it** (X09, T06). A program compiled for CUDA 13 does nothing on the GTX 1080 Ti of `small`, and SDSC's example ends with exit code 0, 3
   of 3 (1291, 1296, 1303). TensorFlow 2.17 computes on the CPU on n06, 2 of 2, and on the GPU on n05, 1 of 1. The cause: n06 has driver 535 and n05 has 580. For an older driver
   NVIDIA's tools load a library of the image that is to help it, and that does not work on a GeForce. Neither is a fault of this project, and driver 580 on n06, too, would cure
   T06. The manual page now shows how a user sees it (DOES THE PROGRAM USE THE GPU?).
4. **Class `large` gives a job one GPU** (U04, E08). For a job with two, here one in each of two pods, the reservation service refused the lease a second after `sbatch`: "On-demand
   GPU lease for 2 x large was denied by the reservation service: Exceeds limit of 1 GPU(s) per reservation. Waiting will not change this". `squeue` shows these words, and the job
   stays there until `scancel` (t148/1001). That two GPUs in one pod are refused, too, was not tried. It is a rule of the reservation service, not of this project. But the manual
   page has `sbatch -p large --gpus=2` as its example for several GPUs. With one GPU, jobs started within seconds and were right (t148/1000, 1002). The first run took the empty
   list `galends_classes` for the cause of its long wait. That was wrong: Galends lets such pods in with an empty list, too, and there was no free GPU then. The empty list has
   another price: Galends does not hear of `--time`, guarantees each job about an hour, and can stop it after that. And `--reservation` is refused. The manual page shows how a site
   fills the list.
5. **`mpirun` of Open MPI is slow if another pod on the machine uses it, too**, one of the same job or of another. It ties its tasks to the first cores of the machine. A program
   that talks much did not end within 60 seconds with two pods, and took 2.7 with `mpirun --bind-to none`. Two separate jobs took 3.0 seconds instead of 1.1. A setting for all
   would break `mpirun --map-by slot:PE=2`, so it is a sentence on the manual page. `srun` does not do it.
6. **Version 5 of MPICH and MVAPICH needs more than other MPIs.** Before `mpirun` it needs `SLURM_MPI_TYPE=none`, and a shell from `srun --pty` needs `--mpi=none`, or even `srun
   --mpi=pmi2` fails in it. The shell of `salloc` is right as it is. Without them they stop with status 16 and the word `PMIX_NAMESPACE`, in 2 of 2 jobs each (t149/1002, 1003,
   1008, 1009), and with them all are right. MPICH 3.4 and 4.1, MVAPICH 3.0, Intel MPI and Open MPI need nothing for `mpirun`. It is the price of `MpiDefault=pmix`, and it is on
   the manual page. So is this: a job that a step of plain `srun` has submitted gets the variables of that step, and there a program with Open MPI crashes if neither `srun` nor
   `mpirun` starts it (1 of 1).
7. **Ctrl-Z for more than an hour loses the job**, after 80 to 120 minutes, and so does an `srun` that is still stopped when its job starts (5 of 5: `FAILED` after ten seconds). Slurm
   cannot tell a stopped `srun` from one that is gone. The job of one that is really gone, with the pod of the head, keeps its GPUs for as long. Both were tried once: Slurm ended both jobs
   after 118 minutes, and the pod of the stopped one stayed 5 minutes more (t150/1008, 1009). The manual page says all this, but for the 5 minutes.
8. **After Ctrl-Z the end of the output can be missing** without a message, if the program wrote more than about half a megabyte and ended more than a minute before `fg`: 5 of 5
   with 1.3 MB. `main` does the same. The manual page says so.
9. **Small things.** They were not looked into, unless it says so:
   - A job with GPUs that submits a job without: each `srun` in the second fails with "Invalid generic resource (gres) specification", because it gets the first one's variables.
     `unset ${!SLURM_GPUS*} ${!SLURM_TRES*}` before `sbatch` helps.
   - If two slices of a job are of one GPU, vLLM needs `VLLM_WORKER_MULTIPROC_METHOD=spawn`, and NCCL in a job of several pods needs `NCCL_MULTI_RANK_GPU_ENABLE=1`. Without them
     they stop with an error. The manual page says so.
   - `-B` is accepted on hold and refused otherwise, in Slurm's words, which do not say that the line can go (X05).
   - When the webhook's course lookup fails for more than 15 seconds, the jobs that want pods in that time are refused for good: "course lookup failed for dsmlp/course=..." ended two
     typed `salloc` at 20:18 (t152/1031, 1032), and new ones started again shortly after. By its code `main` does the same.
   - MVAPICH 3.0 ties its tasks to the first cores by itself, with `srun`, too. `MV2_ENABLE_AFFINITY=0` prevents it under `srun`, and `MVP_ENABLE_AFFINITY=0` under both (t152/1062,
     1064, 1065).
   - After two Ctrl-C the terminal shows lines "--task-epilog failed status=9". Nothing is wrong.
   - Out of memory is `NODE_FAIL` in `squeue` and `scontrol`, and `OUT_OF_MEMORY` in `sacct`. The manual page says so (U21).

## Faults that were cured

| Fault, and the cases | What it was | The cure | Seen after it |
|---|---|---|---|
| Plain `srun` split an MPI program without a message (U08, U10, E06, T03) | `slurm.conf` had no `MpiDefault` | `MpiDefault=pmix`, and a section on the manual page. MPICH needs `--mpi=pmi2`, and version 5 a little more: see the faults that are left. The price: a step of one task takes 0.28 s to start and end, not 0.13, and `srun --async` needs `--mpi=none` | Open MPI was never split again, but for `--mpi=pmi2`. MPICH 5 stops with an error |
| `srun --container=IMAGE --mpi=pmix` failed: "Unspecified error" (U08, X03) | Slurm's PMIx plugin takes for granted that there is an `oci.conf` | Patch `0007`, two lines. Nobody has to `unset SRUN_CONTAINER` | 4 of 4 typed lines, and 9 of 9 sessions of `salloc` |
| Open MPI hung with several pods on one machine (U10, C04, X02) | UCC takes the pods for one, by the machine's boot id: it tries to share memory between them, and if two programs have the same process number it stops in some of them | `OMPI_MCA_coll_ucc_enable=0` for all jobs, in `settings.json`. A small allreduce between two machines takes about 135 µs for it, not 75. To turn off only its shared memory was not enough: 3 of 18 jobs with three pods still hung | 27 of 27 jobs like X02 on one machine, and 18 of 18 steps with the same process number on purpose |
| MPICH's `mpirun`, typed after `salloc -N 2`, hung (U10) | The name of the head's pod was not in the cluster's DNS | A third Service, `slurm-mio-head`. Who has used slurm-mio before gets it with the next head | 4 of 4. Version 5 needs `SLURM_MPI_TYPE=none` before `salloc`, and was right with it (t152/1004) |
| Rarely, a step could not find the second pod (U10) | The cluster has two DNS servers. The wait for the names was over when one knew them, and the other could still say "no" for five seconds | The prolog looks for the addresses in the Service of all pods, and does not ask for names | 0 of 18 jobs in a burst, 7 of 18 before |
| Several GPUs of class `medium`: Slurm refused the pods (E08) | Two slices of one GPU have one device file, and the files were counted | Where there are too few files, the slices come from `nvidia-smi -L` | 12 of 12 jobs with two or four slices; in five of them two slices were of one GPU |
| Ctrl-Z in an `srun` lost the job after 7 to 11 minutes (U06) | Slurm takes an `srun` that does not answer for gone, and its limit was 5 minutes | `InactiveLimit` is an hour now. `AuthInfo` lets `srun` read its messages later | Stopped for 13 minutes: whole output and right status, also when the program had ended 12 minutes before `fg` (t150/1001, 1002), and for 58 minutes: all 3,900 lines (t150/1000) |
| `--gpus=h100:1` showed only Kubernetes' words (E13) | | "no machine with GPU model h100 takes this job now" stands before them | 1 of 1 |
| `--constraint=` was refused (E10) | | It is ignored with a note, as a partition is that does not exist | 4 of 4 forms |
| `sacctmgr` and `sreport` spoke of a plugin (T10) | | A short script in their place: "there are no accounts here, and no job needs one" | 7 of 7 forms |
| `--exclusive` gave 1 CPU without a word (C01) | | A note | 1 of 1 |
| A checkpoint of Lightning without `--requeue` (U13) | | The manual page has it, as for submitit | |
| "Unspecified error" after each refusal of ours (E03, C05) | | "Requested operation not supported on this system" | each refusal |
| Out of memory named 100 MB more than the user had asked for (U21) | The pod's limit has room for `slurmd` | It names the user's number | 1 of 1 |

## What has changed since December 23

Better:

- All that the table above names. Of these, plain `srun` with MPI, Open MPI with two pods on one machine, Ctrl-Z, MPICH's `mpirun` after `salloc`, the typed `srun --container=IMAGE
  --mpi=pmix`, `--constraint` and `sacctmgr` had been the same on 23 December.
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

- Class `large` needs Galends, which gives a job one GPU there (U04, E08).
- TensorFlow 2.17 on `small` depends on the machine (T06).
- Ray wants a token now (U12, U20).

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

- With the 26 other jobs of several pods that I ran, 76 in all. The broker never gave one back because some of its pods found no room, and no job started only in part. The only
  jobs that it gave back, but for those that asked for a requeue, had one pod (1246, 1248).
- `-N 4` without GPUs, ten times: it always started, and `srun hostname` always named four pods (1099 to 1108).
- `torchrun` with `-N 4` on `medium`: world size 4 (1109).
- The same through Galends (1110): released 2 seconds after `sbatch`, with a lease of 20 minutes for `-t 10`. The first pod was made 3 seconds later, and none before. All four ran
  15 seconds after `sbatch`. World size 4. `squeue` said only "Pods starting: 0 of 4 ready". The events of the Job were Suspended, JobAdmitted, SuccessfulCreate, Resumed. After the
  end its Kubernetes Job was gone.
- I did not see a start in part, so I cannot say what the user reads then. The cluster had room on that day.

These are the numbers of the first run. They speak for more than one pod: starts were quick and complete, with and without Galends. For a class in `galends_classes` I see nothing
against it. For the rest the first run wanted two things before: a cure for MPI, which is there now, and a test on a full cluster.

Of that the second run saw a little. The one open machine of class `medium` was out of CPUs for seconds, when many jobs of two pods came at once. Then the second pod of a job came
up to 22 seconds after the first, `squeue` said "Waiting for Kubernetes: 0/42 nodes are available: 1 Insufficient cpu", and all of these jobs started. No job stayed incomplete for
minutes, so what happens then is still not tested.

## All 60 cases

### Common uses, one pod

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| U01 Serial script | `works` | Nothing. For MATLAB there is no image | Python and R ran, also with `set -e` (1002 to 1005). `module load R/4.3.1`: "note: R/4.3.1: this image has R 4.3.3". In the image without R: "error: R/4.3.1: this image does not have it", the image that has it, and the option for it (1006). MATLAB: "no other image is known here that has it" (1007) |
| U02 Several threads | `works` | Nothing | numpy and PyTorch start 4 threads with `-c 4` and `--mem-per-cpu=2G`, in the script and in `srun`, in both images (1010, 1011). Four busy processes with `-c 2` got 2.00 CPUs (1012) |
| U03 One GPU | `works with changes` | The class and, for `medium`, the image. `--gpus-per-task=1` needs `-n 1`, as with any Slurm | One GPU each, and the loss went from 62.6 to 0.004 (`small`: 1013 to 1016, 1021) and from 69.7 to 0.004 (`medium`: 1017, 1018, 1022). `--gpus-per-task=1` alone: "used without either --gpus or -n/--ntasks is not allowed". The wrong image ends as `FAILED` with "no kernel image is available for execution on the device" (1019, 1020). Nothing is said at submission |
| U04 Several GPUs on one node | `works with changes` | Another class than `large`, and a venv for Lightning | On `large` both jobs waited for 15 minutes and were cancelled (1027, 1028), because no GPU was free. Two GPUs for one job are more than the reservation service allowed later: see the faults. With one L40S Lightning is right (t148/1002). On `medium` two ranks with a slice each and a falling loss, with Lightning (t144/1021, 1025, 1027) and with `torchrun` (t144/1022, 1026, 1028), also with two slices of one GPU (t144/1021). The same on `small` (t144/1023, 1024) |
| U05 Arrays | `works` | Nothing | Never more than 3 ran at once. The merge job started 7 seconds after the last element and found 10 files (1029, 1030). A cancelled element does not disturb the others (1040). The merge job behind such an array is cancelled (1044, 1045) |
| U06 Interactive | `works` | Nothing | Ctrl-Z stops `srun` and keeps the job for an hour: after 13 minutes and `fg` the output was whole and the status right (t150/1001, 1002). Also with `bg`, in `srun --pty bash`, and with Ctrl-C after `fg` (t144/1016 to 1019). If the shell ends while `srun` is stopped, the job ends at once (t144/1020, t152/1013); after `bg` it goes on (t152/1012). If `srun` still waits for its pod, only `bg` at once keeps the job (t150/1003 to 1007). The status comes back from `srun --pty bash` (7), `salloc` (5), `salloc COMMAND` (9) and `srun` (3). One Ctrl-C shows the state, two within a second end the job and the program's handler runs (t144/1002). Out of memory: "Out of memory: the job used more than its 512M", and the prompt comes back, with `srun`, `srun --pty bash` and `salloc` (t144/1003, 1015, 1012) |
| U07 Several runs in one job | `works` | Nothing. `--mem-per-cpu` instead of `--mem`, or the runs go one after another | 4 runs of 5 s took 5 s with 4 CPUs (1023), 10 s with 2 (1025) and 20 s with `--mem` for the whole job (1024). With two GPUs each run had one in `CUDA_VISIBLE_DEVICES`, but `nvidia-smi` shows both (1026) |
| U08 MPI on one node | `works` | Nothing but the image, the deep learning one: the default image has no MPI. An MPICH of your own needs `--mpi=pmi2`, and version 5 `SLURM_MPI_TYPE=none` before `mpirun` | With Open MPI plain `srun`, `srun --mpi=pmix` and `mpirun` give 4 of 4 ranks: in a script (t143/1000), typed with `--container=IMAGE` (t143/1087 to 1090), and in `salloc --container=IMAGE` (t143/1091) |
| U09 Server and clients in one job | `works` | Nothing | vLLM with Qwen2.5-0.5B on `medium`. The server answered after 64 s, three answers came, and the job ended by itself (1053) |

### Common uses, several pods

All of these need several pods, so `job_limit.pods` above 1.

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| U10 MPI across nodes | `works with changes` | Open MPI: nothing but the image, the deep learning one. MPICH: `--mpi=pmi2` with each `srun`, and `SLURM_MPI_TYPE=none` before the `mpirun` of version 5 | Open MPI: plain `srun`, `srun --mpi=pmix` and `mpirun` give 4 ranks on 2 hosts (t143/1001 to 1003), and with both pods on one machine (t143/1004 to 1006, t144/1080 to 1082), also typed after `salloc -N 2` (t143/1099 to 1104). MPICH 5: `--mpi=pmi2` is right in a script (t149/1003) and typed (t143/1097), and so is `mpirun` with the variable, in a script and after `salloc -N 2` (t149/1003, t152/1004). Without it `mpirun` stops with status 16 (t152/1000). Plain `srun` stops with exit code 16 and "Runtime environment uses unsupported PMI version PMIx" (t143/1098). An older MPICH is worse off: see the faults |
| U11 PyTorch on several nodes | `works with changes` | Class, image and a venv. Accelerate with one GPU in each pod needs `--multi_gpu` and `--machine_rank` | World size 2 and a falling loss with `torchrun` (1084) and Lightning (1086). Accelerate's script with one GPU for each node ran as two separate trainings, "rank 0/1", and ended as `COMPLETED` (1085). That is Accelerate's own rule: it goes distributed by itself only if it sees more than one GPU on a machine. With two GPUs in each pod it stops without `--machine_rank` (1133). With both options it is right (1098) |
| U12 Ray and Dask | `works with changes` | `export RAY_AUTH_MODE=disabled` for Ray | Ray without the variable: "Token authentication is enabled on this client, but it has no token" (1081). With it 2 nodes and tasks on both (1082). dask-mpi: 2 workers, with `mpirun` and with `srun --mpi=pmix`, and errors only while it ends (1083, 1097). dask-jobqueue from the shell of the head: 2 workers after 14 s, and no job left after it closed (1115, 1116) |

### Common uses, workflow tools and finished jobs

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| U13 Checkpoint and requeue | `works` | Nothing. Without `--requeue` the job ends at its limit, so a user must give it | a) Three runs, each went on at the step where the one before stopped (1134). b) Lightning, 30 epochs: the second run began at epoch 10, the third at 21, and it ended as `COMPLETED` (1135; 1137 without append, so its file holds only the last run). Without `--requeue` Lightning writes its checkpoint, says "Requested operation is presently disabled for job 1136" and "Requeuing SLURM job 1136 failed with error code 1", works on, and ends as `TIMEOUT` (1136). No message names `--requeue`, but the manual page does now. The second run of this report gave the same (t143/1116 with it, 1123 without). Submitted once more by hand, the job without `--requeue` went on from its checkpoint, at epoch 11, though it had come to epoch 21 before its time was up (t143/1156) |
| U14 Pipelines | `works` | Nothing | pre, train (exit 3), eval, clean: eval was cancelled at once, clean ran (1138 to 1141). The same from a job (1142 to 1145), where `sbatch --wait` gave the exit code 4. Three `singleton` jobs ran one after the other (1146 to 1148) |
| U15 Jobs that submit themselves again | `works` | Nothing | Three generations, 10 s apart (1149 to 1151) |
| U16 submitit and Hydra | `works` | `slurm_additional_parameters={"requeue": True}` for a checkpoint, as the manual page says | Result after 13 s, `map_array` of 4 after 18 s, the exception came back (1156 to 1161). Cancelled and out of memory: `done()` within 10 s (1153, 1155). Checkpoint: went on in a second run (1154); without the option `FailedJobError` at the first signal (1152). Hydra: three values, exit 0 (1162). `job.state` may still say PENDING when the result is there. The checkpoint was the same in the second run (t143/1111; without the option 1110) |
| U17 Snakemake | `works` | Nothing | 4 steps and a sum, 131 s (1172 to 1181). As an array with `--slurm-array-jobs=all`, 122 s (1182 to 1186). It names `OUT_OF_MEMORY`, `FAILED` and `TIMEOUT`, and the retries with more memory and time worked (1165 to 1171). Its efficiency report has 0 MB for the job that ran out of memory |
| U18 Parsl | `works` | Nothing | Six results after 48 s, a bash app and an exception (1169). It asks `sacct` now, not `squeue` |
| U19 Nextflow | `works` | `nextflow.config` from the manual page | Seven tasks, four in an array, right sum, 119 s. The failing workflow: exit 3 and the time limit (140) were named, and the retry had 4 min. Out of memory was noticed 3 min 19 s after the submission as "terminated for an unknown reason", then the retry with 3 GB worked (1178, 1187). The task itself had ended after some seconds |
| U20 Server job and client jobs | `works with changes` | A token for Ray, or `RAY_AUTH_MODE=disabled` | MLflow server and client, by host name (1189, 1191). One Optuna study, three jobs, 24 trials (1192). Ray stopped at once: "Token authentication is enabled but no authentication token was found" (1188). With a token file that both jobs read, 4 CPUs on 2 hosts (1204, 1205). That is Ray's own new rule. Switched off, any other pod of the cluster that reaches the port can run code as the user |
| U21 Looking at finished jobs | `works` | Nothing | State, exit code, time and memory are right for jobs that succeeded, failed, ran out of time or memory, or were cancelled (1206 to 1211), and word for word the same after I had removed the pod of the head and it had started again. Out of memory: `sacct` and `seff` say `OUT_OF_MEMORY`, `squeue` and `scontrol` say `NODE_FAIL`, with the right comment. The manual page knows that. In the first run the comment spoke of "400Mi" for `--mem=300M`, and now it says "300M" (t143/1113) |

### SDSC: Expanse

`<<project*>>` stayed in the account line, and names of partitions stayed as printed; both are accepted. `module` is a command of ours by now. For `mvapich2` it says "this image
does not have it", and names the image that has Open MPI. I took MPICH 5, which speaks PMI-2 like MVAPICH2, and Open MPI from the deep learning image. I submitted the printed sizes
only with `--hold`, and ran smaller ones.


| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| E01 Interactive session | `works` | Nothing | A prompt after some seconds, 4 tasks, 4 CPUs in the control group (1239, 1245). `nproc` says 1, because it follows `OMP_NUM_THREADS`, and that is 1 for each task. Four lines "groups: cannot find name for group ID" before the prompt |
| E02 Interactive session with a GPU | `works` | Nothing | With 4 tasks and 8 GB instead of 10 and 96 GB: a GTX 1080 Ti of class `small` computes with the default image's PyTorch (1243) |
| E03 MPI on 2 nodes | `works with changes` | `--mem=8G` instead of `--mem=0`, fewer tasks. With MPICH the printed `--mpi=pmi2` stays; with Open MPI it has to go | As printed it is refused, with a good reason: "--mem=0 (all the memory of a node) means nothing here: a pod is made as large as the job asks. Say how much the job needs". With 2 x 4: 8 ranks of 8 with MPICH (t143/1010), and with Open MPI with plain `srun` or `--mpi=pmix` (t143/1012, 1013). Open MPI with the printed `--mpi=pmi2` starts eight programs of one (t143/1011) |
| E04 OpenMP | `works` | Nothing. With 8 GB instead of 249 GB here | 24 threads (1230). The printed size was accepted on hold (1215) |
| E05 MPI and OpenMP | `works with changes` | Fewer tasks, and no `-genv`, or Intel MPI from pip (`impi-rt`), which takes it | The printed size, 128 x 16 = 2,048 CPUs, is accepted without a word while it is on hold (1216). By the code, and as T04 shows for 129 CPUs, it is then cancelled with "Refused: it asks for 2048 CPUs in one pod, and the limit is 128". With 2 x 4: 2 ranks of 2 with 4 threads each, with `mpirun` (1231) and with `srun --mpi=pmix` (1232). `module load intel-mpi` says that Open MPI takes its place. Intel MPI takes the printed line as it is (t143/1031), and plain `srun` is right with Open MPI (t143/1017) |
| E06 Shared node, 8 tasks | `wrong result` | `--mpi=pmi2` for MVAPICH and MPICH; nothing for Open MPI, which the deep learning image has | As printed, without `--mpi`. The page loads MVAPICH2; the nearest that could be had, MVAPICH 3.0, gives eight times "rank 0/1", `COMPLETED`, without a message (t143/1162), and so does an older MPICH (t143/1027, 1028). MPICH 5 and MVAPICH 5 stop with an error that names PMIx (t143/1018, 1160). With `--mpi=pmi2` all are right (t143/1020, 1029, 1030, 1161, 1163). Open MPI is right as printed (t143/1019) |
| E07 Large memory | `works with changes` | `#!/bin/bash` in the first line, and less than 640 GB | Without that line: "This does not look like a batch script". The printed example is only the header. By the code 2 TB are cancelled with "Refused: it asks for 2055638 MB of memory in one pod, and the limit is 655360". With 4 tasks and 16 GB it ran (1237) |
| E08 AMBER on 4 GPUs | `works with a substitute` | OpenMM for AMBER, and class `medium` instead of `large` | Four slices of `medium`: 832 to 841 ns/day, energy steady, 3 of 3, each with two slices of one GPU (t144/1029, 1031, 1033). Slurm had refused such pods. One slice alone gives 1,048 ns/day (T08), so for this program more slices are slower. On four GTX 1080 Ti: 478 ns/day (1254) |
| E09 AMBER on shared GPUs | `works with a substitute` | OpenMM for AMBER, and class `medium`, or `large` with one GPU | Two slices: 565 to 603 ns/day, energy steady, 3 of 3 (t144/1030, 1032, 1034). One L40S of `large`: 1,829 ns/day (t148/1002) |
| E10 `--constraint=` | `works` | Nothing | All four forms run, with a note: "ignoring --constraint=...: PARASOL's machines have no features. To choose a GPU: -p CLASS or --gpus=MODEL:N" (t143/1042 to 1045) |
| E11 `--no-requeue` | `works` | Nothing | Ran, `Requeue=0` (1238) |
| E12 `--dependency=afterok` | `works` | Nothing | The second job started 9 s after the end of the first (1240, 1241) |
| E13 `--gpus=h100:1` | `works with changes` | `--gpus=1 -p medium`, or `-p large` | It waits, and the user reads "Waiting for Kubernetes: no machine with GPU model h100 takes this job now" before Kubernetes' own words (t143/1053, cancelled after 2 minutes). With `-p medium` it ran (t144/1035), and with `-p large` on an L40S after some seconds (t148/1000) |
| E14 PyTorch sample | `not run` | | Still only under `/cm/shared/examples` on Expanse. The guide and SDSC's public repositories do not have it |

### SDSC: TSCC

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| T01 Header of a batch script | `works with changes` | `--qos` for `--QOS`, a fault of the guide | "unrecognized option '--QOS=hotel'". With small letters it ran; the QOS is ignored without a word (1255) |
| T02 Interactive job on `hotel` | `works` | Nothing | A prompt (1266) |
| T03 `srun --overlap -n 8` inside it | `works with changes` | `--ntasks-per-node=8` for the session, a fault of the guide. `--mpi=pmi2` for MPICH, and for version 5 `--mpi=none` for the session, too | In the session of T02: "More processors requested than permitted" (t143/1082). With 8 tasks plain `srun` gives 8 of 8 with Open MPI (t143/1081). MPICH 5 stops with an error in the session as printed, also with `--mpi=pmi2` (t149/1016). In one from `srun --mpi=none --pty` it is right with `--mpi=pmi2` (t149/1019). Without `--overlap` it waits, as the guide says |
| T04 Two nodes, interactive | `works` | Nothing for the first | I gave `--mem=4G`. `-n 2 -c 60`: a prompt, 60 CPUs in each of two pods (1268). The other two end at once with a reason. `-n 128`: "Refused: it takes 128 CPUs, your Slurm itself takes 0.5, and your quota is 128" (1269). `-n 129`: "Refused: it asks for 130 CPUs for one job, and the limit is 128" (1270) |
| T05 Python hello | `works` | Nothing | "Hello, World!", and "python/3.8: this image has python3 3.11.9" (1256) |
| T06 TensorFlow with Singularity | `wrong result` | `--container=` instead of `singularity exec`, and an image that fits the driver | As printed: "singularity: command not found", and `module` names the way: "let the whole job run in it: sbatch --container=IMAGE" (1257). On the GPU: 2.9.1-gpu on `small` (1264), NVIDIA's image on `medium` (1260), 2.17.0-gpu on one of the two machines of `small` (1262). The part that is wrong: on the other machine 2.17.0-gpu computed on the CPU, 2 of 2, and ended as `COMPLETED` (1258, 1263). In its output: "forward compatibility was attempted on non supported HW". That machine has driver 535, the other 580 |
| T07 OpenMP pi | `works with changes` | `#!`, the job's name on a line of its own, `--account` for `--allocation`. All three are faults of the guide | 8 threads, pi = 3.1368 (1259) |
| T08 AMBER on a GPU | `works with a substitute` | OpenMM for AMBER, class `medium` | 1,048 ns/day on one slice, energy steady; `--mpi=pmi2` may stay (1265) |
| T09 Commands for jobs | `works` | Nothing. `squeue -w` with TSCC's nodes and `sinfo -p hotel` find nothing | `squeue` with all options and with `SQUEUE_FORMAT2`, `sinfo`, `scancel`, `scontrol show job` and `show partitions`, `top` in a running job (1272) |
| T10 `sacct` and `sacctmgr` | `works with changes` | Leave `sacctmgr` and `sreport` out | `sacct` answers as the guide shows. `sacctmgr` and `sreport`, in seven forms: "error: there are no accounts here, and no job needs one. sacct and seff show your jobs", status 1 (t143/1052) |

### SDSC: Cosmos

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| C01 Interactive, `--exclusive` | `works with changes` | `-c` and `--mem`, for more than one CPU | A prompt with 1 CPU and 2 GB, and a note: "--exclusive does not give you a whole machine: a pod has only this job in any case, and is as large as -c, -n and --mem say" (t143/1085). With `-c 4 --mem=8G` 4 CPUs and 8 GB (t143/1086). `scontrol` shows `Exclusive=NODE` |
| C02 Basic job | `works` | Nothing | "Hello world" (1275) |
| C03 vLLM benchmark | `works with a substitute` | `--container=vllm/vllm-openai`, NVIDIA instead of AMD, vLLM's own benchmark, and an open model | As printed "singularity: command not found", with the same advice as in T06 (1276). Qwen2.5-0.5B on one slice of `medium`: 113 requests/s, 29,015 tokens/s (1281) |
| C04 OSU, 2 nodes | `works` | Nothing but the image, the deep learning one | As printed, with plain `srun` and Open MPI: 74 to 86 µs and 163 to 241 MB/s between two machines (t143/1021 to 1023), 11 to 14 µs and 2,500 to 3,300 MB/s with both pods on one (t143/1024 to 1026, t144/1083) |
| C05 `--res=tpx` | `fails` | Leave the line out | "option '--res=tpx' is ambiguous; possibilities: '--resources' '--reservation' '--resv-ports'". With `--reservation=tpx`: "say res-42 for the GPU booking of that number, on-demand to run without one, or wait for whichever of your bookings fits". That is clear. It stays `fails`, because the mode of the GPUs that the line asks for does not exist here. A program that does not need it runs without the line (t143/1155) |

### SDSC: Expanse 101

| Case | Result | What a user has to change | What happened |
|---|---|---|---|
| X00 First batch script | `works with changes` | Take "Simple Hello (GPU-CUDA)" out of the line `--output`, a fault of the page | "Invalid directive found in batch script: Hello". Then it ran (1282) |
| X01 Environment check | `works` | Nothing | Host, directory, 163 variables, and `whoami` says the user's name now (1283). `expanse-client` is not here |
| X02 MPI hello, 3 nodes | `wrong result` | MPICH: nothing. Open MPI: take `--mpi=pmi2` out | With 3 x 4 tasks. With Open MPI, which the script loads, the printed `--mpi=pmi2` gives 12 separate programs, `COMPLETED`, 3 of 3, and only Open MPI's own "12 singletons will be started" (t143/1033 to 1035). With MPICH 12 of 12 as printed (t143/1032). Open MPI with plain `srun` or `--mpi=pmix`: 12 of 12 on several machines (t143/1036, 1037, 1041), and 27 of 27 jobs with all three pods on one (t144/1039 to 1053, t147/1002, 1003 and 1005 to 1014) |
| X03 MPI in a `salloc` | `wrong result` | MPICH: nothing. Open MPI: take `--mpi=pmi2` out | After `salloc --container=IMAGE`, with Open MPI, which the page loads: the printed `srun --mpi=pmi2` gives 8 separate programs, as in X02. Plain `srun`, `srun --mpi=pmix` and `mpirun` give 8 of 8, on two machines and on one (t143/1083, 1158). MPICH is right as printed (t143/1084). The first run called this case `works with changes`; by the measure of X02 it was a wrong result then, too |
| X04 OpenMP hello | `works` | Nothing. With 4 GB instead of 32 GB here | 16 threads (1288) |
| X05 MPI and OpenMP, `-B 2:16:1` | `works with changes` | Leave `-B` out, and Intel's `-genv`, too, unless you use Intel MPI from pip | On hold it is accepted (1299). Not on hold, also as small as `-B 2:2:1`: "Socket, core and/or thread specification can not be satisfied", "Requested node configuration is not available". Without `-B` 2 ranks x 4 threads (1300). The same in the second run: `-B` refused, and 2 x 4 right with Intel MPI and `-genv` (t143/1152) and with Open MPI without it (t143/1154) |
| X07 Matrix product with MKL | `works with changes` | Fewer tasks | 128 tasks were accepted on hold (1226). By T04 they are refused at once with a reason, because the head's own half CPU is one too many. With 4 tasks four right products (1289) |
| X08 CUDA hello | `works with changes` | The last line, `./hello_world`, which the page lacks; class `medium`, less memory | The greeting (1290). `module` says that the image has CUDA 12 and not 11 |
| X09 CUDA vector addition | `wrong result` | Compile it in the image that the job runs in, and do not use the deep learning image on `small` | Compiled in the default image: all elements match on `small` and `medium` (1294, 1295). Compiled in the deep learning image (CUDA 13): right on `medium` in that image (1297). The part that is wrong: on `small` "1044480 elements do not match", `COMPLETED`, exit code 0 (1291, 1296, 1303), and the same in the default image on `medium` (1292). CUDA says "no kernel image is available for execution on the device", but the program does not look, and its count of errors is a multiple of 256, so the exit code is 0. `sbatch -p small` with that image gives no warning |
| X10 Laplace solver with OpenACC | `works with changes` | `--account` for `--acount`, a fault of the page; NVIDIA's HPC image, class `medium` | The residuals of the page, 1.7 s (1293) |

## What was not run

- **E14**, SDSC's PyTorch sample. It is only on Expanse, under `/cm/shared/examples`.
- **AMBER itself** (E08, E09, T08). It needs a licence. OpenMM read the same input files.
- **MATLAB** (U01). There is no image with it.
- **AMD GPUs** (C03). PARASOL has none.
- **The printed sizes** of E02, E03, E04, E05, E07, E08, E09, X02, X04, X07 and X08. I submitted the scripts with `--hold` to see what `sbatch` says, and ran smaller ones. What
  such a job says after its release I know from the code and from T04.
- **Class `large`** with more than one GPU: the reservation service refuses it. And `xlarge` with a booking or with `--reservation=wait`, which the instructions leave out.
- **An image with the cures.** The second run had the new Slurm beside the image rc6.
- **A start in part** that lasts for minutes, of a job with several pods. It would have needed a full cluster.
