#!/bin/bash
# libs.sh DIR: is there all that Blender needs in this image? What is missing comes from the packages of the image's own Ubuntu, into DIR/lib, without root.
# To be called in a job with the image of the film
set -uo pipefail
dir=$(cd "$1" && pwd)
missing() { LD_LIBRARY_PATH=$dir/lib ldd "$dir/blender/blender" | awk '/not found/ { print $1 }' | sort -u; }
if [[ -n $(missing) ]]; then
    echo "missing in this image:" $(missing)
    work=$(mktemp -d); cd "$work" || exit 1; mkdir -p state/lists/partial cache/archives/partial "$dir/lib"
    apt="-o Dir::State=$work/state -o Dir::State::status=/var/lib/dpkg/status -o Dir::Cache=$work/cache -o Debug::NoLocking=1"
    apt-get $apt -qq update
    apt-get $apt -qq download libx11-6 libxext6 libxrender1 libxxf86vm1 libxfixes3 libxi6 libxkbcommon0 libsm6 libice6 libgl1 libglx0 libglvnd0 libegl1 libxcb1 libxau6 libxdmcp6 libbsd0 libmd0
    for p in *.deb; do dpkg -x "$p" x; done
    find x -name '*.so*' -exec cp -P {} "$dir/lib/" \;
fi
[[ -z $(missing) ]] || { echo "still missing:" $(missing); exit 1; }
LD_LIBRARY_PATH=$dir/lib "$dir/blender/blender" -b --version | head -1
