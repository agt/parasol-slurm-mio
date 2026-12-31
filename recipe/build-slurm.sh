#!/bin/bash
# build-slurm.sh : fetch, check, patch and build Slurm as one tree that runs on every course image.
#
#   build-slurm.sh --work DIR --out DIR [--stock] [--cache DIR] [--jobs N] [--fetch-only]
#
# Run it on the OLDEST system that the images use (Ubuntu 20.04, glibc 2.31): what is built there also runs on newer ones.
#   as root (in a Dockerfile)      the tools come from apt-get install
#   as an ordinary user (a pod)    the same packages are downloaded with apt, checked by apt, and unpacked with dpkg -x under WORK/sys
# --work   private directory on a local disk, about 3 GB, not NFS. It can be removed afterwards.
# --cache  where the source archives are kept (default WORK/cache). Archives that are there already are not downloaded again.
# --stock  the source as published, without patches/*.patch and SAVE_MAX_WAIT, to look at a new version
# Result:  OUT/slurm-<version>, for the head and for all other pods. It is made for the prefix /opt/slurm-mio/slurm, and also runs from any
#          other place, see README.md.
set -euo pipefail

SLURM=26.11.1
PREFIX=/opt/slurm-mio/slurm
UB=http://archive.ubuntu.com/ubuntu/pool
# name  sha256  URL.  Slurm's sum is the one in https://download.schedmd.com/slurm/SHA256.  Those from Ubuntu are the upstream archives
# ("orig") of Ubuntu 26.04 with the sums of its signed source index.  SQLite's page has SHA3-256 sums: that of the archive was right.  PMIx publishes no sum that can be fetched from github.com itself: the
# archives were compared with the commits 50fee98d (tag v5.0.12) and 3064f7bd (its submodule config/oac).  README.md says how to check again.
SOURCES="
slurm       1f08e84898d7dc37885f029571a7ff0e576e7724dee2d8ca2a41c9dc3ed597b4 https://download.schedmd.com/slurm/slurm-$SLURM.tar.bz2
json-c      f6439962c9622c1f9f4746d5b3daf5e0800c335281b048fab00159f2a29d7daa $UB/main/j/json-c/json-c_0.18+ds.orig.tar.xz
jansson     c739578bf6b764aa0752db9a2fdadcfe921c78f1228c7ec0bb47fa804c55d17b $UB/main/j/jansson/jansson_2.14.orig.tar.gz
libjwt      8d52fceba532317359eca8e920c6186577aed45504f47a9be0a13c70ef8586cc $UB/universe/libj/libjwt/libjwt_1.17.2.orig.tar.xz
openssl     b28c91532a8b65a1f983b4c28b7488174e4a01008e29ce8e69bd789f28bc2a89 $UB/main/o/openssl/openssl_3.5.5.orig.tar.gz
http-parser 467b9e30fd0979ee301065e70f637d525c28193449e1b13fbcb1b1fab3ad224f $UB/main/h/http-parser/http-parser_2.9.4.orig.tar.gz
libevent    92e6de1be9ec176428fd2367677e61ceffc2ee1cb119035037a27d346b0403bb $UB/main/libe/libevent/libevent_2.1.12-stable.orig.tar.gz
hwloc       52e936afb6ebd80f171f763fcf14f7b1f5ce98b125af5dd2f328b873b1fd0dab $UB/universe/h/hwloc/hwloc_2.13.0.orig.tar.bz2
lua         4f18ddae154e793e46eeab727c59ef1c0c0c2b744e7b94219710d76f530629ae $UB/main/l/lua5.4/lua5.4_5.4.8.orig.tar.gz
sqlite      1d9c4569215c99f8e8e1c4a8aa405a89105de45bb1ce010a6bfba9dfa74049e8 https://sqlite.org/2026/sqlite-autoconf-3550000.tar.gz
pmix        3cc7f7ba09bf132fdb0d285dd918edd6a1a748230c70cc4302a31fa0ee3984d2 https://codeload.github.com/openpmix/openpmix/tar.gz/refs/tags/v5.0.12
oac         63ce85f2d5935ba70a94bd92d74cef10af874933a238063155c62a853982fa42 https://codeload.github.com/open-mpi/oac/tar.gz/3064f7bd191b49a5a5554170ef7be4762246b5ee
"
# tools (python3-minimal: PMIx's configure stops without it); the second line is needed only without root: what the first line needs in its own private root although the image has it
PACKAGES="gcc g++ make cmake perl pkg-config patch patchelf bzip2 xz-utils curl ca-certificates autoconf automake libtool m4 flex libc6-dev python3-minimal"
PACKAGES_SYS="libc6 libgcc-s1 libcrypt1 libstdc++6 perl-base binutils"

here=$(cd "$(dirname "$0")" && pwd); W= OUT= STOCK= CACHE= J=$(nproc) FETCH=0
while (( $# )); do case $1 in
  --work) W=$2 ;; --out) OUT=$2 ;; --stock) STOCK=1; shift; continue ;; --cache) CACHE=$2 ;; --jobs) J=$2 ;; --fetch-only) FETCH=1; shift; continue ;;
  *) sed -n '2,15p' "$0" >&2; exit 2 ;; esac; shift 2; done
[[ -n $W && -n $OUT ]] || { sed -n '2,15p' "$0" >&2; exit 2; }
mkdir -p "$W/log" "$OUT"; W=$(cd "$W" && pwd); OUT=$(cd "$OUT" && pwd); CACHE=${CACHE:-$W/cache}; mkdir -p "$CACHE"
umask 022
say() { echo "[$(date -u +%T) +${SECONDS}s] $*"; }
# run NAME COMMAND... : output to a log, its end on the screen if it fails
run() { local n=$1 rc; shift; set +e; ( set -e; "$@" ) >"$W/log/$n.log" 2>&1; rc=$?; set -e      # not "cmd || ...": that would switch off set -e inside
  (( rc == 0 )) || { echo "FAILED: $n rc=$rc (log: $W/log/$n.log)" >&2; tail -40 "$W/log/$n.log" >&2; exit 1; }; }

# --- 1. tools ---------------------------------------------------------------------------------------------------------------------
SYSFLAG= CACERT=()
tools_root() { export DEBIAN_FRONTEND=noninteractive; apt-get update; apt-get install -y --no-install-recommends $PACKAGES; }
tools_user() {
  local S=$W/sys A=$W/apt f d
  if [[ ! -e $S/.done ]]; then
    mkdir -p "$S" "$A/lists/partial" "$A/cache/archives/partial" "$W/tmp"
    local apt=(apt-get -o Dir::State::lists="$A/lists" -o Dir::Cache="$A/cache" -o Debug::NoLocking=1 -o APT::Sandbox::User= -o Dir::State::status=/var/lib/dpkg/status)
    TMPDIR=$W/tmp "${apt[@]}" update
    TMPDIR=$W/tmp "${apt[@]}" -y --download-only --no-install-recommends --reinstall install $PACKAGES $PACKAGES_SYS
    for f in "$A"/cache/archives/*.deb; do dpkg -x "$f" "$S"; done
    # autoconf, automake and libtool are scripts with their own paths written into them
    grep -rlIE '/usr/(share/(autoconf|automake|aclocal|libtool)|bin/(auto|m4))' "$S"/usr/bin "$S"/usr/share/{autoconf,libtool} "$S"/usr/share/{automake,aclocal}-* |
      xargs sed -i -E "s#/usr/(share/(autoconf|automake|aclocal|libtool)|bin/(auto|m4))#$S/usr/\1#g"
    # what ca-certificates does when it is installed
    cat "$S"/usr/share/ca-certificates/mozilla/*.crt > "$S/ca.crt"
    # names that the alternatives system makes
    for d in awk:mawk automake:automake-1.16 aclocal:aclocal-1.16 lex:flex; do [[ -e $S/usr/bin/${d%%:*} || ! -e $S/usr/bin/${d#*:} ]] || ln -s "${d#*:}" "$S/usr/bin/${d%%:*}"; done
    # the libraries of these tools, without the C library: that one must match the image's loader
    mkdir -p "$S/run"
    for f in "$S"/usr/lib/x86_64-linux-gnu/*{.so.*,-system.so} "$S"/lib/x86_64-linux-gnu/*.so.*; do
      case ${f##*/} in libc[.-]*|libm[.-]*|libmvec*|libdl[.-]*|libpthread*|librt[.-]*|libresolv*|libnsl*|libnss_*|libutil*|libanl*|libBroken*|libthread_db*|ld-*|libcrypt.*) ;; *) ln -sf "$f" "$S/run/" ;; esac; done
    touch "$S/.done"
  fi
  export PATH=$S/usr/bin:$S/bin:$PATH LD_LIBRARY_PATH=$S/run
  export PERL5LIB=$S/usr/lib/x86_64-linux-gnu/perl/5.30:$S/usr/share/perl/5.30:$S/usr/share/perl5 PKG_CONFIG_LIBDIR=$S/none M4=$S/usr/bin/m4
  SYSFLAG=--sysroot=$S; CACERT=(--cacert "$S/ca.crt")
}
if (( $(id -u) == 0 )); then say "tools: apt-get install"; run tools tools_root; export PKG_CONFIG_LIBDIR=$W/none; else say "tools: unpack packages in $W/sys"; run tools tools_user; tools_user; fi
D=$W/dep$PREFIX/deps      # the libraries that the tree carries, during the build
export CC="gcc $SYSFLAG -Wl,-rpath-link,$D/lib" CXX="g++ $SYSFLAG"
say "tools ready: $(gcc --version | head -1); $(ldd --version | head -1)"

# --- 2. sources -------------------------------------------------------------------------------------------------------------------
mkdir -p "$W/src"
while read -r name sum url; do [[ -n $name ]] || continue; f=$CACHE/$name-${url##*/}
  [[ -e $f ]] || { say "fetch $url"; curl -fsS --retry 3 "${CACERT[@]}" -o "$f.part" "$url"; mv "$f.part" "$f"; }
  echo "$sum  $f" | sha256sum -c --quiet - || { echo "wrong checksum: $f" >&2; exit 1; }
done <<<"$SOURCES"
say "sources: all checksums right"
(( FETCH )) && exit 0
# unpack NAME : into WORK/src/NAME, without the archive's own top directory
unpack() { local f; f=$(awk -v n="$1" '$1==n {sub(".*/","",$3); print n "-" $3}' <<<"$SOURCES"); rm -rf "$W/src/$1"; mkdir -p "$W/src/$1"; tar xf "$CACHE/$f" -C "$W/src/$1" --strip-components=1; cd "$W/src/$1"; }

# --- 3. the libraries that the tree carries ------------------------------------------------------------------------------------------
# Everything is built in and for PREFIX/deps but put into WORK/dep. No build path ends up in the files (-ffile-prefix-map).
export CFLAGS="-O2 -pipe -ffile-prefix-map=$W=." CXXFLAGS="-O2 -pipe -ffile-prefix-map=$W=."
cm() { cmake -DCMAKE_INSTALL_PREFIX=$PREFIX/deps -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_BUILD_TYPE=None -DCMAKE_C_COMPILER=gcc -DCMAKE_C_FLAGS="$SYSFLAG $CFLAGS" \
       -DCMAKE_PREFIX_PATH="$D" -DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF "$@" .. && make -j"$J" VERBOSE=1 && make install DESTDIR="$W/dep"; }
dep_jsonc()    { unpack json-c; mkdir -p b; cd b; cm -DBUILD_STATIC_LIBS=OFF -DBUILD_APPS=OFF -DBUILD_TESTING=OFF -DDISABLE_EXTRA_LIBS=ON; }
dep_jansson()  { unpack jansson; mkdir -p b; cd b; cm -DJANSSON_BUILD_SHARED_LIBS=ON -DJANSSON_BUILD_DOCS=OFF -DJANSSON_WITHOUT_TESTS=ON -DJANSSON_EXAMPLES=OFF; }
# OpenSSL goes into libjwt as a static part: images have libcrypto 1.1, 3.0 or a conda one, and none of them should matter. Slurm uses it
# only to sign and check its own tokens. no-atexit: what Slurm does by itself (common/openssl_helper.c) when it can see a libcrypto.
# nodelete, as for a shared libcrypto: OpenSSL leaves a clean-up function with every thread that used it. Without it slurmd dies of SIGSEGV when it
# unloads its auth plugin at the end (seen every time after a job step).
dep_openssl()  { unpack openssl; ./Configure linux-x86_64 --prefix=$PREFIX/deps --libdir=lib --openssldir=/nonexistent no-shared no-module no-dso no-engine no-apps no-docs no-tests \
                   no-legacy no-atexit no-autoload-config no-async no-ui-console no-quic no-comp no-cms no-cmp no-ts no-ocsp no-ct no-srp no-psk no-rc2 no-rc4 no-rc5 no-idea no-seed \
                   no-camellia no-aria no-sm2 no-sm3 no-sm4 no-bf no-cast no-des no-mdc2 no-md4 no-rmd160 no-whirlpool no-blake2 no-ml-dsa no-ml-kem no-slh-dsa no-dtls no-gost -fPIC $SYSFLAG $CFLAGS
                 make -j"$J" build_generated; make -j"$J" libcrypto.a; mkdir -p "$W/ossl/lib"; cp libcrypto.a "$W/ossl/lib/"; cp -r include "$W/ossl/"; }
dep_libjwt()   { unpack libjwt; : > config.h; cp "$here/libjwt-base64.h" libjwt/base64.h; gcc $SYSFLAG $CFLAGS -fPIC -shared -Wl,-soname,libjwt.so.2 -Wl,--exclude-libs,libcrypto.a -Wl,-z,defs -Wl,-z,nodelete -DHAVE_OPENSSL -D_GNU_SOURCE -I. -Iinclude -Ilibjwt -I"$D/include" -I"$W/ossl/include" \
                   -o libjwt.so.2 libjwt/jwt.c libjwt/jwt-openssl.c -L"$D/lib" -ljansson "$W/ossl/lib/libcrypto.a" -lpthread
                 install -D -m 755 libjwt.so.2 "$D/lib/libjwt.so.2"; ln -sf libjwt.so.2 "$D/lib/libjwt.so"; install -D -m 644 include/jwt.h "$D/include/jwt.h"; }
dep_http()     { unpack http-parser; make library CC="$CC" CFLAGS="$CFLAGS"; install -D -m 755 libhttp_parser.so.2.9.4 "$D/lib/libhttp_parser.so.2.9"
                 ln -sf libhttp_parser.so.2.9 "$D/lib/libhttp_parser.so"; install -D -m 644 http_parser.h "$D/include/http_parser.h"; }
dep_libevent() { unpack libevent; ./configure --prefix=$PREFIX/deps --disable-static --disable-openssl --disable-samples --disable-libevent-regress --disable-debug-mode; make -j"$J"; make install DESTDIR="$W/dep"; }
dep_hwloc()    { unpack hwloc; ./configure --prefix=$PREFIX/deps --disable-static --disable-cairo --disable-libxml2 --disable-pci --disable-opencl --disable-cuda --disable-nvml --disable-rsmi \
                   --disable-levelzero --disable-gl --disable-libudev --disable-plugins --disable-readme --disable-doxygen; make -j"$J"; make install DESTDIR="$W/dep"; }
dep_pmix()     { unpack pmix; tar xf "$CACHE"/oac-* -C config/oac --strip-components=1; ./autogen.pl; ./configure --prefix=$PREFIX/deps --disable-static --with-libevent="$D" --with-hwloc="$D" --without-munge --without-zlib --without-tests-examples --disable-man-pages \
                   --disable-python-bindings; make -j"$J"; make install DESTDIR="$W/dep"; }
# Slurm opens it by this name when it reads job_submit.lua (src/lua/slurm_lua.c)
dep_lua()      { unpack lua; make -C src -j"$J" liblua.a CC="$CC" MYCFLAGS="$CFLAGS -fPIC -DLUA_USE_LINUX"; $CC -shared -Wl,-soname,liblua5.4.so.0 -Wl,-z,defs -o liblua5.4.so.0 -Wl,--whole-archive src/liblua.a -Wl,--no-whole-archive -lm -ldl
                 install -D -m 755 liblua5.4.so.0 "$D/lib/liblua5.4.so.0"; ln -sf liblua5.4.so.0 "$D/lib/liblua5.4.so"; install -m 644 src/{lua.h,luaconf.h,lualib.h,lauxlib.h,lua.hpp} "$D/include/"; }
# libtool writes the final path into .la files; during the build the libraries are elsewhere
nola() { rm -f "$D"/lib/*.la "$D"/lib/pmix/*.la; }
for d in jsonc jansson openssl libjwt http libevent hwloc lua pmix; do
  [[ -e $W/dep/.$d ]] && continue
  say "library: $d"; run "dep-$d" "dep_$d"; nola; touch "$W/dep/.$d"; done

# --- 4. Slurm -----------------------------------------------------------------------------------------------------------------------
# SAVE_MAX_WAIT: slurmctld waits up to 5 s before it writes a change to StateSaveLocation. A crash in between loses accepted commands, and a job that
# had just started runs again. PARASOL has one small slurmctld for each user: write at once
slurm_configure() { unpack slurm; [[ -n $STOCK ]] || { export CPPFLAGS=-DSAVE_MAX_WAIT=0; for p in "$here"/patches/*.patch; do patch -p1 --fuzz=0 < "$p"; done; }
    lua_CFLAGS="-I$D/include" lua_LIBS="-L$D/lib -llua5.4" ./configure --prefix=$PREFIX --sysconfdir=$PREFIX/etc --disable-static --disable-dependency-tracking --disable-debug \
    --with-json="$D" --with-jwt="$D" --with-libhttp-parser="$D" --with-pmix="$D" --without-llhttp-parser --without-munge --without-hwloc --without-yaml --without-nvml --without-rsmi --without-oneapi \
    --without-ucx --without-ofed --without-hdf5 --without-freeipmi --without-rdkafka --without-s2n --without-libcurl --without-readline --without-bpf --enable-cgroupv2=no --disable-slurmrestd --disable-sview --disable-pam; }
# finish NAME : WORK/stage-NAME -> OUT/NAME : only what runs, stripped, independent of the place, checked
finish() {
  local st=$W/stage-$1$PREFIX T=$OUT/$1 f b r bad=0
  mkdir -p "$st/deps/lib"; cp -P "$D"/lib/{libjson-c.so.5*,libjansson.so.4*,libjwt.so.2,libhttp_parser.so.2.9,libevent_core-2.1.so.7*,libevent_pthreads-2.1.so.7*,libhwloc.so.15*,libpmix.so.2*,liblua5.4.so.0} "$st/deps/lib/"
  [[ -d $D/share/pmix ]] && mkdir -p "$st/deps/share" && cp -r "$D/share/pmix" "$st/deps/share/"          # PMIx's message texts
  rm -rf "$st/include" "$st/share" "$st"/lib/*.la "$st"/lib/slurm/*.la "$st"/lib/pkgconfig "$st"/lib/perl* "$st"/etc
  # not of use here: the database daemon, the runtime for OCI containers, sources for a debugger, the library behind libpmi (which is not built), the development link
  rm -rf "$st"/sbin/slurmdbd "$st"/bin/scrun "$st"/lib/slurm/{src,libslurm_pmi.so} "$st"/lib/libslurm.so
  unpack sqlite; bash "$here/sacct/build.sh" "$W/src/slurm" "$W/src/sqlite" "$st"         # Slurm's sacct on the file of jobs that the head writes, and seff
  while IFS= read -r f; do [[ $(head -c4 "$f" | tail -c3) == ELF ]] || continue
    strip --strip-unneeded "$f"
    case ${f#"$st/"} in bin/*|sbin/*) r='$ORIGIN/../lib/slurm' ;; lib/slurm/*) r='$ORIGIN:$ORIGIN/../../deps/lib' ;; lib/*) r='$ORIGIN/slurm' ;; *) r='$ORIGIN' ;; esac
    patchelf --force-rpath --set-rpath "$r" "$f"          # DT_RPATH, not DT_RUNPATH: it comes before LD_LIBRARY_PATH, which images with conda or CUDA set
  done < <(find "$st" -type f)
  mkdir -p "$st/share/doc"; cp "$W/src/lua/doc/readme.html" "$st/share/doc/lua.readme.html"; for f in slurm json-c jansson libjwt openssl http-parser libevent hwloc pmix; do for b in COPYING DISCLAIMER LICENSE LICENSE.txt LICENSE.OpenSSL LICENSE-MIT; do
    [[ -e $W/src/$f/$b ]] && cp "$W/src/$f/$b" "$st/share/doc/$f.$b"; done; done
  { echo "Slurm $SLURM, $([[ -n $STOCK ]] && echo stock || echo "patched, SAVE_MAX_WAIT=0")"; echo "built for $PREFIX on $(. /etc/os-release; echo "$PRETTY_NAME"), $(ldd --version | head -1), $(gcc --version | head -1), $(date -u +%FT%TZ)"
    echo "sources (name sha256 URL):"; sed '/^$/d; s/^/  /' <<<"$SOURCES"; if [[ -z $STOCK ]]; then echo "patches (sha256 name):"; (cd "$here/patches" && sha256sum *.patch | sed 's/^/  /'); else echo "patches: none"; fi
    echo "The sources above, the patches, sacct/ and build-slurm.sh are the complete source of this tree."; } > "$st/BUILD-INFO"
  echo "SQLite is in the public domain: https://sqlite.org/copyright.html" > "$st/share/doc/sqlite.LICENSE"
  [[ -n $STOCK ]] || cp -r "$here/patches" "$st/share/doc/slurm.patches"
  # checks: every library found inside the tree or in glibc, and no path of the build
  while IFS= read -r f; do [[ $(head -c4 "$f" | tail -c3) == ELF ]] || continue
    r=$(env -u LD_LIBRARY_PATH ldd "$f" 2>&1 | grep -vE "linux-vdso|/lib64/ld-linux|statically linked|=> (/usr)?/lib/x86_64-linux-gnu/(libc|libm|libdl|libpthread|librt|libresolv|libutil)\.so\.[0-9]+ |=> $st/|=> $W/stage-") || true
    [[ -z $r ]] || { echo "not self-contained: ${f#"$st/"}: $r"; bad=1; }
    grep -qF "$W" "$f" && echo "note: contains the build path: ${f#"$st/"}"
  done < <(find "$st" -type f)
  echo "highest glibc symbol version: $(find "$st" -type f \( -name '*.so*' -o -path '*bin/*' \) -print0 | xargs -0 objdump -T 2>/dev/null | grep -oE 'GLIBC_[0-9.]+' | sort -uV | tail -1)"
  (( bad )) && return 1
  rm -rf "$T.new" "$T"; cp -a "$st" "$T.new"; mv "$T.new" "$T"
}
build() { local name=$1; say "slurm: make ($name)"; run "slurm-make-$name" make -C "$W/src/slurm/src" -j"$J"
  rm -rf "$W/stage-$name"; run "slurm-install-$name" make -C "$W/src/slurm/src" install DESTDIR="$W/stage-$name"
  run "slurm-finish-$name" finish "$name"; grep -E "^note|^highest" "$W/log/slurm-finish-$name.log" || true
  say "$name: $(du -s --apparent-size -BK "$OUT/$name" | cut -f1) in $(find "$OUT/$name" -type f | wc -l) files -> $OUT/$name"; }
say "slurm: configure"; run slurm-configure slurm_configure
build "slurm-$SLURM"
say "done"
