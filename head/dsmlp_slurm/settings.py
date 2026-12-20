"""DSMLP's limits and defaults. They are the same as launch.sh's, kept here in
settings.json; test/test_settings.py compares the two."""
import functools
import json
import os

FILE = os.environ.get("DSMLP_SLURM_SETTINGS", os.path.join(os.path.dirname(__file__), "settings.json"))


@functools.lru_cache(maxsize=1)
def load():
    with open(FILE) as f:
        return json.load(f)
