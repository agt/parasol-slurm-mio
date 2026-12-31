#!/bin/bash
# tables.sh SLURM : the tables that sacct's queries read, in the words of SQLite, from the source of Slurm itself. So with a new version they fit by themselves.
# head/slurm_mio/records.py makes them. "@" stands for the name of the cluster, with which the names of most of them begin.
set -euo pipefail
source=$1/src/plugins/accounting_storage/mysql/accounting_storage_mysql.c
for table in assoc event job job_env job_script kv resv step suspend tres; do
    prefix=@_; [[ $table != tres ]] || prefix=
    # A line there is: { "exit_code", "int unsigned default 0 not null" },
    # As MySQL does, a column that must have a value but has no default gets 0 or an empty text
    sed -nE "/storage_field_t ${table}_table_fields\[\] = \{/,/NULL, *NULL/ s/^[[:space:]]*\{ *\"([a-z_0-9]+)\", *\"([^\"]*)\".*/\1 \2/p" "$source" |
        awk -v name="$prefix${table}_table" '
            { column = $1; $1 = ""; type = $2 ~ /int/ ? "integer" : $2 ~ /double/ ? "real" : "text"
              value = match($0, /[dD][eE][fF][aA][uU][lL][tT] +[^ ]+/) ? substr($0, RSTART + 8, RLENGTH - 8) : $0 !~ /not null/ ? "null" : type == "text" ? "\047\047" : "0"
              lines = lines (lines ? ",\n" : "") "    \"" column "\" " type " default " value }
            END { if (!lines) { print "no table " name > "/dev/stderr"; exit 1 }
                  print "create table \"" name "\" (\n" lines "\n);" }'
done
