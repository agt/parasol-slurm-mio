#!/bin/bash
# Make the packages of the client, for the login node: a Debian package and a zip file, with the same files in them.
# The files come from client.sh, which fills the image in. It needs only bash, the usual small tools, dpkg-deb and zip.
# The workflow .github/workflows/docker.yml puts both into the release of each tag.
#
#   recipe/build-client.sh --image IMAGE:TAG [--version VERSION] [--out DIR]
#       --image      the image of the controller that the client is to start: the one of the same build
#       --version    of the packages. By default the tag of that image
#       --out        where they go (default: dist)
#
# The Debian package puts everything below /opt/slurm-mio, one link into /usr/share/man, so that "man slurm-mio" finds the
# page, and the licence into /usr/share/doc. It does not change anybody's PATH. In the zip file the same files are below slurm-mio-client-VERSION, and it works from any place
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
die() { echo "build-client.sh: error: $*" >&2; exit 1; }

image="" version="" out=dist
while (( $# )); do
    case $1 in
        --image)   image=${2:?an image has to follow $1}; shift ;;
        --version) version=${2:?a version has to follow $1}; shift ;;
        --out)     out=${2:?a directory has to follow $1}; shift ;;
        -h|--help) sed -n '2,/^set /{/^#/s/^# \{0,1\}//p}' "$0"; exit ;;
        *)         die "$1 is not known. See --help" ;;
    esac
    shift
done
for tool in dpkg-deb zip; do command -v $tool > /dev/null || die "there is no $tool here"; done

[[ -n $image ]] || die "which image is the client to start? --image IMAGE:TAG"
[[ $image =~ ^[A-Za-z0-9._:/-]+:([A-Za-z0-9_][A-Za-z0-9._-]*)$ ]] || die "\"$image\" is not an image with a tag, such as ghcr.io/agt/slurm-head:26.11.1"
version=${version:-${BASH_REMATCH[1]}}
[[ $version =~ ^[0-9][A-Za-z0-9.+-]*$ ]] || die "\"$version\" cannot be the version of a package: it has to begin with a digit, and to have only letters, digits and . + -"
# For dpkg, 26.11.1-rc3 would be newer than 26.11.1. What comes after a "~" is older
debian=$(sed -E 's/([0-9])[-.]?(rc|beta|alpha)/\1~\2/' <<< "$version")

work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
umask 022
name=slurm-mio-client tree=$work/deb/opt/slurm-mio
mkdir -p "$tree/client" "$tree/share/man/man1" "$work/deb/usr/share/man/man1" "$work/deb/usr/share/doc/$name" "$work/deb/DEBIAN" "$work/zip" "$out"
out=$(cd "$out" && pwd)

"$here/recipe/client.sh" "$image" "$work/client.tar.gz"
tar -xzf "$work/client.tar.gz" -C "$work"
install -m 755 "$work/slurm-mio/slurm-mio" "$work/slurm-mio/slurm-mio-survey" "$work/slurm-mio/probe.sh" "$tree/client/"
install -m 644 "$work/slurm-mio/head.json" "$work/slurm-mio/client.conf" "$tree/client/"
install -m 644 "$work/slurm-mio/LICENSE" "$tree/"
gzip -9n < "$work/slurm-mio/slurm-mio.1" > "$tree/share/man/man1/slurm-mio.1.gz"

# man-db looks at each new file below /usr/share/man by itself, but at none below /opt
ln -s /opt/slurm-mio/share/man/man1/slurm-mio.1.gz "$work/deb/usr/share/man/man1/slurm-mio.1.gz"
# Where Debian wants the licence of each package
{ printf 'Source: https://github.com/agt/parasol-slurm-mio\n\n'; cat "$tree/LICENSE"; } > "$work/deb/usr/share/doc/$name/copyright"
# client.conf is no conffile on purpose: dpkg would keep an old one that somebody has changed, with the image of an old build
cat > "$work/deb/DEBIAN/control" <<C
Package: $name
Version: $debian
Architecture: all
Section: utils
Priority: optional
Maintainer: PARASOL <parasol@ucsd.edu>
Installed-Size: $(du -sk --apparent-size "$work/deb/opt" | cut -f1)
Suggests: kubectl
Homepage: https://github.com/agt/parasol-slurm-mio
Description: Slurm of one's own for each user of PARASOL (client)
 slurm-mio starts a small Slurm cluster in the user's Kubernetes namespace, and
 opens a shell in it, where the user types real Slurm commands.
 .
 It needs kubectl, from this system or from elsewhere. The program is
 /opt/slurm-mio/client/slurm-mio, and this package puts it on nobody's PATH.
 Settings of the site belong in site.conf, beside it, and what names of modules
 mean there in site.names. slurm-mio-survey makes site.images.
C

# Debian before version 12 cannot read zstd, which is what dpkg-deb of Ubuntu takes by default
deb=$out/$name-$version.deb zip=$out/$name-$version.zip
dpkg-deb --root-owner-group -Zxz --build "$work/deb" "$deb" > /dev/null
cp -R "$tree" "$work/zip/$name-$version"
rm -f "$zip"
(cd "$work/zip" && zip -qrX "$zip" "$name-$version")
printf '%s\n' "$deb" "$zip"
