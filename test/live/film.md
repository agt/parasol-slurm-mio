# The whole cluster for one user: a short film

One user, one `slurm-mio`, all the GPUs. The jobs make a film of an armed space station among a thousand rocks, and the film is the proof: a job that was lost is a frame that is missing.
It is a show, and a test of size. `night.md` is the better test before a release.

| Step | Jobs | What it shows |
|---|---|---|
| Rocks | An array of 1000, each with 8 CPUs | All CPUs, and how fast the broker makes pods |
| Pack | One, which waits for the array | Dependencies |
| Film A | An array of 144 with a GPU each, 48 at once in class `xlarge`, through Galends | 48 leases at once, and all large GPUs busy |
| Film B | The same on the smaller GPUs | Several classes side by side |
| Poster | One job with 12 pods of 4 GPUs | 48 GPUs in one gang, released together |
| Cut | One, which waits for all | It looks whether each frame is there, and makes the films |

In the middle `sabotage.sh` kills `slurmctld` five times, and some of the pods that render.

## Before

**This takes the machines from everybody else.** Do it in a time that is agreed on and announced, best with a booking of all GPUs of class `xlarge`. Jobs in class `medium` need no reservation, so students can be in their way,
and the other way round. Leases and bookings count against your group in Galends.

These limits are not ours, and have to be raised for the user of the test:

| Limit | Full size | Where |
|---|---|---|
| Kubernetes Jobs, pods, CPUs and memory of the namespace | 450 Jobs and pods, 3200 CPUs, 4 TB | ResourceQuota. `slurm-mio --quota` shows it |
| GPUs of the user | 60 | The webhook |
| GPUs of the group in class `xlarge`, and for one reservation (`max_gpus_per_reservation`) | 48 | Galends. The poster is one lease of 48 |
| Service Units of the user and the group | About 50 GPU-hours of class `xlarge` for a run of an hour | Galends |

Class `medium` is slices of the same model of GPU (`docs/use-cases.md`), so first find out how many of the 48 are whole, in class `xlarge`, and set `XLARGE` and the poster to that.
Look how the machines are cut: `kubectl get nodes -l gpu-class=xlarge -o custom-columns=N:.metadata.name,G:.status.allocatable.nvidia\.com/gpu`, or what label the machines have. The poster needs `POSTER_GPUS` (4) that divides the GPUs of each machine.

## Setting up

In a pod of the namespace, in a clean checkout, as for `use-cases.md`:

```sh
unset BASH_ENV ENV
W=~/slurm-probes/film-$(date +%F); mkdir -p $W
SLURM_TREE=/opt/slurm-mio/slurm HEAD_IMAGE=ghcr.io/agt/slurm-head:TAG IDLE=7200 SETTINGS='
    .galends_classes=["large", "xlarge"] | .gpu_types=[] | .job_env.NVIDIA_DRIVER_CAPABILITIES="all"
    | .user_limit={pods:450, cpus:3200, memory_mb:8000000, gpus:60} | .job_limit={pods:12, cpus:384, memory_mb:2400000, gpus:48}' \
    test/live/cluster.sh TRACK $W/TRACK
test/live/film/setup.sh $W/film                 # Blender and ffmpeg, 1.5 GB
```

- `gpu_types=[]`: Slurm has room for 500 nodes (`MaxNodeCount`), and each pod that a job may have takes one of them for each GPU model that we know, and one more. With twelve pods and nine models that would be 120, without them it is 12. A job of this track can then name only a class, no model.
- `NVIDIA_DRIVER_CAPABILITIES=all` gives the pods the driver's libraries for ray tracing. Without them Blender takes CUDA, which is slower. The log of each job says which one it is.

Then look once whether Blender runs in the image, and with which device. `libs.sh` fetches what the image lacks, without root:

```sh
$W/TRACK/run sbatch --wait -p medium --gpus=1 --mem=16G -t 15 --container=ghcr.io/ucsd-ets/parasol-nvidia-dl:latest -o $W/film/log/libs.out --wrap "bash $W/film/bin/libs.sh $W/film; nvidia-smi"
cat $W/film/log/libs.out
```

## Three sizes

The size is in `$W/film/film.conf`. Go on to the next only when the one before is right.

| | First | Second | Full |
|---|---|---|---|
| `ROCKS` | 40 | 300 | 1000 |
| `FRAMES`, `CHUNK`, `XLARGE` | 24, 4, 2 | 240, 10, 12 | 1440, 10, 48 |
| `FRAMES_B`, `OTHERS` | 8, `medium:1` | 96, `"medium:2 large:2"` | 480, `"medium:8 large:4"` |
| `POSTER_PODS`, `POSTER_GPUS` | 2, 1 | 3, 4 | 12, 4 |
| GPUs at once | 3 | 16 | 60 |

- Start each size in a new directory (`setup.sh` again), because what is there already is not made again.
- **After the first size set `SAMPLES`** so that a frame takes 15 to 25 seconds on class `xlarge`. The last job says how long a frame took. With 20 seconds the full film is 10 minutes of work for 48 GPUs.
  Too few make a film with noise, and too short jobs show only how fast pods start.
- `RESERVATION=res-NUMBER` takes one booking for film A and for the poster. With `on-demand` each job of the array has a lease of its own, for 45 minutes (`-t` in `frames.sh`), which ends with the job.
- Whether all jobs of an array really share one booking has not been tried. The first size with a booking of 2 GPUs shows it.

## The run

In three terminals:

```sh
test/live/watch.py watch $W/watch.json -n $(basename ~) -l slurm-probe=TRACK
$W/TRACK/run bash $W/film/bin/submit.sh $W/film
test/live/film/sabotage.sh TRACK 5                   # when the first frames of film A are there: ls $W/film/a
```

If something is missing at the end, call `submit.sh` again: it makes only rocks and frames that are not there. To stop: `$W/TRACK/run scancel -u $(basename ~)`.

## What is right

```sh
cat $W/film/log/film-cut-*.out
test/live/watch.py report $W/watch.json --gpus 48 --gpu-class xlarge
$W/TRACK/run sacct -X -o JobID,JobName%12,State,Elapsed,AllocTRES%50 | grep -v COMPLETED
```

- The last job says `ok` for both films and the poster. It counts 48 different GPUs for the poster.
- The log of the poster says that the noise is as much smaller as it has to be. If two GPUs had made the same picture, it would not be.
- `watch.py` saw 48 GPUs of class `xlarge` at once, and no gang of Galends that stood there in part.
- `sacct` has no job that did not end well. The jobs whose pods were killed have ended `COMPLETED` all the same.
- "Rendered twice" is 0. A frame counts as rendered only when it is whole, so one that was cut off is not in that number.

Write down as well: the time from `submit.sh` until all CPUs and until 48 GPUs were busy; the most pods at once; how long `squeue` takes with 1000 jobs; and what `broker.log` says of refusals.

## What will perhaps break

- **The broker with hundreds of pods.** It has never had more than a few dozen. Each new job is one change in Slurm and one request to Kubernetes, one after another.
- **NFS**, when 400 pods start and read the same scripts at once, or 48 load `rocks.npz`.
- **The controller's container** has 2 CPUs and 2 GB in a track of `cluster.sh`.
- **The pull of the image** on machines that do not have it. Run the second size on the same day.

## Afterwards

Copy the films, the poster, `watch.json` and `film/log` away, then `test/live/remove.sh TRACK`. Set the limits back.
