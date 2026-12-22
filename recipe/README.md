# Slurm 26.11.1 for PARASOL: one tree for every course image

| File | What it is |
|---|---|
| `build-slurm.sh` | fetches, checks, patches and builds; everything else here only serves it |
| `Dockerfile` | job side: the stock tree as `/support/slurm`, to be copied into the k8s-support image. Not run yet |
| `Dockerfile.head` | head pod: patched tree, kubectl, python3, bash, tini. Only its last stage has been run yet |
| `patches/` | five small changes to slurmctld, only in the head |
| `libjwt-base64.h` | replaces one file of libjwt that has a licence which does not go with Slurm's |

## Build

    docker build -t slurm-tree:26.11.1 recipe                         # job side
    docker build -f recipe/Dockerfile.head -t slurm-head:26.11.1 .    # head; both from the top of this repository

Or without Docker and without root, in any pod of `ubuntu:20.04` with a local disk (3 GB, about 8 minutes on 12 CPUs):

    bash build-slurm.sh --work /scratch/w --out /scratch/out          # makes slurm-26.11.1 and slurm-26.11.1-patched

Build on Ubuntu 20.04 and on nothing newer: a program runs on the glibc it was built with and on later ones. Images with Ubuntu 18.04 or older
(glibc 2.27) cannot run the tree. Standard support of Ubuntu 20.04 has ended; its packages are used only to compile, and no file of Ubuntu's ends up in the tree.

The script stops if a checksum is wrong, if a library is not found inside the tree or in glibc, or if a patch does not fit exactly.

## What is in it

`bin` (the commands), `sbin` (slurmctld, slurmd, slurmstepd, sackd), `lib/slurm` (plugins), `deps/lib` (json-c, jansson, libjwt with a static
OpenSSL inside, http-parser, libevent, hwloc, PMIx), `share/doc` (licences), `BUILD-INFO` (sources, sums, patches). From the image it takes only glibc.
Left out: slurmdbd, slurmrestd, man pages, headers, munge, GPU detection (`AutoDetect` finds nothing: write `gres.conf`), cgroup v2, readline,
sview, curl.

## Use

The tree is made for `/opt/k8s-support/slurm`. A copy or a symbolic link there needs no variable except `PATH` and `SLURM_CONF`:

    ln -sfn /somewhere/slurm-26.11.1 /opt/k8s-support/slurm

Run from any other place, two things must be said, because plugins and slurmstepd are looked up by the built-in path:

    slurm.conf:   PluginDir=/somewhere/slurm-26.11.1/lib/slurm
    command:      slurmd -d /somewhere/slurm-26.11.1/sbin/slurmstepd ...

The commands that users type are not those in its `bin`, but the small scripts of `client/`. They belong beside it. In the Dockerfile of the
k8s-support image:

    COPY --from=slurm-tree:26.11.1 /support/slurm /support/slurm
    COPY parasol-slurm-mio/client /support/slurm-mio

Volunteers put `/opt/k8s-support/slurm-mio/bin` in front of their own `PATH`. Later `initenv-createhomedir.sh` can do it for everyone.

`LD_LIBRARY_PATH` is never needed, and one that the image sets does no harm (the libraries are found by DT_RPATH, which comes first).
The pods of the head and of jobs need a writable `/run/slurm`, and the head `/run/slurmctld`, for example emptyDir volumes. The users' own pods need any
directory below `/run` that they can write to, for `sackd`: in images of Ubuntu and Debian that is `/run/lock`. The user's uid needs a name (nss_wrapper).

## Patches (head only)

1. `0001` write a change of the state at once instead of after up to 5 s.
2. `0002` a cancel asks for a save. Stock: none is asked for.
3. `0003` a start by the backfill scheduler asks for a save. Stock: none is asked for, so after a crash the job runs a second time.

4. `0004` a job that waits for pods is said to wait for "Resources". Stock: "nodes are down, drained or reserved", which frightens users and is wrong here.

5. `0005` the end of a prolog asks for a save. Stock: none is asked for, and after a crash in that second the job shows as CONFIGURING until its end, without a time limit.

They change slurmctld and `sched_backfill.so`, and nothing in the protocol: stock slurmd and commands work with the patched head.

## Licences

Slurm is GPL version 2 or later, with an exception for OpenSSL. Who gives the binaries to others (a public image does) must also offer the complete
source: the archives in the cache, `patches/`, `libjwt-base64.h` and `build-slurm.sh`. Simplest: publish this directory, and put the archives next to
the image, because the pools of distributions drop old versions:

    bash build-slurm.sh --work /tmp/w --out /tmp/o --cache ./sources --fetch-only

json-c and jansson: MIT. libjwt: MPL 2.0. OpenSSL: Apache 2.0. http-parser: MIT. libevent, hwloc, PMIx: BSD. Their texts are in `share/doc`.
libjwt's own `base64.c` is under the Apple Public Source License, which the GPL does not accept; Debian and Ubuntu take it out, and so does this build.
This is a reading by an engineer, not legal advice.

## The next version

1. `SLURM=` and its sum, from <https://download.schedmd.com/slurm/SHA256>. Build with `--variant stock` first.
2. The patches go on with `--fuzz=0`. If one stops, look at the place by hand. Ask each time whether they are still needed:
   `grep -n SAVE_MAX_WAIT src/slurmctld/state_save.c`; is there a `schedule_job_save()` after a cancel (`_slurm_rpc_kill_job`,
   `_slurm_rpc_kill_jobs` in `proc_req.c`) and after a start in `_start_job` of `plugins/sched/backfill/backfill.c`?
3. The change log: anything about dynamic nodes, stepmgr, requeue, state.
4. Head first, then the tree for the jobs: slurmctld may be newer than slurmd and the commands (three releases back), never older.
5. The libraries: raise them when there is a security fix. OpenSSL is used here only for HMAC signatures of Slurm's own tokens.

Where the sums come from. Slurm: SchedMD's list. The Ubuntu archives: `Sources.xz` of the release (index: `InRelease`, signed). PMIx and oac: GitHub
publishes no sums; the archives were compared file by file with the git commits. Again: `git clone --branch v5.0.12 https://github.com/openpmix/openpmix`,
then `diff -r` against the unpacked archive; `git -C openpmix ls-tree HEAD config/oac` names the commit of oac.
