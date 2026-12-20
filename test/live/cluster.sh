#!/bin/bash
# A private Slurm from this working copy, on the real cluster, for tests.
#
#   test/live/cluster.sh TRACK DIR     makes DIR/login, with everything that a
#                                      login node has; then: DIR/login sbatch ...
#
# All its objects are called probe-TRACK-... and carry the label
# slurm-probe=TRACK, its data is in ~/private/slurm-probes/TRACK/data. Settings:
#   HEAD_SLURM, JOB_SLURM   directories with a Slurm, patched and as published
#   HEAD_IMAGE              any image with bash and python3
#   IDLE                    seconds until the head closes (default 1800)
#   SETTINGS                a jq filter for head/dsmlp_slurm/settings.json
set -euo pipefail
track=$1 dir=$(mkdir -p "$2" && cd "$2" && pwd) here=$(cd "$(dirname "$0")/../.." && pwd)
user=${DSMLP_TEST_USER:-$(basename "$HOME")} course=${COURSE:-$(sed -n 's/^dsmlp\/course="\(.*\)"/\1/p' /etc/podinfo/labels 2>/dev/null || true)}
course=${course:?set COURSE}
probes=$HOME/slurm-probes
HEAD_SLURM=${HEAD_SLURM:-$probes/t34/slurm-26.11.1-patched} JOB_SLURM=${JOB_SLURM:-$probes/t34/slurm-26.11.1}
HEAD_IMAGE=${HEAD_IMAGE:-ghcr.io/ucsd-ets/scipy-ml-notebook:stable}
data=$HOME/private/slurm-probes/$track/data
mkdir -p "$dir/bin" "$dir/home" "$dir/dsmlp/fs/$course/home" "${data%/data}"
ln -sfn "$HOME" "$dir/dsmlp/fs/$course/home/$user"
for t in sbatch squeue scancel scontrol sinfo srun salloc sattach sstat; do ln -sf "$here/client/dsmlp-slurm" "$dir/bin/$t"; done

jq --arg t "$track" --arg s "$JOB_SLURM" --argjson idle "${IDLE:-1800}" \
    '.labels["slurm-probe"]=$t | .job_env.DSMLP_SLURM_PREFIX=$s | .idle_seconds=$idle | '"${SETTINGS:-.}" "$here/head/dsmlp_slurm/settings.json" > "$dir/settings.json"
cp "$dir/settings.json" "${data%/data}/settings.json"
cat > "${data%/data}/in-head" <<I
#!/bin/bash
# in the head: in-head head|run ...
export PYTHONPATH=$here/head PYTHONDONTWRITEBYTECODE=1 DSMLP_SLURM_SETTINGS=${data%/data}/settings.json SLURM_PREFIX=$HEAD_SLURM DSMLP_SLURM_DATA=$data
export DSMLP_SLURM_RUN_COMMAND="/bin/bash ${data%/data}/in-head run"
export DSMLP_SLURM_JOB_PREFIX=probe-$track-j PATH=/opt/conda/bin:/usr/local/bin:/usr/bin:/bin
exec python3 -m dsmlp_slurm."\$@"
I
chmod 755 "${data%/data}/in-head"
jq --arg t "$track" --arg in "${data%/data}/in-head" '.items |= map(.metadata.labels["slurm-probe"]=$t) | .items[2].spec.template |= (
    .metadata.labels["slurm-probe"]=$t | .spec.activeDeadlineSeconds=3600 | .spec.containers[0] |= (.imagePullPolicy="IfNotPresent" | .command[-1:]=["/bin/bash",$in,"head"]
    | .resources={requests:{cpu:"500m",memory:"512Mi"},limits:{cpu:"2",memory:"2Gi"}}))' "$here/client/head.json" > "$dir/head.json"
cat > "$dir/client.conf" <<C
WHERE=login user=$user NAMESPACE=$user CLUSTER=probe-$track DATA=$data MANIFEST=$dir/head.json IMAGE=$HEAD_IMAGE
WORKSPACES='^($dir/dsmlp/[^/]+/([^/]+)/home/$user)(/.*)?\$'
RUN=(/bin/bash ${data%/data}/in-head run)
C
cat > "$dir/login" <<L
#!/bin/bash -p
# login COMMAND ...: run it as on the login node, in the directory \$AT of the workspace
cd "$dir/dsmlp/fs/$course/home/$user/\${AT:-}" || exit
exec env -i PATH=$dir/bin:$(dirname "$(command -v kubectl)"):/usr/local/bin:/usr/bin:/bin HOME=$dir/home USER=$user LOGNAME=$user SHELL=/bin/bash TERM=\${TERM:-xterm} PWD="\$PWD" \\
    KUBERNETES_SERVICE_HOST=$KUBERNETES_SERVICE_HOST KUBERNETES_SERVICE_PORT=$KUBERNETES_SERVICE_PORT TMPDIR=/tmp LANG=en_US.UTF-8 K8S_COURSE=$course \\
    DSMLP_SLURM_CLIENT_CONF=$dir/client.conf FROM_LOGIN=yes SSH_AUTH_SOCK=/tmp/x "\$@"
L
chmod +x "$dir/login"
echo "$dir/login"
