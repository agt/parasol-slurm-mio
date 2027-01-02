# The site template on the National Research Platform (NRP)

Status on 2027-01-01. [site-template.md](site-template.md) moves what is PARASOL's own out of the images. This page holds that design, and the code of today, against the documentation of a likely second cluster: Nautilus, the cluster of the
[National Research Platform](https://nrp.ai/documentation/). What is said of NRP here is from its pages of 1 January 2027. Nothing has been tried there. Numbers of areas are those of [site-inventory.md](site-inventory.md).

**In short**

- **The file fits.** 100 lines describe NRP ([below](#a-file-for-nrp)). What they make keeps each rule of NRP that can be read off the description of a pod, but for the limits of the head, about which NRP says two things. The head of today would break six of these rules, and the jobs of today four.
- **The file is the small part.** Three things that we take for granted do not exist there: a webhook that gives a pod its home, number and name; a namespace for each user; and a login node. Each needs changes in our code.
- **Five questions have to go to NRP's staff before anybody writes code for NRP.** [The first](#ask-nrp-first) can end the plan: who starts a computation by hand in a Kubernetes Job can be banned, and each `srun --pty` and `salloc` of ours is that.
- **"Kubernetes enforces it" does not hold there** (Adam's reason for advice). NRP's most important rules are kept by people who look at graphs and ban, often the whole namespace. So advice from our side is worth more there than on PARASOL. And ours is too thin: nobody tells a user that a job has asked for a GPU and does not use it. ([More](#advice-is-worth-more-there))
- **PARASOL's courses cannot simply move there.** NRP welcomes classes, but forbids data that falls under FERPA or HIPAA, personal data, and all that an agreement on its use protects. Course work without rosters, submissions and grades may go there. A research group with such data may not.
- **Who would want it?** NRP's pages name nobody who offers Slurm to users. They have only the other direction: [InterLink](https://nrp.ai/documentation/admindocs/participating/interlink/) gives pods to the Slurm of a partner. That can be a gap, or a sign that nobody misses it. I would find two groups with `sbatch` scripts before anybody writes code for NRP.

## Ask NRP first

The place to ask is [Nautilus Support](https://nrp.ai/contact/). I would begin with what suits them: [the queue waits in Slurm](#what-fits-or-is-better-there).

**The first question can end the plan: may somebody type in a Kubernetes Job**, if it has a time limit and ends soon after its terminal is gone?

NRP writes: "Running in interactive mode (`sleep infinity` command and manual start of computation) or any command that doesn't end by itself is prohibited, and user can be banned" ([Jobs](https://nrp.ai/documentation/userdocs/running/jobs/)). `srun --pty` and `salloc` get a Job like any other, and a manual start is what they are for. While the terminal is open it stays, also if nobody types. To end it after some idle hours, as NRP wants it of a JupyterHub, would be new code.
A typed `srun python train.py` ends by itself and is not in question. A notebook in a job is.

If the answer is no, such jobs need bare pods, as NRP means it: 2 GPUs, 32 GB, 16 CPUs, and six hours ([policies](https://nrp.ai/documentation/userdocs/start/policies/#interactive-use-6-hours-max-runtime)). From the six hours a namespace can get an exception, if an application controls the pods for its users, as ours does. So ask for it in the same message.
That is a second way to make pods, and the largest change on this page. Or we offer only `sbatch`, and `srun` for programs that end by themselves.

The others:

| Question | Why | If the answer is no |
|---|---|---|
| **Is `slurmd` all right as the command of a Job?** | It never ends by itself. We delete the Job a second or two after the Slurm job has ended | `node-entry.sh` has to end with 0 when the script of a batch job has ended, but only after Slurm has heard of it. Without a head nobody hears it, and the next one takes a pod that has left for a lost one. So the pod has to leave a note for it, as for [fault 12](site-template.md#faults-of-today) |
| **May a head that is in use live longer than two weeks?** | As a Deployment it has nothing to do with the six hours after which NRP destroys a bare pod. But a Deployment is deleted after two weeks, with three warnings before. Exceptions are for permanent services, such as [Coder](https://nrp.ai/documentation/userdocs/coder/deploy/), and not for "long idle pods". What we have to offer: our head ends 30 minutes after the last job and the last shell, and NRP asks a JupyterHub for six hours | Little. It touches only who has jobs or a shell for two weeks without a break. The shells end, and the jobs that run go on. Those that wait stand still until the user's next `slurm-mio`, which starts a new head. So ask, too, who gets the three warnings: the member, or the admin of the project. Fault 12 has to be mended before, and a word in the shell some days earlier would be good |
| **Whose pods are they**, if one service account makes all Jobs of a project? | "A single user can't submit more than 4 pods" that use too little of what they ask for. For NRP all our pods may be one user's | A service account for each member. The file can name one (`serviceAccountName: "slurm-mio-{{ user }}"`), but an admin of the namespace has to make them |
| **Who can read the description of a Job?** NRP's page for programs says: every user of the cluster. Of pods another page says "nobody else can see your running pods" ([Getting started](https://nrp.ai/documentation/userdocs/start/getting-started/)). `kubectl auth can-i list jobs -A` with an account there shows it | Ours have the names of user and image in them, but no script and no command line. The user's name is in the name of the Job, in paths and in variables | In all these places a name that says nothing by itself, and not the user's own as [below](#several-users-in-one-namespace) |

Smaller ones:

- **Which add-on for fair shares will it be?** NRP writes that one is planned. Such a one, as Kueue, lets Jobs sleep (`suspend: true`) until it is their turn. Step 1 of the design takes a Job that somebody else has put to sleep for one that waits, and can show no reason. What happens to a job that runs and is put to sleep has to be built then.
- GPU machines move to Kata, with another resource (`nvidia.com/pgpu`), another label and a `runtimeClassName`. The file can say all three, but the resource only for a job that names a model: for `--gpus=1` our code always asks for `nvidia.com/gpu`. So the table of step 3 needs a line for that, too. How long does `nvidia.com/gpu` stay?
- May the homes of a project lie on CephFS? They have to be somewhere that all pods see. NRP's pages do not agree: the one on [Ceph](https://nrp.ai/documentation/userdocs/storage/ceph/) speaks of "CephFS home storage", and the one on [desktops](https://nrp.ai/documentation/userdocs/running/gui-desktop/) says of a home directory on it: "never", and gives no reason.
  If the answer is no, the home directory and the directory that all pods share are two things, and our rules for `sbatch` take them for one.
- Do the 400 Jobs count for a person or for a namespace? May a pod take 120 seconds to end? Does the controller that lets jobs with 4 and 8 GPUs onto their own machines also count `nvidia.com/a100`?
- Is what goes from one campus to another encrypted? What Slurm sends is not.

And at UCSD: is the name of a student's account beside the name of a course already a student record?

## What the design took for granted

| On PARASOL | On NRP | What it means for the design |
|---|---|---|
| A webhook gives each pod its home, number, groups and GPU class, and `initenv` gives the number a name | Nothing of it | The file does it: `securityContext`, `HOME`, claims, and an init container that writes `/etc/passwd`. That is why the design needs a part for "each container" |
| `tini` and `nss_wrapper` come from PARASOL's `/opt/k8s-support` | Not there | **They belong into our image, beside Slurm.** The start commands work without `tini`. But `node-entry.sh` needs `nss_wrapper` to know the other pods of a job. Without it a job of several pods hangs now and then at its first `srun` |
| Each user has a namespace | A project has one for all its members | [Several users in one namespace](#several-users-in-one-namespace) |
| A login node, with one client for all | Everybody has `kubectl` on a laptop | [Without a login node](#without-a-login-node) |
| One kind of GPU, `nvidia.com/gpu`, and classes of machines | Nine models have a resource of their own, and four of them a quota of zero | [GPUs](#gpus) |
| The platform's own people write the ConfigMap | Each member of a project may change each ConfigMap in it (`edit`) | It should lie in a second namespace that only the admins can write to. The design allows that: its name and namespace are settings. `immutable: true` helps only against a slip: who has `edit` can still replace it, and each new version then needs `kubectl replace --force` |
| Who installs can look at all from the login node | `kubectl` needs a plugin that our image does not have | `slurm-mio-site` only prints, and the administrator's own `kubectl` sends it |
| The head is a bare pod, for now | A bare pod is destroyed after six hours | Nothing more than [what comes anyway](site-template.md#what-keeps-the-head), and there is no webhook here that it has to wait for. The lock on which a Deployment relies is one on CephFS here. It should hold between two machines, but nobody has tried it, so the pilot has to. And here, too, the head has to notice when it has lost it. A StatefulSet is no way out: on a lost machine its pod "stays `Terminating`, and the StatefulSet can't recreate it" ([NRP on its own models](https://nrp.ai/documentation/admindocs/ai/managing_models/)), and nobody may force the delete |
| Reservations | None | They are only in PARASOL's file. Our defaults have none |

### Several users in one namespace

This is the largest gap. Today two members of a project would share one Slurm, without any error: `CLUSTER=slurm-mio` is the same for both.

- **Names.** The head, the Services and the gangs need the user's name in them. NRP's graphs then also show whose pod it is, and the head of a project answers for all of them. Today `CLUSTER=slurm-mio-$user` in `site.conf` does the first two. But the gangs of all users would still be called `slurm-1000-t1` and so on. Of ten members who each submitted their first job at the same time, seven had it held, with a reason that
  explains nothing (tried with the broker as it is).
- **Who is the user?** The client takes `id -un`. On laptops two people can both be `alex`, and one person can have two names. It needs a name that is the same everywhere, with nothing but small letters, digits and `-`, because Kubernetes refuses `jane.doe` and `Alex` in the name of a Service. Either it is chosen once, or made from what `kubectl auth whoami` says, with a piece of a hash. Who works with a service account has to choose, because all of its users have one name there.
- **No wall between members.** All pods run with the same number, on one claim. Each member can enter the pods of the others, read their files and submit in their name. That is so on NRP without us, too. But who comes from a real Slurm does not expect it, so it has to be said.
- **Who has left** the project leaves a Slurm that goes on making pods, and only an admin can end it. So each object needs a label with the user's name. The three Services of each user stay for ever, too.
- **The limits are for each head, and the quota is for all.** Twenty pods for one user are fine, and for ten users they are the whole 200 that many projects have. `slurm-mio --quota` says "your quota" of something that all share.

A namespace for each user is possible on NRP, too, as a subproject. Then most of this goes away, but each needs an admin, a claim, a Role and perhaps an exception of its own. For five people that is all right.

### Without a login node

- **The client does not run with the bash of a Mac** (3.2.57): `syntax error in conditional expression`, line 88. Tried with exactly that version. There are three such places, and after them four of another kind (`exec {beat}>`). None is hard to change.
- **Everybody has a client of their own, and it gets old.** Today `site.conf` can set the name, the namespace and the cluster, but that is a file on each laptop. What a site sets should come from the ConfigMap, and the laptop should know only where that is. So the ConfigMap gets one more key, with the image of the shell and the like.
  The client has to read it as plain `NAME=VALUE`, and never as a shell script: otherwise whoever can write the ConfigMap runs commands on every laptop.
- **Which cluster?** The client takes whatever `kubectl` points to. On a laptop that may be another one. So it needs a setting for the context. That one stays on the laptop, beside the name of the ConfigMap.
- **A closed laptop ends what was typed.** After 90 seconds the session is over, and a typed `srun` with it, as with ssh. On PARASOL that is rare, because the client runs on a machine that never sleeps. The manual page names `tmux` for this, but it has to be in the user's image. So one should come with us, beside Slurm.
- **What the site knows of modules and images** (`site.names`, `site.images`) lies beside each client. On PARASOL there is one for all. Here the administrator's list would reach only the administrator's own head. So these two have to be keys of the ConfigMap, too.
- **No port of a job on the laptop.** Into a job leads `srun --jobid=N --overlap`. But there is no SSH, and the pod has another name than the node that `squeue` shows. For a notebook of alex `kubectl port-forward job/slurm-alex-1000-t1 8888:8888` should do it (not tried), if NRP allows a notebook in a Job. For most it is better to use NRP's own JupyterHub.
- **Two `kubectl` side by side.** Each session of ours has two. NRP warns of its own configuration file for that: "token refresh doesn't work in concurrent runs" ([scripts](https://nrp.ai/documentation/userdocs/running/scripts/)). If only the second one fails, nobody hears it, and a closed laptop then leaves its `srun` running until the time is up. To be tried.
- **Visual Studio Code.** NRP tells beginners to attach it to a pod. In its terminal there is no `sbatch`, because only the client's own sessions have our `PATH`.
- **Files.** "You'll be affecting the cluster performance if you send more than a couple megabytes" through `kubectl` ([moving data](https://nrp.ai/documentation/userdocs/storage/move-data/)). So `slurm-mio cat results.tar > results.tar` is not the way. NRP's ways are S3 and rclone, and our text for users has to say so.
- **The wrong message.** A new member gets "cannot reach Kubernetes" when it is a right that is missing. That will be the most frequent first error.

A JupyterHub of the project could take the place of the login node: its notebooks have a terminal, can have a service account, and know the user's name. Then nobody installs anything. This is an idea, and not tried.

### GPUs

On PARASOL a GPU model is a label. On NRP it has up to four properties. Three of them have a place in the file:

| | Why | Where |
|---|---|---|
| Its resource | An A100 is `nvidia.com/a100`, an A40 is `nvidia.com/a40` ([GPU pods](https://nrp.ai/documentation/userdocs/running/gpu-pods/)) | `gpu_resources` |
| The label of its machines | `nvidia.com/gpu.product`, with a long name | `vars.products`, and a condition |
| Its class, and what that means | A100, H100, H200 and GH200 have a quota of zero. Only for the A100 can one ask for more. Otherwise they can be had only with the priority `opportunistic`, and then the pod can be stopped at any time | `gpu_type_class`, and `class_notes` |
| How many one machine has | 1 to 16. `--gpus=8` of a model with four in a machine makes one pod that fits nowhere, and waits for ever | **Missing.** `largest_pod` is one number for all models |

In the prototype these are four lists. Step 3 of the design makes one table of them, with a line for each model. PARASOL's classes fit into it, too.

The largest machine is two things in our code: how a job is cut into pods, and what is refused. On PARASOL one number does for both (128 CPUs, 640 GiB, 8 GPUs). NRP has machines with 16 CPUs and with 384. So there it needs two: a usual machine for the cut, and the largest one for the refusal.

What came out of it:

- **One waiting job for an A100 stopped all other jobs of its user.** When a quota is full, the broker holds back what is at least as large. But it counts only `nvidia.com/gpu`. So a job for an A100 is as small as one without GPUs, and everything behind it waits for the A100, too. On PARASOL this cannot happen. It was tried with the broker
  of today, and the prototype now counts each resource and each priority for itself.
- **A class has to say what it means.** The first version of the file gave a job for an A100 the priority `opportunistic`, and told nobody. Now a class can have a note, and `sbatch` prints it: "jobs of the class opportunistic can be stopped at any time (...) Save often, and add --requeue --open-mode=append". That is what advice should be.
- **"Any GPU" is a bad wish there.** `--gpus=1` can get a GTX 1070 with 8 GB, and CUDA 13 does not run on it. The file asks for an RTX 2080 or newer, unless the job names a model.
- **Programs with several GPUs can hang** and say nothing, if NCCL may use what NRP's containers do not have. NRP names the variables, and the file sets them.
- **Three options of Slurm have no meaning yet.** `--constraint` would be the way to ask for a card with 24 GB or a version of CUDA, and is ignored with "PARASOL's machines have no features". `--qos` is Slurm's own word for a priority, and is ignored without a word; until then `-p opportunistic` does it. And `--tmp`, for local disk.
- What fits: jobs with 4 or 8 GPUs may use machines that are kept for them, by a toleration that NRP adds to the Job. The broker does not mind. And a slice of an A100 (`nvidia.com/mig-small`) should work like any other model.

## What our code has to learn

Sorted by what goes wrong without it. "Step" is that of [site-template.md](site-template.md#steps), where there is one.

| | Otherwise | Step |
|---|---|---|
| **Rights.** The head asks at its start whether its account may make Jobs, and ends with a sentence if not. Later (step 4) `slurm-mio-site` prints the Role that an admin has to make | Jobs wait for ever without a reason, and the head never closes. On NRP this is the first thing that happens to everybody | 0 |
| **A refusal, or a quota that is too small, is final** | After most refusals the job waits for ever. For a quota that is too small the broker also makes and deletes a Kubernetes Job again and again: 48 in two hours | 0 |
| **A full volume must not end the broker** | One claim for all: one user fills it, and the Slurm of everybody stops for good | 0 |
| **A pod that has a machine and does not start** gives it back, and says why: an image that does not exist, or a volume that cannot be mounted | The pod has its GPU and keeps it for two weeks, and that three times in a row. That is just the idle GPU for which NRP bans. With a volume the user reads "Pods starting: 0 of 1 ready", and nothing more | 0 |
| **A job that ends while there is no head** gives its GPUs back, and the next head hears how it ended ([fault 12](site-template.md#faults-of-today)) | The pod keeps its GPU, unused, until the time of the job is up. That is what NRP bans for. If no head comes before that, a job that went well counts as lost, and with `--requeue` runs again. A job of several pods can even be ended while it runs, ten minutes after its head is gone | 0 |
| **No `sleep` in the command of a Job.** Ours waits with `sleep 1` for a file (`START` in `head/slurm_mio/pods.py`) | "Users running a Job with `sleep` command or equivalent (...) will be banned" ([policies](https://nrp.ai/documentation/userdocs/start/policies/)). Ours does no harm, but who looks for the word finds it in each of our Jobs | 1 |
| **The client asks for the pod itself**, and not for PARASOL's label | Without that label a head that was evicted counts as not there, and the next one never starts | 1 |
| **GPUs by resource and priority**, also in the limits and the quotas; how many one machine has; and two sizes of machines | See [above](#gpus) | 3 |
| **The head as a Deployment.** It comes anyway if PARASOL takes one, too ([what changes](site-template.md#what-keeps-the-head)), and the force delete in the client goes with it. If PARASOL takes a StatefulSet, our code has to know both | NRP destroys a bare pod after six hours. "Never force Delete Pods" ([rules](https://nrp.ai/documentation/userdocs/start/getting-started/)) | before the pilot |
| **Each pod writes only into files of its own** | All pods of a user append to one `log/pods.log`. NRP says of CephFS: "it is crucial not to open the same file for write from multiple parallel clients" ([Ceph](https://nrp.ai/documentation/userdocs/storage/ceph/)). One line in `job/common.sh` mends it. And each pod leaves a log of its own that nobody deletes | before the pilot |
| **Names and labels with the user in them** | See [above](#several-users-in-one-namespace) | after the pilot |
| **A client for a laptop:** the bash of a Mac, the settings and lists from the ConfigMap, the context, `tmux` in the shell | See [above](#without-a-login-node) | after the pilot |
| **`tini` and `nss_wrapper` in our image** | See [above](#what-the-design-took-for-granted) | after the pilot |
| **Pods that wait for the rest of their job** give their GPUs back as soon as Kubernetes has no room for the others, and that is nobody's fault. Nor is it when a pod is stopped while it starts | On a full cluster three pods hold six GPUs for ten minutes, three times, and then the job is held: "given up after 3 tries". A shorter wait (`partial_wait_seconds`) makes it worse: it also counts while the second machine still fetches a large image | |
| **A Kubernetes Job that somebody has deleted is not made again** | NRP's staff deletes one, and with `--requeue` it is back in a second, without an end. That looks like defiance | |
| **Somebody looks at what is used.** The broker has CPU and memory of each pod, and no GPU | See [Advice](#advice-is-worth-more-there) | |
| **Held jobs and an open shell in which nothing happens do not keep the head for ever** | NRP wants what is idle to be gone. From a JupyterHub it asks for an end after six idle hours or less | |
| **`--tmp`, `--constraint` and `--qos`** | See [above](#gpus). A pod that writes more than 50 GB without having asked for it can be evicted | |
| **Three numbers of `slurm.conf` as settings:** how long a pod may be silent (`SlurmdTimeout`, 30 s), whether a job runs again when its machine is gone (`JobRequeue`, no), and the longest time (`MaxTime`, none) | The network between two campuses fails for half a minute, and the job ends as `NODE_FAIL`. NRP tells people that a Job comes back by itself. But `JobRequeue` must not come first: today it would also bring back a Job that NRP's staff has deleted, and one that had ended well without a head | |
| **The name of the machine** in the log and in the message of a job that failed | One of some hundred machines is broken, and nobody can say which, or report it | |
| The survey, the live tests and the pod that builds Slurm | All have the priority `normal`, which NRP refuses. The pod of the build has limits of twice its requests, and the head of the tests of four to eight times. The tests also force deletes. Who tests there as things are gets the first warning | 5 |

## Advice is worth more there

Adam decided on 1 January that our configuration is advice, because Kubernetes enforces. On PARASOL that is right, if the admission policy of Galends refuses ([question 5](site-template.md#questions-for-adam)). On NRP Kubernetes enforces little of what matters:

| Rule of NRP | Who keeps it |
|---|---|
| GPUs used above 40 %, CPUs 20 to 200 %, memory 20 to 150 % of what was asked for, for all but four pods | People, with a page of [violations](https://nrp.ai/userinfo). "Admins (...) will ban namespaces" |
| One GPU for a job, unless it is used to nearly 100 % and more would help. For more than 50 a plan, beforehand | People |
| No Job that only waits, and none in which somebody types | People. The user is banned |
| Not more than 400 Jobs at once | It is not said. "You block all other users" |
| No conda or pip on CephFS, one writer for each file there, no force delete | People |
| Quotas for special GPUs, priority classes | Kubernetes |

I do not think that this changes the decision: a lock in our code would not help, because users can go around it. But it changes what the advice has to say:

- **Before a job starts:** a warning about scripts that only wait (`sbatch --wrap="... sleep infinity"`), and a smaller usual size for what somebody types. That is one more kind of data in `settings`, a list of patterns with a text for each. And a note for arrays: each element is a Kubernetes Job with a pod of its own, and "hundreds of pods that live a few seconds" are on NRP's list of mistakes. For more than one GPU there is a note already: the file says `job_limit: {gpus: 1}`. Without that line 8 would count as usual, as on PARASOL.
- **While it runs:** "this job has used 3 % of its 16 CPUs for an hour". For GPUs the pod has to ask `nvidia-smi` now and then. This is new code, and `docs/plan.md` has put it off. For NRP it is needed first.
- **A better default.** `--gpus=1` alone gets one CPU and 2 GB. Then the GPU waits for its CPU, and that is how one gets below 40 %. CPUs and memory for each GPU should be a setting. PARASOL would gain from it, too.

## A file for NRP

As in the prototype. `slurm-mio-site check` finds no fault in it. A real API server took the head, 90 kinds of jobs and all their pods with strict checking. A check of my own against the rules on NRP's pages found nothing in them. It does not look at the start commands, and that of each job has a [`sleep`](#what-our-code-has-to-learn) in it until step 1 takes it out. And it leaves out the limits of the head, which are four to eight times its requests:
of an idle Deployment NRP wants "minimal requests and proper limits", and on the same page of policies limits at most a fifth higher in every container. Its own example of an idle Deployment has limits of a hundred times its requests ([long idle pods](https://nrp.ai/documentation/userdocs/running/long-idle/)), so ours should do.
**Nothing of it has run there.** Three things in it are guesses: that a pod with the number 1000 may write into a new directory of the claim, that the machines have the labels as the pages say, and that all nine models, and enough machines without GPUs, stand in `us-west`. NRP only advises the region, for speed. Here it is a must, so a job for a model that stands only elsewhere waits for ever.
And the file had one mistake until late: the claim for the state was mounted right at the directory of our data.
Kubernetes makes that one as root, the head may not set its mode, and no head would have started. `check` knows that now. So expect more of this kind from the first real pod.

What has to be there before: the two claims, both `ReadWriteMany` (NRP's default and its tutorial are `ReadWriteOnce`: then a job on another machine than the head hangs without a word), and the account `slurm-mio` with its Role: [these rights](site-inventory.md#8-a-namespace-for-each-user), and to delete the Deployment. NRP may delete a claim that nobody has used for six months, without a word. If only the small one with the state goes, the numbers of jobs begin again at 1000, and a new job writes over an old `slurm-1000.out`.

```yaml
# The National Research Platform (nrp.ai), cluster Nautilus: a project's namespace with several users, no webhook of ours, storage in claims, and special GPUs with resource names of their own.
# Written from its documentation in January 2027. Nothing of it has run there.
version: 1

vars:
  homes: slurm-homes               # two claims of the project, storage class rook-cephfs (ReadWriteMany), in the region below: the files of all its users,
  state: slurm-state               # and a small one for what their Slurms keep. A full claim stops everybody who is on it
  region: us-west
  uid: 1000
  gid: 100
  products: {1080ti: NVIDIA-GeForce-GTX-1080-Ti, 2080ti: NVIDIA-GeForce-RTX-2080-Ti, rtx3090: NVIDIA-GeForce-RTX-3090, v100: Tesla-V100-SXM2-32GB}

settings:
  gpu_classes: [standard, opportunistic]
  default_gpu_class: standard
  gpu_types: [1080ti, 2080ti, rtx3090, v100, a40, rtxa6000, a100, h100, h200]          # no number alone: --gpus=3090 asks for 3090 GPUs
  gpu_type_class: {a100: opportunistic, h100: opportunistic, h200: opportunistic}        # their quota is zero, and does not count for this priority
  class_notes: {opportunistic: "jobs of the class opportunistic can be stopped at any time, when somebody else needs the machine. Save often, and add --requeue --open-mode=append: then the job starts again, and its output is not overwritten"}
  gpu_resources: {a40: nvidia.com/a40, rtxa6000: nvidia.com/rtxa6000, a100: nvidia.com/a100, h100: nvidia.com/h100, h200: nvidia.com/h200}
  request_divisor: 1               # a limit may be a fifth above the request, and not twice as high
  default_mb_per_cpu: 1948         # so a job without options asks for 2 GiB with what slurmd needs. Nobody looks at the use of less
  job_limit: {gpus: 1}             # more only if one GPU is used to nearly 100 %, and more would help. So sbatch prints a note
  user_limit: {pods: 20, gpus: 8}  # many projects have 200 pods for all their members, and NRP wants no more than 400 Jobs at once
  inactive_seconds: 600            # a typed job whose terminal is gone gives its GPUs back after 20 minutes, not after two hours

pod:
  spec:
    securityContext: {runAsUser: "{{ vars.uid }}", runAsGroup: "{{ vars.gid }}", fsGroup: "{{ vars.gid }}", fsGroupChangePolicy: OnRootMismatch}
    nodeSelector: {topology.kubernetes.io/region: "{{ vars.region }}"}                   # where the files are. A must, so gpu_types should have only the models of this region
    containers:
    - name: "*"                    # the shell, slurmctld and the jobs
      env:                         # conda and pip are forbidden on CephFS. What has to last belongs into an image
      - {name: HOME, value: "/home/{{ user }}"}
      - {name: TZ, value: PST8PDT}                                                       # in this old form every image knows it. Without it all times are UTC
      - {name: XDG_CACHE_HOME, value: /scratch/cache}
      - {name: PYTHONUSERBASE, value: /scratch/python}
      - {name: PIP_CACHE_DIR, value: /scratch/cache/pip}
      - {name: MAMBA_ROOT_PREFIX, value: /scratch/mamba}
      - {name: CONDA_ENVS_PATH, value: /scratch/conda/envs}
      - {name: CONDA_PKGS_DIRS, value: /scratch/conda/pkgs}
      - {name: HF_HOME, value: "/home/{{ user }}/.cache/huggingface"}                    # models are a few large files, for which CephFS is good. On /scratch each job would fetch them again
      - {name: TORCH_HOME, value: "/home/{{ user }}/.cache/torch"}
      volumeMounts:
      - {name: home, mountPath: "/home/{{ user }}", subPath: "{{ user }}"}
      - {name: state, mountPath: "/home/{{ user }}/.slurm", subPath: "{{ user }}"}         # Kubernetes makes this directory as root. So our data is one below it, where the head can set the mode
      - {name: names, mountPath: /etc/passwd, subPath: passwd}
      - {name: scratch, mountPath: /scratch}
    initContainers:
    - {name: slurm, resources: {requests: {ephemeral-storage: 2Gi}, limits: {ephemeral-storage: 2Gi}}}
    - name: names                  # nobody else gives the user's number a name, and Slurm needs one
      image: "{{ image }}"
      command: [/bin/sh, -c, "{ echo '{{ user }}:x:{{ vars.uid }}:{{ vars.gid }}::/home/{{ user }}:/bin/bash'; cat /etc/passwd; } > /names/passwd"]
      resources: {requests: &little {cpu: 100m, memory: 64Mi, ephemeral-storage: 1Gi}, limits: *little}
      volumeMounts: [{name: names, mountPath: /names}]
    volumes:
    - {name: home, persistentVolumeClaim: {claimName: "{{ vars.homes }}"}}
    - {name: state, persistentVolumeClaim: {claimName: "{{ vars.state }}"}}
    - {name: names, emptyDir: {}}
    - {name: scratch, emptyDir: {}}

head:
  spec:
    serviceAccountName: slurm-mio  # a namespace admin makes it, once, with a Role
    affinity:                      # leaves the machines with GPUs to others, if it can
      nodeAffinity: {preferredDuringSchedulingIgnoredDuringExecution: [{weight: 100, preference: {matchExpressions: &no_gpus [{key: feature.node.kubernetes.io/pci-10de.present, operator: NotIn, values: ["true"]}]}}]}
    containers:
    - name: shell                  # together at most 1 CPU and 2 GiB, or NRP expects that they are used
      resources: {requests: {cpu: 250m, memory: 1Gi, ephemeral-storage: 20Gi}, limits: {cpu: "2", memory: 8Gi, ephemeral-storage: 20Gi}}
    - name: slurmctld
      resources: {requests: {cpu: 250m, memory: 512Mi, ephemeral-storage: 2Gi}, limits: {cpu: "2", memory: 2Gi, ephemeral-storage: 2Gi}}
      env: [{name: SLURM_MIO_DATA, value: "/home/{{ user }}/.slurm/data"}, {name: SLURM_MIO_JOB_PREFIX, value: "slurm-{{ user }}"}]

job:
- spec:
    automountServiceAccountToken: false
    terminationGracePeriodSeconds: 120                                                  # for the last words of a job that is preempted, if it has --signal
    containers:
    - name: job
      resources: {requests: {ephemeral-storage: &disk "{{ 50 + 50 * gpus }}Gi"}, limits: {ephemeral-storage: *disk}}
      volumeMounts: [{name: dshm, mountPath: /dev/shm}]                                  # otherwise it has 64 MB
    volumes: [{name: dshm, emptyDir: {medium: Memory, sizeLimit: "{{ memory_mb // 2 }}Mi"}}]
- when: gpu_class == "opportunistic"                                                     # may be preempted at any time
  spec: {priorityClassName: opportunistic}
- when: gpus                                                                             # as NRP says: without the first one NCCL 2.30 crashes, or waits without a word. The others make all pods choose IPv4
  spec: {containers: [{name: job, env: [{name: NCCL_NVLS_ENABLE, value: "0"}, {name: NCCL_SOCKET_IFNAME, value: eth0}, {name: NCCL_SOCKET_FAMILY, value: AF_INET}]}]}
- when: gpus and not gpu_type                                                            # "any GPU" is an RTX 2080 or newer (7.5), because CUDA 13 needs that. Who wants an older one names it
  spec: {affinity: {nodeAffinity: {requiredDuringSchedulingIgnoredDuringExecution: {nodeSelectorTerms: [
    {matchExpressions: [{key: nvidia.com/gpu.compute.major, operator: Gt, values: ["7"]}]},
    {matchExpressions: [{key: nvidia.com/gpu.compute.major, operator: In, values: ["7"]}, {key: nvidia.com/gpu.compute.minor, operator: Gt, values: ["0"]}]}]}}}}
- when: gpu_type in vars.products
  spec: {nodeSelector: {nvidia.com/gpu.product: "{{ vars.products[gpu_type] }}"}}
- when: not gpus
  spec: {affinity: {nodeAffinity: {requiredDuringSchedulingIgnoredDuringExecution: {nodeSelectorTerms: [{matchExpressions: *no_gpus}]}}}}
- when: pods > 1                                                                         # all pods of a job at one place and with one model of GPU, if there is room. A must would hold the job after three tries without room
  spec: {affinity: {podAffinity: {preferredDuringSchedulingIgnoredDuringExecution: [
    {weight: 100, podAffinityTerm: {topologyKey: topology.kubernetes.io/zone, labelSelector: &gang {matchLabels: {slurm-mio/gang: "{{ gang }}"}}}},
    {weight: 100, podAffinityTerm: {topologyKey: nvidia.com/gpu.product, labelSelector: *gang}}]}}}

gang:
  spec: {activeDeadlineSeconds: "{{ (minutes + 20160) * 60 if minutes else none }}"}       # a Job that nobody looks after any more ends two weeks after the time of its job
```

What it does for which rule:

| Rule or advice | Lines |
|---|---|
| Priority classes: only four are allowed, and PARASOL's `normal` is not one of them | No class, but `opportunistic` for who asks for it, and for the models that cannot be had otherwise |
| Each container names its local disk. Limits are at most a fifth above the requests | `ephemeral-storage` everywhere, `request_divisor: 1` for the jobs. For the head see above |
| An idle pod asks for little, and for no GPU | The head: half a CPU and 1.5 GiB |
| Jobs without GPUs stay away from machines with GPUs | `no_gpus`: a must for the jobs, and a wish for the head |
| No conda or pip on CephFS | Their places are on `/scratch`. But a `venv` lies where the user makes it, mostly at home, and no variable can move it. Then `pip` writes to CephFS all the same, so users have to be told before they start. What lies on `/scratch` is not there in the job, and is gone with the pod. What has to last belongs into an image. Models from Hugging Face and PyTorch stay on the claim: they are a few large files, and otherwise each job of an array would fetch them again |
| One GPU for a job, unless more would help | `job_limit: {gpus: 1}`. `sbatch` then prints a note for more |
| Run where the files are (advice) | `region`, as a must. And a job of several pods wishes for one place and one model of GPU |
| Pods up to 2 GiB and one CPU are not watched | `default_mb_per_cpu: 1948` |

What it does not say keeps the number of our image: what is usual for one job but for its GPUs (8 pods, 128 CPUs, 640 GiB), 512 CPUs and 2 TiB of memory at once for one user, six hours for a job without `--time`, and the largest machine. `check` names them. For the last one see [above](#gpus).

## What fits, or is better there

- **The queue waits in Slurm, and not in Kubernetes.** "There is no fair queue implemented on Nautilus. If you submit 1000 jobs, you block all other users from submitting in the cluster." A loop over 1000 scripts is what gets people into trouble there. With us it blocks nobody: 20 pods at once, and the rest stays in the user's own Slurm.
  I would begin every talk with NRP with this, and say in the same breath that each job is still a pod of its own. A thousand jobs of 20 seconds are a mistake with us, too. (There is Armada for large batches. NRP calls it experimental.)
- A job ends at its time, or after six hours if it names none, also without a head. (That it gives its GPUs back when it ends earlier is not so yet: fault 12.) The exception is `--time=UNLIMITED`, which we take today. NRP sets no limit on the time of a Job either. It only forbids commands that never end.
- The pods of jobs have requests equal to their limits, and programs are told how many threads they may start.
- No script, no command line and no key stands in the description of a Job.
- One ConfigMap of a few kilobytes, changed in place, is what NRP wants a ConfigMap for. One for each version, or for each job, is forbidden. NRP counts annotations, too, and each head carries the whole file in one (8 kB, and with a Deployment three times). It is configuration, and small, so it should do.
- A head that NRP deletes loses no job that waits: the queue is on the volume. Those that run go on, but the next head has to come before their time is up, or they count as lost. For a job of several pods it has to come within ten minutes, or the job can be stopped (fault 12). Each open shell ends with it, and each typed `srun` and `salloc`. And nothing starts until somebody calls `slurm-mio` again.
- Storage that stands still for a minute ends no job (tried: 75 and 90 seconds). But `sbatch` then says "Socket timed out" of a job that it has taken, and who types it again has it twice.
- Pods of one project reach each other, and those of other projects do not reach them. On PARASOL this is still open.
- No extra rights, no privileged containers, no machine of another organization.
- The version of Kubernetes seems to be 1.33 (a page about storage names it). That has all that we need.

## In which order

1. **Ask NRP** ([above](#ask-nrp-first)), **and find two groups who want it**, with scripts for `sbatch` that they run today. Both come before steps 3 and 4 and before all that only NRP needs, and each can end the plan. Steps 0 to 2 do not wait for them: PARASOL needs those anyway.
2. **A pilot**, with steps 0 to 4 of [site-template.md](site-template.md#steps) and the head as a Deployment. PARASOL needs all of that anyway but for steps 3 and 4, and for the Deployment if it takes a StatefulSet. They are the price of this pilot. One or two people with Linux, one namespace, only `sbatch`, and jobs of one pod. With two, each needs `CLUSTER=slurm-mio-$user` in `site.conf`, or the second one lands in the Slurm of the first.
   It shows whether the claims, the number 1000, the labels and the lock between two machines are as I think. For a first look at the first three, by one person who watches, an image of the prototype would do, with `head_kind: Pod`, and without the two force deletes in its client and the `sleep` in the command of its Jobs. For a pilot it will not: it has mended nothing of rights, wrong images, full volumes and fault 12.
3. **What makes it usable**, and is in none of these steps: names for several users, a client for laptops, `tini` and `nss_wrapper` in our image. Then the live test of the faults once, because `slurmctld` saves over the network there. That test has to stop breaking NRP's rules first.
4. **Then** typed jobs, as NRP has answered, jobs of several pods, and advice on what jobs use.

If NRP says no to the first question and nobody wants a Slurm without `srun --pty`, stop there. Then steps 3 and 4 of the template have lost their best reason, too.

## How this was checked

- Read: all of NRP's documentation as one file (20,000 lines), its use policy, and its page for programs (`llms.txt`).
- Run: the client, the broker and the quotas of today, with stand-ins for what NRP answers; the file with the prototype, with a Kubernetes API server and its own controllers, and with my own check of NRP's rules (a script that is not in this repository); the client with bash 3.2.57.
- Not used: NRP's own checker, `nrp_preflight.py`. It lies in a repository that this session was not allowed to fetch. It should be run over the Jobs and the head from `slurm-mio-site samples` before anything goes there, and not over the bare pods, which are only for the API server. It will complain of the limits of the head.
- Not done: anything on NRP.
