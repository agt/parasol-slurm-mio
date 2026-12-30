#!/bin/bash
# recipe/client.sh IMAGE FILE.tar.gz: packs client/ for the login node, with IMAGE as HEAD_IMAGE in its client.conf.
# GitHub does this for each tag (.github/workflows/docker.yml). It unpacks into the directory slurm-mio.
set -euo pipefail
image=${1:?which image?} file=${2:?which file?} here=$(cd "$(dirname "$0")/.." && pwd)
[[ $image =~ ^[a-z0-9./:@_A-Z-]+$ ]] || { echo "this is no name of an image: $image" >&2; exit 1; }
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cp -r "$here/client" "$work/slurm-mio"
cp "$here/LICENSE" "$here/job/modules/probe.sh" "$work/slurm-mio/"        # slurm-mio-survey runs probe.sh in the images
rm -f "$work"/slurm-mio/site.*          # of the one who tries this working copy
sed -i "s|@HEAD_IMAGE@|$image|" "$work/slurm-mio/client.conf"
grep -qxF "HEAD_IMAGE=$image" "$work/slurm-mio/client.conf" || { echo "client.conf has no @HEAD_IMAGE@ to fill in" >&2; exit 1; }
tar -czf "$file" --owner=0 --group=0 -C "$work" slurm-mio
