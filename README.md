# parasol-slurm-mio

A small Slurm cluster for each PARASOL user, started when it is needed. `slurm-mio`
on `dsmlp-login` opens a shell in it, where users type real Slurm commands; every
Slurm job runs in Kubernetes pods made to its size.

Nothing here is released. The plan is in [docs/plan.md](docs/plan.md).
