#!/bin/bash
# Put everything that slurm-mio needs into the user's workspace, to try it on the
# real cluster before there is an image of the controller, which also brings
# Slurm. The repository has to be checked out in that workspace.
#
#   test/live/install.sh [DIR]     DIR is in the workspace: by default slurm-mio-runtime in its home directory
#       --slurm TREE               copy this Slurm, which recipe/build-slurm.sh has made
#       --build                    build Slurm in a pod, also if DIR has one. Without either option it is built only if DIR has none
#
# It needs only bash, the usual small tools, and kubectl for the build. Call it on dsmlp-login, or in a pod that runs in the workspace. Call it again
# after a change: the head takes the new code when it starts next. Then, on
# dsmlp-login, in a directory of the workspace:  slurm-mio-runtime/client/slurm-mio
#
# DIR gets
#   client/          slurm-mio, with its client.conf and head.json
#   head/  job/      the controller's code, and what runs in the pods of jobs
#   bin/             what starts the controller
#   slurm-.../       Slurm. A new one gets a new name, so a head that runs keeps its own
#   recipe/          for the build, with its output in build.log
#   data/            Slurm's state, key, slurm.conf and logs. The head makes it. It takes the place of ~/private/.slurm-mio
#
# The names of the Kubernetes objects are made from the workspace and DIR, so this
# Slurm has nothing to do with any other of the user. Settings:
#   IMAGE         of the shell and the jobs (default: the one in client/client.conf)
#   HEAD_IMAGE    of the controller: any image with bash and python3 (default: IMAGE)
#   BUILD_IMAGE   for the build: Ubuntu 20.04, and nothing newer
#   COURSE        the workspace, if a pod does not say it
#   WORKSPACES    where this machine shows the workspaces, as in client/slurm-mio (for tests)
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
say() { echo "install.sh: $*" >&2; }
die() { say "error: $*"; exit 1; }

dir="" tree_from="" build=""
while (( $# )); do
    case $1 in
        --slurm)   tree_from=${2:?a directory has to follow $1}; shift ;;
        --build)   build=1 ;;
        -h|--help) sed -n '2,/^set /{/^#/s/^# \{0,1\}//p}' "$0"; exit ;;
        -*)        die "there is no option $1. See --help" ;;
        *)         [[ -z $dir ]] || die "only one directory, please"; dir=$1 ;;
    esac
    shift
done
[[ -z $tree_from || -z $build ]] || die "either --slurm or --build"

# ---------------------------------------------------------------------------
# The workspace: here it is $root, and in every pod it is /home/USER
# ---------------------------------------------------------------------------
user=${PARASOL_TEST_USER:-$(id -un)} root="" workspace=""
WORKSPACES=${WORKSPACES:-'^(/dsmlp/[^/]+/([^/]+)/home/'$user')(/.*)?$'}
for place in "$here" "$(cd "$here" && pwd -P)"; do
    [[ $place =~ $WORKSPACES ]] && { root=${BASH_REMATCH[1]} workspace=${BASH_REMATCH[2]}; break; }
done
if [[ -z $root && -n ${KUBERNETES_SERVICE_HOST:-} ]]; then
    root=$HOME user=${HOME##*/}
    workspace=${COURSE:-$(sed -n 's/^dsmlp\/course="\(.*\)"/\1/p' /etc/podinfo/labels 2> /dev/null || true)}
    [[ -n $workspace ]] || die "this pod does not say in which workspace it runs. Set COURSE"
fi
[[ -n $root ]] || die "$here is not in a workspace. Check the repository out below /dsmlp/.../WORKSPACE/home/$user, or call this in a pod"
root=$(realpath "$root") run=$(realpath -m -- "${dir:-$root/slurm-mio-runtime}")
inside=${run#"$root"/}
[[ $inside != "$run" ]] || die "$run is not in the workspace $workspace, so the pods would not see it. Name a directory below $root"
[[ $inside =~ ^[A-Za-z0-9._/-]+$ ]] || die "$inside: slurm.conf takes only letters, digits and . _ - / in a path"
pods=/home/$user/$inside

umask 077
[[ -e $run/.slurm-mio-runtime || ! -e $run || -z $(ls -A "$run") ]] || die "$run has other files in it. Name a new directory"
mkdir -p "$run/bin"
: > "$run/.slurm-mio-runtime"

# Of its own for each workspace and directory: two heads with one name would take each other's pods for lost ones
slug=$(tr 'A-Z_' 'a-z-' <<< "$workspace" | tr -cd 'a-z0-9-' | cut -c1-16)
cluster=mio-${slug%-}-$(sha256sum <<< "$workspace:$inside" | cut -c1-6)

# Copy $1 to $run/$2, whole or not at all. The old one is moved away, not written over: bash reads a script while it runs
put() {
    rm -rf "${run:?}/${2:?}.new" "${run:?}/${2:?}.old"
    cp -R "$1" "$run/$2.new"
    find "$run/$2.new" -name '*.pyc' -delete
    [[ ! -e $run/$2 ]] || mv "$run/$2" "$run/$2.old"
    mv "$run/$2.new" "$run/$2"
    rm -rf "${run:?}/${2:?}.old"
}

# ---------------------------------------------------------------------------
# Slurm
# ---------------------------------------------------------------------------
whole() { [[ -x $1/sbin/slurmctld && -x $1/sbin/slurmd && -x $1/bin/sbatch && -d $1/lib/slurm ]]; }
k() { kubectl -n "$user" "$@"; }

# The webhook gives the pod the workspace, as it does for the head and the jobs. The tree appears under its name when it is whole.
# No LD_PRELOAD: initenv may set it for the user's name, and the build's check for foreign libraries would find it
build_pod() {
    cat <<P
{"apiVersion": "v1", "kind": "Pod",
 "metadata": {"name": "$pod", "namespace": "$user", "labels": {"dsmlp/user": "$user", "dsmlp/course": "$workspace", "slurm-mio/build": "$cluster"}},
 "spec": {
  "restartPolicy": "Never", "priorityClassName": "normal", "activeDeadlineSeconds": 7200, "enableServiceLinks": false,
  "containers": [{
   "name": "build", "image": "${BUILD_IMAGE:-docker.io/library/ubuntu:20.04}",
   "command": ["/opt/k8s-support/bin/tini", "--", "/opt/k8s-support/bin/initenv-createhomedir.sh", "/bin/bash", "-c",
    "set -e; unset LD_PRELOAD; bash $pods/recipe/build-slurm.sh --work /build/work --out /build/out --jobs 8; new=\$(mktemp -d $pods/$tree.XXXXXX); cp -a /build/out/slurm-$version/. \$new/; mv -T \$new $pods/$tree"],
   "env": [{"name": "USER", "value": "$user"}, {"name": "SHELL", "value": "/bin/bash"}],
   "resources": {"requests": {"cpu": "4", "memory": "4Gi"}, "limits": {"cpu": "8", "memory": "8Gi"}},
   "volumeMounts": [{"name": "build", "mountPath": "/build"}]}],
  "volumes": [{"name": "build", "emptyDir": {}}]}}
P
}

# Set phase, "" if there is no such pod. An answer that does not come is asked for again
look() {
    local i
    for i in 1 2 3 4 5; do phase=$(k get pod "$pod" --ignore-not-found -o 'jsonpath={.status.phase}') && return; sleep 3; done
    die "cannot reach Kubernetes. Call this again: a build that runs goes on"
}

build_slurm() {
    local phase why told="" begin=$SECONDS lines=-1 i
    command -v kubectl > /dev/null || die "there is no kubectl here, and the build needs a pod. Or name a Slurm that is built: --slurm TREE"
    look
    [[ $phase != @(Failed|Succeeded) ]] || { k delete pod "$pod" > /dev/null; phase=""; }
    if [[ -z $phase ]]; then
        build_pod | k create -f - > /dev/null || die "Kubernetes refuses the pod for the build"
        say "building Slurm $version in the pod $pod. It took 8 minutes on 12 CPUs, and this pod has 8"
    else
        say "a build runs already, in the pod $pod"
    fi
    while look; [[ $phase == Pending ]]; do
        why=$(k get pod "$pod" -o 'jsonpath={.status.conditions[?(@.type=="PodScheduled")].message}{.status.containerStatuses[*].state.waiting.reason}' 2> /dev/null) || why=""
        [[ -z $why || $why == "$told" ]] || { say "waiting: $why"; told=$why; }
        (( SECONDS - begin < 900 )) || die "the pod $pod does not start${why:+: $why}. To give up: kubectl delete pod $pod"
        sleep 2
    done
    : > "$run/build.log"
    while look; [[ $phase == Running ]]; do
        k logs -f --tail="$lines" "$pod" 2> /dev/null | tee -a "$run/build.log" >&2 || true
        lines=1
        sleep 1
    done
    # It may have ended before anybody read it
    [[ -s $run/build.log ]] || k logs "$pod" 2> /dev/null | tee "$run/build.log" >&2 || true
    [[ $phase == Succeeded ]] || die "the build ended with: ${phase:-no pod}. See $run/build.log, and: kubectl describe pod $pod"
    # NFS may say for a while that a new directory does not exist
    for (( i = 0; i < 30; i++ )); do ls -U "$run" > /dev/null; whole "$run/$tree" && break; sleep 1; done
    whole "$run/$tree" || die "the build has ended, but $run/$tree is not there. Does the pod see the same workspace?"
    k delete pod "$pod" --wait=false > /dev/null || true
}

version=$(sed -n 's/^SLURM=//p' "$here/recipe/build-slurm.sh")
tree=$(sed -n 's/^SLURM=.*\/\(slurm-[^/]*\)$/\1/p' "$run/client/client.conf" 2> /dev/null || true)       # what is in use
if [[ -n $tree_from ]]; then
    whole "$tree_from" || die "$tree_from is not a whole Slurm: it needs bin, sbin and lib/slurm"
    tree=slurm-copy-$(cat "$tree_from"/sbin/slurm{ctld,d} | sha256sum | cut -c1-8)
    [[ -e $run/$tree ]] || { say "copying $tree_from"; put "$(realpath "$tree_from")" "$tree"; }
elif [[ -n $build || -z $tree ]] || ! whole "$run/$tree"; then
    put "$here/recipe" recipe
    tree=slurm-$version-$(cd "$here/recipe" && cat build-slurm.sh libjwt-base64.h patches/* $(find sacct -type f | sort) | sha256sum | cut -c1-8)
    pod=$cluster-build-${tree##*-}
    whole "$run/$tree" || build_slurm
else
    say "keeping the Slurm in $run/$tree"
fi

# ---------------------------------------------------------------------------
# The code, and what tells it where everything is
# ---------------------------------------------------------------------------
put "$here/head" head
put "$here/job" job
image=${IMAGE:-$(sed -n 's/^IMAGE=//p' "$here/client/client.conf")}

cat > "$run/bin/slurm-mio-head.new" <<H
#!/bin/bash
# Made by test/live/install.sh. It stands for the program of this name in the controller's image
export PYTHONPATH=$pods/head PYTHONDONTWRITEBYTECODE=1 SLURM_MIO_DATA=$pods/data SLURM_MIO_JOB_PREFIX=$cluster
export PATH=/opt/conda/bin:/usr/local/bin:/usr/bin:/bin
exec python3 -m slurm_mio.head
H
chmod 755 "$run/bin/slurm-mio-head.new"
mv "$run/bin/slurm-mio-head.new" "$run/bin/slurm-mio-head"

client=$(mktemp -d)
trap 'rm -rf "${client:?}"' EXIT
cp "$here/client/slurm-mio" "$here/client/slurm-mio-survey" "$here/client/head.json" "$here/job/modules/probe.sh" "$client/"
# What slurm-mio-survey has found stays, and so do the names that somebody has added
for file in site.names site.images; do [[ ! -e $run/client/$file ]] || cp "$run/client/$file" "$client/"; done
cat > "$client/client.conf" <<C
# Made by test/live/install.sh. The paths are those of the pods, but for MANIFEST, which is read where slurm-mio is typed
CLUSTER=$cluster
MANIFEST=\$here/head.json
IMAGE=$image
HEAD_IMAGE=${HEAD_IMAGE:-$image}
SLURM=$pods/$tree
HEAD_COMMAND=$pods/bin/slurm-mio-head
ONLY_WORKSPACE=$workspace
$(grep "^IMAGES=" "$here/client/client.conf")
C
put "$client" client

say "done. On dsmlp-login, in the home directory of the workspace $workspace: $inside/client/slurm-mio"
say "a head that runs now keeps the old code. To close it: $inside/client/slurm-mio --stop"
say "to remove it, first: kubectl -n $user delete jobs,pods,services -l slurm-mio/cluster=$cluster    and then the directory $run"
