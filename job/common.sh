# Sourced by the scripts that run in the pods of jobs. They run in any image, so
# they use bash and the usual small tools only.

DATA=${SLURM_MIO_DATA:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}     # the prolog and the epilog do not have it, but they are in DATA/job/VERSION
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

# What the job in this pod has used, for sacct and seff. The pod has one job, so its own cgroup says it.
# Put the CPU time, of the programs and of the system, in microseconds, and the memory of now, in bytes, into "used". False if that cannot be read
used() {
    local c=${SLURM_MIO_CGROUP:-/sys/fs/cgroup} key value user="" system="" memory="" limit=0
    if [[ -r $c/memory.max ]]; then             # only the cgroup of a pod has it, and not that of the whole machine
        while read -r key value; do case $key in user_usec) user=$value ;; system_usec) system=$value ;; esac; done < "$c/cpu.stat"
        # Not memory.peak: that counts the files that the kernel keeps in memory, too, and a job that only reads much would seem to need it all
        while read -r key value; do case $key in anon|shmem) memory=$(( memory + value )) ;; esac; done < "$c/memory.stat"
    elif [[ -r $c/memory/memory.limit_in_bytes ]] && read -r limit < "$c/memory/memory.limit_in_bytes" && (( limit < 1 << 60 )); then       # cgroup v1
        while read -r key value; do case $key in user) user=$(( value * 10000 )) ;; system) system=$(( value * 10000 )) ;; esac; done < "$c/cpuacct/cpuacct.stat"
        while read -r key value; do case $key in total_rss|total_shmem) memory=$(( memory + value )) ;; esac; done < "$c/memory/memory.stat"
    fi 2>/dev/null
    used=("$user" "$system" "$memory")
    [[ -n $user && -n $system && -n $memory ]]
}
USED=${SLURM_MIO_USED:-/tmp/slurm/used}
# The job begins: what the pod has used before is not its own. Only the first call counts
begin_use() { [[ -e $USED.before ]] || { used && ( set -C; echo "${used[*]}" > "$USED.before" ) 2>/dev/null; }; }
# Look at the memory, and keep the most that was seen. A peak between two looks is missed
look_at_use() {
    local most=0
    [[ -e $USED.before ]] && used || return
    { read -r most < "$USED.most"; } 2>/dev/null
    (( used[2] > ${most:-0} )) && echo "${used[2]}" > "$USED.most"
    return 0
}
STEPS=${SLURM_MIO_STEPS:-/tmp/slurm/steps}
# The steps that srun has started in the script. In the first pod of a batch job Slurm's step manager writes them there (recipe/sacct/steps.c), on
# the pod's own disk, so that no srun waits for the network. Copied whole, and only if there is something new
steps_told=0
tell_steps() {
    local size new=$DATA/usage/$me.steps.$BASHPID.new
    [[ -s $STEPS ]] && size=$(wc -c < "$STEPS") && (( size > steps_told )) || return 0
    cp "$STEPS" "$new" 2>/dev/null && mv -f "$new" "$DATA/usage/$me.steps" && steps_told=$size
}
# Tell the head (head/slurm_mio/records.py). What was told last counts, also when this pod is killed
tell_use() {
    local user system most new=$DATA/usage/$me.$BASHPID.new
    look_at_use && read -r user system _ < "$USED.before" && read -r most < "$USED.most" || return
    echo "$(( used[0] - user )) $(( used[1] - system )) $most" 2>/dev/null > "$new" && mv -f "$new" "$DATA/usage/$me"
}
