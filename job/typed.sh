#!/bin/bash -p
# typed.sh NAME ARG...: a Slurm command as it was typed in one of the user's
# pods. client/slurm-mio starts this one, of the version that the running head
# has put into the user's directory. In a job it is behind the name sbatch.
#
# sbatch, srun and salloc go through PARASOL's rules in slurm_mio/typed.py. The
# others are Slurm's own from the start. They all need a slurm.conf, and
# somebody who confirms to slurmctld who the user is. In a job that is slurmd.
# In the user's other pods it is sackd, a program of Slurm that the first
# command starts here and that then stays.
#
# All the work is done in functions whose output is caught. So no variable of
# this script takes the place of one that the user has exported.

[[ ${0##*/} == typed.sh ]] || set -- "${0##*/}" "$@"

# Print the words to put before the command's own: variables, a program, its first arguments
prepare() {
    tool=$1 here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
    shift
    source "$here/common.sh"
    source "$here/client.conf"              # CLUSTER, DATA and user
    find_slurm || die "this image has no Slurm, and nor has /opt/k8s-support"
    [[ -e /tmp/slurm/prefix ]] || own_conf
    echo "SLURM_CONF=$SLURM_CONF"
    if [[ $tool == squeue ]]; then
        # The last column is the broker's message: why the job waits, or why it failed. squeue writes (null) where there is none
        for word in "$@"; do [[ ! $word =~ ^(-[ahPrvV]*[oOls]|--([fF]o|lon|ste|star|js|ya)) ]] || SQUEUE_FORMAT=$word; done       # the user wants another format
        if [[ -z $SQUEUE_FORMAT$SQUEUE_FORMAT2 ]]; then
            echo "SQUEUE_FORMAT2=JobArrayID:.14 ,Partition:.6 ,Name:.10 ,StateCompact:.3 ,TimeUsed:.9 ,NumNodes:.6 ,NodeList:.20 ,Reason:16 ,admin_comment:-1"
            printf '%s\n' "$BASH" -pc 'stdbuf -oL "$0" "$@" | sed -u "s/ (null) *$//"; exit "${PIPESTATUS[0]}"'
        fi
    elif [[ $tool == @(sbatch|salloc|srun) && ! ( $tool == srun && -n $SLURM_JOB_ID ) ]]; then     # but srun in the shell of a salloc is a step, and Slurm's own
        python=/usr/bin/python3             # rather than one of the user's own environments
        [[ -x $python ]] || python=$(command -v python3) || die "this image has no python3, which $tool needs here"
        printf '%s\n' "$python" -I -c \
            'import sys; sys.version_info < (3, 8) and sys.exit("Slurm needs a python3 of version 3.8 or newer here"); sys.path.insert(0, sys.argv.pop(1)); from slurm_mio import slurm, typed; slurm.PREFIX = sys.argv.pop(1); typed.main()' \
            "$here" "$SLURM_PREFIX" "$tool"
        return
    fi
    echo "$SLURM_PREFIX/bin/$tool"
}

die() { echo "$tool: error: $*" >&2; exit 1; }

# slurm.conf and sackd for a pod that is not part of a job
own_conf() {
    umask 077
    mine=/tmp/$CLUSTER
    mkdir -p "$mine"
    [[ $(id -u "$user" 2>/dev/null) == "$EUID" ]] || die "this shell does not know the user $user. Open it through /opt/k8s-support/bin/initenv-createhomedir.sh"
    for run in /run/lock /run/slurm /run ""; do [[ -d $run && -w $run ]] && break; done
    [[ -n $run ]] || die "this pod has no directory below /run that you can write to, and sackd of Slurm needs one"
    run=$run/$CLUSTER socket=$run/sack.socket SLURM_CONF=$mine/slurm.conf

    text=$(cat "$DATA/slurm.conf") || die "your Slurm has no slurm.conf in $DATA"
    text+=$'\n'"MessageTimeout=60"          # so that a command waits for a new head, which takes about ten seconds
    [[ ! -d $SLURM_PREFIX/lib/slurm ]] || text+=$'\n'"PluginDir=$SLURM_PREFIX/lib/slurm"     # where it is here, not where it was built to be
    [[ -e $SLURM_CONF && $(<"$SLURM_CONF") == "$text" ]] || { echo "$text" > "$SLURM_CONF.$$" && mv "$SLURM_CONF.$$" "$SLURM_CONF"; } || die "cannot write to $mine"

    if ! sackd_runs; then                   # of many commands at once, one starts it
        exec {lock}> "$mine/lock" && flock "$lock"
        sackd_runs || start_sackd || die "sackd of Slurm does not start: $(tail -n 2 "$mine/sackd.log")"
    fi
    echo "SLURM_SACK_SOCKET=$socket"
}

# Is it there, with the key that the head has now?
sackd_runs() {
    pid="" name="" state=""
    { read -r pid < "$mine/sackd.pid" && read -r _ name state _ < "/proc/$pid/stat"; } 2>/dev/null
    [[ $name == "(sackd)" && $state != Z && -S $socket ]] && cmp -s "$DATA/slurm.key" "$mine/slurm.key"
}

start_sackd() {
    [[ $name != "(sackd)" ]] || kill -KILL "$pid" 2>/dev/null      # with TERM it would remove the socket, perhaps that of the next one
    cp "$DATA/slurm.key" "$mine/slurm.key" && mkdir -p "$run" && rm -f "$socket" || return
    (
        # It must hold none of the caller's open files, or a lock of the user's script would never be free again
        for fd in "/proc/$BASHPID/fd/"*; do (( ${fd##*/} < 3 )) || eval "exec ${fd##*/}>&-"; done
        cd /
        export RUNTIME_DIRECTORY=$run SLURM_CONF
        exec setsid "$SLURM_PREFIX/sbin/sackd" -D
    ) < /dev/null > "$mine/sackd.log" 2>&1 &
    echo $! > "$mine/sackd.pid"
    for _ in {1..100}; do
        [[ ! -S $socket ]] || { sleep 0.05; return; }
        kill -0 $! 2>/dev/null || return
        sleep 0.05
    done
    return 1
}

_slurm_mio=$(prepare "$@") || exit
mapfile -t _slurm_mio <<< "$_slurm_mio"
exec /usr/bin/env "${_slurm_mio[@]}" "${@:2}"
