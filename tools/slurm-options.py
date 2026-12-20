#!/usr/bin/env -S python3 -I
"""Print head/dsmlp_slurm/option_table.py from the source of a Slurm release.

    tools/slurm-options.py /path/to/slurm-26.11.1 > head/dsmlp_slurm/option_table.py

Run it for each new version and read the difference: a new option may need a
decision in submit.py.
"""
import pathlib
import re
import sys

source = pathlib.Path(sys.argv[1])
text = re.sub(r"/\*.*?\*/", "", (source / "src/common/slurm_opt.c").read_text(), flags=re.S)
version = re.search(r"^\s*Version:\s*(\S+)", (source / "META").read_text(), re.M).group(1)
TAKES = {"no_argument": "nothing", "optional_argument": "maybe", "required_argument": "value"}
SETTERS = {"set_func_sbatch": ("sbatch",), "set_func_salloc": ("salloc",), "set_func_srun": ("srun",),
           "set_func": ("sbatch", "salloc", "srun")}

rows = []
for body in re.findall(r"static slurm_cli_opt_t slurm_opt_\w+ = \{(.*?)\n\};", text, re.S):
    field = dict(re.findall(r"\.(\w+) = ([^\n]*?),?\s*\n", body + "\n"))
    name = field.get("name", "").strip('"')
    if name in ("", "NULL") or name.startswith("_"):
        continue        # set by the environment only, or getopt's own "?"
    letter = field["val"].strip("'") if field["val"].startswith("'") else ""
    tools = tuple(t for setter, names in SETTERS.items() if setter in field for t in names)
    if tools:
        rows.append((name, letter, TAKES[field.get("has_arg", "no_argument")], tools))

# The other commands, each with a getopt table of its own
KINDS = {"0": "nothing", "1": "value", "2": "maybe", **TAKES}
others = {}
for tool, file in (("squeue", "opts.c"), ("sinfo", "opts.c"), ("scancel", "opt.c"), ("scontrol", "scontrol.c")):
    code = re.sub(r"/\*.*?\*/", "", (source / "src" / tool / file).read_text(), flags=re.S)
    table = re.search(r"struct option long_options\[\] = \{(.*?)\n\s*\};", code, re.S).group(1)
    for name, takes, value in re.findall(r'\{\s*"([\w-]+)",\s*(\w+),\s*0,\s*([^}]+?)\s*\}', table):
        others.setdefault((name, value.strip("'") if value.startswith("'") else "", KINDS[takes]), []).append(tool)
rows += [(*row, tuple(tools)) for row, tools in others.items()]

print(f'"""The options of the commands of Slurm {version}. Made by tools/slurm-options.py; do not edit."""\n')
print("# name, letter, takes (nothing, maybe, value), commands\nTABLE = (")
for row in sorted(rows):
    print(f"    {row!r},")
print(")")
