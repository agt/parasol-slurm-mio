#!/bin/bash
# sabotage.sh TRACK [PODS]: while the film is rendered, kill the controller of this track five times, and PODS (default 5) of its render pods. Nothing else is touched.
# The jobs of these pods have --requeue: each starts again, and renders only what is missing
set -u
track=$1 count=${2:-5} user=${PARASOL_TEST_USER:-$(basename "$HOME")}
head() { kubectl get pods -n "$user" -l "slurm-probe=$track,slurm-mio/role=head" --field-selector=status.phase=Running -o name | sed 1q; }
victims=$(kubectl get pods -n "$user" -l "slurm-probe=$track,slurm-mio/role=job,gpu-class=xlarge" --field-selector=status.phase=Running -o name | shuf -n "$count")
[[ -n $victims ]] || { echo "no render pod of track $track runs"; exit 1; }
for i in 1 2 3 4 5; do kubectl exec -n "$user" "$(head)" -c slurmctld -- pkill -KILL -x slurmctld && echo "$(date +%T) slurmctld killed"; sleep $(( 5 + RANDOM % 10 )); done
for v in $victims; do kubectl delete -n "$user" "$v" --wait=false && echo "$(date +%T) $v"; sleep 1; done
