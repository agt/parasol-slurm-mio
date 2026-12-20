#!/bin/bash
# All tests that need no cluster: test/run.sh, or test/run.sh test_client.Faults
cd "$(dirname "$0")" || exit
export PYTHONPATH=$PWD/../head PYTHONDONTWRITEBYTECODE=1
exec python3 -m unittest "$@"
