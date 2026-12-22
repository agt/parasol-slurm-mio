"""What has to happen to a typed sbatch, srun or salloc before Slurm sees it.

Slurm's own commands are stricter than PARASOL's old wrappers and do not know
PARASOL. Here its names are taken out of the request and stored with the job, and
what would go wrong without a message is refused with one. Nothing is run here.
"""
import dataclasses
import os
import re

from . import options
from .shape import MODEL

# PARASOL's own options and values go into the job's Extra field, for the broker
MARKS = ("tok", "image", "course", "class", "prio")
# Variables that would change how sbatch itself runs if they were set for it.
# They travel under another name, and the TaskProlog sets them in the job.
RISKY = re.compile(r"(PATH|HOME|USER|LOGNAME|SHELL|IFS|BASH_ENV|ENV|TMPDIR|(LD|NSS_WRAPPER|SLURM|SLURMD|SBATCH|SRUN|SALLOC|PARASOL|MALLOC|GLIBC)_.*)")
CARRIED = "PARASOL_SET_"
# Slurm's own variables that are taken over from where the command was typed
INPUT = {
    "sbatch": r"SBATCH_\w+|SLURM_(HINT|UMASK|DEBUG_FLAGS|EXIT_ERROR|EXIT_IMMEDIATE)",
    "salloc": r"SALLOC_\w+|SLURM_(HINT|DEBUG_FLAGS|EXIT_ERROR|EXIT_IMMEDIATE)",
    "srun": r"SRUN_\w+|SLURM_\w+",
}
NEVER = re.compile(r"SLURM_(CONF|CONF_SERVER|JWT|SACK\w*|JOB\w*|STEP\w*|TASK_PID|PROCID|LOCALID|NODEID|GTIDS|LAUNCH\w*|SRUN_COMM\w*|SUBMIT\w*|PODENV)")
GPU_OPTIONS = ("gres", "gpus", "gpus-per-node", "gpus-per-socket", "gpus-per-task")
# File systems of one pod alone. What is there is not in the pods of a job
OF_THE_POD = ("/", "/tmp", "/dev/shm", "/scratch")


# Variables that stand for an option that is looked at here
VARIABLES = {
    "sbatch": {"SBATCH_EXPORT": "export", "SBATCH_PARTITION": "partition", "SBATCH_WAIT": "wait", "SBATCH_MEM_PER_NODE": "mem"},
    "salloc": {"SALLOC_PARTITION": "partition", "SALLOC_MEM_PER_NODE": "mem"},
    # A later one counts more, as in Slurm
    "srun": {"SLURM_EXPORT_ENV": "export", "SRUN_EXPORT_ENV": "export", "SLURM_PARTITION": "partition",
             "SLURM_WORKING_DIR": "chdir", "SLURM_MEM_PER_NODE": "mem"},
}


class Refused(Exception):
    """The request cannot be carried out; the text is for the user."""


@dataclasses.dataclass
class Typed:
    """A command as it was typed."""
    tool: str
    args: list
    env: dict                   # the environment it was typed in
    token: str                  # marks the job, so that it is found again if slurmctld goes away under sbatch


@dataclasses.dataclass
class Ready:
    """What to run."""
    args: list
    env: dict                   # besides what every program needs, such as PATH
    rest: list = dataclasses.field(default_factory=list)      # what follows the options and the script
    path: str = ""              # the job script, if Slurm can have it as it is
    script: bytes = None        # ... or its text
    script_name: str = ""       # "": give the text on standard input
    notes: list = dataclasses.field(default_factory=list)
    found: dict = dataclasses.field(default_factory=dict)     # the options that matter outside: wait, quiet, parsable


def check_directory(chdir):
    """Slurm would start the job in /tmp of its pod if the directory is not
    there, and its output would be lost with the pod."""
    home, place = os.path.realpath(os.path.expanduser("~")), os.path.realpath(chdir or ".")
    at_home = (place + "/").startswith(home + "/")
    if chdir.startswith("/") and not at_home:
        return                                  # perhaps only the job has it, such as /scratch
    if not os.path.isdir(place):
        raise Refused(f"there is no directory {chdir or place}")
    if not at_home and os.stat(place).st_dev in {os.stat(p).st_dev for p in OF_THE_POD if os.path.exists(p)}:
        raise Refused(f"{place} is a directory of this pod alone, and the job would not see it. Go to a directory in your home first: cd {home}")


def quote_list(text):
    """Split at commas, as Slurm reads --export: not inside quotes, and quotes
    go only if they enclose a whole item."""
    items, item, quote = [], "", ""
    for c in text + ",":
        if c == "," and not quote:
            if item:
                items.append(item)
            item = ""
            continue
        if c == quote:
            quote = ""
        elif not quote and c in "'\"":
            quote = c
        item += c
    if quote:
        raise Refused(f"--export: there is a {quote} without a second one")
    return [i[1:-1] if len(i) > 1 and i[0] == i[-1] and i[0] in "'\"" else i for i in items]


def exported(spec, typed_env, notes):
    """The variables that --export names. Only these go to the job: the
    environment of another pod would damage the one that the job's image sets up."""
    out = {}
    for item in quote_list(spec or ""):
        name, equals, value = item.partition("=")
        if not equals and name.upper() in ("NONE", "NIL"):
            continue
        if not equals and name.upper() == "ALL":
            notes.append("--export=ALL: the environment here is not passed to the job, whose software comes from its image. "
                         "To pass a variable, name it: --export=NAME")
            continue
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise Refused(f"cannot read --export={spec} (expected NAME or NAME=VALUE, separated by commas)")
        if not equals:
            if name not in typed_env:
                notes.append(f"--export: {name} is not set here")
                continue
            value = typed_env[name]
        out[name] = value
    return out


def carried(variables):
    """The same variables in a form that cannot disturb sbatch or srun."""
    out = {}
    for name, value in variables.items():
        if not RISKY.fullmatch(name):
            out[name] = value
        elif "\n" in value:
            raise Refused(f"--export: the value of {name} has more than one line")
        else:
            out[CARRIED + name] = value
    return out


def slurm_input(tool, env):
    """Slurm's own variables from where the command was typed."""
    wanted = re.compile(INPUT[tool])
    return {k: v for k, v in env.items() if wanted.fullmatch(k) and not NEVER.fullmatch(k)}


def gpu_class(value, classes, notes):
    """A partition here is a GPU class. Names from other clusters are common in
    job scripts, so one that is not a class is left out, not refused."""
    names = [n for n in value.split(",") if n in classes]
    if not names:
        notes.append(f"ignoring --partition={value}: PARASOL has no partition of that name, only GPU classes: " + " ".join(classes))
        return ""
    if len(set(names)) > 1:
        notes.append(f"--partition={value}: using {names[0]}: a job here can name only one GPU class")
    return names[0]


def mark_value(name, value):
    if not re.fullmatch(r"[\w./:@+-]+", value):
        raise Refused(f"cannot read --{name}={value}")
    return value


def gpu_models(name, value, known):
    """GPUs as Slurm needs them: it knows the models in small letters only, and
    says nothing about which ones there are."""
    for model in re.findall(rf"(?:^|,)gpu:(?!gpu\b)({MODEL})" if name == "gres" else rf"(?:^|,)(?:gpu:)?(?!gpu\b)({MODEL})", value, re.I):
        if model.lower() not in known:
            raise Refused(f"--{name}={value}: there is no GPU model {model} here. There are: " + ", ".join(known))
    return value.lower()


def prepare(typed, settings, read_script):
    """Turn what was typed into what to run. "read_script" is asked for the job
    script, with its name, or None for standard input, and the directory of
    --chdir. It gives the path and the text."""
    tool, notes = typed.tool, []
    classes = settings["gpu_classes"]
    parser = options.Parser(tool)
    try:
        line = parser.parse(typed.args)
        if any(name in line for name in ("help", "usage", "version", "autocomplete")):
            return Ready(typed.args, slurm_input(tool, typed.env))
        path, script, lines = "", None, []
        if tool == "sbatch" and "wrap" not in line:
            path, script = read_script(line.rest[0] if line.rest else None, line.get("chdir", ""))
            script = script.decode("utf-8", "surrogateescape")
            lines = options.script_lines(script)
        in_script = parser.parse([w for _, words in lines for w in words])
    except options.OptionError as e:
        raise Refused(str(e)) from None

    env = slurm_input(tool, typed.env)
    found = {}                  # what is looked at below

    def adjust(name, value):
        """The option as Slurm gets it, or None to leave it out."""
        if name in ("image", "course"):
            found[name] = mark_value(name, value)
        elif name == "priority" and value.lower() in ("low", "normal"):
            found["prio"] = value.lower()
        elif name in ("partition", "export"):
            found[name] = value
        elif name == "extra":
            notes.append("ignoring --extra: PARASOL uses it itself")
        else:
            if name in ("chdir", "wait", "quiet", "parsable"):
                found[name] = value
            elif name in ("mem", "mem-per-cpu", "mem-per-gpu"):         # the last of them counts
                found["mem"] = value if name == "mem" else ""
            elif name in GPU_OPTIONS:
                found["gpu"], value = True, gpu_models(name, value, settings["gpu_types"])
            return name, value
        return None

    # In Slurm the script's lines count least, then the environment, then the command line
    changed, kept = False, {}
    starts = [number for number, words in lines for _ in words]
    for (name, value), at in zip(in_script.given, in_script.at):
        new = adjust(name, value)
        changed = changed or new != (name, value)
        kept.setdefault(starts[at], []).extend([options.spell(*new)] if new else [])
    if changed:
        text = script.split("\n")
        for number, _ in lines:
            words = kept.get(number)
            text[number] = options.join_line(words) if words else "# (read by PARASOL)"
        script = "\n".join(text)
    args = []
    for variable, name in VARIABLES[tool].items():
        if variable in env:
            if new := adjust(name, env.pop(variable)):
                args.append(options.spell(*new))
    for name, value in line.given:
        if new := adjust(name, value):
            args.append(options.spell(*new))

    if re.fullmatch(r"0+[KMGT]?", found.get("mem", ""), re.I):
        raise Refused("--mem=0 (all the memory of a node) means nothing here: a pod is made as large as the job asks. "
                      "Say how much the job needs")

    inside = "jobid" in line                    # srun --jobid: a step in a job that exists
    check_directory(found.get("chdir", ""))

    variables = exported(found.get("export"), typed.env, notes)
    if "export" not in found and tool == "sbatch":
        conda = typed.env.get("CONDA_PREFIX") if typed.env.get("CONDA_DEFAULT_ENV") != "base" else None       # "base" is the image's own
        active = typed.env.get("VIRTUAL_ENV") or conda
        if active and not re.search(r"(conda|mamba|source|\.)\s+(\S*/)?activate", script or ""):
            notes.append(f"the environment {active} is active here, but will not be in the job, whose software comes from its "
                         "image. A job that needs it must activate it")
    env.update(carried(variables))

    if not inside:
        marks = {"tok": typed.token, "image": found.get("image"), "course": found.get("course"), "prio": found.get("prio")}
        if found.get("partition"):
            marks["class"] = gpu_class(found["partition"], classes, notes)
            if marks["class"] and "gpu" not in found:
                notes.append(f"this job asks for no GPU, and will get none on a machine of class {marks['class']}. For one GPU: --gpus=1")
            env["PARASOL_PARTITION"] = found["partition"]
        args.append("--extra=" + " ".join(f"{k}={marks[k]}" for k in MARKS if marks.get(k)))
    if tool != "salloc":
        args.append("--export=ALL")             # of the small environment that is made for it here

    ready = Ready(args, env, line.rest, notes=notes, found=found)
    if script is not None:
        ready.rest = line.rest[1:]
        if path and not changed:
            ready.path = path
        else:
            ready.script = script.encode("utf-8", "surrogateescape")
            ready.script_name = os.path.basename(path)
    return ready
