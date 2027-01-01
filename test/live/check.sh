#!/bin/bash
# test/live/check.sh RUN [CASE ...]: ordinary use, through DIR/run of
# cluster.sh, on the real cluster. Prints "ok" or "NOT OK" for each case.
# The private Slurm needs SETTINGS='.job_limit.pods=2'. OTHER_IMAGE is any image
# that is not the one of the shell.
set -u
run=$(readlink -f "$1"); shift
work=$HOME/slurm-probes/live-$$; mkdir -p "$work"; cd "$work" || exit 1
# NFS on this machine may say for some seconds that a new file does not exist, unless the directory is read again
L() { timeout "${T:-120}" "$run" "$@"; local rc=$?; ls -U . > /dev/null; return $rc; }
track=$(sed -n 's/.* CLUSTER=probe-\(\S*\) .*/\1/p' "$(dirname "$run")/client.conf")
small="--mem=256M -t 5"
OTHER_IMAGE=${OTHER_IMAGE:-ghcr.io/ucsd-ets/parasol-nvidia-dl:latest}
bad=0
ok() { echo "ok      $case"; }
no() { echo "NOT OK  $case: $*"; bad=$(( bad + 1 )); }
same() { [[ $1 == "$2" ]] && ok || no "expected $(printf %q "$2"), got $(printf %q "$1")"; }
state() { L scontrol show job "$1" | grep -o 'JobState=[A-Z_]*' | cut -d= -f2; }
job() { grep -o '[0-9]*$'; }                                    # from "Submitted batch job N"
until_state() { local i; for (( i = 0; i < ${3:-60}; i++ )); do [[ $(state "$1") == $2 ]] && return; sleep 1; done; return 1; }

t_wait_code() { L sbatch $small --wait --wrap 'exit 5' > /dev/null; same $? 5; }
t_fail_state() { j=$(L sbatch $small --wait --wrap 'exit 5' | job); same "$(state "$j")" FAILED; }
t_output_default() { j=$(L sbatch $small --wait --wrap 'echo hi; echo there >&2' | job); same "$(cat "slurm-$j.out")" $'hi\nthere'; }
t_directory() { mkdir -p sub; j=$(cd sub && L sbatch $small --wait --wrap 'pwd' | job); same "$(cat "sub/slurm-$j.out")" "$work/sub"; }
t_chdir() { mkdir -p sub2; L sbatch $small --wait --chdir sub2 -o out.txt --wrap 'pwd' > /dev/null; same "$(cat sub2/out.txt)" "$work/sub2"; }
t_script_arguments() { printf '#!/bin/bash\nprintf "<%%s>" "$@"\n' > args.sh; L sbatch $small --wait -o args.out args.sh 'a b' '' "c'd" '$HOME' '*' > /dev/null; same "$(cat args.out)" "<a b><><c'd><\$HOME><*>"; }
t_environment() { L env MY_VAR='x "y" $z' PATH_LIKE=1 LD_LIBRARY_PATH=/nowhere sbatch $small --export=MY_VAR,PATH_LIKE,LD_LIBRARY_PATH --wait -o env.out --wrap 'echo "$MY_VAR|$PATH_LIKE|$LD_LIBRARY_PATH"' > /dev/null; same "$(cat env.out)" 'x "y" $z|1|/nowhere'; }
t_export_none() { L env MY_VAR=1 sbatch $small --wait --export=NONE -o none.out --wrap 'echo "[$MY_VAR]$HOME"' > /dev/null; same "$(cat none.out)" "[]$HOME"; }
t_python() { printf '#!/usr/bin/env python3\nprint(6*7)\n' > p.py; L sbatch $small --wait -o p.out p.py > /dev/null; same "$(cat p.out)" 42; }
t_script_is_a_copy() { printf '#!/bin/bash\necho first\n' > c.sh; L sbatch $small --wait -o c.out c.sh > /dev/null & sleep 2.5; printf '#!/bin/bash\necho second\n' > c.sh; wait; same "$(cat c.out)" first; }
t_dependency() { a=$(L sbatch $small -o d1 --wrap 'sleep 3; date +%s%N' | job); L sbatch $small --wait -d "afterok:$a" -o d2 --wrap 'date +%s%N' > /dev/null; (( $(cat d2) > $(cat d1) )) && ok || no "$(cat d1 d2)"; }
t_dependency_fails() { a=$(L sbatch $small --wrap 'exit 1' | job); b=$(L sbatch $small -d "afterok:$a" --wrap true | job); c=$(L sbatch $small -d "afterok:$a" --kill-on-invalid-dep=no --wrap true | job); until_state "$b" CANCELLED; r="$(state "$b") $(state "$c")"; L scancel "$c"; same "$r" "CANCELLED PENDING"; }
t_array() { L sbatch $small --wait -a 1-3 -o 'a%a.out' --wrap 'echo $SLURM_ARRAY_TASK_ID' > /dev/null; same "$(cat a1.out a2.out a3.out)" $'1\n2\n3'; }
t_cancel_waiting() { j=$(L sbatch $small -H --wrap true | job); L scancel "$j"; same "$(state "$j")" CANCELLED; }
t_cancel_running() { j=$(L sbatch $small -o can.out --wrap 'trap "echo got it; exit 0" TERM; echo up; sleep 300 & wait' | job); until_state "$j" RUNNING; sleep 2; L scancel "$j"; until_state "$j" CANCELLED 30; sleep 1; same "$(state "$j") $(head -1 can.out)" "CANCELLED up"; }
t_shell_environment() { L bash -c "python3 -m venv --without-pip v; . v/bin/activate; export MY_VAR='x y'; sbatch $small --wait -o se.out --wrap 'echo \"\$VIRTUAL_ENV|\$(command -v python)|\$MY_VAR\"'" > /dev/null; same "$(cat se.out)" "$work/v|$work/v/bin/python|x y"; }
t_other_image() { L bash -c "export MY_VAR=1 PATH=/nowhere:\$PATH; sbatch $small --container=$OTHER_IMAGE --wait -o oi.out --wrap 'echo \"\$MY_VAR|\$PARASOL_IMAGE\"; echo \$PATH; srun hostname | wc -l'" > /dev/null; [[ $(head -1 oi.out) == "1|$OTHER_IMAGE" && $(sed -n 2p oi.out) != *nowhere* && $(tail -1 oi.out) == 1 ]] && ok || no "$(cat oi.out)"; }
t_srun_other_image() { out=$(L srun $small --container=$OTHER_IMAGE bash -c 'echo $PARASOL_IMAGE' 2> so.err); same "$out" "$OTHER_IMAGE"; }
# "module" in the shell, in a batch script, in a step, with sh and in another image, and what a job says about its image afterwards
t_module() { printf '#!/bin/bash\nmodule purge; module load gcc/1.2 && echo yes; module load no-such-thing || echo no; srun -n1 bash -c "module load gcc && echo step"\n' > mo.sh; L sbatch $small --wait -o mo.out -e mo.err mo.sh > /dev/null; [[ $(cat mo.out) == $'yes\nno\nstep' && $(cat mo.err) == *"note: gcc/1.2: this image has gcc "* ]] && ok || no "$(cat mo.out mo.err)"; }
t_module_shell() { out=$(L bash -c 'module load python && echo "$LOADEDMODULES"' 2>&1); same "$out" python; }
t_module_sh() { printf '#!/bin/sh\nmodule load gcc && echo yes\n' > ms.sh; L sbatch $small --export=NONE --wait -o ms.out ms.sh > /dev/null; same "$(cat ms.out)" yes; }
t_module_probe() { out=$(L module probe "$OTHER_IMAGE" 2>&1); again=$(L module spider python 2>&1); [[ $out == *"python/"* && $again == *"$OTHER_IMAGE"* ]] && ok || no "$out $again"; }
t_module_batch_memory() { j=$(L sbatch --mem=100M -t 5 --wait -o mm.out --wrap 'module load python && echo yes' | job); [[ $(tail -n 1 mm.out) == yes ]] && ok || no "$(state "$j") $(cat mm.out)"; }
t_low_priority() { j=$(L sbatch $small --qos=low --wrap true | job); sleep 4; c=$(kubectl get pods -l "slurm-mio/job=$j" -o jsonpath='{.items[0].spec.priorityClassName}'); L scancel "$j"; same "$c" low; }
t_unknown_model() { out=$(L sbatch $small --gpus=k80:1 --wrap true 2>&1); [[ $? != 0 && $out == *"there is no GPU model k80 here. There are: 1080, "*"Requested operation not supported on this system"* ]] && ok || no "$out"; }
t_foreign_partition() { out=$(L sbatch $small -p gpu-a100 --wrap true 2>&1); j=$(job <<< "$out"); L scancel "$j"; [[ $out == *"note: ignoring --partition=gpu-a100"* && -n $j ]] && ok || no "$out"; }
t_foreign_features() { out=$(L sbatch $small -C 'lustre&ib' --prefer=ib --wait --wrap true 2>&1); [[ $? == 0 && $out == *"note: ignoring --constraint=lustre&ib: "*"note: ignoring --prefer=ib: "* ]] && ok || no "$out"; }
t_messages() { j=$(L sbatch $small --wait --wrap true | job); r=$(L squeue -t all -h -j "$j"); [[ $r == *CD* && $r != *null* ]] && ok || no "$r"; }
t_time_limit() { j=$(L sbatch --mem=256M -t 1 --wait -o tl.out --wrap 'sleep 400' | job); same "$(state "$j")" TIMEOUT; }
t_srun_code() { L srun $small bash -c 'exit 9' 2> /dev/null; same $? 9; }
t_srun_streams() { L srun $small bash -c 'echo out; echo err >&2' > o 2> e; grep -qx out o && ! grep -q err o && grep -qx err e && ok || no "$(cat o) / $(cat e)"; }
t_srun_binary() { head -c 30000000 /dev/urandom > bin.in; L srun $small cat < bin.in > bin.out 2> bin.err; cmp -s bin.in bin.out && ok || no "$(ls -l bin.in bin.out; tail -3 bin.err)"; }
t_srun_interrupt() { ( exec timeout -s INT 25 env --default-signal=INT "$run" srun $small -J interrupt bash -c 'trap "echo INT; exit 3" INT; echo up; for i in {1..200}; do sleep .2; done' > int.out 2> int.err ) ; grep -q up int.out || no "never ran"; sleep 6; [[ -z $(L squeue -h -n interrupt) ]] && ok || no "$(L squeue)"; }
t_srun_killed() { "$run" srun $small -J killme sleep 300 > /dev/null 2>&1 & p=$!; for i in {1..40}; do [[ -n $(L squeue -h -t R -n killme) ]] && break; sleep 1; done; kill -KILL $p; for i in {1..90}; do [[ -z $(L squeue -h -n killme) ]] && { ok; return; }; sleep 1; done; no "$(L squeue)"; }
# Ctrl-Z stops srun, but not its job, also for longer than inactive_seconds. Afterwards srun still hears that the program has ended. STOP=460 shows that the messages may be old, too (AuthInfo in slurm.conf)
t_srun_stopped() { out=$(T=700 L bash -c "srun $small -t 15 -J stopped$$ bash -c 'echo up; sleep 30; echo on; exit 3' 2> /dev/null & until squeue -h -t R -n stopped$$ | grep -q .; do sleep 1; done; sleep 3; kill -STOP \$!; sleep ${STOP:-100}; squeue -h -n stopped$$ -o %T; kill -CONT \$!; wait \$!; echo \$?"); same "$out" $'up\nRUNNING\non\n3'; }
# What a salloc has started may live longer than salloc, but not keep the job
t_salloc_gone() { out=$(T=400 L bash -c "salloc $small -J sgone$$ sleep 333 2> /dev/null & until pgrep -xf 'sleep 333' > /dev/null; do sleep 1; done; kill -KILL \$!; for i in {1..110}; do [[ -z \$(squeue -h -t R -n sgone$$) ]] && break; sleep 1; done; pkill -c -xf 'sleep 333'; squeue -h -t all -n sgone$$ -o '%T %r'" 2> /dev/null); same "$out" $'1\nTIMEOUT InactiveLimit'; }
t_pty() { out=$(TERM=vt220 T=90 script -qec "stty rows 33 cols 99; $run srun $small --pty bash -c 'tty; stty size; echo \$TERM'" /dev/null < /dev/null | tr -d '\r'); [[ $out == *"/dev/pts/"* && $out == *"33 99"* && $out == *vt220* ]] && ok || no "$out"; }
t_salloc() { out=$(L salloc $small srun hostname 2> sal.err); [[ $out == *-0 ]] && ok || no "$out $(cat sal.err)"; }
t_salloc_shell() { out=$(printf 'echo "in $SLURM_JOB_ID"; srun echo step; exit 4\n' | L salloc $small bash 2> sals.err); rc=$?; [[ $out == *"in 1"* && $out == *step* && $rc == 4 ]] && ok || no "rc=$rc $out $(cat sals.err)"; }
t_two_pods() { L sbatch $small --wait -N 2 -o two.out --wrap 'srun hostname | sort; srun -N1 -n1 echo one' > /dev/null; same "$(sed 's/.*-//' two.out)" $'0\n1\none'; }
t_steps() { L sbatch --mem=512M -c 1 -n 2 -t 5 --wait -o st.out --wrap 'srun -n1 --exact --mem=100M echo a & srun -n1 --exact --mem=100M echo b & wait' > /dev/null; same "$(sort st.out)" $'a\nb'; }
t_from_a_job() { L sbatch $small --wait -o in.out --wrap 'squeue -h -j $SLURM_JOB_ID -o "%i %T"; echo "echo inner" > inner.sh; sed -i "1i #!/bin/bash" inner.sh; sbatch --mem=256M -t 5 -p nosuch -o $PWD/inner.out inner.sh; scontrol show job $SLURM_JOB_ID | grep -c ^JobId' > /dev/null; for i in {1..30}; do [[ -s inner.out ]] && break; sleep 1; done; [[ $(cat inner.out) == inner && $(cat in.out) == *RUNNING*Submitted*1 ]] && ok || no "$(cat in.out inner.out)"; }
t_hold_release() { j=$(L sbatch $small -H -o h.out --wrap 'echo x' | job); sleep 4; [[ $(state "$j") == PENDING ]] || no "did not hold"; L scontrol release "$j"; until_state "$j" COMPLETED && ok || no "$(state "$j")"; }
t_update() { j=$(L sbatch $small -H --wrap true | job); L scontrol update jobid="$j" jobname="new name" timelimit=7; r=$(L scontrol show job "$j"); L scancel "$j"; [[ $r == *"JobName=new name"* && $r == *TimeLimit=00:07:00* ]] && ok || no "$r"; }
t_requeue() { j=$(L sbatch $small --requeue -o rq.out --open-mode=append --wrap 'echo run $SLURM_RESTART_COUNT; [ $SLURM_RESTART_COUNT = 1 ] || sleep 100' | job); until_state "$j" RUNNING; sleep 2; L scontrol requeue "$j"; until_state "$j" COMPLETED 90; ls > /dev/null; same "$(grep ^run rq.out | tr '\n' '|')" "run 0|run 1|"; }
t_memory() { j=$(L sbatch --mem=256M -t 5 --wait -o m.out --wrap 'python3 -c "x=bytearray(900000000); print(len(x))"' | job); s=$(state "$j"); r=$(L squeue -t all -h -j "$j"); [[ $s != COMPLETED && $r == *"Out of memory"*" more than its 256M, "* ]] && ok || no "$s $r"; }
# With --requeue it gets one more run, because it may have been the machine that had no memory left
t_memory_requeue() { j=$(L sbatch --mem=256M -t 5 --requeue --open-mode=append -o mr.out --wrap 'echo run $SLURM_RESTART_COUNT; python3 -c "x=bytearray(900000000); print(len(x))"' | job); for i in {1..90}; do [[ $(L squeue -t all -h -j "$j") == *"second time"* ]] && break; sleep 1; done; ls > /dev/null; same "$(grep ^run mr.out | tr '\n' '|')" "run 0|run 1|"; }
# What waits for a job that ran out of memory waits for its second run, too
t_memory_dependency() { a=$(L sbatch --mem=256M -t 5 --requeue -o md.out --wrap '[ "$SLURM_RESTART_COUNT" = 1 ] || python3 -c "x=bytearray(900000000); print(len(x))"' | job); b=$(L sbatch $small -d "afterok:$a" --wrap true | job); c=$(L sbatch $small -d "afternotok:$a" --wrap true | job); until_state "$b" COMPLETED 120; until_state "$c" CANCELLED 20; same "$(state "$a") $(state "$b") $(state "$c")" "COMPLETED COMPLETED CANCELLED"; }
# The script has all CPUs, each task of a step its own part, and what the script sets stays
t_threads() { L sbatch --mem=512M -n 4 -t 5 --wait -o th.out --wrap 'echo $OMP_NUM_THREADS $PYTHON_CPU_COUNT; srun bash -c "echo \$OMP_NUM_THREADS \$PYTHON_CPU_COUNT" | sort -u; export OMP_NUM_THREADS=3; srun -n1 bash -c "echo \$OMP_NUM_THREADS"' > /dev/null; same "$(cat th.out)" $'4 4\n1 1\n3'; }
t_sattach() { j=$(L sbatch $small -o at.out --wrap 'srun -n1 bash -c "for i in {1..30}; do echo tick \$i; sleep 1; done"' | job); until_state "$j" RUNNING; sleep 3; out=$(T=10 L sattach "$j.0" 2>&1); L scancel "$j"; [[ $out == *tick* ]] && ok || no "$out"; }
t_sstat() { j=$(L sbatch $small --wrap 'srun sleep 60' | job); until_state "$j" RUNNING; sleep 12; out=$(L sstat -n -j "$j.0" -o JobID,MaxRSS 2>&1); L scancel "$j"; [[ $out == *"$j.0"* ]] && ok || no "$out"; }
# What sacct says of a job, some seconds after its end
kept() { local r i; for i in {1..20}; do r=$(L sacct -n -P "$@" 2>&1); [[ $r == *COMPLETED* || $r == *FAILED* || $r == *OUT_OF_MEMORY* ]] && break; sleep 1; done; echo "$r"; }
t_sacct_states() { a=$(L sbatch $small -J "two words" --wait --wrap true | job); b=$(L sbatch $small --wait --wrap 'exit 3' | job); same "$(kept -X -j "$a" -o JobName,State) $(kept -X -j "$b" -o State,ExitCode) $(L sacct -n -X -P -j "$a,$b" --name "two words" -o JobID)" "two words|COMPLETED FAILED|3:0 $a"; }
t_sacct_array() { j=$(L sbatch $small --wait -a 1-2 --wrap true | job); same "$(kept -X -j "$j" -o JobID,State | sort)" "${j}_1|COMPLETED"$'\n'"${j}_2|COMPLETED"; }
t_sacct_from_a_job() { a=$(L sbatch $small --wait --wrap true | job); kept -j "$a" > /dev/null; L sbatch $small --wait -o sj.out --wrap "sacct -n -X -P -j $a -o State" > /dev/null; same "$(cat sj.out)" COMPLETED; }
t_sacct_json() { a=$(L sbatch $small --wait --wrap true | job); kept -j "$a" > /dev/null; same "$(L sacct --json -j "$a" | jq -r '"\(.warnings | length) \(.jobs[0].qos) \([.jobs[0].tres.allocated[].type] | sort | join(","))"')" "0 normal billing,cpu,mem,node"; }
t_sacct_memory() { j=$(L sbatch --mem=3G -t 5 --wait --wrap 'python3 -c "import time; x=bytearray(2000000000); x[::4096]=b\"x\"*len(x[::4096]); time.sleep(20)"' | job); r=$(kept -j "$j.batch" -o State,MaxRSS --units=M); m=${r##*|}; m=${m%%[.M]*}; (( ${m:-0} > 1850 && m < 2200 )) && L seff "$j" | grep -q "^Memory Efficiency: 6" && ok || no "$r $(L seff "$j")"; }
t_sacct_steps() { j=$(L sbatch $small --wait --wrap 'srun -J one true; srun -J two bash -c "exit 3"; true' | job); kept -j "$j.1" > /dev/null; same "$(L sacct -n -P -j "$j" -o JobID,JobName,State,ExitCode | tail -n +2)" "$j.batch|batch|COMPLETED|0:0"$'\n'"$j.0|one|COMPLETED|0:0"$'\n'"$j.1|two|FAILED|3:0"; }
t_sacct_steps_memory() { j=$(L sbatch $small --wait --wrap 'srun python3 -c "import time; x=bytearray(200000000); time.sleep(4)"' | job); r=$(kept -j "$j.0" -o State,MaxRSS --units=M); m=${r##*|}; m=${m%%[.M]*}; (( ${m:-0} > 180 && m < 260 )) && ok || no "$r"; }     # shorter than 10 seconds
t_sacct_steps_lost() { j=$(L sbatch $small --wait --wrap 'srun -J long sleep 300 & sleep 8' | job); for i in {1..30}; do r=$(L sacct -n -P -j "$j.0" -o State); [[ $r == CANCELLED* ]] && break; sleep 1; done; same "${r%% *}" CANCELLED; }
t_sacct_steps_salloc() { L salloc $small bash -c 'echo $SLURM_JOB_ID > ss.out; srun -J in true' > /dev/null 2>&1; j=$(cat ss.out); kept -j "$j.0" > /dev/null; same "$(L sacct -n -P -j "$j.0" -o JobName,State)" "in|COMPLETED"; }
t_sacct_files() { j=$(L sbatch --mem=1G -t 10 --wait --wrap 'head -c 5G /dev/zero > /scratch/big; cat /scratch/big > /dev/null; sleep 10' | job); r=$(kept -j "$j.batch" -o State,MaxRSS --units=M); m=${r##*|}; m=${m%%[.M]*}; [[ -n $m ]] && (( m < 300 )) && ok || no "$r"; }     # what the kernel keeps of files is not the job's
t_sacct_out_of_memory() { j=$(L sbatch --mem=256M -t 5 --wait --wrap 'python3 -c "x=bytearray(900000000); print(len(x))"' | job); r=$(kept -X -j "$j" -o State); same "$r" OUT_OF_MEMORY; }
t_sinfo() { out=$(L sinfo -h 2>&1); [[ $? == 0 && $out != *template* ]] && ok || no "$out"; }
t_watch() { out=$(T=8 L script -qec "squeue -i 2" /dev/null 2>&1 | grep -c JOBID); (( out >= 2 )) && ok || no "$out"; }
t_bad_option() { L sbatch --no-such-option x > /dev/null 2> bo; rc=$?; (( rc != 0 )) && grep -q 'no-such-option' bo && ok || no "rc=$rc $(cat bo)"; }
t_too_large() { out=$(L sbatch --mem=5000G -t 5 --wrap true 2>&1); rc=$?; (( rc != 0 )) && ok || no "$out"; }
# Somebody waits before a typed command: it ends and says why, where an sbatch job is held
t_typed_refused() { r=; for c in "srun -N 3 $small hostname" "salloc -N 3 $small" "salloc -N 3 $small hostname"; do out=$(T=60 L $c 2>&1); r+="$? $(grep -c 'Refused: it asks for 3 pods' <<< "$out") "; done; j=$(L sbatch $small -N 3 --wrap true | job); sleep 4; r+=$(L squeue -h -j "$j"); L scancel "$j"; [[ $r == "1 1 1 1 1 1 "*"JobHeld"*"Refused: it asks for 3 pods"* ]] && ok || no "$r"; }
t_typed_gives_up() { L srun $small -J "$case$$" hostname > gu.out 2>&1 & p=$!; for i in {1..60}; do kill -0 $p 2> /dev/null || break; n=$(sed -n 's/^srun: job \([0-9]*\) queued.*/\1/p' gu.out); [[ $n ]] && kubectl delete jobs -l "slurm-mio/job=$n,slurm-probe=$track" --wait=false > /dev/null 2>&1; sleep 1; done; wait $p; rc=$?; [[ $rc == 1 && $(cat gu.out) == *"Given up after 3 tries"* ]] && ok || no "rc=$rc $(cat gu.out)"; }
t_absolute() { L sbatch $small --wait -D /tmp -o "$work/ab.out" --wrap pwd > /dev/null; same "$(cat ab.out)" /tmp; }
t_own_directory() { out=$(L bash -c "cd /tmp; sbatch $small --wrap true" 2>&1); [[ $? == 1 && $out == *"of this pod alone"* ]] && ok || no "$out"; }
t_own_directory_error() { out=$(L bash -c "cd /tmp; sbatch $small -o $work/oe.out -e oe.err --wrap true" 2>&1); [[ $? == 1 && $out == *"of this pod alone"* ]] && ok || no "$out"; }
t_own_output() { out=$(L sbatch $small -o /scratch/oo.out --wrap true 2>&1); [[ $? == 1 && $out == *"--output=/scratch/oo.out: each pod has a /scratch of its own"* ]] && ok || no "$out"; }
t_no_directory() { out=$(L sbatch $small --wait -D /none -o "$work/nd.out" --wrap pwd 2>&1); [[ $out == *"note: /none is not one of your directories"* && $(grep -x /tmp nd.out) ]] && ok || no "$out $(cat nd.out)"; }

t_mpi() { L sbatch $small --wait -n 2 -o mpi.out --wrap 'srun bash -c "echo \$PMIX_RANK" | sort; SLURM_MPI_TYPE=none srun -N1 --external-launcher bash -c "echo [\$PMIX_RANK]"' > /dev/null; same "$(cat mpi.out)" $'0\n1\n[]'; }     # the second is how MPICH's mpirun starts its helpers, with the variable that the manual page names
t_head_name() { out=$(L srun $small bash -c 'getent hosts $SLURM_SUBMIT_HOST | wc -l' 2> hn.err); same "$out" 1; }
t_names() { L sbatch $small --wait -N 2 -o n.out --wrap 'getent hosts its-dsmlp-fs05.ucsd.edu | wc -l; for n in $(scontrol show hostnames); do getent hosts $n | wc -l; done; srun -N2 -n2 sh -c "getent hosts $(scontrol show hostnames | tail -1) | wc -l"' > /dev/null; same "$(tr '\n' ' ' < n.out)" "1 1 1 1 1 "; }
t_time_zone() { L sbatch $small --wait -o z.out --wrap 'date +%Z' > /dev/null; [[ $(cat z.out) == P[SD]T ]] && [[ $(L scontrol show config | grep -c .) -gt 50 ]] && ok || no "$(cat z.out)"; }
t_no_such_image() { printf '#!/bin/bash\n#SBATCH --container=ghcr.io/ucsd-ets/scipy-ml-notebook:no-such-tag\ntrue\n' > ni.sh; j=$(L sbatch $small ni.sh | job); for i in {1..40}; do r=$(L squeue -h -j "$j"); [[ $r == *no-such-tag* ]] && break; sleep 1; done; L scancel "$j"; [[ $r == *no-such-tag* ]] && ok || no "$r"; }

pod_of() { kubectl get pods -l "slurm-mio/job=$1,slurm-probe=$track" -o name | head -1; }
qos_of() { kubectl get "$(pod_of "$1")" -o jsonpath='{.status.qosClass}'; }
t_qos() { a=$(L sbatch $small --wrap 'sleep 60' | job); b=$(L sbatch $small --oversubscribe --wrap 'sleep 60' | job); until_state "$a" RUNNING; until_state "$b" RUNNING; r="$(qos_of "$a") $(qos_of "$b")"; L scancel "$a" "$b"; same "$r" "Guaranteed Burstable"; }
t_pod_killed() { j=$(L sbatch $small -o pk.out --wrap 'echo up; sleep 300' | job); until_state "$j" RUNNING; sleep 2; kubectl delete "$(pod_of "$j")" --grace-period=0 --force > /dev/null 2>&1; for i in {1..40}; do s=$(state "$j"); [[ $s != RUNNING ]] && break; sleep 1; done; r=$(L squeue -t all -h -j "$j"); [[ $s == NODE_FAIL && $r == *"Pod lost"* || $r == *"it was deleted"* ]] && ok || no "$s $r"; }
t_pod_killed_requeue() { j=$(L sbatch $small --requeue --open-mode=append -o pr.out --wrap 'echo run $SLURM_RESTART_COUNT; [ $SLURM_RESTART_COUNT = 1 ] || sleep 300' | job); until_state "$j" RUNNING; sleep 2; kubectl delete "$(pod_of "$j")" --grace-period=0 --force > /dev/null 2>&1; until_state "$j" COMPLETED 90; ls > /dev/null; same "$(state "$j") $(grep ^run pr.out | tr '\n' '|')" "COMPLETED run 0|run 1|"; }
t_pod_deleted_gently() { j=$(L sbatch $small --requeue --open-mode=append -o pg.out --wrap 'trap "echo warned; exit 1" TERM; echo run $SLURM_RESTART_COUNT; [ $SLURM_RESTART_COUNT = 1 ] || { sleep 300 & wait; }' | job); until_state "$j" RUNNING; sleep 2; kubectl delete "$(pod_of "$j")" --wait=false > /dev/null; until_state "$j" COMPLETED 90; ls > /dev/null; same "$(state "$j") $(grep -E '^(run|warned)' pg.out | tr '\n' '|')" "COMPLETED run 0|warned|run 1|"; }
t_one_of_two_pods_killed() { j=$(L sbatch $small -N 2 -o p2.out --wrap 'srun sh -c "echo up; sleep 300"; echo after' | job); until_state "$j" RUNNING; sleep 5; kubectl delete "$(kubectl get pods -l "slurm-mio/job=$j,batch.kubernetes.io/job-completion-index=1,slurm-probe=$track" -o name)" --grace-period=0 --force > /dev/null 2>&1; for i in {1..40}; do s=$(state "$j"); [[ $s != RUNNING && $s != COMPLETING ]] && break; sleep 1; done; sleep 8; [[ $s == NODE_FAIL && -z $(pod_of "$j") ]] && ok || no "$s $(pod_of "$j") $(cat p2.out)"; }

# The pod of a typed command is lost, here because its program takes too much memory. The command has to come back, and with an error. 124: it did not
big='python3 -c "x=bytearray(900000000); print(len(x))"'
came_back() { (( $1 != 0 && $1 != 124 )) && ok || no "status $1: $(tail -n 3 big.out)"; }
t_srun_memory() { L srun $small bash -c "$big" > big.out 2>&1; came_back $?; }
t_srun_pty_memory() { timeout 120 script -qec "$run srun $small --pty bash -c '$big'" /dev/null < /dev/null > big.out 2>&1; came_back $?; }
t_srun_two_pods_memory() { L srun $small -N 2 bash -c "[ \$SLURM_PROCID = 0 ] && $big; sleep 100" > big.out 2>&1; came_back $?; }
t_salloc_memory() { L salloc $small srun bash -c "$big" > big.out 2>&1; came_back $?; }
t_salloc_shell_memory() { L salloc $small <<< "$big" > big.out 2>&1; came_back $?; }
# Kubernetes ends the pod with a grace period, as when it needs the room. The command says so, and still shows the last words of its program and its status
t_srun_deleted_gently() { L srun $small -J "dg$$" bash -c 'trap "sleep 3; echo last words; exit 7" TERM; echo up; while :; do sleep .2; done' > dg.out 2>&1 & p=$!; for i in {1..60}; do grep -q '^up' dg.out && break; sleep 1; done; kubectl delete "$(pod_of "$(L squeue -h -n "dg$$" -o %i)")" --wait=false > /dev/null; wait $p; rc=$?; [[ $rc == 7 && $(cat dg.out) == *"srun: Kubernetes ends pod 0: it was deleted"*"last words"* ]] && ok || no "status $rc: $(cat dg.out)"; }

# A salloc as somebody has it who sits at a terminal: its shell is in the pod of the job. The line is typed when the pod is there. FILE gets what the terminal shows, and with it the line as it was typed
in_salloc() {                               # FILE LINE [OPTION ...]
    local i file=$1 line=$2; shift 2
    { for i in {1..100}; do grep -q 'ready for job' "$file" 2> /dev/null && break; sleep 1; done; sleep "${QUIET:-4}"; printf '%s\n' "$line"; sleep "${STAY:-2}"; } |
        TERM=vt220 timeout "${T:-150}" script -qfec "$run salloc $small $*" "$file" > /dev/null
}
t_salloc_tty() { in_salloc st.out 'echo "in <$(tty)> of <$SLURMD_NODENAME>"; srun echo "a step of $SLURM_JOB_ID"; exit 4'; rc=$?; [[ $rc == 4 && $(cat st.out) == *"in </dev/pts/"*"-0>"*"a step of 1"* ]] && ok || no "rc=$rc $(tail -n 5 st.out)"; }
t_salloc_image() { in_salloc si.out 'echo "in <$PARASOL_IMAGE>"; exit' --container="$OTHER_IMAGE"; [[ $(cat si.out) == *"in <$OTHER_IMAGE>"* ]] && ok || no "$(tail -n 5 si.out)"; }
t_salloc_module() { in_salloc sm.out 'module load python && echo "with <$LOADEDMODULES> $(type -t ml)"; conda activate base && echo "in <$CONDA_DEFAULT_ENV>"; exit' --container="$OTHER_IMAGE"; [[ $(cat sm.out) == *"with <python> function"*"in <base>"* ]] && ok || no "$(tail -n 6 sm.out)"; }
t_salloc_no_shell() { L salloc $small --no-shell > ns.out 2>&1; j=$(sed -n 's/^salloc: Granted job allocation //p' ns.out); out=$(L srun --jobid="$j" sh -c 'echo "$SLURM_JOB_ID $SLURMD_NODENAME"' 2>> ns.out); L scancel "$j"; [[ -n $j && $out == "$j "*-0 ]] && ok || no "$out $(cat ns.out)"; }
# The shell itself is no program with MPI, but what is started in it can be one
t_salloc_mpi() { in_salloc sp.out 'echo "shell <$PMIX_RANK>"; srun bash -c "echo rank \<\$PMIX_RANK\>"; exit'; [[ $(cat sp.out) == *"shell <>"*"rank <0>"* ]] && ok || no "$(tail -n 5 sp.out)"; }
# Its user hears of the end before it comes, and that a job that runs gets no more time
t_salloc_time() { T=240 STAY=70 in_salloc tm.out 'scontrol update jobid=$SLURM_JOB_ID timelimit=60' -t 1; [[ $(cat tm.out) == *"cannot get more time"*"Your job ends in "*" seconds, at "* ]] && ok || no "$(tail -n 5 tm.out)"; }
# The client is killed, as when its connection breaks. It takes the place of the shell that writes its number to the file pid
t_salloc_killed() {
    mkfifo quiet; TERM=vt220 script -qfec "echo \$\$ > pid; exec $run salloc $small -J gone$$" gone.out <> quiet > /dev/null &
    for i in {1..100}; do grep -q 'ready for job' gone.out 2> /dev/null && break; sleep 1; done; sleep 4
    [[ $(L squeue -h -t R -n "gone$$" -o %i) == 1* ]] || { no "it never ran: $(tail -n 5 gone.out)"; return; }
    kill -KILL "$(cat pid)"
    for i in {1..60}; do left=$(L squeue -h -n "gone$$"); [[ -z $left ]] && break; sleep 1; done
    [[ -z $left ]] && ok || no "$left"
}
# While it waits it says why, once
t_says_why() {
    r=
    for c in srun salloc; do
        L $c $small -J "why$$" --container=ghcr.io/ucsd-ets/scipy-ml-notebook:no-such-tag true > "why.$c" 2>&1 & p=$!
        for i in {1..60}; do grep -q 'Waiting for the image' "why.$c" && break; sleep 1; done; sleep 15
        L scancel -n "why$$"; wait $p; r+="$(grep -c "^$c: Waiting for the image: .*no-such-tag" "why.$c") "
    done
    same "$r" "1 1 "
}
# Nobody types and nothing is shown for longer than the four hours after which Kubernetes cuts a stream. Takes four and a half hours, and so runs only when named
t_long_quiet() { QUIET=16200 T=17000 in_salloc lq.out 'echo "still in $SLURM_JOB_ID"; exit 5' -t 5:00:00; rc=$?; [[ $rc == 5 && $(cat lq.out) == *"still in 1"* ]] && ok || no "rc=$rc $(tail -n 5 lq.out)"; }

# Cancelled by name while the pods start, which here never ends: then Slurm's record of the array no longer says which element was the last
t_array_cancelled() {
    j=$(L sbatch $small -a 1-3 -J "ac$$" --container=ghcr.io/ucsd-ets/scipy-ml-notebook:no-such-tag --wrap true | job)
    for i in {1..100}; do [[ -n $(pod_of "$j-3") ]] && break; sleep 0.5; done
    [[ -n $(pod_of "$j-3") ]] || { no "its pods never came"; return; }
    L scancel -n "ac$$"
    # Until they are gone Kubernetes may need more than 30 seconds. What counts is that somebody has deleted them
    for i in {1..30}; do left=$(kubectl get pods -l "slurm-probe=$track" -o go-template='{{range .items}}{{if not .metadata.deletionTimestamp}}{{.metadata.name}}{{"\n"}}{{end}}{{end}}' | grep -- "-$j-"); [[ -z $left ]] && break; sleep 1; done
    [[ -z $left ]] && ok || no "still there: $left"
}

# With GPUs; only when named: check.sh RUN gpu_one gpu_two gpu_five gpu_two_pods gpu_none gpu_torch gpu_class gpu_hidden gpu_salloc gpu_model gpu_sacct
# GPU_CLASS=medium takes most of them to that class. There a job gets slices of GPUs, and nvidia-smi -L shows the whole GPU, too
g="--mem=4G -t 5 ${GPU_CLASS:+-p $GPU_CLASS}"
count="awk '/MIG/ { n++ } END { print n ? n : NR }'"
t_gpu_one() { L sbatch $g --wait -o g1.out --gres=gpu:1 --wrap "nvidia-smi -L | $count; echo \$CUDA_VISIBLE_DEVICES; srun -n1 nvidia-smi -L | $count; srun -n1 sh -c 'echo \$CUDA_VISIBLE_DEVICES'" > /dev/null; same "$(tr '\n' ' ' < g1.out)" "1 0 1 0 "; }
t_gpu_two() { L sbatch $g --wait -o g2.out -n 2 --gpus-per-task=1 --wrap "nvidia-smi -L | $count; srun --gpus-per-task=1 sh -c 'echo \$SLURM_PROCID \$CUDA_VISIBLE_DEVICES; sleep 3' | sort" > /dev/null; r=$(tr '\n' ' ' < g2.out); [[ $r == "2 0 0 1 1 " || $r =~ ^"2 0 "(MIG-[^ ]+)" 1 "(MIG-[^ ]+)" "$ && ${BASH_REMATCH[1]} != "${BASH_REMATCH[2]}" ]] && ok || no "$r"; }     # UUIDs if both are slices of one GPU
# Each task computes on another GPU, by what CUDA itself says. The machine of class medium has four GPUs, so with five slices two are always of the same one
one='import ctypes as t; c = t.CDLL("libcuda.so.1"); d = t.c_int(); x = t.c_void_p(); u = t.create_string_buffer(16); c.cuInit(0); c.cuDeviceGet(t.byref(d), 0); c.cuDeviceGetUuid_v2(u, d); print(c.cuCtxCreate_v2(t.byref(x), 0, d), u.raw.hex())'
t_gpu_five() { L sbatch $g --wait -o g5.out -n 5 --gpus-per-task=1 --wrap "srun --gpus-per-task=1 python3 -c '$one' | sort -u" > /dev/null; [[ $(grep -c '^0 [0-9a-f]*$' g5.out) == 5 && $(wc -l < g5.out) == 5 ]] && ok || no "$(cat g5.out)"; }
t_gpu_two_pods() { L sbatch $g --wait -o g3.out -N 2 --gres=gpu:1 --wrap "srun sh -c \"nvidia-smi -L | $count\"; srun nvidia-smi -L | sort -u | $count" > /dev/null; same "$(tr '\n' ' ' < g3.out)" "1 1 2 "; }
t_gpu_none() { L sbatch $small --wait -o g4.out --wrap 'echo "[$CUDA_VISIBLE_DEVICES]"; ls /dev/nvidia[0-9]* 2>/dev/null | wc -l; scontrol show node $(hostname) | grep -i "^ *Gres="' > /dev/null; cat g4.out; [[ $(cat g4.out) == *"Gres=(null)"* ]] && ok || no "$(cat g4.out)"; }
t_gpu_torch() { cat > t.py <<'P'
import torch, os
x = torch.randn(4096, 16, device="cuda"); y = x @ torch.randn(16, 1, device="cuda")
m = torch.nn.Linear(16, 1).cuda(); o = torch.optim.Adam(m.parameters(), 0.05)
for i in range(300):
    loss = ((m(x) - y) ** 2).mean(); o.zero_grad(); loss.backward(); o.step()
print("trained", loss.item() < 0.05, torch.cuda.device_count(), os.cpu_count())
P
    printf '#!/bin/bash\n#SBATCH --gres=gpu:1 --cpus-per-task=2 --mem=8G -t 10 -o t.out\npython t.py\n' > t.sh; L sbatch --wait t.sh > /dev/null; [[ $(cat t.out) == *"trained True 1 "* ]] && ok || no "$(tail -3 t.out)"; }
# A GPU job stays Guaranteed, also with --oversubscribe
t_gpu_class() { j=$(L sbatch $g -p medium --gres=gpu:1 --oversubscribe --wrap 'sleep 30' | job); sleep 6; c=$(kubectl get "$(pod_of "$j")" -o jsonpath='{.spec.nodeSelector.gpu-class} {.status.qosClass}'); L scancel "$j"; same "$c" "medium Guaranteed"; }
# What CUDA finds in a step with a GPU, and in one without. nvidia-smi would not do, because it does not look at CUDA_VISIBLE_DEVICES
cuda='import ctypes; c = ctypes.CDLL("libcuda.so.1"); n = ctypes.c_int(); c.cuInit(0); c.cuDeviceGetCount(ctypes.byref(n)); print(n.value)'
t_gpu_hidden() { L sbatch $g --wait -o gh.out --gres=gpu:1 --wrap "srun python3 -c '$cuda'; srun --gres=none python3 -c '$cuda'; srun --gres=none sh -c 'echo \"[\${CUDA_VISIBLE_DEVICES-not set}]\"'" > /dev/null; same "$(tr '\n' ' ' < gh.out)" "1 0 [] "; }
t_gpu_salloc() { in_salloc gs.out "echo \"found \$(nvidia-smi -L | $count) \$(srun nvidia-smi -L | $count) [\$CUDA_VISIBLE_DEVICES] \$(srun --gres=none sh -c 'echo \"[\${CUDA_VISIBLE_DEVICES-not set}]\"')\"; exit" $g --gres=gpu:1; [[ $(cat gs.out) == *"found 1 1 [0] []"* ]] && ok || no "$(tail -n 5 gs.out)"; }
# The job names a model and its steps do not. For this there has to be a machine with that model
t_gpu_model() { L sbatch --mem=4G -t 5 --wait -o gm.out --gpus="${GPU_MODEL:-1080ti}:1" --wrap "srun -n1 --gpus-per-task=1 nvidia-smi -L | $count; srun -n1 --gres=gpu:1 nvidia-smi -L | $count" > /dev/null; same "$(tr '\n' ' ' < gm.out)" "1 1 "; }
# Slurm does not count GPUs without slurmdbd, so the broker adds them to its record
t_gpu_sacct() { j=$(L sbatch $g --wait --gres=gpu:1 --wrap 'sleep 5' | job); r=$(kept -X -j "$j" -o State,ReqTRES,AllocTRES); [[ $r == COMPLETED*"|"*gres/gpu=1*"|"*gres/gpu=1* ]] && ok || no "$r"; }

all=$(declare -F | sed -n 's/^declare -f t_//p' | grep -v '^gpu_\|^long_')
# the cases do not depend on each other: four at a time
run_one() { case=$1; "t_$1"; }
n=0
for c in ${*:-$all}; do
    while (( $(jobs -rp | wc -l) >= ${PARALLEL:-4} )); do wait -n; done
    ( mkdir -p "$work/$c"; cd "$work/$c" || exit; work=$work/$c; run_one "$c" ) > "$work/$c.result" 2>&1 &
    n=$(( n + 1 ))
done
wait
cat "$work"/*.result
echo "$(cat "$work"/*.result | grep -c '^ok') of $n ok; files in $work"
! grep -q '^NOT OK' "$work"/*.result
