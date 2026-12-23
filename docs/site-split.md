# Plan: take what is only PARASOL's out of the rest

Status on 2026-12-23: a proposal. Nothing of it is built, and nothing is decided.

The aim is that `head/`, `job/` and `client/slurm-mio` know nothing of PARASOL, and that all
of it stands in one directory. What the code does on PARASOL does not change.

## When

**Not all of it now.** This code has never run on PARASOL, and `plan.md` still has open
questions about the webhook, such as whether it serves a pod with two containers. The answers
could change where the line has to be drawn. The live checks come first, and what needs a GPU has
to be tried before 15 January.

| When | Steps |
|---|---|
| Now | 0 and 1. They are small, and of use also if there is never a second site |
| When the live checks have passed, and before volunteers get it (C1) | 2 to 5. Nothing is released, so names and files can still change |
| When there is a real second site | 6 |

If nobody expects a second site, stop after step 1.

## Where it shall stand

```
sites/parasol/
  site.json      GPU classes and models, limits, labels, the start command of the pods, names of the priorities,
                 the quota message, time zone, data directory, name of the site
  head.json      the manifest of the head
  client.conf    images, paths, how to find the workspace
head/ job/ client/slurm-mio    nothing of one site
```

1. **Data, not a system of plugins.** A site is two JSON files and one that bash reads.
2. **Each site has a whole `head.json`.** The login node has only bash and kubectl, so the client
   cannot put JSON together. A test checks that `head.json` and `site.json` agree on the labels,
   the start command and the time zone.
3. **What starts the controller chooses the site**, with a variable. The manifest does not,
   because the client and the image of the head may be of different ages.
4. **Galends stays where it is**, as a part that can be switched off, and is off as delivered. An
   interface for reservation systems, made from a single one, would be a guess.

## Steps

**0. Write down what comes out today**

- Keep the exact output for a number of jobs: the manifests of the pods, the manifest of the head with its
  names filled in, `slurm.conf`, and the table that goes before the Lua rules.
- Each later step has to give the same again, but for differences that its commit names.
- This needs a Lua. Without one `test_rules.py` is skipped, and nothing says whether the rules still work.

**1. Say everything once**

- `broker.py`, `explain`: take `default_gpu_class`, and not the word `"small"`.
- `cluster.local` stands in `pods.py` and in `conf.py`. Once is enough.
- Move the words about reservations and the questions about their mode from `broker.py` to
  `galends.py`, and the name `gpu-reservation-controller` from `kube.py`.
- `test_settings.SameAsLaunchSh` compares the models, the default time, the time zone and the request
  divisor. Add the limits on jobs and users, where `launch.sh` has them.

**2. Split the settings**

- The times of the broker stay in `settings.json`. What belongs to the site goes to `site.json`, which is read
  after it and wins.
- These go there, too: the labels `gpu-class` and `gputype`, the names of the priorities,
  `private/.slurm-mio`, and the webhook's words "GPU quota exceeded".
- The Lua table `PARASOL` becomes `SITE`, and messages take the name of the site from `site.json`.
  A site may have no GPU classes: then no message may end with "only GPU classes:" and nothing after it.

**3. Split the pods**

- `site.json` gets a part `pod`: labels, the start command (`tini` and `initenv-createhomedir.sh`) and the
  affinity. `pods.py` puts it together with the rest.
- Our own labels, the resources and the deadline always win.

**4. Split the client and the paths of Slurm**

- `client.conf` gets a function `default_workspace`, the start command, and the hint for a user without a workspace.
- The head gets a label of our own, `slurm-mio/workspace`, so that the client does not have to read
  `dsmlp/course`. This is a difference that is wanted.
- `build-slurm.sh` takes its prefix as an option. The scripts in `job/` no longer name
  `/opt/k8s-support/slurm`: they get `SLURM_MIO_PREFIX` already.
- `Dockerfile.head`, `install.sh` and `cluster.sh` have to follow. The last two write a `client.conf` of
  their own, so they break most easily.

**5. Show that it is true**

- A made-up site, `test/sites/plain`, with other labels, no GPU classes and no start command. The tests of the
  manifests, the rules and the client run with it, too.
- A test that fails if words such as `dsmlp`, `k8s-support` or `ucsd` stand in `head/`, `job/` or `client/slurm-mio`.
- `check.sh` and `faults.sh` once more on PARASOL. No unit test can say whether the webhook
  still takes the pods.
- `CLAUDE.md` and `plan.md` say where things are now.

**6. A site without PARASOL's webhook**

This is the hard part, and only a real site can say what it needs. Today the webhook, or something else on PARASOL, gives
each pod what no manifest here asks for: the home directories, the user's numbers and groups, and
`/opt/k8s-support` with Slurm, `tini` and `initenv-createhomedir.sh`, which gives the user's number a name.
Another site has to find its own way to all of these, and perhaps to tolerations for GPU machines
and to the rights of the service account.

Volumes and a security context can go into the part `pod`. To find a user's groups or file server may need
code.

## What stays

- **`PARASOL_IMAGE` and `PARASOL_IN_JOB`.** Jobs see them, and another name gains nothing.
- **What `-p`, `--container` and `--qos` mean.** That fits any Slurm on Kubernetes. Only the values belong to the site.
- **One workspace for each head.** It is part of the design. A site without workspaces can take one fixed name.

## Risks

| Risk | What guards against it |
|---|---|
| A small change to a manifest, which only the real webhook refuses | The output of step 0, then the live checks |
| `head.json` and `site.json` drift apart | The test that compares them, from the first step in which both say the same thing |
| A client and a head of different ages | All is done before C1, and the manifest never chooses the site |
| The jq filters of the live scripts no longer fit | They are applied to `site.json`, which wins |

Each step is a pull request of its own. Steps 2 and 3 above all: then it is easy to see where a
difference in a manifest comes from.

## Open questions

1. **Is there a real second site, or is this for order alone?** The plan takes it that there is none yet. If there is,
   look at its home directories and its users' numbers before step 2. They could change what `site.json` looks like.
2. **Do the files of a site stay in this repository?** The plan says yes. In a repository of their own, `site.json`
   would need a version.
