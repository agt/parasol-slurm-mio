# What is PARASOL's own here, and what it stands for elsewhere

Status on 2027-01-01, at commit `428a5ad` with [pull request 43](https://github.com/agt/parasol-slurm-mio/pull/43), which takes out the priorities. This is an inventory and no plan: it says what in this repository belongs to PARASOL, where it is,
and which general function of a shared cluster it fills. Nothing here is to be built. One suggestion for later is in [its own section](#a-suggestion-for-later-one-description-of-the-site).

An earlier look at the same question is the plan `docs/site-split.md` of 23 December, in [pull request 10](https://github.com/agt/parasol-slurm-mio/pull/10),
which was closed and never merged. What has changed since is [at the end](#what-has-changed-since-23-december).

**In short**

- Most of what is PARASOL's comes through one door: the admission webhook, which reads the labels of a pod and adds the storage, the user's
  identity, the GPU class and the tools for the start of the pod. Our code asks for little and relies on much.
- One label, `dsmlp/course`, stands for three things that other clusters mostly keep apart: the shared storage, the groups of the
  user, and who pays. So "workspace" has no single counterpart elsewhere.
- Limits, defaults, GPU names and images are settings already. What the pods look like, and how the login node finds the workspace,
  are in the code.
- The head's pod and the pods of jobs are described in two places, and neither is made from the other. What is PARASOL's in them is there twice.
- The core is not PARASOL's: a Slurm for each user, the broker and its gangs, the patches, the steps and the records of jobs.

## How firmly each part is bound

| Word | Meaning |
|---|---|
| **Setting** | A site can change it without a new image: in `site.conf`, or through `SETTINGS` there, which changes `head/slurm_mio/settings.json` |
| **Manifest** | It is in `client/head.json`. `MANIFEST` can name another file, but that covers only the head's pod, and not the pods of jobs |
| **Code** | It is written into a program or a script |
| **Platform** | Nothing here names it, or only a comment does, but without it things fail |

## Overview

| | On PARASOL | General function | Bound by |
|---|---|---|---|
| [1](#1-workspaces) | Workspace (`dsmlp/course`) | Shared storage that all pods of a user see at the same path; the project in which one works | Code, manifest, platform |
| [2](#2-the-personal-home) | `~/private` | Durable storage of one user, the same in every project | Code, manifest, platform |
| [3](#3-directories-of-one-pod) | `/scratch`, `/tmp` | Scratch space of one node | Code |
| [4](#4-who-the-user-is-in-a-pod) | Number, groups and name from the webhook and `initenv` | Identity of the user in containers | Platform, code |
| [5](#5-the-admission-webhook) | The webhook for `dsmlp/...` labels | Site policy that is put into each pod | Platform, manifest, code |
| [6](#6-the-start-of-a-container) | `/opt/k8s-support` with `tini` and `initenv-createhomedir.sh` | Entry point of containers, init process | Code, manifest |
| [7](#7-the-login-node) | `dsmlp-login` with `kubectl` | The place where users come in, and how they prove who they are | Code, platform |
| [8](#8-a-namespace-for-each-user) | Namespace named like the user, and what users may do in it | Tenancy and access rights | Setting, platform |
| [9](#9-gpu-classes) | `xsmall` to `xlarge` (`gpu-class`) | Partitions, or pools of machines | Setting, code |
| [10](#10-gpu-models) | `gputype` and the list of models | Types of accelerators as `gres` | Setting, code |
| [11](#11-how-a-pod-gets-its-gpus) | NVIDIA, slices (MIG), `NVIDIA_VISIBLE_DEVICES=void` | How devices reach a container, and are kept from others | Code, platform |
| [12](#12-gpu-reservations-galends) | Galends | Advance reservations, leases and preemption: admission of jobs | Setting, code, platform |
| [13](#13-who-pays) | The workspace as `galends/usage-group` | Accounts and allocations | Code |
| [14](#14-priorities) | The PriorityClass `normal` | Quality of service (QOS) | Code, manifest, platform |
| [15](#15-limits-and-defaults) | The values of `launch.sh` | Limits and defaults for jobs | Setting |
| [16](#16-quotas) | ResourceQuota, and a GPU quota that only the webhook knows | Limits for each user or group, enforced by the cluster | Code, platform |
| [17](#17-special-machines) | `dsmlp/unique-node` | Preference among machines | Code, manifest |
| [18](#18-images) | `ghcr.io/ucsd-ets/...` | The software that the site supports | Setting |
| [19](#19-names-of-modules) | `site.names`, `site.images` | Catalogue of software, environment modules | Setting |
| [20](#20-variables-for-programs) | `TZ`, `XDG_CACHE_HOME`, `OMPI_MCA_coll_ucc_enable` | Environment that the site gives to each job | Setting, manifest |
| [21](#21-other-tools-of-the-platform) | `launch.sh`, `kubesh`, SSH, `workspace` | Other ways onto the same cluster | Manifest, code |
| [22](#22-names-words-and-packages) | "PARASOL" in messages, `PARASOL_*`, packages | The site's name, contact and way of installing | Code |
| [23](#23-the-live-tests) | `test/live/` | Acceptance tests on the real cluster | Code |

## Storage

### 1. Workspaces

**On PARASOL.** A workspace belongs to a course or a research group. In a pod that runs in it, it is `/home/USER`. On the login node the same
directory is `/dsmlp/FS/WORKSPACE/home/USER`. A head and all its jobs run in one workspace.

**In general.** Two things in one:

- *Shared storage among the pods.* The shell, the controller and all pods of a job see the same files at the same path. That is what Slurm
  expects of any cluster, where it is mostly an NFS, Lustre or GPFS home or project directory.
- *The project in which one works.* Elsewhere this is a group directory, or an account, and is chosen for each job (`--account`) and not for a whole Slurm.

| Where | What |
|---|---|
| `client/slurm-mio` | `WORKSPACES`, the pattern that finds the workspace in the current directory and turns it into a path in the pods; the default from `K8S_COURSE` or `~/.dsmlp-default-workspace`; the hint `workspace --list`; `--workspace`; `give_way`, one workspace at a time; `look`, which reads the label `dsmlp/course` of the head |
| `client/slurm-mio-survey` | The same default, and the label |
| `client/head.json` | The label `dsmlp/course`; the volume `course-workspace` with `subPath`, for the controller's container |
| `head/slurm_mio/pods.py` | The label on the pods of jobs |
| `head/slurm_mio/head.py` | `other_workspace` and the file `workspace` in the data directory |
| `head/slurm_mio/job_submit.lua` | `PARASOL.home`, `is_here`: what is below the home directory is in all pods, the rest perhaps not |

`WORKSPACES` can be set in `site.conf`, but it is there for tests. The labels cannot be changed by a setting: `labels` in `settings.json` only adds others.

A cluster with one home directory for everything has no such choice. There the workspace would be a fixed name, and the change between two workspaces would never come up.

### 2. The personal home

**On PARASOL.** Every workspace shows the user's personal home at `/home/USER/private`. On the login node it is `~`.

**In general.** Durable storage that belongs to one user and is the same in every project. We need it for the state of Slurm: the queue, the key, the logs,
the scripts for jobs and the record of jobs. It has to be readable by nobody else, because the key is there.

| Where | What |
|---|---|
| `head/slurm_mio/head.py` | `/private/.slurm-mio`, the default for the data directory (`SLURM_MIO_DATA` names another), and `/private/.slurm-mio-names` |
| `job/node-entry.sh`, `job/modules/module.sh`, `job/modules/names` | `~/private/.slurm-mio-names`, and the text that explains it |
| `client/head.json` | The volume `home` at `/home/@USER@/private` |

On most clusters the home directory itself is this place, and areas 1 and 2 are one.

The code is also made for NFS, which is general and not PARASOL's: it waits for files that another machine has just written (`START` in `pods.py`), renames whole files
(`conf.write`), keeps SQLite's locks off it (`records.py`), and needs a `flock` that works between machines (`lock` in `head.py`).

### 3. Directories of one pod

**On PARASOL.** `/tmp`, `/scratch` and the like belong to one pod and are gone with it. We make `/scratch` ourselves, as an `emptyDir`.

**In general.** Scratch space of a node, often `$TMPDIR` or `/scratch/$SLURM_JOB_ID`. On other clusters `/scratch` is often *shared* and large. There the rule below would refuse what is right.

| Where | What |
|---|---|
| `head/slurm_mio/conf.py` | `POD_ONLY`, the list, which goes into the rules |
| `head/slurm_mio/job_submit.lua` | `pod_only`: a job whose output would go there is refused |
| `head/slurm_mio/pods.py` | The volume `scratch` |
| `job/task-prolog.sh` | `TMPDIR=/tmp` |

## The user and the pods

### 4. Who the user is in a pod

**On PARASOL.** The webhook gives each pod the number and the groups of its user. `initenv-createhomedir.sh` gives the number a name, with `nss_wrapper`. Our manifests have no
`securityContext`.

**In general.** Identity: the same number and groups in every pod as on the file server, and a name for them. Other sites do this with a policy engine, a
`securityContext` from their portal, LDAP or SSSD, or names baked into images. Slurm needs the name, because `SlurmUser` is one.

| Where | What |
|---|---|
| `head/slurm_mio/head.py` | `one_name`, which repairs a line that some machines put into the list of users (`NSS_WRAPPER_PASSWD`) |
| `job/node-entry.sh`, `job/task-prolog.sh` | `NSS_WRAPPER_HOSTS`, which uses the same library for the names of the job's pods, and only works because the library is loaded already |
| `recipe/Dockerfile.head` | `libnss-wrapper` in the controller's image |
| `client/slurm-mio` | `user` is the name on the login node, and is taken to be the same in the pods |

### 5. The admission webhook

**On PARASOL.** A webhook changes each new pod that has the labels `dsmlp/user` and `dsmlp/course`. It adds the workspace, the personal home, data sets, groups and `/opt/k8s-support`, turns
`gpu-class` into a node selector, sets the priority and a deadline if there is none, and checks the GPU quota.

**In general.** The place where a site puts its policy into pods. Others use Kyverno or Gatekeeper, a mutating webhook of their own, a pod template of
their portal, or write it all into the manifest. This is the largest single dependency here: areas 1, 2, 4, 6, 9 and 16 come through it.

Some of our design is only there because of how this webhook behaves now:

| Behaviour | What it has caused here |
|---|---|
| It serves only the first container of a pod | `slurmctld`'s container mounts `course-workspace`, `home` and `support` by the names of the webhook's volumes (`client/head.json`). So the head is a bare pod and no Deployment, and nothing brings it back but the next `slurm-mio` |
| It gives a pod without a deadline 6 hours | `activeDeadlineSeconds` in `client/head.json`, as high as Kubernetes allows |
| It replaces a node selector for the GPU class | The class is a label, and never a selector (`head/slurm_mio/pods.py`) |
| It takes class `small` if there is no label | `class_of` in `head/slurm_mio/galends.py`; the word `small` in `explain` in `head/slurm_mio/broker.py` |
| It can be away for a while | `explain` in `broker.py` knows "failed calling webhook", and says that Kubernetes tries again. The text is Kubernetes' own, so this fits any webhook |

### 6. The start of a container

**On PARASOL.** `/opt/k8s-support/bin` has `tini` and `initenv-createhomedir.sh`. The containers of the head and of the jobs start through them, and each session uses the second.

**In general.** An entry point that prepares the environment, and a first process that collects dead children. Elsewhere that is the image's own `ENTRYPOINT`, `shareProcessNamespace`, or `tini` in the image.

| Where | What |
|---|---|
| `client/head.json` | The commands of both containers, and the volume `support` |
| `client/slurm-mio` | `run`, for each session |
| `head/slurm_mio/pods.py` | The command of the pods of jobs |
| `job/common.sh`, `job/node-entry.sh` | `/opt/k8s-support/slurm`, one of several places to look for Slurm. It is a leftover: since 23 December Slurm comes from the head's image |

### 7. The login node

**On PARASOL.** Users log in to `dsmlp-login` with SSH. There is a `kubectl` that knows them, and the workspaces are mounted.

**In general.** The place where users come in, and the credentials for the cluster. It could as well be a laptop with a kubeconfig, a pod of a JupyterHub, or a web portal.

What we need there is little: bash, the usual small tools, `kubectl` with rights in the user's namespace, and a user name that fits. That the files of the
workspace are there, too, only serves to start in the right directory. `client/slurm-mio` also assumes that a stream of `kubectl exec` is cut after four hours without data (`run_while_here`).
That depends on the cluster, and does no harm where it is not so.

### 8. A namespace for each user

**On PARASOL.** Each user has a namespace with their own name, and may make Jobs, pods and Services in it. The service account of the pods has enough rights there for the broker.

**In general.** Tenancy. Many clusters give a namespace to a *group*. That would matter here: the names of the objects are made from `CLUSTER` alone (`client/head.json`), which is the same for all as delivered, so two users in one namespace would take each other's head.

| Who | Needs these rights |
|---|---|
| The client, as the user | `pods`: get, list, watch, create, delete; `pods/exec`; `pods/log` for the survey; `services`: get, create, patch; `jobs`: list, delete |
| The head, with the service account of its pod (`head/slurm_mio/kube.py`) | `jobs`: list, watch, create, delete; `pods`: list, watch, patch, delete; `events`, `resourcequotas`, `limitranges`: list |

`NAMESPACE` can be set in `client.conf` or `site.conf`. That events can be listed but not watched is how PARASOL has it, and the broker does not try to.

## GPUs and the scheduling

### 9. GPU classes

**On PARASOL.** The GPU machines are in classes from `xsmall` to `xlarge`. A pod chooses one with the label `gpu-class`.

**In general.** Partitions, or pools of machines. Users say it in Slurm's way, with `--partition`. But inside, all jobs are in the partitions `batch` and `pods`, so `squeue -p medium` finds nothing, and tools that ask so need help
(Nextflow on the manual page).

| Where | What |
|---|---|
| `head/slurm_mio/settings.json` | `gpu_classes`, `default_gpu_class`, `gpu_type_class` |
| `head/slurm_mio/job_submit.lua` | `gpu_class`: a name that is no class is ignored with a note |
| `head/slurm_mio/pods.py` | The label `gpu-class` |
| `head/slurm_mio/broker.py` | `explain`: "no machine of class ..." |
| `client/slurm-mio.1` | Which classes have slices of GPUs, and which to take for what |

A class here means only GPUs. Partitions elsewhere are also for large memory, long jobs or one group's own machines.

### 10. GPU models

**On PARASOL.** The label `gputype` on the machines has the model. `gpu_types` lists those that a job can name.

**In general.** Types of accelerators: in Slurm the type in `--gres=gpu:TYPE:N`, in Kubernetes a label such as `nvidia.com/gpu.product`.

| Where | What |
|---|---|
| `head/slurm_mio/settings.json` | `gpu_types`, and `gpu_type_class`, the class that has each model. This second list is a guess, and not complete. `docs/plan.md` has the labels that the machines had on 29 December |
| `head/slurm_mio/pods.py` | The node selector `gputype` |
| `head/slurm_mio/conf.py` | A template node for each model |
| `head/slurm_mio/job_submit.lua` | `gpu_models`: an unknown model is refused with the list |

### 11. How a pod gets its GPUs

**On PARASOL.** All GPUs are from NVIDIA, and Kubernetes counts them as `nvidia.com/gpu`, also slices (MIG). A container without GPUs could still see all of the machine, if its image asks for them.

**In general.** How devices reach a container, and how they are kept from those who have not asked. Little of this is PARASOL's own; most of it is NVIDIA's.

| Where | What |
|---|---|
| `head/slurm_mio/pods.py`, `head/slurm_mio/quota.py`, `head/slurm_mio/broker.py` | `nvidia.com/gpu` |
| `head/slurm_mio/pods.py`, `client/slurm-mio-survey` | `NVIDIA_VISIBLE_DEVICES=void` for a pod without GPUs. Only needed where the machines let an image ask for GPUs by this variable |
| `job/node-entry.sh` | `/dev/nvidia*`, `nvidia-smi` and the `MIG-` numbers, for `gres.conf` |
| `job/task-prolog.sh` | `CUDA_VISIBLE_DEVICES`, and `CUDA_*` and `NVIDIA_*` as part of the machine |
| `job/modules/names` | "The GPUs here are from NVIDIA" |

### 12. GPU reservations: Galends

**On PARASOL.** Galends keeps the machines of `medium`, `large` and `xlarge` for pods that have a booking, or a lease that it takes out on demand. We make the Kubernetes Job asleep, with labels that say what it wants, and its controller wakes it.

**In general.** A system outside of Slurm decides when a job may start, for how long it is safe, and when it has to go. It fills three functions of Slurm at once: reservations (`--reservation`), a minimum run time before preemption
(`PreemptExemptTime`), and preemption with a warning. In Kubernetes the nearest relative is Kueue, which also lets Jobs wait with `suspend`.

| Where | What |
|---|---|
| `head/slurm_mio/galends.py` | All names of its interface (`galends/...`), what to ask for, and its messages in our words |
| `head/slurm_mio/settings.json` | `galends_classes` (an empty list turns all of it off), `default_lease_minutes`, `booking_slack_minutes`, `warning_signal_risk`, `admitted_wait_seconds`, `image_wait_seconds` |
| `head/slurm_mio/job_submit.lua` | `reservation`: `res-42`, `on-demand`, `wait`; the notes at submission; a job without GPUs is refused in such a class |
| `head/slurm_mio/broker.py` | `arriving`, `at_risk`, `notice`, `stopped`, and the texts "GPU reservation system" |
| `head/slurm_mio/kube.py` | `notices`, the events of `gpu-reservation-controller` |
| `head/slurm_mio/records.py` | The reservation in `sacct` |
| `client/slurm-mio.1` | GPU RESERVATIONS, written for any site that has them |

Much of what the broker does for it is of use without it as well: a gang that is stopped and started again, a warning before the end, a pod that leaves with a grace period.

### 13. Who pays

**On PARASOL.** Galends charges the workspace, which the broker names in `galends/usage-group`. Nothing that a user sees here speaks of charges; that was decided on 31 December. `--account` has no effect.

**In general.** Accounts and allocations: `--account` and `sacctmgr` in Slurm, or a system such as ColdFront beside it. Here each user has a Slurm of their own with one user in it, so there is nobody to share with and nothing to account for inside.

| Where | What |
|---|---|
| `head/slurm_mio/galends.py` | `write`, with the workspace as the group |
| `head/slurm_mio/records.py` | The account in `sacct` is always the user |
| `recipe/sacct/no-accounts` | What `sacctmgr` and `sreport` say |

### 14. Priorities

**On PARASOL.** All pods have the Kubernetes PriorityClass `normal`. Users have no choice. The two levels of `launch.sh`, `normal` and `low`, no longer matter since there are
GPU reservations, and `--qos=low` and `--priority=low` are ignored without a word.

**In general.** Quality of service: levels that differ in who starts first and who has to go. In Slurm that is `--qos`. Here Galends (area 12) decides who has to go. Only the name of the PriorityClass is the site's.

| Where | What |
|---|---|
| `head/slurm_mio/pods.py`, `client/head.json`, `client/slurm-mio-survey` | `priorityClassName`, which is always `normal`. A cluster without a PriorityClass of this name refuses the pods |
| `head/slurm_mio/records.py`, `recipe/sacct/plugin.c` | The one QOS `normal`, which `sacct` shows for all jobs. It has nothing to do with the PriorityClass |

### 15. Limits and defaults

**On PARASOL.** The values follow `launch.sh`, the older way to start a pod, except for the longest times.

**In general.** What Slurm has as `DefaultTime`, `DefMemPerCPU`, `MaxNodes` and the limits of a QOS.

All are in `head/slurm_mio/settings.json`, and can be changed with `SETTINGS`:

| Setting | General function |
|---|---|
| `largest_pod` | The size of the largest machine that a pod can have |
| `job_limit`, `user_limit` | The most for one job, and for all jobs of a user |
| `default_minutes`, `default_mb_per_cpu` | Time and memory if the job says nothing |
| `request_divisor` | How much a job with `--oversubscribe` may use beyond what it reserves |
| `waiting_deadline_seconds`, `idle_seconds`, `inactive_seconds`, `notice_seconds` and the other times | Times of the broker. They were chosen here, and are not the site's |

They are no lock: users can change their own Slurm. What must hold has to be enforced by the cluster (areas 12 and 16).
`test_settings.SameAsLaunchSh` compares four values with `launch.sh`: the models, the default time, the time zone and the divisor.

### 16. Quotas

**On PARASOL.** The namespace has a ResourceQuota for CPUs and memory. The quota for GPUs is known only to the webhook, which refuses a pod with a text of its own.

**In general.** Limits that the cluster itself enforces. The handling of ResourceQuota and LimitRange in `head/slurm_mio/quota.py` and `head/slurm_mio/limits.py` is plain Kubernetes, and holds anywhere. PARASOL's own is only:

| Where | What |
|---|---|
| `head/slurm_mio/quota.py` | `read`: the webhook's words "GPU quota exceeded. Wanted ..." |
| `head/slurm_mio/limits.py` | The last line of `--quota`: GPUs have a quota that cannot be read here. A cluster with `requests.nvidia.com/gpu` in its ResourceQuota could show it, but `COUNTS` in `quota.py` has only CPUs and memory |

### 17. Special machines

**On PARASOL.** The label `dsmlp/unique-node` marks machines of which there are few. Our pods go there only if nothing else is free.

**In general.** A preference among machines, as `Weight` of a node in Slurm. Other clusters mostly use taints, for which the pods would need tolerations. We have none.
It is in `client/head.json` and `head/slurm_mio/pods.py`.

## Software and environment

### 18. Images

**On PARASOL.** The images of the courses come from `ghcr.io/ucsd-ets`. `scipy-ml-notebook` is the default for the shell and the jobs.

**In general.** The software that the site supports, and what a user has without choosing anything.

| Where | What |
|---|---|
| `client/client.conf` | `IMAGE`, the default, and `IMAGES`, those that the survey looks into |
| `test/live/` | The same names |

`--container=IMAGE` for a job's image is our own meaning of an option of Slurm, and fits any Slurm on Kubernetes. Images have to be public, or the site has to give the pods the rights to fetch them: no manifest has `imagePullSecrets`.
Slurm is built to run in the oldest of these images (glibc 2.31, `recipe/build-slurm.sh`).

### 19. Names of modules

**On PARASOL.** There are no modules. `module` looks whether the image has what the name means.

**In general.** A catalogue of the site's software, which elsewhere is Lmod or Environment Modules. This part is already divided: `job/modules/names` is for all, and what a site adds goes into `site.names` and `site.images` beside the client.
What is left of PARASOL are the switch `PARASOL_MODULES` and the path `~/private/.slurm-mio-names`.

### 20. Variables for programs

**In general.** What a site puts into the environment of each job, as `/etc/profile.d` or a `TaskProlog` elsewhere.

| Variable | Why | Where |
|---|---|---|
| `TZ=PST8PDT` | The site's time zone | `job_env` in `settings.json`, and twice in `client/head.json` |
| `XDG_CACHE_HOME=/tmp/xdg-cache` | Caches stay out of the home directory | `job_env` |
| `OMPI_MCA_coll_ucc_enable=0` | UCC takes two pods on one machine for one. This holds for any Kubernetes | `job_env` |

The numbers of threads in `job/task-prolog.sh` are general: a pod shows all cores of its machine.

## The platform around it

### 21. Other tools of the platform

**On PARASOL.** `launch.sh` starts pods for notebooks and single jobs, `kubesh` opens a shell in one, and `launch.sh -H` gives SSH into a running pod. `workspace` lists the workspaces.

**In general.** Other ways onto the same cluster, which should go on working beside Slurm: portals, notebooks, SSH, VS Code.

| Where | What |
|---|---|
| `client/head.json` | `initenv-createhomedir.sh` is the third word of the shell's command, because `kubesh` looks for it there. The same command sets the environment for SSH, because `launch.sh -H` takes it from the first process |
| `job/task-prolog.sh` | `IMPORT_TINI_ENV`, which comes from `launch.sh -H`, is taken out |
| `client/slurm-mio` | The hint `workspace --list` |
| `test/test_settings.py` | `SameAsLaunchSh` and `test_where_others_look_for_initenv` |

### 22. Names, words and packages

**In general.** The name of the site, whom to ask, and how software gets onto its machines.

| Where | What |
|---|---|
| `head/slurm_mio/job_submit.lua` | "PARASOL" in the notes to users, and the table `PARASOL` from `conf.py` |
| `client/slurm-mio.1` | The title, the first lines, an example, and what PARASOL does when `galends_classes` is empty |
| `PARASOL_IMAGE`, `PARASOL_IN_JOB`, `PARASOL_THREADS`, `PARASOL_BASH_ENV`, `PARASOL_MODULES` | Variables that a job sees. Another name would gain nothing |
| `recipe/build-client.sh` | The maintainer `parasol@ucsd.edu`, the description, the addresses of the repository |
| `recipe/Dockerfile.head`, `recipe/build-client.sh`, `.github/workflows/docker.yml` | The registry. The workflow takes the owner of the repository, so a copy publishes under its own name |
| `recipe/patches/` | "PARASOL" in comments |
| `LICENSE` | The Regents of the University of California |

Our own labels (`slurm-mio/...`), variables (`SLURM_MIO_*`) and paths (`/opt/slurm-mio`) have nothing of the site in them.

### 23. The live tests

**In general.** Acceptance tests on a real cluster. What they check is mostly general, and how they reach the cluster is PARASOL's: `/etc/podinfo/labels` and `COURSE` for the workspace, `~/private/slurm-probes`, the images,
a name of a file server at UCSD (`t_names` in `test/live/check.sh`), and the pod for the build in `test/live/install.sh`, which relies on the webhook. Unit tests have PARASOL's names in what they expect, above all
`test_settings.py`, `test_broker.py` and `test_rules.py`.

## Where the pods are described

The pod of a job is not made from the one of the head. There are two descriptions:

| | The head's pod | The pods of a job |
|---|---|---|
| Where | `client/head.json`, a whole manifest with names such as `@USER@` | `job_manifest` in `head/slurm_mio/pods.py`, which puts it together in Python |
| Who fills it in | `create` in `client/slurm-mio`, on the login node, which has only bash and `kubectl` and cannot put JSON together | The broker, for each Slurm job |

`job_manifest` takes its parts from these:

| From | What |
|---|---|
| The request, as Slurm has understood it (`head/slurm_mio/shape.py`) | Number of pods, and the CPUs, memory, GPUs and GPU model of each. It becomes one Indexed Job with that many pods. The time limit gives the deadline |
| The marks of `head/slurm_mio/job_submit.lua` | Image, GPU class, `--oversubscribe`, and the reservation |
| The environment of the controller's container (`head/slurm_mio/head.py`) | User, workspace, namespace, name of the cluster, the image of the shell as the default, and the image that brings Slurm |
| `head/slurm_mio/settings.json`, with `SETTINGS` | More labels and variables (`labels`, `job_env`), memory for slurmd (`overhead_mb`), the part that is reserved, and the longest wait |
| `head/slurm_mio/galends.py` | For a class with reservations: the Job is made asleep, with what it asks for |
| The webhook, after that | Home directories, data sets, groups, and the rest of area 5. The only volumes in our own text are empty ones: `run-slurm`, `scratch` and `slurm` |

So a change of `client/head.json` does not reach the pods of jobs. A mount or a toleration that both need has to go into `pods.py`, too. On a cluster without such a webhook, `pods.py` would have to
add the storage and the identity of the user itself, as `client/head.json` does already with the mounts of the controller's container.

These parts are in both, and would have to change together:

| Part | Does a test compare them? |
|---|---|
| The init container that brings Slurm | Yes, `test_the_shell_gets_the_slurm_of_the_controllers_image` in `test/test_settings.py` |
| The labels `dsmlp/user` and `dsmlp/course` | No |
| The start through `/opt/k8s-support` (area 6) | No |
| The preference against `dsmlp/unique-node` (area 17) | No |
| `priorityClassName` (area 14) | No |
| The time zone (area 20) | Only beside a copy of `launch-sh`, by `SameAsLaunchSh` |

The labels and the priority are also in two smaller pods: the one of `client/slurm-mio-survey`, and the one for the build in `test/live/install.sh`.

### A suggestion for later: one description of the site

This is an idea, and nothing is decided. The two pods do different work, so neither should be made from the other. But if this is ever made for other sites, what belongs to the site could be
in one small template that both read: the labels, the start command, the mounts and the identity of the user, the preference among machines and tolerations, the priority, and the site's variables.

**The login node may be required to have `jq`** (Adam, 1 January). Today the client has only bash and `kubectl`, and can do no more than put texts in the place of names. With `jq` it can put the site's part
into `client/head.json` as JSON, and no build is needed for a change. The Debian package would then depend on `jq`, and a user who takes the zip file needs it, too. Without `jq` the ways were a template that bash can fill in, making both
descriptions at the build, or, as in the plan of pull request 10, a whole `head.json` for each site and a test that compares it with the settings.

**A ConfigMap could keep the template between the login node and the head** (Adam, 1 January). The site's file is on the login node, which the head does not see. Today `SETTINGS` goes to the head as a variable in its
manifest. With a ConfigMap the client would make the head's pod from the template, and the broker the pods of jobs from the same one. It stays when the head's pod goes, as the Services do.

Open questions for that:

| Question | What is known |
|---|---|
| One in each user's namespace, or one for all? | *One in each namespace:* the client writes it, and the head's pod can mount it, without new rights for its service account. But it can be out of date until the client writes it again, and the user can change it. *One in a shared namespace:* there is one truth, which only the site can change. But a pod cannot mount a ConfigMap of another namespace, so each user and each service account needs the right to read it |
| Does it matter that a user can change it? | Not more than today: `SETTINGS` is no lock, either, and users can change their own Slurm. What must hold has to be enforced by the cluster (area 15) |
| When does a change count? | Today a head keeps the settings with which it was started. If the broker read the template anew while it runs, the head's pod and the pods of jobs could differ |
| What if the client and the image are of different ages? | The template needs the rule that `SETTINGS` has: a name that the image does not know does nothing |

## What we expect of any cluster

These are not PARASOL's, but another cluster may not have them:

| What | Where it counts |
|---|---|
| Pods reach each other directly, under their own addresses, on ports 6817 and 6818 and on those that `srun` opens. A NetworkPolicy has to leave that open inside the namespace | `head/slurm_mio/conf.py` |
| The DNS domain `cluster.local` | `head/slurm_mio/conf.py` and `head/slurm_mio/pods.py`, each for itself |
| Pods get the token of their service account | `head/slurm_mio/kube.py` |
| Machines with x86-64 | `recipe/build-slurm.sh`, `recipe/Dockerfile.head`; `job/modules/probe.sh` looks there for libraries |
| A container can write to its own `/tmp` | `/tmp/slurm` in all scripts |
| Images have bash | `job/`, `client/head.json` |
| Indexed Jobs, and Jobs that can be suspended | `head/slurm_mio/pods.py`, `head/slurm_mio/galends.py` |
| No rule that wants a `securityContext` in the manifest itself | No manifest has one |

## What has changed since 23 December

The plan in pull request 10 was written before any of this had run on PARASOL. It named the labels, the start command, the GPU names, the priorities, the data directory, the webhook's words and the time zone. All of them are still there, but for the choice between two priorities.

**Less is bound now**

- Slurm comes from the head's own image, and no longer from `/opt/k8s-support/slurm`. Only the leftover in area 6 is still there.
- `SETTINGS` and `site.conf` exist, so a site can change limits, names of GPUs and images without a new image.
- `module` was made with a place for the site's own lists from the start.
- What Galends says is turned into our words in one place, `galends.py`. Some texts about reservations are still in `broker.py`.
- The quota of the namespace is handled as plain Kubernetes.
- Users no longer choose between two priorities. One name of a PriorityClass is left.

**More is bound now**

- The head's manifest names the webhook's volumes, and the head is a bare pod for the same reason.
- `galends_classes` has three classes as delivered. It was empty. A site without Galends has to empty it, or jobs of these classes wait for ever.
- The shell's command follows `kubesh` and `launch.sh -H`.
- `one_name` repairs what PARASOL's machines and `initenv` do together.

**Still as the plan found it:** the word `small` in `explain`, `cluster.local` in two files, `gpu-reservation-controller` in `kube.py`, and the client that reads `dsmlp/course`.
The plan expected `SameAsLaunchSh` to compare the limits on jobs and users, too. It still does not.
