#!/bin/bash
# test/live/faults.sh DIR TRACK [FAULT ...]: what could lose a user's work,
# provoked COUNT times each on the real cluster. DIR and TRACK as for
# cluster.sh. FAULT: export restart headloss sbatch srun gone
# open and close need IDLE=20 for cluster.sh, so they run only when named.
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
        until kubectl exec -n "$user" "$(head_pod)" -c head -- pkill -KILL -x slurmctld 2> /dev/null; do lost=$(( lost + 1 )); sleep 0.5; done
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

# slurmctld is killed, and now and then the whole head, while large scripts are submitted: each job is there once, with all of its script
f_sbatch() {
    local i j n rc start slow=0 errors=0 wrong=0 killer
    { echo '#!/bin/bash'; echo 'exit 0'; head -c 2200000 /dev/urandom | base64 | sed 's/^/# /'; echo '# the end'; } > big.sh
    ( for (( i = 1; ; i++ )); do
        if (( i % 10 )); then kubectl exec -n "$user" "$(head_pod)" -c head -- pkill -KILL -x slurmctld && echo slurmctld >> killed; else lose_head; echo head >> killed; fi
        sleep "$(( RANDOM % 3 )).$(( RANDOM % 10 ))"
        until (( $(heads | wc -l) )); do sleep 0.5; done
    done > /dev/null 2>&1 ) & killer=$!
    for (( i = 0; i < COUNT; i++ )); do
        start=${EPOCHREALTIME/./}; L sbatch -H -J "send$$.$i" $small big.sh > "send$i.out" 2> "send$i.err"; rc=$?
        (( ${EPOCHREALTIME/./} - start < 2000000 )) || slow=$(( slow + 1 ))
        [[ $rc == 0 && $(wc -l < "send$i.out") == 1 && ! -s send$i.err ]] || { errors=$(( errors + 1 )); echo "        $i: rc $rc, $(tail -n 1 "send$i.err")"; }
    done
    kill $killer; wait $killer 2> /dev/null
    L squeue -h -o '%j %A' | grep "^send$$" > jobs
    for (( i = 0; i < COUNT; i++ )); do
        n=$(grep -c "^send$$.$i " jobs); j=$(job < "send$i.out")
        [[ $n == 1 && $(grep "^send$$.$i " jobs) == "send$$.$i $j" ]] || { wrong=$(( wrong + 1 )); echo "        $i: $n jobs, and sbatch said ${j:-nothing}"; continue; }
        diff -q <(tr -d '\0' < "$data/state/hash.$(( j % 10 ))/job.$j/script") big.sh > /dev/null || { wrong=$(( wrong + 1 )); echo "        $i: job $j has another script"; }
    done
    L scancel $(cut -d' ' -f2 jobs)
    echo "        $(grep -c slurmctld killed) times slurmctld and $(grep -c head killed) times the head were lost; $slow submissions took more than 2 s"
    (( wrong + errors == 0 )) && echo "ok      sbatch: $COUNT" || no "sbatch: of $COUNT, $errors ended with an error, and $wrong are wrong"
}

# The head is lost while srun waits or runs: the program runs once, whatever it prints, and its output and exit status arrive.
# If the head is lost just when srun says that it is done, the job stays for a while: see f_gone
f_srun() {
    local i rc n=0 lines wrong=0 lost=0 left start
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
        while (( $(jobs -rp | wc -l) >= 5 )); do wait -n; (( ++n % 3 )) || lose_head; done
        { L srun $small -J "srun$i" ./once.sh "$i" > "srun$i.out" 2> "srun$i.err"; echo $? > "srun$i.rc"; } &
        sleep 0.3
    done
    wait; ls > /dev/null
    sleep 5; left=$(L squeue -h -o %j | grep -c '^srun') start=$SECONDS
    while (( $(L squeue -h -o %j | grep -c '^srun') && SECONDS - start < 240 )); do sleep 2; done
    echo "        $left jobs outlived their srun, by $(( SECONDS - start )) s at most"
    (( SECONDS - start < 240 )) || no "srun: jobs without an srun stay: $(L squeue -h -o %i | paste -sd' ')"
    for (( i = 0; i < COUNT; i++ )); do
        rc=$(cat "srun$i.rc") n=$(cat "ran.$i" 2>/dev/null | wc -l) lines=$(grep -c '^line' "srun$i.out")
        [[ "$rc $n $lines" == "3 1 16" ]] || { wrong=$(( wrong + 1 )); echo "        $i: rc $rc, ran $n times, $lines lines: $(grep -v 137 "srun$i.err" | tail -n 1)"; }
    done
    (( wrong == 0 )) && echo "ok      srun: $COUNT, and $lost heads lost" || no "srun: $wrong of $COUNT wrong"
}

# The pod of a running srun is gone: so is its job after a while (InactiveLimit), or it would hold a GPU until its time is up.
# (If only srun is killed, a second process of it cancels the job.) The job of a waiting srun ends as soon as it would start
f_gone() {
    local p1 p2 name start
    setsid "$dir/run" srun $small -J "gone1.$$" sh -c 'echo up > gone.up; sleep 1000' > /dev/null 2>&1 & p1=$!
    setsid "$dir/run" srun $small -J "gone2.$$" -H sleep 1000 > /dev/null 2>&1 & p2=$!
    until [[ -s gone.up && $(L squeue -h -n "gone2.$$" -o %T) == PENDING ]]; do sleep 1; ls > /dev/null; done
    kill -KILL -- "-$p1" "-$p2"; wait $p1 $p2 2> /dev/null; start=$SECONDS
    L scontrol release "jobname=gone2.$$"
    for name in "gone2.$$" "gone1.$$"; do
        while [[ -n $(L squeue -h -n "$name" -o %i) ]] && (( SECONDS - start < 240 )); do sleep 2; done
        (( SECONDS - start < 240 )) && echo "ok      gone: $(L squeue -h -t all -n "$name" -o '%j %T %r'), $(( SECONDS - start )) s after its srun" || no "gone: $(L squeue -h -n "$name")"
        L scancel -n "$name"
    done
}

# The first command of the day, ten times at once; and idle closing
f_open() {
    local i n j k
    kubectl delete job -n "$user" -l "slurm-probe=$track,slurm-mio/role=head" --ignore-not-found > /dev/null
    for i in {1..10}; do { L squeue > "open$i.out" 2> "open$i.err"; echo $? > "open$i.rc"; } & done; wait
    n=$(heads | wc -l)
    [[ $(cat open*.rc | sort -u) == 0 && $n == 1 ]] && echo "ok      open: ten at once, one head" || no "open: $n heads; $(cat open*.err | sort | uniq -c)"
    j=$(L sbatch $small -t 1 -o o.out --wrap 'echo first' | job)
    for i in {1..90}; do sleep 2; ls "$data" > /dev/null; [[ -s $data/workspace ]] || break; done
    [[ ! -s $data/workspace ]] || no "open: the head did not close when idle"
    sleep 3; n=$(kubectl get pods -n "$user" -l "slurm-probe=$track" --field-selector=status.phase=Running -o name | wc -l)
    (( n == 0 )) || no "open: $n pods run after closing"
    [[ $(state "$j") == COMPLETED ]] || no "open: the job before is $(state "$j")"
    k=$(L sbatch $small --wait -o o2.out --wrap 'echo second' | job)
    [[ $k == $(( j + 1 )) && $(cat o2.out) == second ]] && echo "ok      open: closed when idle, opened again, job $j is remembered, the next is $k" || no "open: $j then $k"
}

# Jobs that come while the head closes: none is lost. COUNT / 10 times, a job in each half second around the end
f_close() {
    local i k n=$(( (COUNT + 9) / 10 )) before after said lines
    for (( i = 0; i < n; i++ )); do
        before=$(L sbatch $small --wait -o close.out --wrap true | job)
        until [[ $(L scontrol -o show partition batch) == *State=DOWN* ]]; do sleep 0.3; done
        for k in {1..16}; do { L sbatch $small -t 1 -J "close$i" -o close.out --wrap true > "close$i.$k" 2>&1; } & sleep 0.5; done; wait
        after=$(L squeue -h -t all -n "close$i" | wc -l) said=$(cat close$i.* | grep -c '^Submitted batch job') lines=$(cat close$i.* | wc -l)
        [[ "$after $said $lines" == "16 16 16" ]] || no "close: $after jobs of 16, $said said to be submitted: $(cat close$i.* | grep -v ^Submitted | sort | uniq -c)"
    done
    echo "$( (( bad )) && echo 'NOT OK' || echo 'ok    ')  close: $n times"
}

for f in ${*:-export restart headloss sbatch srun gone}; do "f_$f"; done
echo "files in $work"
(( bad == 0 ))
