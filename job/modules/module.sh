#!/bin/bash -p
# What "module" does here. There are no modules: a pod has the software of its image, always and all of it. But scripts from other
# clusters load modules, and each cluster has names of its own. So "module load NAME" looks whether the image has what the name means:
#   - if it has, there is nothing to do. When the script asks for another version, a note says which one is here
#   - if not, it says so with the images that have it, and fails, as it does elsewhere
# With PARASOL_MODULES=off it looks at nothing: all that a script calls succeeds without a word
#
# bash-env.sh calls it as "module.sh module ARG..." or "module.sh ml ARG...". It says everything on stderr, as Lmod does. What it
# prints on stdout is for the shell that called it: the variables to set.
# What the image has is in /tmp/slurm/image (probe.sh). What other images have is in /tmp/slurm/modules/images: those that the user's jobs
# have run in, and in .site what the site has found out about its own (client/slurm-mio-survey). That is only ever a hint
here=/tmp/slurm/modules
shopt -s nullglob extglob
set -f                      # a pattern in the list of names is not one for files
export LC_ALL=C

say() { echo "module: $*" >&2; }
quiet=""
note() { [[ -n $quiet ]] || say "note: $*"; }

# ---------------------------------------------------------------------------
# What images have
# ---------------------------------------------------------------------------
declare -A has=()       # "KIND NAME" -> its version, perhaps empty. Of the image that is looked at

# Read the facts of the next image from stdin. Sets image. False if there is no whole one
read_image() {
    local kind name version
    has=() image=""
    while read -r kind name version; do
        case $kind in
            image)  has=() image=$name ;;
            end)    return 0 ;;
            command|python|library|mpi) has[$kind $name]=$version ;;
        esac
    done
    return 1
}

this_image() {
    [[ -r /tmp/slurm/image ]] || /bin/bash -p $here/probe.sh --keep
    read_image 2> /dev/null < /tmp/slurm/image || { say "error: cannot find out what this image has"; exit 1; }
    image=${PARASOL_IMAGE:-$image}
}

# Call $1 for each other image that we know of. The user's own look counts more than the site's
other_images() {
    local file seen=" ${PARASOL_IMAGE:-} "
    set +f
    local files=("$here"/images/* "$here"/images/.site)
    set -f
    for file in "${files[@]}"; do
        [[ -r $file ]] || continue
        while read_image; do
            [[ $seen != *" $image "* ]] || continue
            seen+="$image "
            "$1"
        done < "$file"
    done
}

# ---------------------------------------------------------------------------
# What names mean
# ---------------------------------------------------------------------------
# The user's own lines come first, then the site's, then ours. The first line that fits counts, so each can add to the next and override it.
# my-names leads to ~/.slurm-mio-names in the personal home, and the client has put the site's lines before what it knows about images
patterns=() needs_of=() words_of=() advice_of=() wrong=()
read_names() {
    if [[ -r $here/my-names ]]; then take_names "~/private/.slurm-mio-names" < $here/my-names; fi
    if [[ -r $here/images/.site ]]; then take_names "site.names, which the owners of this system have made" < <(sed -n 's/^names //p' $here/images/.site); fi
    take_names "names" < $here/names
    (( ! ${#wrong[@]} )) || note "${#wrong[@]} lines in the lists of names are wrong. To see them: module names"
}

take_names() {                  # $1 is what to call the file, if a line in it is wrong
    local a b c d number=0 kinds='(command|python|library|mpi):[^ :+]+'
    while IFS='|' read -r a b c d || [[ -n $a ]]; do
        number=$(( number + 1 ))
        a=${a%$'\r'} b=${b%$'\r'} c=${c%$'\r'} d=${d%$'\r'}
        [[ $a != *([[:space:]])?(\#*) ]] || continue
        if ! [[ $b =~ ^[[:space:]]*(nothing|folder|$kinds([ +]$kinds)*)[[:space:]]*$ ]]; then
            wrong+=("line $number of $1 is left out: \"$a${b:+|$b}\". It has to be NAMES | NEEDS, such as: samtools* | command:samtools")
            continue
        fi
        patterns+=("${a,,}") needs_of+=("$b") words_of+=("$c") advice_of+=("${d#"${d%%[! ]*}"}")
    done
}

# Sets line to the first one with a pattern for one of the arguments. "folder" as the first argument looks only at the first parts of names,
# and without it they do not count
find_line() {
    local i pattern name list folder=""
    line=""
    [[ $1 != folder ]] || { folder=1; shift; }
    for (( i = 0; i < ${#patterns[@]}; i++ )); do
        case ${needs_of[i]} in
            *folder*)   [[ -n $folder ]] || continue ;;
            *nothing*)  ;;                                  # StdEnv/2020, but also StdEnv/python/3.8
            *)          [[ -z $folder ]] || continue ;;
        esac
        read -ra list <<< "${patterns[i]}"
        for pattern in "${list[@]}"; do for name in "$@"; do [[ $name != $pattern ]] || { line=$i; return 0; }; done; done
    done
    return 1
}

# Take a name such as "bio/samtools/1.9-foss-2018b" or "cuda11.2" apart. Sets base, asked (the version, if it is one that can be compared),
# and needs, words and advice from the list of names. For a name that is not in the list, needs is what it may be itself
understand() {
    local name=${1,,} rest part line short
    needs="" words="" advice="" asked="" base="" own=""
    name=${name//[^a-z0-9.\/_+-]/} name=${name%[-_]x86_64}
    while name=${name#/}; [[ $name == */* ]]; do
        part=${name%%/*} rest=${name#*/}
        [[ $rest != ?(v)[0-9]* && -n $rest ]] && find_line folder "$part" || break
        name=$rest
    done
    base=${name%%/*} rest=${name#*/}
    [[ $name == */* ]] || rest=""
    [[ $rest =~ ^v?([0-9]+(\.[0-9]+)*)([-_/+].*)?$ ]] && asked=${BASH_REMATCH[1]}
    # openmpi_4.1 and gcc-9.3.0-gcc-4.8.5-pqn7o2k
    short=${base%%[-_]?(v)[0-9]*}
    if [[ -n $short && $short != "$base" ]]; then
        [[ ${base#"$short"} =~ ^[-_]v?([0-9]+(\.[0-9]+)*)([-_].*)?$ ]] && asked=${asked:-${BASH_REMATCH[1]}}
        base=$short
    fi
    # A number at the end can be the version, as in cuda11.2. But hdf5 and bowtie2 are names in themselves
    if ! find_line "$base/$asked" "$base" && itself "$base" && ! met && [[ $base =~ ^(.*[a-z])([0-9.]+)$ ]]; then
        short=${BASH_REMATCH[1]} part=${BASH_REMATCH[2]}
        if find_line "$short/$part" "$short" || { itself "$short"; met; }; then base=$short asked=${asked:-$part}; else itself "$base"; fi
    fi
    [[ -z $line ]] || own="" needs=${needs_of[line]} words=${words_of[line]} advice=${advice_of[line]}
}
# What a name is that is in no line
itself() { needs="command:$1 python:${1//[_.]/-} library:$1 library:${1#lib} command:${1^^}" own=1; }

# Does the image that is looked at have what the needs say? Sets what, version and instead, if it is not what was meant but does in its place
met() {
    local choice need kind name key all count=0
    what="" version="" instead=""
    for choice in $needs; do
        all=1 what="" version=""
        for need in ${choice//+/ }; do
            kind=${need%%:*} name=${need#*:} key=""
            if [[ $kind == nothing ]]; then return 0
            elif [[ $name != *[*?[]* ]]; then
                [[ -z ${has[$kind $name]+there} ]] || key="$kind $name"
            else
                for key in "${!has[@]}" ""; do [[ $key != "$kind "$name ]] || break; done
            fi
            [[ -n $key ]] || { all=""; break; }
            what+="${what:+ and }${key#* }${has[$key]:+ ${has[$key]}}"
            [[ -n $version ]] || version=${has[$key]}
        done
        [[ -z $all ]] || { [[ $count == 0 || -n $own ]] || instead=1; return 0; }
        count=$(( count + 1 ))
    done
    return 1
}

# Is the version $1 what "$2" asks for? As far as both say something: 3.8 fits 3.8.12
same_version() {
    local a b i
    IFS=. read -ra a <<< "$1"; IFS=. read -ra b <<< "$2"
    for (( i = 0; i < ${#a[@]} && i < ${#b[@]}; i++ )); do [[ ${a[i]} == "${b[i]}" ]] || return 1; done
}

# ---------------------------------------------------------------------------
# The commands
# ---------------------------------------------------------------------------
IFS=: read -ra loaded <<< "${LOADEDMODULES:-}"

put_variable() { printf 'export %s=%q\n' "$1" "$2"; }

forget() {                      # $1, with or without its version
    local m keep=()
    for m in "${loaded[@]}"; do [[ $m == "$1" || $m == "$1"/* ]] || keep+=("$m"); done
    loaded=("${keep[@]}")
}

set_variables() {
    local word name program
    for word in $words; do
        [[ $word == *=* ]] || continue
        name=${word%%=*}
        [[ -z ${!name:-} ]] && program=$(type -P "${word#*=}") && program=$(readlink -f "$program") && put_variable "$name" "$(dirname "$(dirname "$program")")"
    done
}

others=()
is_there() { ! met || [[ $what == "" ]] || others+=("$image has $what"); }

load() {
    local name rc=0
    for name in "$@"; do
        [[ $name != -* ]] || continue
        understand "$name"
        if met; then
            if [[ -n $instead ]]; then note "$name: this image has $what in its place"
            elif [[ -n $asked && -n $version && $words != *any-version* ]] && ! same_version "$version" "$asked"; then
                note "$name: this image has $what$([[ ${version%%.*} == "${asked%%.*}" ]] || echo ". That is another major version")"
            fi
            set_variables
            forget "$name"; loaded+=("$name")
            continue
        fi
        rc=1
        [[ -z $quiet ]] || continue
        say "error: $name: this image does not have it (${image:-?})"
        [[ -z $advice ]] || say "$advice"
        others=()
        ( other_images is_there; (( ${#others[@]} )) || exit
          printf 'module: %s\n' "${others[@]:0:3}" >&2
          say "to run the job in one of these images: sbatch --container=IMAGE" ) || say "no other image is known here that has it. If the job does not need it, take the line out, or turn this off: module help"
    done
    return $rc
}

show() {                        # one line for a name: what it is in the image that is looked at
    met && printf '  %-28s %s\n' "$1" "${what:-nothing to do}${instead:+, in its place}" >&2
}

avail() {
    local i list name
    echo "This image has (${image:-?}):" >&2
    if (( $# )); then
        for name in "$@"; do understand "$name"; show "$name" || echo "  $name: no. For other images: module spider $name" >&2; done
        return 0
    fi
    own=""
    for (( i = 0; i < ${#patterns[@]}; i++ )); do
        needs=${needs_of[i]}
        [[ $needs != *@(folder|nothing)* ]] || continue
        read -ra list <<< "${patterns[i]//[*]/}"
        [[ ${list[0]} != */* && ${list[0]} != "" ]] || continue
        met && [[ -z $instead ]] && { [[ ${words_of[i]} != *any-version* ]] || version=""; echo "  ${list[0]}${version:+/$version}"; } >&2
    done
    echo "and all other programs, Python packages and libraries in it: module avail NAME. For other images: module spider NAME" >&2
}

one_other() { needs=$wanted; ! met || { printf '  %-50s %s\n' "$image" "${what:-nothing to do}" >&2; found=0; }; }
list_image() { echo "  $image" >&2; }

spider() {
    local found=1 wanted
    if (( ! $# )); then
        echo "Images that are known here:" >&2
        list_image; other_images list_image
        echo "Which of them has something: module spider NAME. To look into another: module probe IMAGE" >&2
        return
    fi
    understand "$1"
    wanted=$needs
    echo "$1:" >&2
    one_other; other_images one_other
    (( ! found )) || say "no image that is known here has it. To look into another: module probe IMAGE"
    return $found
}

# Each pod of a job looks into its image and keeps what it finds. So a small job is all that is needed
probe() {
    local one rc=0
    (( $# )) || { say "error: which image? module probe IMAGE"; return 1; }
    [[ -z ${SLURM_JOB_ID:-} ]] || { say "error: only in the shell of slurm-mio, and not in a job"; return 1; }
    for one in "$@"; do
        srun -J probe -N 1 -n 1 -c 1 --mem=1G -t 10 --container="$one" /bin/bash -p $here/module.sh module avail >&2 || { say "error: could not look into $one"; rc=1; }
    done
    return $rc
}

names() {
    cat >&2 <<U
What names mean is in three lists. The first line that fits counts:
  ~/private/.slurm-mio-names    your own, if you make it. In your personal home directory it is ~/.slurm-mio-names
  site.names                    from the owners of this system
  $here/names      for all. Its first lines say how to write one
A line that takes MyTool/1.2 for the program mytool, and one for a name that needs nothing:
  mytool* | command:mytool
  ourlab-setup | nothing

U
    if [[ -r $here/my-names ]]; then echo "Your own:" >&2; cat $here/my-names >&2; fi
    if [[ -r $here/images/.site ]]; then echo "Of this system:" >&2; sed -n 's/^names //p' $here/images/.site >&2; fi
}

usage() {
    cat >&2 <<U
There are no modules here: a job has the software of its image. "module load NAME" looks whether that has what other clusters call NAME.
  module load NAME...      succeed if the image has it, whatever the version. Else say which images have it, and fail
  module avail [NAME]      what this image has
  module spider [NAME]     which images have it, of those that are known here
  module probe IMAGE...    look into another image, with a small job
  module names             what the names mean, and how to add to that or change it
  module list, unload, purge, swap, try-load, is-loaded, is-avail: as elsewhere
For the software of another image: sbatch --container=IMAGE
To turn this off, so that "module load" and the like do nothing and always succeed: export PARASOL_MODULES=off, in the script
or before sbatch. For good, also with --export=NONE: the line "* | nothing" in ~/private/.slurm-mio-names
U
}

main() {
    local how=$1 command m word rc=0; shift
    while [[ ${1:-} == @(-t|--terse|-q|--quiet|-s|--silent|-f|--force|-l|--long|-D|-w|--width=*|--no-pager|--redirect|--ignore_cache|-i|--ignore-cache) ]]; do
        [[ $1 != @(-q|--quiet|-s|--silent) ]] || quiet=1
        shift
    done
    command=${1:-}
    if [[ $how == ml ]]; then
        case $command in
            "")     command=list ;;
            load|add|try-load|try-add|swap|switch|unload|rm|del|remove|delete|purge|reset|restore|save|update|refresh|list|avail|av|spider|key|keyword|search|show|display|whatis|help|use|unuse|is-loaded|is-avail|probe|names|-h|--help|--version|-v) shift ;;
            *)      # "ml NAME -OTHER"
                    for m in "$@"; do [[ $m != -* ]] || forget "${m#-}"; done
                    command=load ;;
        esac
    else
        shift
    fi
    # A script goes on as if all were there. Only who asks what there is still gets an answer
    if [[ ${PARASOL_MODULES:-} == @(off|OFF|no|0|false) && $command != @(""|help|-h|--help|-H|-\?|avail|av|show|display|whatis|spider|key|keyword|search|names|probe) ]]; then return 0; fi
    case $command in
        ""|help|-h|--help|-H|-\?)    usage ;;
        --version|-v|-V|--v)         say "a stand-in from slurm-mio, and neither Lmod nor Environment Modules" ;;
        load|add)                    this_image; read_names; load "$@"; rc=$?; changed=1 ;;
        try-load|try-add)            quiet=1; this_image; read_names; load "$@"; changed=1 ;;
        swap|switch)                 (( $# < 2 )) || { forget "$1"; shift; }
                                     this_image; read_names; load "$@"; rc=$?; changed=1 ;;
        unload|rm|del|delete|remove) for m in "$@"; do forget "$m"; done; changed=1 ;;
        purge|reset|restore|clear)   loaded=(); changed=1 ;;
        list)                        if (( ${#loaded[@]} )); then echo "Loaded, which changes nothing here:" >&2; printf '  %s\n' "${loaded[@]}" >&2; else echo "No modules loaded" >&2; fi ;;
        is-loaded)                   for m in "$@"; do rc=1; for word in "${loaded[@]}"; do [[ $word != "$m" && $word != "$m"/* ]] || rc=0; done; (( ! rc )) || break; done ;;
        is-avail)                    this_image; read_names; for m in "$@"; do understand "$m"; met || { rc=1; break; }; done ;;
        avail|av)                    this_image; read_names; avail "$@" ;;
        show|display|whatis)         this_image; read_names; avail "$@" ;;
        spider|key|keyword|search)   this_image; read_names; spider "$@"; rc=$? ;;
        use)                         (( ! $# )) || note "module use: module files are not read here. Set in the script what they would set" ;;
        unuse|update|refresh|save|savelist|saverm|source|initadd|initprepend|config) ;;
        names)                       quiet=1; read_names; names; for m in "${wrong[@]}"; do say "error: $m"; rc=1; done ;;
        probe)                       probe "$@"; rc=$? ;;
        *)                           say "error: there is no \"module $command\" here. See: module help"; rc=1 ;;
    esac
    if [[ -n $changed ]]; then
        m=$(IFS=:; echo "${loaded[*]}")
        [[ $m == "${LOADEDMODULES:-}" ]] || put_variable LOADEDMODULES "$m"
    fi
    return $rc
}

changed="" own=""
main "$@"
