#!/bin/bash
# test/live/faults.sh DIR TRACK [FAULT ...]: what could lose a user's work,
# provoked COUNT times each on the real cluster. DIR and TRACK as for
# cluster.sh. FAULT: export restart steps headloss sbatch srun gone memory
# open needs IDLE=20 for cluster.sh, so it runs only when named. So does reset, which loses all jobs of the TRACK.
set -u
dir=$(readlink -f "$1") track=$2; shift 2
user=$(basename "$HOME") data=$HOME/private/slurm-probes/$track/data COUNT=${COUNT:-100}
work=$HOME/slurm-probes/faults-$$; mkdir -p "$work"; cd "$work" || exit 1
L() { timeout "${T:-200}" "$dir/run" "$@"; }
small="--mem=256M -t 30"
bad=0
no() { echo "NOT OK  $*"; bad=$(( bad + 1 )); }
job() { grep -o '[0-9]*$'; }
state() { L scontrol show job "$1" | grep -o 'JobState=[A-Z_]*' | cut -d= -f2; }
kill_slurmctld() { kubectl exec -n "$user" "$(head_pod)" -c slurmctld -- pkill -KILL -x slurmctld; }
heads() { kubectl get pods -n "$user" -l "slurm-probe=$track,slurm-mio/role=head" --field-selector=status.phase=Running -o name; }
head_pod() { heads | head -1; }
lose_head() {                               # in turn at once, and with the usual notice
    lost=$(( ${lost:-0} + 1 ))
    if (( lost % 2 )); then kubectl delete -n "$user" "$(head_pod)" --grace-period=0 --force > /dev/null 2>&1; else kubectl delete -n "$user" "$(head_pod)" --wait=false > /dev/null 2>&1; fi
}

# slurmctld is killed, again and again, while a job of two pods runs
f_restart() {
    local j lost=0 i before deleted p
    j=$(L sbatch $small -N "${NODES:-2}" --requeue --open-mode=append -o restart.out --wrap 'echo start $SLURM_RESTART_COUNT; srun sh -c "while ls > /dev/null; [ ! -e stop ]; do date +%s >> beat.\$SLURM_PROCID; sleep 1; done"; echo end' | job)
    for i in {1..90}; do [[ -s beat.0 ]] && break; sleep 1; ls > /dev/null; done
    before=$(grep -c ' delete ' "$data/log/broker.log")
    for (( i = 0; i < COUNT; i++ )); do
        until kill_slurmctld 2> /dev/null; do lost=$(( lost + 1 )); sleep 0.5; done
        sleep "$(( RANDOM % 3 )).$(( RANDOM % 10 ))"
    done
    sleep 15; squeue_says=$(L squeue -h -j "$j" -o '%i %t'); touch stop; sleep 15
    deleted=$(( $(grep -c ' delete ' "$data/log/broker.log") - before ))
    ls > /dev/null
    p=$(awk 'NR > 1 && $1 - last > 10 { gap++ } { last = $1 } END { print gap + 0 }' beat.0)
    echo "        job $j: $(tr '\n' ' ' < restart.out)| state $(state "$j"), deletions $deleted (1 is its own end), gaps over 10 s $p, tries while the head itself was being replaced $lost"
    [[ $squeue_says == "$j R" ]] || no "restart: squeue says $squeue_says"
    [[ $(cat restart.out) == $'start 0\nend' && $(state "$j") == COMPLETED && $deleted == 1 ]] && echo "ok      restart: $COUNT kills of slurmctld" || no restart
}

# slurmctld does not answer for 20 seconds. A batch job has a step manager in its first pod, so it goes on starting one step after another
f_steps() {
    local j gap i
    j=$(L sbatch $small -N "${NODES:-2}" -o steps.out --wrap 'for i in $(seq 40); do srun echo "step $i" || echo "lost $i"; date +%s >> after; sleep .5; done' | job)
    for i in {1..90}; do [[ -s after ]] && break; sleep 1; ls > /dev/null; done
    kubectl exec -n "$user" "$(head_pod)" -c slurmctld -- pkill -STOP -x slurmctld; sleep 20
    kubectl exec -n "$user" "$(head_pod)" -c slurmctld -- pkill -CONT -x slurmctld
    for i in {1..60}; do [[ $(state "$j") == COMPLETED ]] && break; sleep 1; done; ls > /dev/null
    gap=$(awk 'NR > 1 && $1 - last > most { most = $1 - last } { last = $1 } END { print most + 0 }' after)
    [[ $(state "$j") == COMPLETED && $(grep -c '^step' steps.out) == $(( 40 * ${NODES:-2} )) ]] && ! grep -q '^lost' steps.out && (( gap < 10 )) \
        && echo "ok      steps: 40, at most $gap s from one to the next" || no "steps: $(state "$j"), $gap s from one to the next, $(sort steps.out | uniq -c | sort -rn | head -3)"
}

# The same with the whole head pod
f_headloss() {
    local j i n=$(( (COUNT + 9) / 10 ))
    j=$(L sbatch $small --requeue --open-mode=append -o headloss.out --wrap 'echo start $SLURM_RESTART_COUNT; while ls > /dev/null; [ ! -e stop2 ]; do sleep 1; done; echo end' | job)
    for i in {1..90}; do [[ -s headloss.out ]] && break; sleep 1; ls > /dev/null; done
    for (( i = 0; i < n; i++ )); do
        lose_head
        sleep $(( RANDOM % 5 )); L squeue -h -j "$j" -o '%i %T' > q; [[ $(cat q) == "$j RUNNING" ]] || no "headloss: after loss $i squeue says $(cat q)"
    done
    touch stop2; sleep 10; ls > /dev/null
    [[ $(cat headloss.out) == $'start 0\nend' && $(state "$j") == COMPLETED ]] && echo "ok      headloss: $n heads lost" || no "headloss: $(cat headloss.out) $(state "$j")"
}

# Variables that the scripts on the way could use themselves
f_export() {
    local v w out fail=0
    printf '#!/bin/bash\nprintf "%%s|" "$v" "$i" "$HOME" "$PATH" "$tool" "$token" "$PYTHONPATH" "$LD_LIBRARY_PATH" "$SLURM_CONF_X" "$BASH_ENV" "$SBATCH_PARTITION" "$data"\n' > e.sh
    w="v=1,i=two words,HOME=/h,PATH=/p:/usr/bin:/bin,tool=srun,token=0,PYTHONPATH=/nowhere,LD_LIBRARY_PATH=/l,SLURM_CONF_X=c,BASH_ENV=/none,SBATCH_PARTITION=q,data=/d"
    L sbatch $small --wait -o e1 "--export=$w" e.sh > /dev/null || fail=1
    L env v=1 i='two words' HOME_X=1 tool=srun token=0 PYTHONPATH=/nowhere SLURM_CONF_X=c data=/d sbatch $small --wait -o e2 --export=v,i,HOME=/h,PATH=/p:/usr/bin:/bin,tool,token,PYTHONPATH,LD_LIBRARY_PATH=/l,SLURM_CONF_X,BASH_ENV=/none,SBATCH_PARTITION=q,data e.sh > /dev/null || fail=1
    ls > /dev/null
    v='1|two words|/h|/p:/usr/bin:/bin|srun|0|/nowhere|/l|c|/none|q|/d|'
    for out in e1 e2; do [[ $(cat $out) == "$v" ]] || no "export $out: $(cat $out)"; done
    (( fail )) && no "export: sbatch failed" || echo "ok      export"
}

# slurmctld is killed while large scripts are submitted. Slurm's own sbatch cannot always say whether a job has got through, but
# it must never say something wrong: a job that it names is there once, with all of its script, and no other is there twice
f_sbatch() {
    local i j n rc wrong=0 errors=0 doubt=0 killer
    { echo '#!/bin/bash'; echo 'exit 0'; head -c 2200000 /dev/urandom | base64 | sed 's/^/# /'; echo '# the end'; } > big.sh
    ( while :; do kill_slurmctld && echo x >> killed; sleep "$(( RANDOM % 3 )).$(( RANDOM % 10 ))"; done > /dev/null 2>&1 ) & killer=$!
    for (( i = 0; i < COUNT; i++ )); do L sbatch -H -J "send$$.$i" $small big.sh > "send$i.out" 2> "send$i.err"; echo $? > "send$i.rc"; done
    kill $killer; wait $killer 2> /dev/null
    L squeue -h -o '%j %A' | grep "^send$$" > jobs
    for (( i = 0; i < COUNT; i++ )); do
        n=$(grep -c "^send$$.$i " jobs) j=$(job < "send$i.out") rc=$(cat "send$i.rc")
        if [[ $rc != 0 ]]; then errors=$(( errors + 1 )); doubt=$(( doubt + n )); (( n <= 1 )) || { wrong=$(( wrong + 1 )); echo "        $i: $n jobs"; }; continue; fi
        [[ $n == 1 && $(grep "^send$$.$i " jobs) == "send$$.$i $j" ]] || { wrong=$(( wrong + 1 )); echo "        $i: $n jobs, and sbatch said ${j:-nothing}"; continue; }
        diff -q <(tr -d '\0' < "$data/state/hash.$(( j % 10 ))/job.$j/script") big.sh > /dev/null || { wrong=$(( wrong + 1 )); echo "        $i: job $j has another script"; }
    done
    L scancel $(cut -d' ' -f2 jobs)
    echo "        slurmctld was lost $(wc -l < killed) times. sbatch ended with an error $errors times, and the job was there all the same $doubt times"
    (( wrong == 0 )) && echo "ok      sbatch: $COUNT" || no "sbatch: $wrong of $COUNT are wrong"
}

# slurmctld is killed while srun waits or runs: the program runs once, whatever it prints, and its output and exit status arrive
f_srun() {
    local i rc n=0 lines wrong=0 lost=0
    cat > once.sh <<'P'
#!/bin/bash
echo "$1 $(date +%s.%N)" >> "ran.$1"
echo "srun: error: Unable to contact slurm controller (connect failure)"
echo "srun: error: command terminated with exit code 137" >&2
for i in {1..16}; do echo "line $i"; sleep .5; done
exit 3
P
    chmod 755 once.sh
    for (( i = 0; i < COUNT; i++ )); do
        while (( $(jobs -rp | wc -l) >= 5 )); do wait -n; (( ++n % 3 )) || { kill_slurmctld && lost=$(( lost + 1 )); }; done
        { L srun $small -J "srun$i" ./once.sh "$i" > "srun$i.out" 2> "srun$i.err"; echo $? > "srun$i.rc"; } &
        sleep 0.3
    done
    wait; ls > /dev/null
    for (( i = 0; i < COUNT; i++ )); do
        rc=$(cat "srun$i.rc") n=$(cat "ran.$i" 2>/dev/null | wc -l) lines=$(grep -c '^line' "srun$i.out")
        [[ "$rc $n $lines" == "3 1 16" ]] || { wrong=$(( wrong + 1 )); echo "        $i: rc $rc, ran $n times, $lines lines: $(grep -v 137 "srun$i.err" | tail -n 1)"; }
    done
    (( wrong == 0 )) && echo "ok      srun: $COUNT, and slurmctld lost $lost times" || no "srun: $wrong of $COUNT wrong"
}

# An srun is gone, because this side or its stream is gone, or with the pod of the head: so is its job, soon with the limit of cluster.sh, or it would hold a GPU until its time is up
f_gone() {
    local p start how
    for how in side stream pod; do
        rm -f gone.up
        setsid "$dir/run" srun $small -J "gone.$how.$$" sh -c 'echo up > gone.up; sleep 1000' > /dev/null 2>&1 & p=$!
        until [[ -s gone.up ]]; do sleep 1; ls > /dev/null; done
        case $how in
            side)   kill -KILL -- "-$p" ;;
            stream) pkill -KILL -g "$p" -f 'exec .*/initenv-createhomedir[.]sh' ;;
            pod)    kubectl delete -n "$user" "$(head_pod)" --grace-period=0 --force > /dev/null 2>&1 ;;
        esac
        wait $p 2> /dev/null; start=$SECONDS
        while [[ -n $(L squeue -h -n "gone.$how.$$" -o %i) ]] && (( SECONDS - start < 240 )); do sleep 2; done
        (( SECONDS - start < 240 )) && echo "ok      gone: $(L squeue -h -t all -n "gone.$how.$$" -o '%j %T %r'), $(( SECONDS - start )) s after its srun" || no "gone: $(L squeue -h -n "gone.$how.$$")"
        L scancel -n "gone.$how.$$"
    done
}

# Something in the shell takes more memory than its container has: slurmctld in the other one must not notice, and the shell comes back
f_memory() {
    local pod before after j rc
    j=$(L sbatch $small -o m.out --wrap 'sleep 30; echo done' | job)
    pod=$(head_pod) before=$(kubectl exec -n "$user" "$pod" -c slurmctld -- pgrep -x slurmctld)
    L python3 -c 'x = []
while True: x.append(bytearray(50000000))' > /dev/null 2>&1; rc=$?
    for i in {1..60}; do L true > /dev/null 2>&1 && break; sleep 1; done
    after=$(kubectl exec -n "$user" "$pod" -c slurmctld -- pgrep -x slurmctld)
    for i in {1..60}; do [[ $(state "$j") == COMPLETED ]] && break; sleep 1; done; ls > /dev/null
    [[ $rc != 0 && -n $before && $before == "$after" && $(head_pod) == "$pod" && $(cat m.out) == done ]] && echo "ok      memory: the program ended with $rc, slurmctld is still process $after, and the shell is back" || no "memory: rc $rc, slurmctld $before $after, pod $pod $(head_pod), job $(state "$j")"
}

# The first command of the day, ten times at once; and closing when nobody needs it
f_open() {
    local i n j k p r
    kubectl delete pods -n "$user" -l "slurm-probe=$track,slurm-mio/role=head" --ignore-not-found > /dev/null
    for i in {1..60}; do (( $(kubectl get pods -n "$user" -l "slurm-probe=$track,slurm-mio/role=head" -o name | wc -l) )) || break; sleep 1; done
    for i in {1..10}; do { L squeue > "open$i.out" 2> "open$i.err"; echo $? > "open$i.rc"; } & done; wait
    n=$(heads | wc -l)
    [[ $(cat open*.rc | sort -u) == 0 && $n == 1 ]] && echo "ok      open: ten at once, one head" || no "open: $n heads; $(cat open*.err | sort | uniq -c)"
    p=$(head_pod); j=$(L sbatch $small -t 1 -o o.out --wrap 'echo first' | job)
    L sleep 100 & sleep 60; r=$(L -w no-such-workspace true 2>&1)              # the job has ended, but somebody is in the shell
    [[ $r == *"You have a shell open there"* ]] && echo "ok      open: does not give way under a shell" || no "open: another workspace: $r"
    wait; [[ $(head_pod) == "$p" ]] && echo "ok      open: stays while somebody is in the shell" || no "open: the head closed under a shell"
    for i in {1..60}; do (( $(heads | wc -l) )) || break; sleep 2; done; ls "$data" > /dev/null
    (( $(heads | wc -l) == 0 )) && [[ ! -s $data/workspace ]] || no "open: the head did not close when idle"
    k=$(L sbatch $small --wait -o o2.out --wrap 'echo second' | job); ls > /dev/null
    [[ $(state "$j") == COMPLETED ]] || no "open: the job before is $(state "$j")"
    [[ $k == $(( j + 1 )) && $(cat o2.out) == second ]] && echo "ok      open: closed when idle, opened again, job $j is remembered, the next is $k" || no "open: $j then $k"
    for p in "${OTHER_IMAGE:-ghcr.io/ucsd-ets/parasol-nvidia-dl:latest}" "$(sed -n 's/.* IMAGE=\(\S*\) .*/\1/p' "$dir/client.conf")"; do       # there and back
        for i in {1..30}; do [[ -z $(L squeue -h) ]] && break; sleep 1; done
        r=$(T=1800 L -i "$p" bash -c 'echo $PARASOL_IMAGE' 2> image.err)
        [[ $r == "$p" && $(heads | wc -l) == 1 && $(cat image.err) == *"closing your Slurm with the image"* ]] && echo "ok      open: gives way to the image $p" || no "open: image $p: $r $(cat image.err)"
    done
}

# slurm-mio --reset, with a job that runs, one that waits and an srun, and the same without a head. The next head has an empty queue, and only once
f_reset() {
    local how a b c p i left again
    for how in head none; do
        rm -f reset.*
        a=$(L sbatch $small -o reset.a --wrap 'trap "echo TERM" TERM; echo up; while :; do sleep 1; done' | job)
        b=$(L sbatch $small --begin=now+1hour --wrap true | job)
        "$dir/run" srun $small sh -c 'echo up > reset.c; sleep 1000' > /dev/null 2>&1 & p=$!
        for i in {1..90}; do [[ -s reset.a && -s reset.c ]] && break; sleep 1; ls > /dev/null; done
        [[ $how == head ]] || kubectl delete -n "$user" "$(head_pod)" --grace-period=0 --force > /dev/null 2>&1
        i=$SECONDS
        "$dir/run" --reset 2> reset.err || no "reset $how: $(cat reset.err)"
        echo "        reset took $(( SECONDS - i )) s"
        (( $(heads | wc -l) == 0 )) || no "reset $how: there is a head"
        wait $p
        for i in {1..45}; do left=$(kubectl get jobs,pods -n "$user" -l "slurm-probe=$track,slurm-mio/role=job" -o name); [[ -z $left ]] && break; sleep 1; done
        [[ -z $left ]] && echo "        the pods were gone $i s later. The job said: $(ls > /dev/null; tr '\n' ' ' < reset.a)" || no "reset $how: still there: $left"
        [[ -z $(L squeue -h -t all) ]] || no "reset $how: the queue has $(L squeue -h -t all)"
        c=$(L sbatch $small -H --wrap true | job)
        (( c > a && c > b )) || no "reset $how: jobs $a and $b, and after it $c"
        kubectl exec -n "$user" "$(head_pod)" -c slurmctld -- pkill -KILL -f slurm_mio[.]head      # the container starts again, with the same number
        sleep 3; until L true > /dev/null 2>&1; do sleep 1; done
        again=$(L squeue -h -o %A)
        [[ $again == "$c" ]] || no "reset $how: after another start of the container the queue has: $again"
        [[ $(L sbatch $small --wait -o reset.d --wrap 'echo works' > /dev/null; ls > /dev/null; cat reset.d) == works ]] || no "reset $how: no job runs after it"
        L scancel "$c"
        (( bad == 0 )) && echo "ok      reset $how: jobs $a and $b are gone, and the next is $c"
    done
}

for f in ${*:-export restart steps headloss sbatch srun gone memory}; do "f_$f"; done
echo "files in $work"
(( bad == 0 ))
