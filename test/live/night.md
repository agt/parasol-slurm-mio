# Many users at once: the night before the deadline

30 to 50 test accounts, each with a Slurm of its own, submit for 20 minutes what students submit: arrays, chains, typed `srun` and `salloc`, jobs with a GPU of each class, and jobs of one to four pods through Galends.
Together they want more than the cluster has. Some lose the head of their Slurm, and some a pod. This is what a release has to stand; `film.md` is the show for one user.

Nothing here has been tried with a second user yet (`docs/plan.md`), so it begins with two.

## Before

- **Test accounts** that are used for nothing else, with the rights and the quota of a student, in one course. `night.sh stop` cancels all jobs of these accounts. Never put a student's account on the list.
- You can run commands as each of them, such as with a key for `ssh` that is there for these accounts (`AS` in `night.conf`).
- `slurm-mio` from a release on the login node, with `galends_classes` as it will be, and with `job_limit.pods` of 4 for the gangs of several pods:
  `SETTINGS='{"galends_classes": ["large", "xlarge"], "job_limit": {"pods": 4}}'` in `site.conf`. Without that set `GANG_PODS=1`.
- For `watch.py` over all users somebody who may list pods and Jobs in all namespaces.
- A time that is agreed on. With 50 users this fills the GPUs for about an hour, and students get less. Leases count against the group of the course.

## The run

```sh
cp test/live/night/night.conf my.conf                       # set AS and PLACE, and say in users.txt who takes part, one name in each line
N="test/live/night/night.sh my.conf users.txt"
$N check                                                    # each opens its Slurm and runs one job
test/live/watch.py watch night.json                         # in a second terminal, until the end
$N start
$N status                                                   # submitting, submitted, done
$N collect results-$(date +%F)
test/live/watch.py report night.json --gpus 48 --gpu-class xlarge
```

| | Users | `MINUTES` | `FAULTS` | Go on if |
|---|---|---|---|---|
| First | 2 | 5 | no | Both are `ok`, and neither sees the jobs of the other |
| Second | 10 | 10 | yes | All are `ok`, and a shell opens in the usual time |
| Full | 30 to 50 | 20 | yes | |

In the first two leave out `--gpus 48`: there are not enough jobs for all GPUs. `$N stop` ends it at once.

## What is right

- **No job is lost, and none runs twice.** Each job writes down itself that it began and ended (`ran/`), and `user.sh` compares that with what it has submitted, and with `sacct`. One that lost its pod may begin again, but ends once.
- **All 48 GPUs of class `xlarge` are busy at once**, and nearly all while others wait (`watch.py`). If the number is much lower, look whether Galends or Kubernetes holds back.
- **No gang of Galends stands there in part** for more than 90 seconds, which is time for the start.
- **A new user gets a shell.** `collect` says how long `slurm-mio` took: `first` is the first command of the evening, with the start of the head. `srun` and `salloc` have the wait for a pod in them.
- **Those who lost the head** (one of five) have no fault: the next command made a new head, and it went on where the old one stopped.
- Nobody's jobs are cancelled for a quota, and nobody waits because of another user's Slurm.

If `sbatch` fails while a head is replaced, the job may be there or not. Such a job counts as "doubt" and is right either way, but never twice.

## Results

Put `results`, the report of `watch.py`, the number of users, the versions and each fault into `docs/full-cluster.md`. The files of each user are in the directory of `collect`; their `~/private/.slurm-mio/log/` stays in the accounts.
