# What the use cases do on PARASOL

**The run is not finished yet.** The tables below are filled in case by case.

## What was tested

- 31 December 2026, `main` at b34211e, with the image `ghcr.io/agt/slurm-head:26.11.1-rc6`. `recipe/` did not change between that tag and this commit.
- A bare-pod head from `test/live/cluster.sh`, on a track of its own. Different from the settings as delivered: `job_limit.pods` is 4, `galends_classes` is `["xlarge"]`, the head stays for an hour, and
  a job whose `srun` is gone ends after 30 seconds (`inactive_seconds`, delivered: 300).
- Scripts and outputs are in `~/slurm-probes/use-cases-2026-12-31/`.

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
| U08 MPI on one node | `wrong result` | `--mpi=pmix` with each `srun`, and `salloc` or a script instead of the typed line | The part that is wrong is plain `srun`: four times "rank 0/1", `COMPLETED`, status 0 (1051, 1054). `mpirun` and `srun --mpi=pmix` in a script are right (1051), also in `salloc --container=IMAGE` (1057). Typed `srun --container=IMAGE --mpi=pmix` fails: "task 0 launch failed: Unspecified error", 4 of 4 (1050, 1055, 1056, 1059) |
| U09 Server and clients in one job | `works` | Nothing | vLLM with Qwen2.5-0.5B on `medium`. The server answered after 64 s, three answers came, and the job ended by itself (1053) |


