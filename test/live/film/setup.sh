#!/bin/bash
# setup.sh DIR: Blender, ffmpeg and the scripts of the film in DIR, a directory in your home. Nothing needs root. Calling it again changes only the scripts
set -euo pipefail
dir=$(mkdir -p "$1" && cd "$1" && pwd) here=$(cd "$(dirname "$0")" && pwd)
version=5.2.6
mkdir -p "$dir"/{bin,rocks,a,b,log,poster}
cp "$here"/*.py "$here"/*.sh "$dir/bin/"
[[ -e $dir/film.conf ]] || cp "$here/film.conf" "$dir/"
if [[ ! -x $dir/blender/blender ]]; then
    cd "$dir"
    curl -fsSO "https://download.blender.org/release/Blender${version%.*}/blender-$version-linux-x64.tar.xz"
    curl -fsS "https://download.blender.org/release/Blender${version%.*}/blender-$version.sha256" | grep linux-x64.tar.xz | sha256sum -c
    rm -rf blender.new && mkdir blender.new && tar -xf "blender-$version-linux-x64.tar.xz" -C blender.new --strip-components=1
    rm "blender-$version-linux-x64.tar.xz" && mv blender.new blender
fi
python=$(ls "$dir"/blender/*/python/bin/python3* | head -1)
[[ -d $dir/ffmpeg ]] || "$python" -m pip install -q --no-warn-script-location --target "$dir/ffmpeg" imageio-ffmpeg
ln -sfn "$python" "$dir/bin/python"
echo "ready: $dir. Its size is in $dir/film.conf"
