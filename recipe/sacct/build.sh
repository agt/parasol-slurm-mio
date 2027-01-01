#!/bin/bash
# build.sh SLURM SQLITE TREE : Slurm's sacct with our two plugins, seff, and an answer for sacctmgr and sreport, into a tree of Slurm. build-slurm.sh calls it, with CC and CFLAGS.
#   SLURM    the source, configured and made     SQLITE   its source, with sqlite3.c     TREE   where Slurm was installed
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd) slurm=$(cd "$1" && pwd) sqlite=$(cd "$2" && pwd) tree=$(cd "$3" && pwd)
CC=${CC:-gcc} CFLAGS=${CFLAGS:--O2}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
[[ $sqlite/sqlite3.o -nt $sqlite/sqlite3.c ]] || $CC $CFLAGS -fPIC -DSQLITE_THREADSAFE=0 -DSQLITE_OMIT_LOAD_EXTENSION -DSQLITE_DEFAULT_MEMSTATUS=0 -c "$sqlite/sqlite3.c" -o "$sqlite/sqlite3.o"
flags=(-fPIC -pthread -Wall -Werror=implicit-function-declaration -Werror=incompatible-pointer-types -DHAVE_CONFIG_H -I"$here/mysql" -I"$sqlite" -I"$slurm" -I"$slurm/slurm")
$CC $CFLAGS "${flags[@]}" -c "$here/plugin.c" -o "$work/plugin.o"
$CC $CFLAGS "${flags[@]}" -c "$here/jobs.c" -o "$work/jobs.o"
$CC $CFLAGS "${flags[@]}" -c "$slurm/src/plugins/accounting_storage/mysql/as_mysql_jobacct_process.c" -o "$work/queries.o"
# Nothing of SQLite is to be seen from outside. But slurm_conf has to be, or the plugin has an empty one of its own instead of sacct's
echo '{ global: plugin_*; init; fini; *_storage_p_*; slurm_conf; local: *; };' > "$work/names"
$CC -shared -pthread -Wl,--version-script="$work/names" "$work"/{plugin,jobs,queries}.o "$sqlite/sqlite3.o" -lm -o "$tree/lib/slurm/accounting_storage_sqlite.so"
# What is still missing in it has to be in Slurm's library, or in the system's. Without this check only a user would see it
$CC -shared -pthread -Wl,--no-undefined "$work"/{plugin,jobs,queries}.o "$sqlite/sqlite3.o" -L"$tree/lib/slurm" -lslurmfull -lm -o "$work/check" || { echo "nobody has something that the plugin for sacct wants" >&2; exit 1; }
# The other one writes down the steps of jobs, for slurmstepd and slurmctld
$CC $CFLAGS "${flags[@]}" -c "$here/steps.c" -o "$work/steps.o"
for out in "$work/check" "$tree/lib/slurm/accounting_storage_steps.so"; do
    [[ $out != "$work/check" ]] && of=() || of=(-Wl,--no-undefined -L"$tree/lib/slurm" -lslurmfull)
    $CC -shared -pthread -Wl,--version-script="$work/names" "$work/steps.o" "${of[@]}" -o "$out"
done
# The program itself goes out of the PATH, and in its place comes the script that tells it where the jobs are
[[ $(head -c 2 "$tree/bin/sacct") == "#!" ]] || mv "$tree/bin/sacct" "$tree/lib/slurm/sacct"
install -m 755 "$here/sacct" "$here/seff" "$tree/bin/"
for name in sacctmgr sreport; do install -m 755 "$here/no-accounts" "$tree/bin/$name"; done
mkdir -p "$tree/share/sacct"
"$here/tables.sh" "$slurm" > "$tree/share/sacct/tables.sql"
