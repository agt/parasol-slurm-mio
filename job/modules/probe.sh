#!/bin/bash -p
# What this image has, one fact in each line:
#   command NAME [VERSION]    a program in the PATH. Only a few are asked for their version
#   python NAME VERSION       a Python package
#   library NAME [VERSION]    what a compiler can link with, or what pkg-config knows
#   mpi KIND [VERSION]        openmpi, intel, mpich or mvapich
#   end                       the last line. Without it something is missing
# It looks at what is there, and starts only the few programs below. So it says what the image has, and not whether that works.
#
#   probe.sh            print it. client/slurm-mio-survey runs it so, in any image, where nothing of ours is but this text
#   probe.sh --keep     keep it for module.sh: as /tmp/slurm/image for this pod, and in the user's own collection for the others
export LC_ALL=C
shopt -s nullglob extglob

print() {
    local d f n v p out dirs
    declare -A seen=() version=() libs=()
    IFS=: read -ra dirs <<< "$PATH"
    for d in "${dirs[@]}"; do
        [[ $d != /tmp/slurm/* ]] || continue
        for f in "$d"/*; do n=${f##*/}; [[ -f $f && -x $f && $n != *[[:space:]]* ]] && seen[$n]=1; done
    done
    # The programs to start, all at once: some take a second when the machine has not read them before
    while read -r n v; do
        [[ $n == version ]] && version[${v%% *}]=${v#* }
        [[ $n == mpi ]] && echo "mpi $v"
    done < <(
        first() {               # NAME ARG...: the first number that looks like a version. Some say it on stderr
            [[ -n ${seen[$1]:-} ]] && out=$(timeout 10 "$@" 2>&1 < /dev/null) && [[ $out =~ [0-9]+(\.[0-9]+)+ ]] && echo "version $1 ${BASH_REMATCH[0]}"
        }
        for n in gcc g++ gfortran; do first $n -dumpfullversion & done
        for n in python3 python python2 R julia cmake conda micromamba clang apptainer perl git; do first $n --version & done
        first java -version &
        first ffmpeg -version &
        { [[ -n ${seen[nvcc]:-} ]] && out=$(timeout 10 nvcc --version < /dev/null) && [[ $out =~ release\ ([0-9.]+[0-9]) ]] && echo "version nvcc ${BASH_REMATCH[1]}"; } &
        # mpirun is there under this name in all of them
        { [[ -n ${seen[mpirun]:-} ]] && out=$(timeout 10 mpirun --version 2>&1 < /dev/null)
          case $out in *"Open MPI"*|*OpenRTE*) n=openmpi ;; *Intel*) n=intel ;; *[Mm][Vv][Aa][Pp][Ii][Cc][Hh]*) n=mvapich ;; *HYDRA*) n=mpich ;; *) n="" ;; esac
          [[ $out =~ [0-9]+(\.[0-9]+)+ ]]; [[ -z $n ]] || echo "mpi $n ${BASH_REMATCH[0]:-}"; } &
        wait
    )
    for n in "${!seen[@]}"; do echo "command $n${version[$n]:+ ${version[$n]}}"; done
    for p in python3 python; do
        [[ -n ${seen[$p]:-} ]] || continue
        # -I: nothing from the user's own directory. The packages are read here, because asking Python for them takes ten times as long
        while IFS= read -r d; do
            for f in "$d"/*.dist-info "$d"/*.egg-info; do
                f=${f##*/} f=${f%.*-info} n=${f%%-*} v=${f#"$n"} v=${v#-}
                n=${n,,}; echo "python ${n//[_.]/-} ${v%%-*}"
            done
        done < <(timeout 10 "$p" -I -c 'import sys; print(*[p for p in sys.path if p.endswith("-packages")], sep="\n")' 2> /dev/null < /dev/null)
        break
    done
    for d in /usr/lib/x86_64-linux-gnu /usr/lib64 /usr/lib /usr/local/lib ${CONDA_DIR:+"$CONDA_DIR/lib"}; do
        for f in "$d"/lib*.so; do f=${f##*/lib}; f=${f%.so}; [[ $f == *[[:space:]]* ]] || libs[$f]=""; done
    done
    for d in /usr/lib/x86_64-linux-gnu/pkgconfig /usr/lib64/pkgconfig /usr/lib/pkgconfig /usr/share/pkgconfig /usr/local/lib/pkgconfig ${CONDA_DIR:+"$CONDA_DIR/lib/pkgconfig"}; do
        for f in "$d"/*.pc; do
            v=""
            while read -r n p _; do [[ $n == Version: ]] && { [[ $p == [0-9]* ]] && v=$p; break; }; done < "$f" 2> /dev/null
            f=${f##*/} f=${f%.pc}
            [[ $f == *[[:space:]]* ]] || libs[$f]=$v
        done
    done
    for n in "${!libs[@]}"; do echo "library $n${libs[$n]:+ ${libs[$n]}}"; done
}

if [[ ${1:-} != --keep ]]; then
    print | sort -u
    echo end
    exit
fi

# Whole or not at all, and /tmp/slurm/image last, because module.sh takes it as the sign that all is done
new=/tmp/slurm/image.$$ image=${PARASOL_IMAGE:-} there=/tmp/slurm/modules/images
{ echo "image ${image:-?}"; /bin/bash -p "$0"; } > "$new" 2> /dev/null || { rm -f "$new"; exit 1; }
if [[ -n $image && -d $there ]]; then
    file=$there/${image//[^A-Za-z0-9.:@_-]/_}
    [[ -r $file && $(< "$file") == "$(< "$new")" ]] ||
        { cat "$new" > "$there/.new.${HOSTNAME:-x}.$$" && mv -f "$there/.new.${HOSTNAME:-x}.$$" "$file"; } 2> /dev/null
fi
mv -f "$new" /tmp/slurm/image
