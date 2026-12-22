# Sourced by the scripts that run in the pods of jobs. They run in any image, so
# they use bash and the usual small tools only.

DATA=$SLURM_MIO_DATA
export SLURM_CONF=/tmp/slurm/conf/slurm.conf

# Slurm comes from the place where the head has it, from /opt/k8s-support, or from the image itself
find_slurm() {
    local slurmd
    for slurmd in "$(cat /tmp/slurm/prefix 2>/dev/null || echo /none)/sbin/slurmd" "${SLURM_MIO_PREFIX:-/none}/sbin/slurmd" /opt/k8s-support/slurm/sbin/slurmd "$(command -v slurmd)" /opt/slurm/sbin/slurmd /usr/sbin/slurmd; do
        [[ -x $slurmd ]] && { SLURM_PREFIX=$(dirname "$(dirname "$slurmd")"); export PATH=$SLURM_PREFIX/bin:$PATH; return; }
    done
    return 1
}

log() { echo "[$(hostname) $(date -u +%T.%3N)] $*" | tee -a "$DATA/log/pods.log"; }

# Does the head answer? SLURM_HEAD is the name of its Service.
head_answers() { timeout 2 bash -pc ": < /dev/tcp/$SLURM_HEAD/6817" 2>/dev/null; }
