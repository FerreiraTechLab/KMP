#!/bin/sh
# Builds the aarch64 libtheoradec.so.1 that PortMaster's LÖVE 11.5 needs.
# Firmwares with libtheora 1.2 (AmberELEC since 2026-09) only ship
# libtheoradec.so.2. Debian's own binary is not used because it needs libcairo.
set -eu

repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/kmp-theora.XXXXXX")
trap 'rm -rf "$work"' EXIT HUP INT TERM

curl -sSfL https://downloads.xiph.org/releases/theora/libtheora-1.1.1.tar.xz -o "$work/theora.tar.xz"
curl -sSfL https://downloads.xiph.org/releases/ogg/libogg-1.3.5.tar.xz -o "$work/ogg.tar.xz"
(
  cd "$work"
  sha256sum -c - <<'SUMS'
f36da409947aa2b3dcc6af0a8c2e3144bc19db2ed547d64e9171c59c66561c61  theora.tar.xz
c4d91be36fc8e54deae7575241e03f4211eb102afb3fc0775fbbc1b740016705  ogg.tar.xz
SUMS
)

cat > "$work/build.sh" <<'BUILD'
set -e
apt-get update -qq
apt-get install -y -qq --no-install-recommends gcc-aarch64-linux-gnu \
  libc6-dev-arm64-cross make xz-utils file autotools-dev >/dev/null 2>&1
mkdir /tmp/ogg /tmp/theora
tar xf /w/ogg.tar.xz -C /tmp/ogg --strip-components=1
tar xf /w/theora.tar.xz -C /tmp/theora --strip-components=1
cd /tmp/ogg
./configure --host=aarch64-linux-gnu --prefix=/tmp/inst --disable-shared CFLAGS="-O2 -fPIC" >/dev/null
make -s install >/dev/null 2>&1
cd /tmp/theora
cp /usr/share/misc/config.* .
./configure --host=aarch64-linux-gnu --with-ogg=/tmp/inst --disable-oggtest \
  --disable-vorbistest --disable-sdltest --disable-examples --disable-spec \
  --disable-encode --disable-static CFLAGS="-O2" >/dev/null 2>&1
make -C lib >/dev/null 2>&1
aarch64-linux-gnu-strip --strip-unneeded "$(readlink -f lib/.libs/libtheoradec.so.1)"
cp "$(readlink -f lib/.libs/libtheoradec.so.1)" /w/libtheoradec.so.1
BUILD
podman run --rm --platform linux/amd64 -v "$work:/w:Z" \
  docker.io/library/debian:bookworm-slim sh /w/build.sh

file "$work/libtheoradec.so.1" | grep -q 'ARM aarch64'
install -m 644 "$work/libtheoradec.so.1" "$repo_dir/KMP/libs.aarch64/libtheoradec.so.1"
sha256sum "$repo_dir/KMP/libs.aarch64/libtheoradec.so.1"
