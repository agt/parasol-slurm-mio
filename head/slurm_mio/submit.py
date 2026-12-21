"""What has to happen to a typed sbatch, srun or salloc before Slurm sees it.

Slurm's own commands are stricter than PARASOL's old wrappers and do not know
PARASOL. Here its names are taken out of the request and stored with the job, and
what would go wrong without a message is refused with one. Nothing is run here.
"""
import dataclasses
import posixpath
import re

from . import options
from .shape import MODEL

# PARASOL's own options and values go into the job's Extra field, for the broker. "share" is --oversubscribe, which
# Slurm keeps too, but does not show in its JSON
MARKS = ("tok", "image", "course", "class", "prio", "share")
# Variables that would change how sbatch itself runs if they were set for it.
# They travel under another name, and the TaskProlog sets them in the job.
RISKY = re.compile(r"(PATH|HOME|USER|LOGNAME|SHELL|IFS|BASH_ENV|ENV|TMPDIR|(LD|NSS_WRAPPER|SLURM|SLURMD|SBATCH|SRUN|SALLOC|PARASOL|MALLOC|GLIBC)_.*)")
CARRIED = "PARASOL_SET_"
# Slurm's own variables that are taken over from where the command was typed
INPUT = {
    "sbatch": r"SBATCH_\w+|SLURM_(HINT|UMASK|DEBUG_FLAGS|EXIT_ERROR|EXIT_IMMEDIATE)",
    "salloc": r"SALLOC_\w+|SLURM_(HINT|DEBUG_FLAGS|EXIT_ERROR|EXIT_IMMEDIATE)",
    "srun": r"SRUN_\w+|SLURM_\w+",
    "": r"(SLURM|SQUEUE|SINFO|SCANCEL|SCONTROL|SACCT|SSTAT|SATTACH|SPRIO)_\w+",
}
NEVER = re.compile(r"SLURM_(CONF|CONF_SERVER|JWT|SACK\w*|JOB\w*|STEP\w*|TASK_PID|PROCID|LOCALID|NODEID|GTIDS|LAUNCH\w*|SRUN_COMM\w*|SUBMIT\w*|PODENV)")
# Options that name a file or directory of the job
PATH_OPTIONS = ("chdir", "output", "error", "input", "export-file", "nodefile")
GPU_OPTIONS = ("gres", "gpus", "gpus-per-node", "gpus-per-socket", "gpus-per-task")


# Variables that stand for an option that is looked at here
VARIABLES = {
    "sbatch": {"SBATCH_EXPORT": "export", "SBATCH_PARTITION": "partition", "SBATCH_WAIT": "wait", "SBATCH_OUTPUT": "output",
               "SBATCH_ERROR": "error", "SBATCH_INPUT": "input", "SBATCH_MEM_PER_NODE": "mem"},
    "salloc": {"SALLOC_PARTITION": "partition", "SALLOC_MEM_PER_NODE": "mem"},
    # A later one counts more, as in Slurm
    "srun": {"SLURM_EXPORT_ENV": "export", "SRUN_EXPORT_ENV": "export", "SLURM_PARTITION": "partition",
             "SLURM_WORKING_DIR": "chdir", "SLURM_MEM_PER_NODE": "mem", "SLURM_STDOUTMODE": "output", "SRUN_OUTPUT": "output",
             "SLURM_STDERRMODE": "error", "SRUN_ERROR": "error", "SLURM_STDINMODE": "input", "SRUN_INPUT": "input"},
}


class Refused(Exception):
    """The request cannot be carried out; the text is for the user."""


class NeedScript(Exception):
    """The text of the script has not come. "word" is its place among the
    arguments, or "-" for standard input. "directory" is where Slurm would look
    for it first, if that is not the place where the command was typed."""

    def __init__(self, word, directory=""):
        super().__init__(word)
        self.word, self.directory = word, directory


@dataclasses.dataclass
class Typed:
    """A command as it was typed."""
    tool: str
    args: list
    place: "Place"              # where it was typed
    env: dict                   # the environment it was typed in
    token: str                  # marks the request, however often it is sent
    script: bytes = None        # the text of the job script, if it came along
    script_word: str = ""       # ... and which argument it is, "-": standard input
    script_directory: str = ""  # ... and where else it was looked for first


@dataclasses.dataclass
class Ready:
    """What to run."""
    args: list
    env: dict                   # in addition to the head's own
    cwd: str
    rest: list = dataclasses.field(default_factory=list)      # what follows the options and the script
    script: bytes = None
    script_name: str = ""       # "": give the script on standard input
    notes: list = dataclasses.field(default_factory=list)
    wait: bool = False
    batch: bool = False


class Place:
    """Where a command was typed.

    The workspace is mounted at one path on the login node and at another in
    the pods, where it is the home directory. So from the login node only the
    directory within the workspace comes along ("inside"), and only relative
    paths mean the same on both sides. In a pod ("in_pod") all paths do.
    """

    def __init__(self, home, inside, in_pod=False, login_root=""):
        self.home, self.in_pod, self.login_root = home, in_pod, login_root
        self.directory = inside if in_pod else posixpath.normpath(posixpath.join(home, inside.lstrip("/")))
        if not in_pod and not self.within(self.directory):
            raise Refused(f"{inside} is not a directory within the workspace")

    def within(self, path):
        return (posixpath.normpath(path) + "/").startswith(self.home + "/")

    def check(self, name, value, directory):
        """Refuse a path that would mean another file in the job."""
        if self.in_pod or value.startswith("/dev/"):
            return
        if value.startswith("/"):
            raise Refused(f"--{name}={value}: give a path relative to the directory you are in. The workspace has another "
                          "path in the job than on this machine, so one that begins with / would not be found")
        if not self.within(posixpath.join(directory, value)):
            raise Refused(f"--{name}={value} leads out of the workspace, and the job sees nothing there")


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
    """The variables that --export names. Only these go to the job: a login
    environment would damage the one that the job's image sets up."""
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
    wanted = re.compile(INPUT.get(tool, INPUT[""]))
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


def prepare(typed, settings, is_dir):
    """Turn what was typed into what to run. "is_dir" says whether the pods
    have a directory."""
    tool, place, notes = typed.tool, typed.place, []
    classes = settings["gpu_classes"]
    parser = options.Parser(tool)
    try:
        line = parser.parse(typed.args)
        if any(name in line for name in ("help", "usage", "version", "autocomplete")):
            return Ready(typed.args, slurm_input(tool, typed.env), "/")
        script, lines = None, []
        if tool == "sbatch" and "wrap" not in line:
            word = str(line.rest_at) if line.rest else "-"
            # Slurm looks for a plain name in the directory of --chdir, then in PATH, then here
            directory = line.get("chdir", "") if line.rest and line.rest[0][:1] not in "./" else ""
            if typed.script is None or (typed.script_word, typed.script_directory) != (word, directory):
                raise NeedScript(word, directory)
            script = typed.script.decode("utf-8", "surrogateescape")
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
        elif name == "wait" and tool == "sbatch":
            found["wait"] = True
        elif name == "extra":
            notes.append("ignoring --extra: PARASOL uses it itself")
        else:
            if name in PATH_OPTIONS:
                found[name] = value
            elif name in ("mem", "mem-per-cpu", "mem-per-gpu"):         # the last of them counts
                found["mem"] = value if name == "mem" else ""
            elif name in GPU_OPTIONS:
                found["gpu"], value = True, gpu_models(name, value, settings["gpu_types"])
            elif name in ("oversubscribe", "exclusive"):               # the last of them counts, as in Slurm
                found["share"] = name == "oversubscribe"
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
    if "chdir" in found:
        place.check("chdir", found["chdir"], place.directory)
    directory = posixpath.join(place.directory, found.get("chdir", ""))
    for name in PATH_OPTIONS[1:]:
        if name in found:
            place.check(name, found[name], directory)
    if not is_dir(directory):
        raise Refused(f"the job's pods do not have the directory {directory}")
    if place.login_root and place.login_root in "\n".join([script or "", line.get("wrap", "")] + line.rest[1:]):
        notes.append(f"{place.login_root} is named in this job, but that path exists only on this machine. In the job the same "
                     f"directory is {place.home}; a relative path works in both")

    variables = exported(found.get("export"), typed.env, notes)
    if "export" not in found and tool == "sbatch" and not place.in_pod:
        active = typed.env.get("VIRTUAL_ENV") or typed.env.get("CONDA_PREFIX")
        if active and not re.search(r"(conda|mamba|source|\.)\s+(\S*/)?activate", script or ""):
            notes.append(f"the environment {active} is active here, but will not be in the job, whose software comes from its "
                         "image. A job that needs it must activate it")
    env.update(carried(variables))

    if not inside:
        marks = {"tok": typed.token, "image": found.get("image"), "course": found.get("course"), "prio": found.get("prio"),
                 "share": 1 if found.get("share") else None}
        if found.get("partition"):
            marks["class"] = gpu_class(found["partition"], classes, notes)
            if marks["class"] and "gpu" not in found:
                notes.append(f"this job asks for no GPU, and will get none on a machine of class {marks['class']}. For one GPU: --gpus=1")
            env["PARASOL_PARTITION"] = found["partition"]
        args.append("--extra=" + " ".join(f"{k}={marks[k]}" for k in MARKS if marks.get(k)))
    if tool != "salloc":
        args.append("--export=ALL")             # of the small environment that is made for it here

    ready = Ready(args, env, place.directory, line.rest, notes=notes, wait="wait" in found, batch=tool == "sbatch")
    if script is not None:
        ready.script = script.encode("utf-8", "surrogateescape")
        ready.script_name = line.rest[0].rsplit("/", 1)[-1] if line.rest else ""
        ready.rest = line.rest[1:]
    return ready
