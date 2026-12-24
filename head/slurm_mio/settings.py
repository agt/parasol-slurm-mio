"""PARASOL's limits and defaults. They are the same as launch.sh's, kept here in
settings.json; test/test_settings.py compares the two. SETTINGS in client.conf
can change some of them without a new image: the client puts it into the variable
SLURM_MIO_OVERRIDES of the controller's container."""
import functools
import json
import os

FILE = os.environ.get("SLURM_MIO_SETTINGS", os.path.join(os.path.dirname(__file__), "settings.json"))


class Wrong(Exception):
    """SETTINGS cannot be used. The text is for the user."""


@functools.lru_cache(maxsize=1)
def load(tell=print):
    with open(FILE) as f:
        ours = json.load(f)
    text = os.environ.get("SLURM_MIO_OVERRIDES", "").strip()
    if not text:
        return ours
    try:
        theirs = json.loads(text)
    except ValueError as e:
        raise Wrong(f"SETTINGS in client.conf is not proper JSON: {e}") from None
    if not isinstance(theirs, dict):
        raise Wrong("SETTINGS in client.conf has to be a JSON object, such as {\"idle_seconds\": 900}")
    tell("SETTINGS in client.conf:", json.dumps(theirs))
    return merge(ours, theirs, tell)


def merge(ours, theirs, tell, inside=""):
    """Ours, with what they change. A name that we do not know is no fault: the client may be newer than this image."""
    merged = dict(ours)
    free = inside and all(isinstance(v, str) for v in ours.values())        # such as job_env: any name, and a text
    for name, value in theirs.items():
        full = inside + name
        if name not in ours and not free:
            tell(f"SETTINGS in client.conf: {full} is not known here, and does nothing")
            continue
        old = "" if free else ours[name]
        if isinstance(old, dict) and isinstance(value, dict):
            merged[name] = merge(old, value, tell, full + ".")
        elif trouble := wrong(old, value):
            raise Wrong(f"SETTINGS in client.conf: {full} has to be {trouble}, and not {json.dumps(value)}")
        else:
            merged[name] = value
    return merged


def wrong(old, value):
    """What the value has to be, if it is something else."""
    if isinstance(old, dict):
        return "a JSON object"
    if isinstance(old, list):
        return "" if isinstance(value, list) and all(isinstance(v, str) for v in value) else "a list of names"
    if isinstance(old, str):
        return "" if isinstance(value, str) else "a text"
    if isinstance(old, float):
        return "" if type(value) in (int, float) and value >= 0 else "a number from 0"
    return "" if type(value) is int and value >= 0 else "a whole number from 0"
