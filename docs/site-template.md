# The site's part of the pods, outside of the images

Status on 2027-01-01. This is a design, and nothing of it is in the code. A prototype has tried most of it ([what was tried, and what not](#what-was-tried-and-what-not)). It is not in this repository, and neither are the scripts that counted and compared.
Nobody but Adam has used slurm-mio so far (Adam, 1 January), so nothing here makes room for older heads, clients or settings. The head is a bare pod only until PARASOL's webhook is mended. Soon a Deployment or a StatefulSet keeps it (Adam, 1 January), and this page counts on that.
Numbers of areas are those of [site-inventory.md](site-inventory.md). [site-nrp.md](site-nrp.md) holds the design against a second cluster, the National Research Platform (NRP).

**In short**

- **One file for the site.** What PARASOL adds to our pods goes into `site.yaml`. It has a part for all pods, one for the head alone, one for the pods of jobs alone, and one for the Kubernetes Job around them. PARASOL's has 81 lines. It lies in one ConfigMap for the whole cluster.
- **Only the site's part, and not the whole pods.** Here the design differs from the first idea. Our own part of the pods has changed 16 times since 20 December. A site with a copy of the whole would have missed all 16, and nine of them [without any error](#not-the-whole-pods).
- **Jinja2, but only inside the texts of a YAML file that has been read already.** A condition stands beside a part: `when: gpu_type`. So no name of a user or a workspace can change what the file means, and a misspelt name is found before the file is installed.
- **`suspend: true` is a line of that file**, with `when: reservation`. A condition on the GPU class works as well, but [would be a second list of the same classes](#suspend-and-the-gpu-class).
- **The file is the same for a Deployment and for a StatefulSet.** I would take [the Deployment](#what-keeps-the-head), **but only if a lock in `~/private` holds between two machines, and if the head notices when it has lost it**. Two commands show the first, and nobody has tried them on PARASOL. The second is new code: version 4 of NFS gives the lock of a machine away when that is cut off for a while. A StatefulSet needs no lock, but it gives no new head as long as the machine of the old one does not answer.
- **All of it is advice** (Adam, 1 January). Kubernetes enforces. So the broker no longer refuses a job because it is larger than usual. It still refuses one that no machine can hold. [What follows from that](#advice-and-no-lock)
- **The login node needs nothing new**, neither `jq` nor Python. And a new image no longer needs a new client there.
- **What I would do:** [steps](#steps) 0 to 2 now. They mend faults and take our policy out. At the same time ask NRP [the question that can end the plan there](site-nrp.md#ask-nrp-first), and look for two groups who want it. If there are two who want it with what NRP allows, build steps 3 and 4, the file itself, before PARASOL has its first users: they are cheapest while nobody has a head. But these users should not wait for that without an end.
  If nobody but PARASOL will use it, leave the pods in the code: up to now the file [would have saved no image](#is-it-worth-it).
- **Fourteen faults of today came out on the way** ([list](#faults-of-today)). They do not wait for this design. The worst on PARASOL: a full personal home ends the broker for good, a typing mistake in `--container` can hold a GPU for six weeks, the shell gets all GPUs of its machine if its image asks for them, and a job of several pods can be ended ten minutes after its head is lost.

## PARASOL's file

This is all that is PARASOL's own in the two descriptions of pods, with the lists and numbers that our code needs to know. The prototype makes the same pods from it as the code does today, but for what this design itself adds (at the head a label, two annotations and the file, at each Kubernetes Job two annotations), and for one variable in the shell that mends a fault. The second part of `head` is only there for the bare pod, and goes with it.

```yaml
# What PARASOL adds to the pods of slurm-mio: the head of each user, and the pods of their jobs.
version: 1

vars:
  tini: /opt/k8s-support/bin/tini
  initenv: /opt/k8s-support/bin/initenv-createhomedir.sh          # gives the container the user's name, groups and home directory

# What has to be known before a job has pods. The names are those of head/slurm_mio/settings.json
settings:
  gpu_classes: [xsmall, small, medium, large, xlarge]
  gpu_types: ["1080", 1080ti, 2080ti, a30, a5000, a100, h100, l40s, rtxtitan]
  gpu_type_class: {a5000: medium, h100: medium, l40s: large}
  default_gpu_class: small
  galends_classes: [medium, large, xlarge]                        # jobs of these get a "reservation" below
  passing_refusals: [course lookup failed]                        # what the webhook says when it cannot look up the workspace just now
  largest_pod: {cpus: 128, memory_mb: 655360, gpus: 8}            # the largest machine. More in one pod is refused
  job_limit: {pods: 8, cpus: 128, memory_mb: 655360, gpus: 8}     # what is usual for one job. More gets a note
  user_limit: {pods: 40, cpus: 512, memory_mb: 2097152, gpus: 16} # what one user has at once. The rest waits in Slurm's queue
  default_minutes: 360
  default_mb_per_cpu: 2048
  request_divisor: 2                                              # only for jobs with --oversubscribe and without GPUs
  head_kind: Pod                                                  # for now, see below

# Before each command that somebody types in the shell of the head
session: [/opt/k8s-support/bin/initenv-createhomedir.sh]

pod:                                                              # all pods
  metadata:
    labels:                                                       # the admission webhook adds the storage, the groups and /opt/k8s-support by these
      dsmlp/user: "{{ user }}"
      dsmlp/course: "{{ workspace }}"
  spec:
    priorityClassName: normal
    affinity:                                                     # special machines rather not: it is only a wish
      nodeAffinity:
        preferredDuringSchedulingIgnoredDuringExecution:
        - weight: 10
          preference: {matchExpressions: [{key: dsmlp/unique-node, operator: DoesNotExist}]}

head:
- spec:
    containers:
    - name: shell
      command: "{{ ['/bin/bash', '-p', vars.initenv] + command.environment + [vars.tini, '--'] + command.stay }}"        # kubesh looks for initenv as the third word
      env: [{name: TZ, value: PST8PDT}]
    - name: slurmctld
      command: "{{ [vars.tini, '--', vars.initenv] + command.slurmctld }}"
      env: [{name: TZ, value: PST8PDT}]
- spec:                                                           # For now. This part goes, and head_kind, when the webhook serves all containers and sets no deadline: then a Deployment can keep the head
    activeDeadlineSeconds: 2147483647                             # without one the webhook sets six hours
    containers:
    - name: slurmctld                                             # the webhook serves only the first container, so this one names its volumes itself
      env: [{name: HOME, value: "/home/{{ user }}"}]
      volumeMounts:
      - {name: course-workspace, mountPath: "/home/{{ user }}", subPath: "home/{{ user }}"}
      - {name: home, mountPath: "/home/{{ user }}/private"}
      - {name: support, mountPath: /opt/k8s-support}

job:
- spec:
    containers:
    - name: job
      command: "{{ [vars.tini, '--', vars.initenv] + command.job }}"
      env: [{name: TZ, value: PST8PDT}, {name: XDG_CACHE_HOME, value: /tmp/xdg-cache}]
      volumeMounts: [{name: scratch, mountPath: /scratch}]
    volumes: [{name: scratch, emptyDir: {}}]
- when: gpu_class
  metadata: {labels: {gpu-class: "{{ gpu_class }}"}}              # without it the webhook takes its own default
- when: gpu_type
  spec: {nodeSelector: {gputype: "{{ gpu_type }}"}}

gang:                                                             # the Kubernetes Job around the pods of one Slurm job
- when: reservation                                               # Galends wakes it when a booking or a lease covers all its pods
  metadata:
    labels:
      galends/admission-mode: "{{ reservation.mode }}"
    annotations:
      galends/usage-group: "{{ workspace }}"
      galends/reservation-id: "{{ 'res-' ~ reservation.booking if reservation.booking else none }}"
      galends/minimum-runtime-seconds: "{{ none if reservation.booking else reservation.seconds | string }}"
  spec: {suspend: true}
```

## How the file is read

| Section | For |
|---|---|
| `settings` | Data, with the names of `settings.json`. The rules for `sbatch` and the broker read it. The other sections get what follows from it, such as `gpu_class` and `reservation` |
| `vars` | Names that the file gives to itself |
| `session` | The words that the client puts before each command that somebody types in the shell |
| `pod` | All pods: the head and the jobs |
| `head` | The head's pod alone |
| `job` | The pods of jobs alone |
| `gang` | The Kubernetes Job around the pods of one Slurm job |

Each of the last four is a part of a Pod (`gang`: of a Kubernetes Job), or a list of such parts, each with its own `when`. `slurm-mio-site` fills in what the head needs once, when the file is installed. The broker fills in the rest for each job.

**In what order.** Our defaults first, then `pod`, then `head` or `job`, then `gang`, and at the end [what has to be ours](#what-stays-ours-and-comes-last). Each is laid over what is there, as `kubectl patch` does it (strategic merge): containers, volumes, variables and mounts are found by
their name or path, and `null` takes a key away. One thing differs on purpose: what is new comes behind ours, and with `kubectl` in front of it. PARASOL's webhook serves only the first container as yet, and our own code looks for the first one, too.

**What does not add up.** Lists without names are replaced whole, above all `tolerations` and the terms of an affinity. If one part asks for CUDA 12 and a later one for a model, only the model is left. `check` says so, if one of the jobs that it makes gets both parts. What is written as a `nodeSelector` does add up, so a file should choose machines that way where it can.

**What is filled in.** Any text with `{{ }}` in these four sections. If it is nothing else but one expression, it becomes the value itself: a list, a number, or `none`, which takes the key away. That is how the start commands work: the site puts its words around `command.job`, and never writes ours down. In the other sections `{{ }}` is an error.

**`when`** is an expression, and only at the top of a part. There is no `{% if %}` around lines, and there cannot be: the file is YAML before anything is filled in.

**`name: "*"`** among the containers means each one that is there, also one that we add in a later version. Without it the settings that a strict namespace asks of every container (`securityContext`) would be missing in the next one of ours.

The names:

| Name | Where | What |
|---|---|---|
| `user`, `workspace`, `namespace`, `cluster`, `image`, `uid`, `gid`, `groups` | everywhere | Who starts the head, and with what. In `pod` and `head` they can be written into a text, but not tested, because the head's part is filled in before anybody has started a head. `workspace == "X"` is an error there, and not simply false |
| `head_image`, `role`, `vars` | everywhere | The image of the controller; `head` or `job`; the file's own names |
| `command` | `head`, `job` | Our part of each start command: `environment`, `stay` and `slurmctld`, or `job` |
| `gpus`, `gpu_type`, `gpu_class`, `cpus`, `memory_mb`, `pods`, `minutes`, `share`, `job`, `gang` | `job`, `gang` | What the broker has understood of the Slurm job. `gpus`, `cpus` and `memory_mb` are for each pod. `minutes` is nothing for a job without an end |
| `reservation` | `job`, `gang` | Nothing, or `mode`, `seconds` and `booking` |

A name that is not there is an error, with its place in the file, when the file is read. That holds also in a branch that hardly any job takes, and for a line of a table (`vars.paths.big`). Where the job says which line, as in `vars.products[gpu_type]`, only a job can show it, and `check` makes one for each model.
Two equal keys are an error, too, and so are a key with `{{ }}` in it, and a condition that is nothing but a number or a text.

`check` finds the rest: an amount such as `64MB`, a number where Kubernetes wants a text (a label, an annotation, a `nodeSelector`, a variable), a condition on a class or a model that stands in no list, and numbers with which no job or no head could start. It makes the usual jobs, and looks for one more for each part that none of them gets, such as one with 4 GPUs for `when: gpus == 4`.
What may be right all the same it only tells: a part for which it finds no job, or that nothing uses, a condition that every job meets, such as `gpus >= 0`, and a GPU model for which nothing in the pod asks.

## How it gets into the pods

```
site.yaml, in git                    no passwords in it: every user can read the ConfigMap
   |   slurm-mio-site check site.yaml                            makes the head and 144 kinds of jobs from it, and one for each part that none of them gets
   |   slurm-mio-site samples NAMESPACE USER WORKSPACE site.yaml
   |        | kubectl create --dry-run=server --validate=strict -f -                            what does the cluster itself say to them?
   |   slurm-mio-site configmap slurm-mio/slurm-mio-site HEAD_IMAGE=... site.yaml               checks again, and prints nothing if there is a fault
   |        | kubectl apply --server-side -f -
   v
ConfigMap slurm-mio/slurm-mio-site     two keys: site.yaml, and head.json, which is the whole head with the site's part in it
   |   kubectl get configmap, as the user
   v
slurm-mio on the login node            puts in @USER@, @WORKSPACE@ and the like, and creates the head, as today
   v
the head's pod                         carries site.yaml in its annotation slurm-mio/site, which the controller's container sees as a file
   |   the broker, for each Slurm job
   v
Kubernetes Job
```

`slurm-mio-site` is a program in the controller's image (`docker run --rm -u "$(id -u)" -v "$PWD:/site" -w /site IMAGE slurm-mio-site ...`, or in any pod with that image that sees the file), beside our own part of both pods. So what it makes always fits that image. It only prints, and the administrator's own `kubectl` sends it. The name of the image has to be given to it,
because no program can see what its own image is called.

This answers what the inventory had left open:

| Question | Answer |
|---|---|
| One ConfigMap in each namespace, or one for all? | **One for all.** Users need one new right: `get` for this one ConfigMap, by a Role in its own namespace. A pod cannot mount a ConfigMap of another namespace, so the head's pod carries the file itself, and its account needs no right. A copy in each namespace would need somebody who keeps all of them up to date |
| `jq` on the login node (Adam, 1 January)? | **Not needed.** The site's part is put in once, at the installation. With `jq` there, two programs in two languages would have to read one file in the same way, and `jq` cannot read Jinja2 |
| When does a change count? | **For heads that start after it.** A head keeps the file with which it was started, so the head and its jobs never differ. One that Kubernetes brings back has the file of the one before. How to get it at once stands below |
| What if client, file and image are of different ages? | File and image are in one ConfigMap, so they cannot be. A client that is too old or too new for them says so (tried). A new version is one `kubectl apply`, and so is the way back, but not over another major release of Slurm: an older `slurmctld` does not read the state of a newer one. Today the description of the head comes with the client and that of the jobs with the image. Of 110 pairs of different ages that were tried, 70 had a fault, and none said so |
| What if the file is wrong? | `check` and the dry run find most of it before it is installed. If it gets through, a head says at its start that the description of the cluster cannot be used, and the client shows that. If only one kind of job is wrong, only such jobs are held, with the line of the file as the reason, and the others start (tried). **What is only misspelt in a value passes both:** `dsmlp/corse`, a label that no machine has, or a wrong path of `initenv`, with which no head starts any more. So whoever changes the file starts a head of their own with it first, and one small job for each class |
| What is the worst that can happen? | **A file that moves our own data**, by `SLURM_MIO_DATA` or a mount of `slurmctld`. The next head of each user begins with an empty queue and with number 1000, and if it finds pods of jobs that still run, it deletes them after three minutes. `check` always says where the data lies, but not that it was at another place before. So it should also get the file that is installed, and say what is different, and a head that finds Kubernetes Jobs of its own but no state should stop with a message. The prototype has neither yet. **The next worst, on PARASOL:** a line that no machine of a class can meet. Then a job gets its lease and no machine, and until it gives up Galends lets nobody start on demand in that class (tried with its real controller) |
| What if the ConfigMap is gone? | No new head starts, and the client says why. Heads that run do not need it |

**To get a change at once**, each user can call `kubectl delete deployment slurm-mio-head` (today `pod`), and then `slurm-mio`. The queue and the batch jobs stay. Open shells end, and each `srun` and `salloc` that was typed in them. (`slurm-mio --stop` is not enough: it refuses while there are jobs.) For all users at once:

- After a change of `settings`, `job` or `gang`: write the new file into the annotation `slurm-mio/site` in the pod template of each Deployment (`kubectl patch`). Kubernetes then starts each head anew by itself, also one that still has an older pod on a machine that does not answer (both tried).
- After any other change, or with a new image: `kubectl delete deployments -A -l slurm-mio/role=head`. Then each user has to call `slurm-mio` once. Until they do, none of their waiting jobs starts, also none with a booking, and [fault 12](#faults-of-today) meets the jobs that run. So not before that one is mended.

What the old file has done stays done: a held job waits for `scontrol release`, and a gang that waits keeps its pods, because it could have a lease.

**The dry run** has to ask for the pods, too, and not only for the Jobs: Kubernetes looks at the pods of a Job only when it makes them. `samples` prints both. On PARASOL the user and the workspace have to be real, because the webhook looks them up. It refuses samples with more GPUs than that user may have, and this says nothing about the file.

**The name of the ConfigMap** is in `client.conf`, where `MANIFEST` is today. `MANIFEST` can still be a file, which `slurm-mio-site prepare` writes: to try a new file with one head before all get it, for tests, and for a cluster where nobody can make a ConfigMap for all. Files can be laid over each other, so a trial of one number is a second file of two lines.
Then `SETTINGS` in `site.conf` can go. It is a second way to say the same, and the only one that no check sees.

**Who has which file?** A label with a hash of the file on each head would show it. That is not in the prototype.

## What stays ours, and comes last

Over the site's part we lay: the names of all objects, our labels and annotations (`slurm-mio/...`), the variables `SLURM_MIO_*` that we set ourselves, the number of pods, the CPUs, memory and GPUs of the job, the deadline of its pods, the init container that brings Slurm, our volumes and their mounts, and how the pods find each other (`subdomain`, `dnsConfig`).
What the site says in the same fields has no effect, and `check` tells it. What it adds beside them stays, such as the `ephemeral-storage` of that init container, which NRP's file needs. Two variables are for the site to set: `SLURM_MIO_DATA`, where our data is, and `SLURM_MIO_JOB_PREFIX`, with which the names of gangs begin.

These have to hold for the finished pods, or our own code breaks. `check` looks at each of them:

- `shell` and `slurmctld` are the first containers of the head, and `job` is the first of a job's pod.
- Each start command ends with ours.
- The pods of a job are Guaranteed, unless it has the mark `share`. So one more container needs limits that are equal to its requests.
- The Kubernetes Job sleeps if the job has a reservation, and only then. What it tells Galends is what the broker has decided: the mode, and the seconds or the booking.
- The head has no `shareProcessNamespace`.
- `slurmctld` has a `HOME`, from the file or from a webhook. Without one no head starts.
- The shell and the jobs see the data directory of `slurmctld` at the same path. (On PARASOL only the webhook knows whether they do. `check` then names the volume, and a person has to look.) And what the shell and the jobs share, `slurmctld` should see, too, or `sbatch` is refused there.

**Our defaults** come first, and the site can change them: the pull policy (not that of the container that brings Slurm), the size of the head, and two variables that are right on any cluster, `OMPI_MCA_coll_ucc_enable=0`, and `NVIDIA_VISIBLE_DEVICES=void` for the shell and for a job without GPUs. They were in PARASOL's file at first, and the file for NRP had then forgotten both.
Two programs belong here, too, and the prototype does not have them yet: `tini`, and the library `nss_wrapper`, by which the pods of a job know each other. Both come from PARASOL's `/opt/k8s-support` today. They should be in our image beside Slurm.

## What keeps the head

`head` describes the pod, and not what keeps it. From the same part the prototype makes a Deployment and a StatefulSet, each with one pod and with PARASOL's labels, and Kubernetes' own controllers made the pod with the file in it (tried). On that day PARASOL's file loses ten lines: the deadline, `HOME`, and the three mounts by the names of the webhook's volumes.

**The webhook has to learn two things:** to serve all containers, and to leave a pod without a deadline alone. Kubernetes takes neither the deadline nor those mounts in a Deployment or a StatefulSet (tried). If it learns only the first, each head ends after six hours, with all its shells.

**I would take the Deployment, but only if the lock in `$DATA` can be trusted.** With a Deployment two heads of one user can be there at once, and nothing but this lock keeps the second one away from the jobs of the first. Two things have to be right:

1. *The lock holds between two machines.* Nobody has tried it on PARASOL's NFS: what `docs/plan.md` says of it was seen on a small Kubernetes in one container. Two pods on two machines show it:

   ```sh
   flock ~/private/lock-test sleep 60                  # in the first pod
   flock -n ~/private/lock-test true; echo $?          # in the second, while the first one sleeps. 1: the lock holds. 0: it does not
   grep private /proc/mounts                           # the version of NFS (vers=), and local_lock, which has to be none
   ```

2. *The head notices when it has lost the lock.* The two commands do not show this. With version 4 of NFS the server gives the lock of a machine away when it has heard nothing from it for a while (90 seconds on a Linux server), also if that machine is only cut off and its `slurmctld` still runs. Kubernetes makes the new head after five and a half minutes, so that one gets the lock.
   The old one does not notice, because today's head asks for the lock once, at its start. When its network is back, both work on one state, and the old broker deletes the pods of jobs that still run (tried with stand-ins, and not with NFS). So before each round the head has to look whether the file `owner` beside the lock still names it. If not, it has to end at once, and `slurmctld` with KILL: after a TERM that would write its whole state once more.

With version 3 it is the other way round: a machine that is dead keeps its lock until it is up again. So there the Deployment brings no new head, either.

**Today's head needs both, too.** When a head has not ended 75 seconds after it was told to, the client takes it for lost and deletes it by force, and the next one trusts the lock. If the lock does not hold, I would take the StatefulSet, and delete nothing by force.

Tried with Kubernetes 1.37.4, its own controllers and stand-ins for the machines:

| What happens | Deployment | StatefulSet |
|---|---|---|
| The machine of the head does not answer any more | A new head on another one. On the small Kubernetes of `docs/plan.md` it was there after five minutes and a half, and then waited until the old `slurmctld` was gone. On PARASOL nobody has tried it | **No new head** until the machine is back, or somebody forces the delete. NRP forbids that, and runs [a job of its own](https://nrp.ai/documentation/admindocs/ai/managing_models/) to get around it for its models |
| The pod is deleted, or its machine is drained | The new one starts while the old one still ends. So the lock has to hold | The new one waits until the old one is gone. That is better where nobody can trust the lock |
| The machine runs short of memory | A new one. The old one stays in the list as `Failed`, and the client has to pass over it | A new one with the same name |
| The webhook or a quota refuses the pod | The first reason stands in the conditions of the Deployment, and a later one only in an Event. Kubernetes tries again, each time after twice as long, in the end after 17 minutes | The same, but each reason is only in an Event |
| The name | The pod's is another one each time. Its host name is ours | Both are `slurm-mio-head-0`, whatever the file says. `slurm.conf` follows by itself (`local_conf`). But the pods of jobs do not find that name, and MPICH's `mpirun` in a `salloc` needs it (`searches` in `pods.py`) |

What changes in our code, beside this design:

- **To close, the head deletes the Deployment**, and not its pod. If that is gone already, this has to count as done: today's code would take jobs again, in a head that ends. So do `--stop`, and `--reset`, which has to delete the pod as well, but after the Deployment. Without that the pod keeps its 40 seconds, and the other way round Kubernetes makes a new one (both tried).
  Both then have to wait only for the pod that they end. Today they wait for all with our labels: with an older one on a machine that does not answer each takes a full minute, and `--stop` ends with an error (tried).
  I would not scale it to 0, as it was until 23 December: an old Deployment keeps the old file and the old images, and on NRP its two weeks go on.
- **The Deployment is not `Recreate`**, but `RollingUpdate` with `maxSurge: 0` and `maxUnavailable: 1`. After a change of the file `Recreate` waits for each older pod, also for one whose machine does not answer: the head that runs ends, and the next one comes only when its user calls `slurm-mio`. The other way it comes at once (both tried). It needs the lock, as a Deployment does anyway.
- **It keeps no old versions** (`revisionHistoryLimit: 0`). Otherwise each change that is patched into a running head leaves a ReplicaSet with the old file in it. The prototype has this line and the one before.
- **Rights.** The head's account has to delete the Deployment, and each user has to make, read and delete one. Whether PARASOL allows that I cannot see from here.
- **The client** asks the Deployment whether there is a head, and with which workspace and image, as until 23 December. The labels lead only to its pod. If the Deployment has none, the client shows the reason, deletes it and makes it anew. Then Kubernetes tries at once, and the reason is the one of now (tried).
- **The force delete goes**, with all of `make_room`: the next pod has another name. The old pod then stays in the list until its machine is back. So `publishNotReadyAddresses` has to go from the Service `slurm-mio-head`: otherwise that name leads to both, and MPICH's `mpirun` in the shell may try the dead one.
- **A head that waits for the lock** has to tell the client so. Today only its own log says it.
- **`launch.sh -H -N pod/slurm-mio-head`** does not find the head by that name any more, and has to look for its labels.
- **The live tests:** `remove.sh` and the hint of `install.sh` have to delete the Deployment first, or it makes a new head while the data is being deleted. And `open` and `reset` in `faults.sh` count on a head that does not come back.
- [Fault 12](#faults-of-today) gets smaller, but does not go: a head is then away for minutes, and not until its user comes back. After the loss of a machine that can still be too long: of the ten minutes five and a half are over before Kubernetes makes the new pod, and its machine may have to fetch the image of the shell first.

## Where this differs from the first idea

### Not the whole pods

The idea was a template of the whole head and the whole pod of a job in the ConfigMap. Three things speak against it:

- **The file is there to be changed without this repository, and our own part changes often.** Since the first day on which all live checks passed, 21 commits have changed one of the two descriptions: 14 only our part, 5 only PARASOL's, 2 both. Who has a copy of the whole has to carry each of the 16 changes of ours over by hand.
  In those days that was more than once a day. Here `slurm-mio-site` does it: 12 of 15 later changes of ours would have gone through without anybody touching the site's file.
- **Who misses one mostly does not hear it.** Of the 16, five would have failed loudly and two would have done no harm. **Nine would have been silent.** With `a60b99c` missed, no head closes any more, and `slurm-mio --stop` says "your Slurm does not run" while it runs. Without `ae44e98`, `slurm-mio --reset` does nothing and says that it has worked.
  Without `a72b090`, a job of 20 days ends after 14, without a word. A number in the template that each image checks would make them loud. But then a site stands still after each change until somebody has done the work.
  The next one is planned already: [what keeps the head](#what-keeps-the-head). Here it costs a site nothing, and PARASOL ten lines less.
- **What our own code reads back** ([inventory](site-inventory.md#what-our-own-code-reads-back)) would stand in a file where nobody sees that it must not change: names of containers, our annotations, the end of a start command.

**For whom this counts:** for a copy that lives outside of this repository, and a second site has one from its first day. If PARASOL's template lay beside this code, and the same person changed both, whole pods would work as well.

PARASOL's part is small: about a fifth of the fields of the head, and of a job's pod. Who wants to see the whole still can: `slurm-mio-site prepare` prints the head, and `samples` the pods of jobs.

### `suspend` and the GPU class

The obvious line is `when: gpus and gpu_class in ["medium", "large", "xlarge"]`, and it works: for all 2976 combinations that the broker can make, the prototype gives the same Kubernetes Jobs with it. I would still write `when: reservation`:

- **The classes have to be known before there is a pod.** At `sbatch`, `job_submit.lua` reads `--reservation`, tells the user that the job runs on demand, and refuses a job without GPUs. The broker does not let a job without an end ask for a lease, and lets those that wait for a booking overtake. So the list is data
  (`galends_classes: [medium, large, xlarge]`), and a list in the condition is a second one. If the two differ, jobs are held, or ask for GPUs without a reservation. `check` finds both.
- **The broker decides more than yes or no:** which booking, for how long, or on demand. The file gets that result as `reservation`, and has to pass it on.

It is still the class that decides, and it is still one line of the file. And whatever the condition is, `suspend` alone is not enough: Galends looks only at Jobs with its label. One that sleeps without it is never woken, and nobody says why (tried with its real controller).

**What this part of the file does not give:**

- *For PARASOL it gains little.* These are ten lines, and their words are fixed in Galends. What they mean stays in our code: how long, which booking, when to give up, what to tell the user. The gain is that another site has none of it in its pods. One setting of Galends, `REQUIRED_GROUP_LABEL`, would no longer need a new image.
- *It is the part where a mistake hurts most, and is heard least.* With wrong seconds a job is stopped early, and with a wrong group somebody else pays. `check` compares the mode, the seconds and the booking with what the broker has decided. The group it cannot know.
- *It does not make other queues work.* For Kueue the file can write what is needed, its label `queue-name`, and a job ran so with the real Kueue. But why a job waits stands in an object of Kueue's own, which our broker does not read. So the user would see that it waits, and never why. To change that needs code, and with one example alone I would not write it.

## Jinja2 and the other ways

| Way | |
|---|---|
| **Jinja2 inside the texts of YAML that has been read** | **Chosen.** 0.2 ms for a job. Two packages more in the controller's image (`python3-jinja2`, `python3-yaml`), 2 MiB on 110. Ansible works in the same way |
| Jinja2, or Go's templates as in Helm, over the text of the whole file | A user called `1234` becomes a number, `no` becomes false, and a wrong indentation puts a field at another place without an error. Jupyter Enterprise Gateway works so, and had two critical holes from it in 2026 (CVE-2026-44181, CVE-2026-44182) |
| Plain comparisons as data, `match: {gpu_class: [large]}` | **Enough for PARASOL.** Its whole file was written so as a trial, and gave the same pods with nothing but the standard library. But NRP needs a table from the GPU model to a label, numbers that stay numbers, and `pods > 1`. Each such wish would be a change of our code. If no second site comes, this is the smaller choice |
| `jq`, on both sides | The file would be a program. A misspelt name is `null` without an error, 1.6 and 1.7 differ, and the broker would need a process for each job |
| `kubectl kustomize`, `kubectl patch` | They merge, but have no conditions and no "each container", and take 45 ms for each job. A test of the prototype compares our merge with theirs |
| A hook in Python, as in JupyterHub | It can do everything, so nothing can be checked before. And it breaks with changes of our code |
| The cluster does it: a webhook, or Kubernetes' own MutatingAdmissionPolicy (stable since 1.36) | **The better place for what every pod on PARASOL needs**, ours or not. A policy with one ConfigMap for all could add labels, mounts, priority and tolerations, and even `suspend` (tried on a server). But only an administrator of the cluster can make one, a tenant of NRP cannot, and the rules and the broker would still need their lists from somewhere. Both can live side by side |

Of a dozen other programs that lay a site's part over a pod (GitLab Runner, GitHub's runners, Airflow, Spark, JupyterHub, Slinky's operator for Slurm) none has conditions in it. They have a part for each role, and named variants. So conditions should stay few, and ask for plain facts. PARASOL's file has three.
Most of them lay their own part over the site's at the end, as we do. Spark comes nearest to this design: it also carries the template to its own controller in the cluster, which makes the workers' pods from it.

The sandbox of Jinja2 is on. It keeps a slip from doing damage, and is no wall: who can write the file can name a command anyway.

## Advice, and no lock

What is configured here only helps users to stay within what is reasonable. What must hold, Kubernetes enforces. So each number is one of three kinds, and they should be treated differently:

| Kind | Today | In this design |
|---|---|---|
| **What is usual**: `job_limit` (8 pods, 128 CPUs, 8 GPUs for one job) | The broker refuses a larger job. This is the only refusal of today that is pure policy | `sbatch`, `srun` and `salloc` print a note, and the job goes on: "note: this job asks for 9 pods, and up to 8 are usual for one job here. It may wait for long. If you did not mean it: scancel". (For memory the prototype has no such note yet.) It is not held until somebody says yes: a job that was submitted in the evening would still stand there in the morning |
| **What exists**: the GPU models, the largest machine | Refused, with what there is | The same, but not as policy: `slurm.conf` has template machines for each, and Slurm itself refuses what fits none of them. The largest machine has to be right: with too little a job is refused that would fit, and with too much a job that says nothing of nodes becomes one pod that fits nowhere |
| **What Kubernetes refuses**: quotas, limits, a webhook | The broker waits or refuses, and shows the words of Kubernetes | The same, but [a fault of today](#faults-of-today) has to go first: most refusals of Kubernetes leave a job waiting for ever |

**A class can have a note of the site's** (`class_notes`), which `sbatch` prints. A part of the file can change what a job means, such as that it can be stopped at any time, but it cannot speak to the user. Without the note the first file for NRP did that to each job for an A100, and said nothing.

**`user_limit` is the one number that still holds somebody back** (40 pods and 16 GPUs at once for one user). Jobs wait for it although Kubernetes may have room, and Slurm refuses one that names a model and wants more than 40 pods. It is there so that they wait in Slurm's queue and not in Kubernetes'. Where a quota does that, it can go up. I have left it in all the same ([question 4](#questions-for-adam)), for three reasons:

- **A Job that sleeps for Galends has no pods, so quotas on pods, CPUs and GPUs do not count it.** Only one on the number of Jobs does (`count/jobs.batch`). Where there is none, `user_limit` alone keeps such jobs in Slurm's queue.
- **With such a quota today's broker has a fault** ([14](#faults-of-today)). With jobs on demand it waits as it should. But each job that waits for a booking it tries again in every round. That has to be mended before the number goes up.
- **Slurm takes 65536 machines at most**, and `slurm.conf` has a template for each of these pods and each GPU model. With PARASOL's nine models 6503 pods are the most. With one more `slurmctld` does not start, and so no head does (tried). `check` finds such a number.

Two things would go wrong if `job_limit` simply went away:

- **A job can then be larger than `user_limit`**, and would wait for ever. So it has to start as soon as nothing else of the user runs.
- **Slurm itself would refuse a job that names a model.** `slurm.conf` has as many templates of each GPU model as `job_limit.pods`, now 8. It needs as many as `user_limit.pods`, and a higher `MaxNodeCount`. A job that names a model cannot have more pods than that.

More that follows:

- The 8 pods of D11 become a note. Then only that note and the quota stand between a typing mistake and a job of 80 pods.
- `check` tells an administrator that a toleration for `gpu-class-reservation` lets jobs take GPUs without a reservation. That is a note, and no error.
- Since nothing here is a lock, a user could have a part of their own, `~/private/.slurm-mio-site.yaml`, for `settings`, `job` and `gang`. The names of modules are found in this order, too. I would wait until somebody asks: support does not see what stands there.
- **One thing is no advice: who may write the ConfigMap.** It has commands, images and mounts, and all users' pods are made from it. Who can change it can read everybody's files, as the one can who pushes the image. And it does not even need a pod: the client gives all of `head.json` to `kubectl create`, with the rights of whoever calls it.
  So the client should look first what is in it (`kubectl create --dry-run=client -o name`), and take nothing but our Services and one head. The prototype does not do that yet.

**Two places where Kubernetes does not hold what this relies on:**

- *PARASOL.* Galends keeps its machines free with a taint. A user can make pods, and so can write the toleration into one and go past the reservations. Galends has a policy against that, and ships it switched off (`admissionPolicy.enabled: false`). Once it is on, it only warns, until `validationActions` is `["Deny"]`. I cannot see from here how it is set.
- *NRP.* Its most important rules are kept by people: who reserves much more than they use, or has a job that only waits, is banned, and sometimes the whole namespace with them. There advice is worth more than here ([site-nrp.md](site-nrp.md)).

## What moves, and what stays

| Area | Goes into the file | Stays, and why |
|---|---|---|
| [1](site-inventory.md#1-workspaces) Workspaces | The label `dsmlp/course`, the controller's mount | How the login node finds the workspace, in `site.conf`: it is needed before anything else. And a label of our own, `slurm-mio/workspace`, for the client, which today reads PARASOL's back |
| [2](site-inventory.md#2-the-personal-home) Personal home | The controller's mount, and another place for our data (`SLURM_MIO_DATA`) | The path of `~/private/.slurm-mio-names` becomes a setting |
| [3](site-inventory.md#3-directories-of-one-pod) Directories of one pod | `/scratch`, `TMPDIR` | `POD_ONLY` can be made from the file. What the container of `slurmctld` has on an `emptyDir` or on its own disk, such as `/tmp`, belongs to one pod alone. Only its other mounts are what all pods share. Of a directory that it does not have at all it knows nothing, as today |
| [4](site-inventory.md#4-who-the-user-is-in-a-pod) Who the user is | The label `dsmlp/user` and `HOME`. Elsewhere the `securityContext`, and an init container that gives the number a name | `one_name` and `nss_wrapper`, which work inside the containers |
| [5](site-inventory.md#5-the-admission-webhook) The webhook | Labels, mounts by the names of its volumes, the head's deadline, and which of its refusals pass by themselves (`passing_refusals`) | [What keeps the head](#what-keeps-the-head). The prototype has a setting for it (`head_kind`), which goes with the bare pod, if all clusters take the same kind |
| [6](site-inventory.md#6-the-start-of-a-container) The start | `tini` and `initenv`, in all containers and before each session | `/opt/k8s-support/slurm`, the leftover, is deleted |
| [7](site-inventory.md#7-the-login-node) The login node | | All of it. It is in `site.conf`, as far as it can be set |
| [8](site-inventory.md#8-a-namespace-for-each-user) Namespace | The service account | The names of our objects. Where several users share a namespace they need the user's name ([site-nrp.md](site-nrp.md)) |
| [9](site-inventory.md#9-gpu-classes) GPU classes | The label `gpu-class`. The lists, as `settings` | What `-p` means. And the message of a job that waits for a GPU, which today is made from PARASOL's labels in the pod: class, model and resource come from an annotation of our own |
| [10](site-inventory.md#10-gpu-models) GPU models | The node selector. The list, as `settings` | As above |
| [11](site-inventory.md#11-how-a-pod-gets-its-gpus) How a pod gets its GPUs | The name of the resource for each model, as a setting (`gpu_resources`) | `gres.conf`, `CUDA_VISIBLE_DEVICES`: inside the pod |
| [12](site-inventory.md#12-gpu-reservations-galends) Galends | `suspend`, the label, the annotations. The classes and times, as `settings` | What to ask for, what Galends answers, and our words for it. That is a protocol with another program, and no description of a pod |
| [13](site-inventory.md#13-who-pays) Who pays | `galends/usage-group` | The account in `sacct` |
| [14](site-inventory.md#14-priorities) Priorities | `priorityClassName` | The QOS `normal` in `sacct`, which is something else |
| [15](site-inventory.md#15-limits-and-defaults) Limits | All of `settings.json`, and the size of the head. PARASOL's numbers stand in its file. `labels` and `job_env` are no settings any more: their place is in `pod` and `job` | What a site does not say keeps our value, such as the times of the broker. `check` names the numbers that a site has not said |
| [16](site-inventory.md#16-quotas) Quotas | | Plain Kubernetes. The webhook's words for its GPU quota can become a setting when a second site has other words |
| [17](site-inventory.md#17-special-machines) Special machines | The preference, and tolerations | |
| [18](site-inventory.md#18-images) Images | Pull policy and pull secrets. The controller's image is named in the ConfigMap | The default image of the shell, in `site.conf`. It could come from the ConfigMap, too: the client reads that before it makes the pod |
| [19](site-inventory.md#19-names-of-modules) Modules | | It is outside already. `site.names` and `site.images` could be two more keys of the ConfigMap |
| [20](site-inventory.md#20-variables-for-programs) Variables | `TZ`, `XDG_CACHE_HOME`, and any other | "Head only" does not hold for a variable: a job gets the environment of the shell |
| [21](site-inventory.md#21-other-tools-of-the-platform) Other tools | The order of the words in the shell's command, for `kubesh` and SSH | |
| [22](site-inventory.md#22-names-words-and-packages) Names and words | | "PARASOL" in three notes to users becomes a setting. The manual page and the packages stay |
| [23](site-inventory.md#23-the-live-tests) Live tests | | They have to make their head with `slurm-mio-site prepare`, or they test something else than users get |

The pod of the survey and the one that builds Slurm have PARASOL's labels, too. They are not worth a section. The ConfigMap can have a prepared one for the survey, like `head.json`. A cluster without a login node needs one more key, with what stands in `site.conf` today ([site-nrp.md](site-nrp.md#without-a-login-node)).

## Is it worth it?

**Up to now: no.** Counted from the first commit, and with the settings, PARASOL has changed its part 11 times. Four of these changes could have been made in such a file alone. Three are settings, which `SETTINGS` can change today. Four needed a new image all the same, because they were more than a description, such as the reservations. And none of the ten images so far would have been saved.
The next one, which is not built yet, would be the first. The head's description is outside of the image already, so there nothing is won.

**What it costs:** the prototype has some 920 lines of new Python with 310 lines of tests, and changes some 200 lines elsewhere. What [it lacks](#what-was-tried-and-what-not) comes on top. Then two packages in the image, a small language that an administrator has to learn, and one new place where a mistake stops all new heads at once.
If it is built before C1, the first users wait for it. The checks with GPUs need not: GPUs are sure only until 15 January (`docs/plan.md`), and what has run before step 3 still counts, because that makes the same Jobs.

**What it gives:**

- A second cluster without a second copy of the code. For NRP [the file](site-nrp.md#a-file-for-nrp) has 100 lines. But NRP also needs changes of our code that no template gives.
- Those who run PARASOL can change a mount, a taint or a label without building anything: one file, one check, one `kubectl apply`. Today that needs an image, which takes six minutes to build and took 7 hours with review, merge and tag (both are medians), and a new client on the login node. The review stays as it is. A class, a model and the time zone need no image today, either.
- PARASOL's part is there once. Today six things are in two places, and a test compares only one of them, the time zone.
- What the client says about the head and what the image says about jobs can no longer be of different ages.

**So NRP should be decided before PARASOL has its first users (C1).** But they should not wait for that without an end: if it is not decided when steps 0 to 2 are done and the checks before C1 have passed, I would let them in without the file.
Steps 0 to 2 now. At the same time ask NRP, and look for two groups who want it. If there are two who want it with what NRP allows, steps 3 and 4 before C1, while nobody has a head, and together with the change to a Deployment: both rewrite `client/head.json`, the client and the end of the head. After C1 they need more than stands here. A new client gives an older head a shell without `initenv`, and a new broker
takes back the waiting gangs of an older one, also one that has its lease (both tried). If nobody but PARASOL will use it, leave the pods in the code. The count above says little of later: it is of 12 days in which one person decided everything.

## Steps

Nobody has this yet, so they need not be released one by one. But each is of use without the next.

| | What | How we see that it is right |
|---|---|---|
| 0 | Mend [the faults of today](#faults-of-today) | Each with the test that shows it |
| 1 | Read back only what is our own: our containers by their name, `slurm-mio/workspace`, what a gang takes and which GPUs from an annotation and not from its first container, that a Job sleeps from `suspend` alone, and whether there is a head from the pod itself and not from PARASOL's label. Ask Kubernetes to refuse fields that it does not know (`fieldValidation=Strict`). Take the `sleep` out of the start command of a job's pod ([why](site-nrp.md#what-our-code-has-to-learn)). The five variables that jobs see (`PARASOL_IMAGE`, `PARASOL_IN_JOB`, `PARASOL_THREADS`, `PARASOL_MODULES`, `PARASOL_BASH_ENV`) lose that name: that is cheap only before somebody has a script with them. The new one must not begin with `SLURM`, which Slurm would carry from the shell into each job | The tests of the broker, with one more container in front |
| 2 | Advice in the place of `job_limit`, with what has to change for it. `settings.json` stays as it is | `test_rules.py`, and a job with 9 pods and a GPU model on a real `slurmctld` |
| | *Not of this design, and when the webhook allows it:* [what keeps the head](#what-keeps-the-head) | On PARASOL: a second head on another machine waits as long as the first one runs, and a head ends when another one has its lock |
| 3 | Two packages in the image. PARASOL's lists and numbers go from `settings.json` into the section `settings` of a file in the image, and the pods of jobs are made from that file (`template.py`). The GPU models stand there as one table, with class, resource, label and how many one machine has. The largest machine becomes two numbers: one by which a job is cut into pods, and one above which it is refused ([why](site-nrp.md#gpus)). The prototype has four lists and one number. Limits and quotas count each GPU resource and each priority for itself. `slurm-mio/request`, by which the broker sees that a waiting job was changed with `scontrol update`, covers all names that a file can use. | For every combination of class, model, size, reservation and marks the same Job as before: 5184 of them |
| | *With step 3, four small things:* the path of `~/private/.slurm-mio-names` and the word "PARASOL" in three notes become settings, `POD_ONLY` is made from the file, and the leftover `/opt/k8s-support/slurm` goes | The tests of the rules, the head and the steps |
| 4 | The head from the same file, `slurm-mio-site`, the ConfigMap, and the client that reads it. `client/head.json`, `SETTINGS` and `SLURM_MIO_OVERRIDES` go. `check` compares with the installed file, the client looks what is in `head.json`, and a head with Jobs but without a state stops. `slurm-mio-site` also prints the Role that the head's account needs. What Galends says of a Job goes whole into `broker.log`: our text for the user leaves out just the words that name a line of the file | The same head as before. Then once on PARASOL, with the dry run and a live run |
| 5 | The survey and the live tests | The live checks |

NRP needs more after that ([site-nrp.md](site-nrp.md#what-our-code-has-to-learn)).

## What was tried, and what not

With a copy of this repository that has steps 1 to 4, but for what is called missing above. Missing there are also: a start command of the job's pod without `sleep`, a client that knows a Deployment and forces no delete, a head that looks after its lock, the wider `slurm-mio/request`, the four small things of step 3, the end of `SETTINGS`, the new names for the variables of step 1, and the words of Galends in the log.

- All 5184 combinations of jobs give the same Kubernetes Job as today's code, but for two new annotations of our own (`slurm-mio/counts` and `slurm-mio/gpus`), in which the broker notes what a gang takes. It takes 0.2 ms for each and not 0.02. With 1000 waiting jobs a round of the broker takes 0.3 s and not 0.1.
- The head is the same as today's, but for our own label and annotations, the file that it carries, and `NVIDIA_VISIBLE_DEVICES=void` in the shell. Preparing it takes 0.1 s. It has 10 kB, of which the site's file is 4.
- All 424 unit tests pass, also those of the rules, with a real Lua. A dozen of the old ones had to change a little, and 17 are for the file. The four that compare our numbers with `launch.sh` ran with a stand-in for it, so they prove nothing. `test_sacct.py` was left out: it needs a built Slurm. Those of the file, the broker and the rules also pass with Python, Jinja2 and PyYAML of Ubuntu 24.04, which the image would get.
- Of 88 files with a typical mistake, `check` finds 75, and says of the other 13 that something has no effect or is unwise. They are among the tests. What is only misspelt in a value, such as a label, it does not find. A field that Kubernetes does not know only the dry run finds, in about a second for PARASOL's 292 objects.
- Our merge gives the same as `kubectl patch --local` for 196 pairs of parts.
- With a real API server (Kubernetes 1.37.4) and strict checking: all Jobs and pods of NRP and of a made-up third site are accepted, and all of PARASOL's but the head. That one mounts three volumes which only the webhook adds. With these put in by hand it is accepted, too. With `name: "*"` the head and the jobs also pass in a namespace with Pod Security `restricted`.
- The head of PARASOL's file, without the part for the bare pod, as a Deployment and as a StatefulSet: the same server takes both, and Kubernetes' own controllers make the pod. What is said of the two [above](#what-keeps-the-head) was seen there. A new file in the annotation of a Deployment's pod template ends the head, and the next one has the new file, also while an older pod cannot end.
- There an ordinary user can read the one ConfigMap, and cannot list or change any, and the client makes the head from it.
- With the real controller of Galends, a list of bookings made up for it, and stand-ins for Slurm and the machines: jobs with PARASOL's file get their GPUs on demand and with a booking, and one without a booking waits, with the right reason.
- With a real `slurmctld`, Ubuntu's package 25.11.2 and not our own Slurm: it takes the changed `slurm.conf` and the changed rules. With today's files it refuses a job with 9 pods and a GPU model ("Requested node configuration is not available"), and takes the same without a model. With those of the prototype it takes up to 40 pods, with the note.
- A head that starts again with another file leaves all gangs alone. A file that is wrong for one GPU model holds only the jobs with that model.

**Not tried:** PARASOL itself, with its webhook and its Galends. The pods of the head and of jobs on a real machine: their start commands were only compared. (A small pod with the file in its annotation has run with a real kubelet, and saw it.) The image: its recipe has the two packages and the program, and was never built. And nothing with our own Slurm 26.11.1.
The users' groups in a job's pod were made up.

## Faults of today

Found on the way, and independent of the design. All but fault 2 were shown by running the code as it is: fault 12 with a real `slurmctld` and `slurmd`, the others with stand-ins for Slurm and Kubernetes. Faults 2 and 5 were written down before. The prototype has mended faults 2, 4, 5, 6, 10 and 11.

| | Fault | What happens | Where |
|---|---|---|---|
| 1 | **A full volume ends the broker for good** | It writes its error into a log on the same volume, and its thread dies of that. As long as the volume is full, `sbatch` is refused. When there is room again, `slurmctld` takes all jobs, and none gets pods. Ended jobs keep their pods and GPUs until their time is up, and the head never closes | `broke` in `head.py` |
| 2 | **The shell of the head gets all GPUs of its machine**, if its image asks for them | Seen on PARASOL in December with the pods of jobs without GPUs, which have said `NVIDIA_VISIBLE_DEVICES=void` since then (`docs/plan.md`). The shell runs the user's image without GPUs, too, and does not say it. One line closes it for us. The machines themselves are still open | `client/head.json` |
| 3 | **An image that does not exist keeps a GPU for six weeks** | After a typing mistake in `--container` the pod has its GPU and waits for the image, until its deadline comes after 14 days and the time of the job. The broker takes that for a failed try and makes new pods, three times in all. Only jobs with a reservation give their pods back after five minutes. A volume that cannot be mounted does the same, but there a job with a reservation gives its pods back only after half an hour | `no_image` in `broker.py` |
| 4 | **Most refusals of Kubernetes are never final** | Of the texts about a pod only two end the wait: "denied the request", the words of a webhook, and "Invalid value". A missing PriorityClass or service account, Pod Security, a LimitRange for anything but CPUs and memory, a policy of the cluster (also that of Galends), or a volume that is not there leave the job waiting for ever, and an `srun`, too. `quota.plain` takes out "is forbidden" before `explain` looks for it. But not each of these is final: an API server that has just started says "not yet ready to handle request". So there has to be a list of texts that pass by themselves | `quota.py`, `explain` in `broker.py` |
| 5 | **One failed look-up of the course can end a job** | "course lookup failed" counts as final when the Kubernetes Job is older than 15 seconds, and not when it has lasted for 15 seconds. So after an outage of the webhook a job that has waited is held at its first failed look-up, and a typed `srun` ends | `explain` in `broker.py` |
| 6 | **One odd Job stops all jobs of a user** | If a gang has `1500m` CPUs or `4G` of memory, each round of the broker ends with an error, and nothing starts any more. Without `slurm-mio/request` that is so while its job waits. Today nobody writes such a Job. A template could, or a webhook that changes Jobs | `shape_of` in `pods.py` |
| 7 | **If the head's account may not list Jobs and pods, nobody hears it** | Every round of the broker fails. The job waits with an empty message, and the head never closes. On PARASOL the rights are there. At a new site this is the first thing that goes wrong | `broke` in `head.py` |
| 8 | **If Galends does not answer, nobody hears it** | Switched off, or down: "Waiting for GPUs on demand", for ever. It promises to say something at once. So after some minutes without a word we should say that | `arriving` in `broker.py` |
| 9 | **Our words hide the reason of Galends** | Of its 11 reasons against a Job we cut out 6, because they name its labels, and the whole text is in no log. Today our code writes these labels, and they are right. With a file of the site it is the first thing that one has to know | `plain` in `galends.py` |
| 10 | **A Job that somebody else has put to sleep** looks like one that starts | "Pods starting: 0 of 1 ready", for ever, and it counts for `user_limit`, so it can keep others waiting | `asleep` in `galends.py` |
| 11 | A job above the GPU quota is tried for ever, if only its pods together are above it | The webhook's words are about one pod. And a quota for GPUs in Kubernetes' own ResourceQuota, as NRP has it, is not counted at all | `read` and `COUNTS` in `quota.py` |
| 12 | **A job whose head is gone ends wrongly** | *One pod:* when the job ends, it keeps its GPUs until its time is up. Slurm's process in the pod tries for ever to report the end, and `node-entry.sh` takes it for a step that runs. So the pod does not leave after 10 minutes, as `docs/plan.md` says. If the next head comes only when the pod is gone, the job counts as `NODE_FAIL`, although it has ended well, and with `--requeue` it runs a second time. *Several pods:* those in which no step runs do leave after 10 minutes. Kubernetes then ends the whole job, also a script that still runs in the first pod (tried). Until the head is a Deployment, this can meet each job whose head was lost. With one it is rarer, but after the loss of a machine the new head can still come too late | `job/node-entry.sh` |
| 13 | **More time for a job that waits does not reach its pods** | `scontrol update` with a longer time changes nothing of a gang that is there already, unless Galends is asked for that time (on demand or with `wait`, and without `--time-min`). Its pods end 14 days after the time that the job had before. So a job that gets 30 days in that way ends after 14, with "Pod 0 ended: DeadlineExceeded" | `request` in `pods.py` |
| 14 | **With a quota on the number of Jobs, the broker does not rest** | When `count/jobs.batch` is used up, each job that waits for a booking (`wait`, `res-42`) is tried again in every round: one refused request to Kubernetes and two calls of `scontrol` for each. Ten such jobs made 3000 requests in 300 rounds. Jobs on demand wait as they should. Today `user_limit.pods` hides it, as long as the quota has room for 40 such Jobs beside all others. A Job that sleeps takes nothing of the other quotas, so it should wait for this one alone | `ask` in `broker.py` |

### Adam's answers to the faults

Given on 2 January 2027, one fault after the other. The design above does not follow them yet: that is work of its own. The second column is what Adam has chosen. The third is not his word: it says what was seen in the code on the way, and what his answer leaves open.

| | Answer | Notes, not from Adam |
|---|---|---|
| 1 | **Mend it in both ways.** If the log cannot be written, the line goes to the output of the container. And the main loop starts the broker's thread again if it ever dies | The second also helps against causes that nobody has found yet |
| 2 | **The line in `client/head.json` now. The GPU machines are an item of their own**, for those who run them | With the line our shell is closed. Any other pod that says `all` still gets all GPUs of its machine, until the machines are mended |
| 3 | **By the cause, and for all jobs, with a reservation or without.** An image that does not exist, or a name that is not valid: the job is held at once. Any other error with an image: the pods are given back after 5 minutes, three tries at most. A volume that cannot be mounted: given back after 30 minutes | A slow download is not hit, because Kubernetes calls it `ContainerCreating`. Three tries of 5 minutes are over after a quarter of an hour, so a longer outage of a registry holds jobs |
| 4 | **A list of texts that pass by themselves: with these the job goes on waiting. What a webhook denies is final after 15 seconds, as today. All else is final after about 5 minutes** | To look for "forbidden" again is not enough, because some texts with that word pass, too |
| 5 | **The time counts from the first failure, and not from the age of the Kubernetes Job. "course lookup failed" may last for about an hour, then the job is held.** The same for typed jobs. **But nothing that is only about PARASOL's webhook may stand in the code of the head, and that holds for its message about the GPU quota, too** | So the code gets only the general part: the time from the first failure, and a list of texts that the site gives, with the hour for them. The text itself is the site's, as `passing_refusals` in [its file](#parasols-file). Until there is such a file it needs another place outside of the code. The hour is there because nobody has looked yet whether the webhook says the same of a course that does not exist. The message about the GPU quota is in the code today: `read` in `quota.py` knows the words "GPU quota exceeded. Wanted ...". It has to move out. See [the lists of the site](#lists-of-the-site-for-what-kubernetes-says) |
| 6 | **Only keep the damage small: what cannot be read is logged and left out, and the round goes on for all others. Such a job still counts for the user's limit, but the code does not try to read its amounts** | It is worse than the table says: `share` comes before `sweep`, so the pods of ended jobs stay, too. What the job counts can come from Slurm, which knows what was asked for, and not from the Kubernetes Job. No pods may be deleted because of it. And a site's file must not write `1500m` or `4G` for a job, so `check` should say so |
| 7 | **At the start and at the jobs.** A head that has no jobs does not start if Kubernetes clearly says 403, and says why. Later, if the broker has had no good answer for a minute, the waiting jobs show that as their reason | Only a 403 may stop a head, and not an API server that is away. A head with jobs has to start all the same, or nobody writes down how they end |
| 8 | **Leave it as it is.** That Galends is down is for those to notice who run it | So "Waiting for GPUs on demand" can go on meaning both, and the promise to say something at once does not hold then |
| 9 | **The whole text of Galends goes into `broker.log`, each time it changes for a job. If nothing of it is left for the user, they see its short reason and where the log is** | |
| 10 | **Say that somebody has paused the job in Kubernetes. Leave it alone, and go on counting it for `user_limit`** | So `suspend` alone says whether a Job sleeps, as in step 1 |
| 11 | **Both.** A job is refused if all its pods together want more GPUs than the webhook's quota. And GPUs in a ResourceQuota count like CPUs and memory. **The words of the webhook come from the site's configuration, and not from the code** (see fault 5) | The webhook's quota is known only from its refusal, so such a job still fails once before it is refused. The ResourceQuota is plain Kubernetes, so that part stays in the code |
| 12 | **Count on the Deployment. Nothing changes in the pods of jobs, and the gap that is left is accepted for now** | The gap: until there is a Deployment, the loss of a head can end a job of several pods after 10 minutes, a job of one pod that has ended can keep its GPU until its time is up, and with `--requeue` it can run again. With a Deployment this can still happen if the new head comes late. So [a new image for all users at once](#how-it-gets-into-the-pods) no longer waits for a cure of this fault, and can meet jobs that run. `docs/plan.md` still says that a pod in which nothing runs leaves after 10 minutes, which is wrong for a job of one pod that has ended |
| 13 | **Make new pods, but only if the deadline of the old ones is too short for the new time.** After any other change of the time they stay, with their place in the line | So the time does not belong into `request` itself |
| 14 | **Mend it now**, whether such a quota exists or not | `count/jobs.batch` needs a wait of its own, which counts for each job: today's `Backoff` compares sizes, and here the smallest job fits no more than the largest. After that [question 4](#questions-for-adam) is only about the quota itself |

### Lists of the site for what Kubernetes says

An idea of Adam's (2 January), and not decided: the site's configuration could have lists of statuses or events that are fatal, that hold the job, or that are ignored. `passing_refusals` would then be one of these lists. They could serve faults 3, 4, 5 and 11 together.

What the design has to settle for it (notes, not from Adam):

- **What is the difference between "fatal" and "hold"?** Today there is only one end: a batch job is held, and a typed `srun` or `salloc` is cancelled, because it would wait for ever. "Fatal" could mean that a batch job is cancelled, too.
- **"Ignored" needs a time.** "course lookup failed" may last for an hour, and then the job is held. So a line needs a text and, if the site wants, how long it may last.
- **The GPU quota needs more than a list.** A full quota is a fourth kind: the pods are given back, it does not count as a failure, and `Backoff` says when to try again. And fault 11 needs the numbers in the message. So such a line has to be a pattern that names them, such as `GPU quota exceeded\. Wanted (?P<asked>\d+) but with (?P<used>\d+) already in use, the quota of (?P<quota>\d+)`.
- **What is the same on every cluster stays in the code**, such as `exceeded quota`, `failed calling webhook` and `ImagePullBackOff`. The site's lines come first, so that a site can judge these otherwise.
- **`check` should read each pattern**, and say so if one is not valid, or if a pattern for a quota lacks a number.

## Questions for Adam

1. The file has only the site's part, and not the whole pods, as you had assumed ([why](#not-the-whole-pods)). Is that right for you? If PARASOL's file lies beside this code and you change both, whole pods would do nearly as well. So where shall it lie, and who changes it?
2. You asked for this file for PARASOL. If PARASOL stays the only site, I would not build it ([why](#is-it-worth-it)). Do you want it all the same, so that a mount or a label can be changed without an image? Then plain comparisons are enough, [without Jinja2](#jinja2-and-the-other-ways). And if NRP stays likely: who would use it there first, may steps 3 and 4 be built before PARASOL has users, and how long may those wait for it?
3. [Deployment or StatefulSet](#what-keeps-the-head)? That hangs on four things that I cannot see from here. Does a lock in `~/private` hold between two machines, and which version of NFS is it? May each user make, read and delete a Deployment, and may the account `default` of their namespace delete it? Will the new webhook leave a pod without a deadline alone? And will it be there before the first users (C1)? If it is the StatefulSet here and NRP comes, our code needs both kinds, because there only a Deployment will do.
4. By your word on advice `user_limit` (40 pods and 16 GPUs at once for one user) should go up until only the quotas count. For the classes with reservations the broker has to change first (fault 14), and it needs a quota on the number of Jobs (`count/jobs.batch`), because no other counts a Job that sleeps. Is there one, or can there be one?
5. Does the admission policy of Galends refuse? As it is delivered it is off, and once it is on it only warns, until `admissionPolicy.validationActions` is `["Deny"]`. Before that Kubernetes does not hold what we rely on.
6. May there be a namespace, such as `slurm-mio`, where all users can read one ConfigMap? Who writes there?
7. Does PARASOL's webhook take a dry run? One pod with the labels `dsmlp/user` and `dsmlp/course` shows it: `kubectl create --dry-run=server -f -`. If not, only the Jobs can be checked there, and a new file has to be tried with a head of one's own.
8. Does Galends have `REQUIRED_GROUP_LABEL` and `DEFAULT_USAGE_GROUP` set? With the first a label on the pods says who pays, and not our annotation. With the second the wrong group pays if that label is not the right one, and nobody is told.
9. How large is `/dev/shm` in the pod of a job? Without a volume it has 64 MB, and PyTorch with several workers needs more. Our description has none. If the webhook adds none either, it belongs into our defaults.
10. Shall the prototype be kept, as a branch to read and not to merge? Steps 3 and 4 would begin from it.
