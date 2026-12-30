#!/bin/bash
# build.sh SLURM SQLITE TREE : Slurm's sacct with our plugin, and seff, into a tree of Slurm. build-slurm.sh calls it, with CC and CFLAGS.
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
$CC -shared -pthread -Wl,--version-script="$work/names" "$work"/*.o "$sqlite/sqlite3.o" -lm -o "$tree/lib/slurm/accounting_storage_sqlite.so"
# What is still missing in it has to be in sacct itself or in its library. Without this check only a user would see it
missing=$(comm -23 <(nm -D --undefined-only "$tree/lib/slurm/accounting_storage_sqlite.so" | awk '$1 == "U" && $2 !~ /@/ {print $2}' | sort -u) \
                   <(nm -D --defined-only "$tree/lib/slurm/libslurmfull.so" | awk '{print $3}' | sort -u))
[[ -z $missing ]] || { echo "nobody has what the plugin for sacct wants: $missing" >&2; exit 1; }
# The program itself goes out of the PATH, and in its place comes the script that tells it where the jobs are
[[ $(head -c 2 "$tree/bin/sacct") == "#!" ]] || mv "$tree/bin/sacct" "$tree/lib/slurm/sacct"
install -m 755 "$here/sacct" "$here/seff" "$tree/bin/"
mkdir -p "$tree/share/sacct"
"$here/tables.sh" "$slurm" > "$tree/share/sacct/tables.sql"
