#!/bin/bash
# A private Slurm from this working copy, on the real cluster, for tests. To be
# called in one of the user's pods.
#
#   test/live/cluster.sh TRACK DIR     makes DIR/run; then: DIR/run sbatch ...
#                                      is the command as it is typed in this pod
#
# All its objects are called probe-TRACK-... and carry the label
# slurm-probe=TRACK, its data is in ~/private/slurm-probes/TRACK/data. Settings:
#   HEAD_SLURM, JOB_SLURM   directories with a Slurm, patched and as published
#   HEAD_IMAGE              any image with bash and python3
#   IDLE                    seconds until the head closes (default 1800)
#   SETTINGS                a jq filter for head/slurm_mio/settings.json
set -euo pipefail
track=$1 dir=$(mkdir -p "$2" && cd "$2" && pwd) here=$(cd "$(dirname "$0")/../.." && pwd)
user=${PARASOL_TEST_USER:-$(basename "$HOME")} course=${COURSE:-$(sed -n 's/^dsmlp\/course="\(.*\)"/\1/p' /etc/podinfo/labels 2>/dev/null || true)}
course=${course:?set COURSE}
probes=$HOME/slurm-probes
HEAD_SLURM=${HEAD_SLURM:-$probes/t34/slurm-26.11.1-patched} JOB_SLURM=${JOB_SLURM:-$probes/t34/slurm-26.11.1}
HEAD_IMAGE=${HEAD_IMAGE:-ghcr.io/ucsd-ets/scipy-ml-notebook:stable}
data=$HOME/private/slurm-probes/$track/data
mkdir -p "${data%/data}"

# A job whose srun is gone ends after about a minute, instead of 7 to 11
jq --arg t "$track" --arg s "$JOB_SLURM" --argjson idle "${IDLE:-1800}" \
    '.labels["slurm-probe"]=$t | .job_env.SLURM_MIO_PREFIX=$s | .idle_seconds=$idle | .inactive_seconds=30 | '"${SETTINGS:-.}" "$here/head/slurm_mio/settings.json" > "${data%/data}/settings.json"
cat > "${data%/data}/in-head" <<I
#!/bin/bash
export PYTHONPATH=$here/head PYTHONDONTWRITEBYTECODE=1 SLURM_MIO_SETTINGS=${data%/data}/settings.json SLURM_PREFIX=$HEAD_SLURM SLURM_MIO_DATA=$data
export SLURM_MIO_JOB_PREFIX=probe-$track-j PATH=/opt/conda/bin:/usr/local/bin:/usr/bin:/bin
exec python3 -m slurm_mio.head
I
chmod 755 "${data%/data}/in-head"
jq --arg t "$track" --arg in "${data%/data}/in-head" '.items |= map(.metadata.labels["slurm-probe"]=$t) | .items[2].spec.template |= (
    .metadata.labels["slurm-probe"]=$t | .spec.activeDeadlineSeconds=3600 | .spec.containers[0] |= (.imagePullPolicy="IfNotPresent" | .command[-1:]=["/bin/bash",$in]
    | .resources={requests:{cpu:"500m",memory:"512Mi"},limits:{cpu:"2",memory:"2Gi"}}))' "$here/client/head.json" > "$dir/head.json"
echo "user=$user NAMESPACE=$user WORKSPACE=$course CLUSTER=probe-$track DATA=$data MANIFEST=$dir/head.json IMAGE=$HEAD_IMAGE" > "$dir/client.conf"
cat > "$dir/run" <<R
#!/bin/bash -p
export PATH=$here/client/bin:\$PATH SLURM_MIO_CLIENT_CONF=$dir/client.conf SLURM_MIO_PREFIX=$JOB_SLURM
exec "\$@"
R
chmod +x "$dir/run"
echo "$dir/run"
