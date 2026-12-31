# Slurm 26.11.1 for PARASOL: one tree for every pod

| File | What it is |
|---|---|
| `build-slurm.sh` | fetches, checks, patches and builds; everything else here only serves it |
| `Dockerfile.head` | the image of slurm-mio: Slurm, `kubectl`, python3 and the broker. Built, but not yet run in a head pod |
| `client.sh` | packs `client/` for the login node, with the name of the image in it |
| `build-client.sh` | makes a Debian package and a zip file of that |
| `patches/` | seven small changes to Slurm |
| `sacct/` | the plugin with which Slurm's `sacct` reads the file of jobs that the head writes, `seff`, and what `sacctmgr` and `sreport` say |
| `libjwt-base64.h` | replaces one file of libjwt that has a licence which does not go with Slurm's |

## Build

    docker build -f recipe/Dockerfile.head -t slurm-head:26.11.1 .    # from the top of this repository

GitHub builds it and publishes it as `ghcr.io/OWNER/slurm-head:TAG` when a tag is pushed (`.github/workflows/docker.yml`). OWNER is the
owner of the repository.

Then it makes a release of the same name, with the client for `dsmlp-login` in `slurm-mio-client-TAG.tar.gz`, `.deb` and `.zip`, and with the sources of Slurm ("Licences", below). `HEAD_IMAGE` in its `client.conf` names that
image; in the repository it is only a place to fill in. By hand, for any image:

    recipe/client.sh ghcr.io/OWNER/slurm-head:TAG client.tar.gz       # unpacks into slurm-mio/

Or Slurm alone, without Docker and without root, in any pod of `ubuntu:20.04` with a local disk (3 GB, about 8 minutes on 12 CPUs):

    bash build-slurm.sh --work /scratch/w --out /scratch/out          # makes slurm-26.11.1

Build on Ubuntu 20.04 and on nothing newer: a program runs on the glibc it was built with and on later ones. On an older one
(tried: glibc 2.27 of Ubuntu 18.04 and 2.28 of Rocky 8) the commands and `slurmd` still run, but not `slurmctld` with Lua, which needs 2.29 and runs only in our own
image. So jobs run in both. Alpine has no glibc and cannot run the tree. Standard support of Ubuntu 20.04 has ended; its packages are used only to compile, and no file of Ubuntu's ends up in the tree.

The script stops if a checksum is wrong, if a library is not found inside the tree or in glibc, or if a patch does not fit exactly.

## What is in it

`bin` (the commands), `sbin` (slurmctld, slurmd, slurmstepd), `lib/slurm` (plugins), `deps/lib` (json-c, jansson, libjwt with a static
OpenSSL inside, http-parser, libevent, hwloc, PMIx, Lua), `share/doc` (licences), `BUILD-INFO` (sources, sums, patches). From the image it takes only glibc.
Left out: slurmdbd, slurmrestd, scrun, man pages, headers, munge, GPU detection (`AutoDetect` finds nothing: write `gres.conf`), cgroup v2, readline,
sview, curl.

## Use

The tree is made for `/opt/slurm-mio/slurm`, where the image has it. An init container in this image copies it into a volume, and the shell and the pods
of jobs, which run in other images, have that volume at the same place. So nothing has to be in the k8s-support image, and a head and its jobs always
have the same Slurm. `kubectl` is in its `bin`, one minor version before the newest at the time of the build. The build looks that up. A copy or a symbolic link there needs no variable except `PATH` and `SLURM_CONF`:

    ln -sfn /somewhere/slurm-26.11.1 /opt/slurm-mio/slurm

Run from any other place, two things must be said, because plugins and slurmstepd are looked up by the built-in path:

    slurm.conf:   PluginDir=/somewhere/slurm-26.11.1/lib/slurm
    command:      slurmd -d /somewhere/slurm-26.11.1/sbin/slurmstepd ...

On `dsmlp-login`, the client of a release is all that is needed: `slurm-mio`, with `client.conf` and `head.json` beside it, and `kubectl`.

`LD_LIBRARY_PATH` is never needed, and one that the image sets does no harm (the libraries are found by DT_RPATH, which comes first).
The pods of jobs need a writable `/run/slurm`, and the head `/run/slurmctld`, for example emptyDir volumes. The user's uid needs a name (nss_wrapper).

## sacct

There is no database server. The head keeps the user's jobs in an SQLite file (`head/slurm_mio/records.py`), with the tables of Slurm's own database, and `sacct` reads it with Slurm's own queries:

- `sacct/build.sh` compiles `as_mysql_jobacct_process.c`, the file of Slurm's MySQL plugin that reads jobs, unchanged, with `jobs.c`, which gives it SQLite in the place of MySQL, and `plugin.c`.
- `sacct/tables.sh` takes the tables from the source of Slurm, for the head: `share/sacct/tables.sql`.
- `bin/sacct` is a script that starts the real one, in `lib/slurm`, with `sacct.conf`, which lies beside `slurm.conf`. Only that file names the plugin.
- `sacct/steps.c` is another plugin, a small one, for `slurmctld` and the step managers. It writes a line for each beginning and end of a step, from which the head makes the rows of each `srun`.

`SLURM_TREE=TREE test/run.sh test_sacct` tries each option of `sacct` on such a file. The build of the image does the same.

## The packages of the client

    recipe/build-client.sh --image ghcr.io/OWNER/slurm-head:26.11.1 --out dist

makes `slurm-mio-client-26.11.1.deb` and `slurm-mio-client-26.11.1.zip` in a second, with `dpkg-deb` and `zip`. Both have the same files, from `client.sh`.

- The tag of the image is the version. For dpkg, `-rc3` becomes `~rc3`: with a hyphen it would be newer than the release.
- The Debian package puts `client/slurm-mio`, `client.conf`, `head.json` and the manual page below `/opt/slurm-mio`. A link in `/usr/share/man/man1`
  makes `man slurm-mio` and `apropos` find the page. No `PATH` is changed. A volunteer adds `/opt/slurm-mio/client`.
- The zip file can be unpacked anywhere. With its `client` on the `PATH`, `man slurm-mio` finds the page there, too.
- What a site changes, such as `SETTINGS`, belongs in `site.conf` beside `client.conf`. An upgrade replaces `client.conf` without a question.
  Else dpkg would keep an old one, and with it the image of an old build. `site.conf` stays, also when the package is removed.

## Changes to Slurm

A crash of slurmctld must lose nothing that a user has been told. So it is built with `SAVE_MAX_WAIT=0`, which the source allows: it writes a change of
its state at once, and not after up to 5 s. The patches do the rest:

- `0002` a cancel asks for a save. Stock: none is asked for.
- `0005` the end of a prolog asks for a save. Stock: none is asked for, and after a crash in that second the job shows as CONFIGURING until its end, without a time limit.
- `0004` a job that waits for pods is said to wait for "Resources". Stock: "nodes are down, drained or reserved", which frightens users and is wrong here.
- `0006` `job_submit.lua` can read the signal of `--signal`, `SBATCH_SIGNAL` and the like. Stock: Slurm shows it nowhere, and the broker, which sends it when Kubernetes ends a pod,
  has to look for it in the command line and the script. There it misses what came from the environment.
- `0009` an `srun` that Ctrl-Z has stopped keeps its job. slurmctld asks each `srun` and `salloc` now and then whether it is still there (`InactiveLimit`). One that is stopped can be
  reached but does not answer, and one that is gone cannot be reached. Stock: both count as gone. So that this is true for `salloc`, the command that it starts no longer inherits its port.

They change only slurmctld, a plugin that it alone loads, and one line of `srun` and `salloc`. Two others make `MpiDefault=pmix` work, which `slurm.conf` has so that plain `srun` starts a program with MPI:

- `0007` `srun --container=IMAGE` with PMIx. Stock: each one ends with "launch failed: Unspecified error", with MPI in the program or without. There is no `oci.conf` here, and `mpi/pmix` takes for granted that there is one.
- `0008` a shell from `srun --pty` or `salloc`, and the helpers of MPICH's `mpirun`, start without PMIx. Stock: they give its variables on, and each program with MPICH stops.

None changes the protocol. The numbers 0001 and 0003 are gone: the first is `SAVE_MAX_WAIT` now, and the second was for the
backfill scheduler, which is not used here. It does not save a start at once, so a job would run twice after a crash. Do not turn it on without that patch.

## Licences

What this repository has of its own is under the BSD 3-Clause licence (`LICENSE`). Each package of the client brings that text, and the image has it in `/opt/slurm-mio`. The files that change other
software are under the licence of that software: `patches/` and `sacct/` under Slurm's, and `libjwt-base64.h` under libjwt's.

Slurm is GPL version 2 or later, with an exception for OpenSSL. Who gives the binaries to others (a public image does) must also offer the complete
source: the archives, `patches/`, `sacct/`, `libjwt-base64.h` and `build-slurm.sh`. So each release has them in `slurm-sources-TAG.tar`. They come from the build of the
image itself, so they are the archives that this Slurm was built from, also when the pools of the distributions have dropped them. An image that you publish
by hand needs them, too:

    docker build -f recipe/Dockerfile.head --target sources --output DIR .        # from the top of this repository

To build Slurm from them again, in `slurm-sources`: `bash recipe/build-slurm.sh --work /scratch/w --out /scratch/out --cache archives`. They cover Slurm and the
libraries in its tree, and not the packages of Ubuntu in the image, whose source Ubuntu has, nor `kubectl` (Apache 2.0).

SQLite: public domain. json-c, jansson and Lua: MIT. libjwt: MPL 2.0. OpenSSL: Apache 2.0. http-parser: MIT. libevent, hwloc, PMIx: BSD. Their texts are in `share/doc`.
libjwt's own `base64.c` is under the Apple Public Source License, which the GPL does not accept; Debian and Ubuntu take it out, and so does this build.
This is a reading by an engineer, not legal advice.

## The next version

1. `SLURM=` and its sum, from <https://download.schedmd.com/slurm/SHA256>. Build with `--stock` first.
2. The patches go on with `--fuzz=0`. If one stops, look at the place by hand. Ask each time whether they are still needed:
   `grep -n SAVE_MAX_WAIT src/slurmctld/state_save.c`; is there a `schedule_job_save()` after a cancel (`_slurm_rpc_kill_job`,
   `_slurm_rpc_kill_jobs` in `proc_req.c`)? Is there a `warn_signal` in `src/plugins/job_submit/lua/job_submit_lua.c`?
   For `0007` and `0008`: `test/live/check.sh DIR/run srun_other_image mpi salloc_mpi`.
   For `0009`: `test/live/check.sh DIR/run srun_stopped salloc_gone srun_killed`.
3. The change log: anything about dynamic nodes, stepmgr, requeue, state. In 27.05 every job is to get a step manager by default. Then a typed srun
   whose pod dies waits for ever again, unless it is switched off for those: `test/live/check.sh DIR/run srun_memory salloc_memory` shows it.
4. A head that already runs keeps its image, and so do the pods of its jobs. The new version comes with the next head. It may still have jobs whose pods run
   with the old one: slurmctld may be newer than slurmd (three releases back), never older.
5. `sacct`: does it compile, and does `test_sacct` pass? If not, look at what is new in `as_mysql_jobacct_process.c`: a function that it calls (`jobs.c`), or words of MySQL (`dialect` there).
   A new column that `sacct` shows comes from `values()` in `records.py`.
6. The libraries: raise them when there is a security fix. OpenSSL is used here only for HMAC signatures of Slurm's own tokens.

Where the sums come from. Slurm: SchedMD's list. The Ubuntu archives: `Sources.xz` of the release (index: `InRelease`, signed). PMIx and oac: GitHub
publishes no sums; the archives were compared file by file with the git commits. Again: `git clone --branch v5.0.12 https://github.com/openpmix/openpmix`,
then `diff -r` against the unpacked archive; `git -C openpmix ls-tree HEAD config/oac` names the commit of oac.
