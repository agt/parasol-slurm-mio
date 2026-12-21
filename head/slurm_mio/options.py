"""Read the options of Slurm's commands the way these do.

Every option that Slurm has is known here, whether or not PARASOL supports it.
Only by knowing which ones take a value can one tell where the options end and
the script or command begins.
"""
from .option_table import TABLE

# PARASOL's own, and --container, which Slurm adds from a plugin
OURS = (
    ("course", "", "value", ("sbatch", "salloc", "srun")),
    ("image", "", "value", ("sbatch", "salloc", "srun")),
    ("container", "", "value", ("sbatch", "salloc", "srun")),
)


class OptionError(Exception):
    """An option that Slurm does not have, or one that lacks its value."""


class Options:
    """The options of one command line: (name, value) in the order typed.

    A value is None where the option was given without one. "at" has, for each
    option, the place of its first word among the arguments. "rest" holds the
    script or command and its arguments, "rest_at" the place of the first.
    """

    def __init__(self):
        self.given = []
        self.at = []
        self.rest = []
        self.rest_at = 0

    def add(self, name, value, at=-1):
        self.given.append((name, value))
        self.at.append(at)

    def __contains__(self, name):
        return any(n == name for n, _ in self.given)

    def get(self, name, default=None):
        """The last value given for an option, "" if it was given without one."""
        for n, v in reversed(self.given):
            if n == name:
                return "" if v is None else v
        return default


class Parser:
    def __init__(self, tool):
        self.long, self.short = {}, {}
        for name, letter, takes, tools in TABLE + OURS:
            if tool in tools:
                self.long[name] = takes
                if letter:
                    self.short[letter] = name

    def find_long(self, typed):
        """The full name. It may be shortened while only one option fits."""
        if typed in self.long:
            return typed
        found = sorted(n for n in self.long if n.startswith(typed)) if typed else []
        if len(found) == 1:
            return found[0]
        if found:
            raise OptionError(f"option '--{typed}' is ambiguous; it could be " + ", ".join("--" + n for n in found))
        raise OptionError(f"unrecognized option '--{typed}'")

    def parse(self, args, mixed=False):
        """"mixed": options may also stand after the other words, as with squeue and scancel."""
        out, i, others = Options(), 0, []
        while i < len(args):
            arg, at = args[i], i
            if arg == "--":
                i += 1
                break
            if arg.startswith("--"):
                typed, equals, value = arg[2:].partition("=")
                name = self.find_long(typed)
                takes, i = self.long[name], i + 1
                if equals and takes == "nothing":
                    raise OptionError(f"option '--{name}' doesn't take a value")
                if not equals:
                    value = None
                    if takes == "value":
                        if i == len(args):
                            raise OptionError(f"option '--{name}' needs a value")
                        value, i = args[i], i + 1
                out.add(name, value, at)
            elif arg.startswith("-") and arg != "-":        # one or more letters: -v, -N2, -N 2, -vN2
                letters, i = arg[1:], i + 1
                while letters:
                    if letters[0] not in self.short:
                        raise OptionError(f"unrecognized option '-{letters[0]}'")
                    name, letters, value = self.short[letters[0]], letters[1:], None
                    if self.long[name] != "nothing" and letters:
                        value, letters = letters, ""
                    elif self.long[name] == "value":
                        if i == len(args):
                            raise OptionError(f"option '{arg}' needs a value")
                        value, i = args[i], i + 1
                    out.add(name, value, at)
            elif mixed:
                others.append(arg)
                i += 1
            else:
                break
        out.rest, out.rest_at = others + list(args[i:]), i
        return out


def script_lines(text):
    """The #SBATCH lines as Slurm reads them: pairs of line number (from 0) and
    words, up to the first line that is neither empty nor a comment."""
    found = []
    for number, line in enumerate(text.split("\n")):
        if line.startswith("#SBATCH"):
            found.append((number, split_line(line[len("#SBATCH"):])))
        elif line.strip() and not line.lstrip().startswith("#"):
            break
    return found


def split_line(line):
    """The words of one #SBATCH line, as get_argument() in Slurm's
    src/sbatch/opt.c finds them: quotes group, a backslash escapes everywhere,
    and a # ends the line, also inside a word."""
    words, word, quote, i = [], None, "", 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            i += 1
            word = (word or "") + line[i]
        elif quote:
            if c == quote:
                quote = ""
            else:
                word += c
        elif c in "\"'":
            quote, word = c, word or ""
        elif c == "#":
            break
        elif c.isspace():
            if word is not None:
                words.append(word)
                word = None
        else:
            word = (word or "") + c
        i += 1
    if quote:
        raise OptionError(f"a {quote} without a second one in: #SBATCH{line}")
    if word is not None:
        words.append(word)
    return words


def join_line(words):
    """The inverse of split_line: one #SBATCH line."""
    return "#SBATCH " + " ".join("".join("\\" + c if c in "\\\"'# \t" else c for c in w) for w in words)


def spell(name, value):
    """One option as a single word."""
    return f"--{name}" if value is None else f"--{name}={value}"
