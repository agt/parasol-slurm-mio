#!/bin/bash
# test/live/remove.sh TRACK: delete what cluster.sh and its jobs made, and show what is left
set -u
track=${1:?TRACK}
kubectl delete deployments,jobs,pods,services -n "$(basename "$HOME")" -l "slurm-probe=$track" --wait=false
for _ in {1..30}; do [[ -z $(kubectl get pods -n "$(basename "$HOME")" -l "slurm-probe=$track" -o name) ]] && break; sleep 2; done
kubectl get deployments,jobs,pods,services -n "$(basename "$HOME")" -l "slurm-probe=$track"
rm -rf "$HOME/private/slurm-probes/$track/data"
