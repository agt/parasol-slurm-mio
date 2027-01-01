#!/bin/bash
# A private Slurm from this working copy, on the real cluster, for tests. To be
# called in one of the user's pods, or on any machine that shows the workspace
# at the same path as the pods.
#
#   test/live/cluster.sh TRACK DIR     makes DIR/run; then: DIR/run sbatch ...
#                                      is the command as it is typed in the shell of the head
#
# All its objects are called probe-TRACK-... and carry the label
# slurm-probe=TRACK, its data is in ~/private/slurm-probes/TRACK/data. Settings:
#   SLURM_TREE    directory with the patched Slurm, in the home directory. Or /opt/slurm-mio/slurm, for that of HEAD_IMAGE, if it is our own image
#   IMAGE         of the shell and the jobs
#   HEAD_IMAGE    of the controller: any image with bash and python3
#   IDLE          seconds until the head closes (default 1800)
#   SETTINGS      a jq filter for head/slurm_mio/settings.json
set -euo pipefail
track=$1 dir=$(mkdir -p "$2" && cd "$2" && pwd) here=$(cd "$(dirname "$0")/../.." && pwd)
user=${PARASOL_TEST_USER:-$(basename "$HOME")} course=${COURSE:-$(sed -n 's/^dsmlp\/course="\(.*\)"/\1/p' /etc/podinfo/labels 2>/dev/null || true)}
course=${course:?set COURSE}
SLURM_TREE=${SLURM_TREE:-$HOME/slurm-probes/slurm-26.11.1} IMAGE=${IMAGE:-ghcr.io/ucsd-ets/scipy-ml-notebook:stable}
data=$HOME/private/slurm-probes/$track/data code=${data%/data}/code
mkdir -p "$code"
rm -rf "${code:?}"/* && cp -r "$here/head" "$here/job" "$code/"             # the pods may not see this working copy

# A job whose srun is gone ends after about a minute, instead of one and a half to two hours
jq --arg t "$track" --argjson idle "${IDLE:-1800}" \
    '.labels["slurm-probe"]=$t | .idle_seconds=$idle | .inactive_seconds=30 | '"${SETTINGS:-.}" "$here/head/slurm_mio/settings.json" > "$code/settings.json"
cat > "$code/in-head" <<I
#!/bin/bash
export PYTHONPATH=$code/head PYTHONDONTWRITEBYTECODE=1 SLURM_MIO_SETTINGS=$code/settings.json SLURM_MIO_DATA=$data
export SLURM_MIO_JOB_PREFIX=probe-$track-j PATH=/opt/conda/bin:/usr/local/bin:/usr/bin:/bin
exec python3 -m slurm_mio.head
I
chmod 755 "$code/in-head"
jq --arg t "$track" --arg in "$code/in-head" '.items |= map(.metadata.labels["slurm-probe"]=$t) | .items[2] |= (
    .metadata.labels["slurm-probe"]=$t | .spec.containers |= map(.resources={requests:{cpu:"250m",memory:"512Mi"},limits:{cpu:"2",memory:"2Gi"}}
    | if .name == "slurmctld" then .command[-1:]=["/bin/bash",$in] else . end))' "$here/client/head.json" > "$dir/head.json"
cat > "$dir/client.conf" <<C
user=$user NAMESPACE=$user CLUSTER=probe-$track MANIFEST=$dir/head.json IMAGE=$IMAGE HEAD_IMAGE=${HEAD_IMAGE:-$IMAGE} SLURM=$SLURM_TREE
WORKSPACES='^(()$HOME)(/.*)?\$'
C
cat > "$dir/run" <<R
#!/bin/bash -p
export K8S_COURSE=$course SLURM_MIO_CLIENT_CONF=$dir/client.conf
exec $here/client/slurm-mio "\$@"
R
chmod +x "$dir/run"
echo "$dir/run"
