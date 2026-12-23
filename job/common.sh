# Sourced by the scripts that run in the pods of jobs. They run in any image, so
# they use bash and the usual small tools only.

DATA=$SLURM_MIO_DATA
export SLURM_CONF=/tmp/slurm/conf/slurm.conf
read -r me < /proc/sys/kernel/hostname      # not every image has the program "hostname"

# Slurm comes from the place where the head has it, from /opt/k8s-support, or from the image itself
find_slurm() {
    local slurmd
    for slurmd in "$(cat /tmp/slurm/prefix 2>/dev/null || echo /none)/sbin/slurmd" "${SLURM_MIO_PREFIX:-/none}/sbin/slurmd" /opt/k8s-support/slurm/sbin/slurmd "$(command -v slurmd)" /opt/slurm/sbin/slurmd /usr/sbin/slurmd; do
        [[ -x $slurmd ]] && { SLURM_PREFIX=$(dirname "$(dirname "$slurmd")"); export PATH=$SLURM_PREFIX/bin:$PATH; return; }
    done
    return 1
}

log() { echo "[$me $(date -u +%T.%3N)] $*" | tee -a "$DATA/log/pods.log"; }

# Does the head answer? SLURM_HEAD is the name of its Service.
head_answers() { timeout 2 bash -pc ": < /dev/tcp/$SLURM_HEAD/6817" 2>/dev/null; }

# The steps of the job in this pod. Many images have no pgrep and no pkill, and without them it looked as if nothing ran here. So bash reads /proc.
# Put the numbers of the slurmstepd processes into "stepds". With $1, only those whose name goes on like this pattern. False if there are none
steps() {
    local p title pattern="^slurmstepd: ${1:-}"
    stepds=()
    for p in "${SLURM_MIO_PROC:-/proc}"/[0-9]*; do
        title=""
        { IFS= read -r -d '' title < "$p/cmdline"; } 2>/dev/null        # it may have ended by now
        [[ $title =~ $pattern ]] && stepds+=("${p##*/}")
    done
    (( ${#stepds[@]} ))
}
# PrologFlags=Contain adds a step "extern", which stays when slurmctld has forgotten the job
job_steps() { steps '\[[0-9]+\.([0-9]|batch|interactive)'; }

# Send the signal $1 to the tasks: the children of all steps
signal_tasks() {
    local p stat parent
    steps || return
    for p in "${SLURM_MIO_PROC:-/proc}"/[0-9]*; do
        stat=""
        { IFS= read -r -d '' stat < "$p/stat"; } 2>/dev/null
        stat=${stat##*) }                   # the name before the ")" can have blanks
        read -r _ parent _ <<< "$stat"
        [[ -n $parent && " ${stepds[*]} " == *" $parent "* ]] && kill "-$1" "${p##*/}" 2>/dev/null
    done
}
