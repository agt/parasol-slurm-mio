# client/slurm-mio reads this from /run/slurmctld/modules at the beginning of each session in the shell. It brings "module" there:
# to the place where the jobs have it, because they get the environment of the shell. For sessions over SSH, client/head.json does the same
mkdir -p /tmp/slurm 2> /dev/null
[[ -e /tmp/slurm/modules ]] || ln -sfn "${BASH_SOURCE[0]%/*}" /tmp/slurm/modules 2> /dev/null
[[ ! -r /tmp/slurm/modules/bash-env.sh ]] || . /tmp/slurm/modules/bash-env.sh
