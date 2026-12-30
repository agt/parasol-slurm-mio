# parasol-slurm-mio

A small Slurm cluster for each PARASOL user, started when it is needed. `slurm-mio`
on `dsmlp-login` opens a shell in it, where users type real Slurm commands; every
Slurm job runs in Kubernetes pods made to its size.

To try it on the cluster before its image is built, check this repository out in your
workspace and call `test/live/install.sh`, on `dsmlp-login` or in a pod of that workspace.
It builds Slurm in a pod, or copies one with `--slurm TREE`, and puts all that is needed
into `slurm-mio-runtime` in the home directory of the workspace. Then, there on `dsmlp-login`:

    slurm-mio-runtime/client/slurm-mio

Each tag gets a release with the client for the login node, as a Debian package, a zip file and a tar.gz, which start the image of that
tag ([recipe/README.md](recipe/README.md)). The manual page is `client/slurm-mio.1`.

Scripts from other clusters can keep their `module load` lines: `module` looks whether the image has what the name means, and
names images that have it if not. What names mean is in `job/modules/names`. A site adds to it in `site.names`, and a user in
`~/.slurm-mio-names`. With `PARASOL_MODULES=off` these lines do nothing and always succeed. So that `module` knows the images of the site, its owners name them in `IMAGES` and run `slurm-mio-survey`,
beside the client.

Nothing here is released. The plan is in [docs/plan.md](docs/plan.md).

## Licence

BSD 3-Clause, see [LICENSE](LICENSE). Copyright © 2026 The Regents of the University of California. Slurm, and the few files in `recipe/` that
change it or its libraries, have their own licences ([recipe/README.md](recipe/README.md)).
