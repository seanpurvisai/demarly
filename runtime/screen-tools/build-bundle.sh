#!/bin/sh
# Build Demarly's offline "screen tools" bundle for managed agent VMs (Ubuntu 24.04, amd64):
#   OUT_DIR/demarly-screen-tools-noble-amd64.tar.gz and OUT_DIR/demarly-screen-tools-noble-amd64.sha256
#
# Managed VMs can only reach the model provider, so apt cannot download anything there. This script
# runs in an `ubuntu:24.04` build stage of the API image and packs:
#   repo/    x11vnc and websockify with every dependency a minimal Ubuntu 24.04 lacks, as a flat
#            apt repository (Packages + Release) that install.sh installs with no network access;
#   novnc/   noVNC's static web client from Ubuntu's `novnc` package (its Node/Python helpers and
#            their dependencies are not needed: websockify serves the files);
#   install.sh and MANIFEST (package and version list).
# The archive is deterministic for a given set of .debs: sorted entries, fixed mtimes, `gzip -n`.
set -eu
out=${1:?usage: build-bundle.sh OUT_DIR}
here=$(cd "$(dirname "$0")" && pwd)
name=demarly-screen-tools-noble-amd64

. /etc/os-release
if [ "${VERSION_CODENAME:-}" != noble ] || [ "$(dpkg --print-architecture)" != amd64 ]; then
  echo "build this on ubuntu:24.04 (amd64)" >&2
  exit 64
fi
export DEBIAN_FRONTEND=noninteractive LC_ALL=C

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bundle="$work/bundle"
mkdir -p "$bundle/repo" "$bundle/novnc" "$work/archives/partial" "$work/novnc-deb"
chown -R _apt "$work/archives" "$work/novnc-deb"  # apt downloads as _apt
chmod 0755 "$work"

apt-get -qq update
# Resolve against a minimal Ubuntu: everything missing here is downloaded, nothing is installed.
apt-get -qq -y --no-install-recommends --download-only \
  -o "Dir::Cache::Archives=$work/archives" install x11vnc websockify
(cd "$work/novnc-deb" && apt-get -qq download novnc)

# Stable file names (no epochs or URL escapes) and a flat repository index.
for deb in "$work"/archives/*.deb; do
  package=$(dpkg-deb -f "$deb" Package)
  arch=$(dpkg-deb -f "$deb" Architecture)
  target="$bundle/repo/${package}_${arch}.deb"
  [ ! -e "$target" ] || { echo "duplicate package $package" >&2; exit 65; }
  cp "$deb" "$target"
done
(
  cd "$bundle/repo"
  for deb in $(ls -1 -- *.deb | sort); do
    dpkg-deb -f "$deb"
    echo "Filename: ./$deb"
    echo "Size: $(stat -c %s "$deb")"
    echo "SHA256: $(sha256sum "$deb" | cut -d ' ' -f 1)"
    echo
  done > Packages
  {
    echo "Origin: Demarly"
    echo "Label: Demarly screen tools"
    echo "Suite: demarly-screen-tools"
    echo "Codename: demarly-screen-tools"
    echo "Architectures: amd64 all"
    echo "SHA256:"
    echo " $(sha256sum Packages | cut -d ' ' -f 1) $(stat -c %s Packages) Packages"
  } > Release
)

dpkg-deb -x "$work"/novnc-deb/novnc_*.deb "$work/novnc-root"
mkdir -p "$bundle/novnc/doc"
# Dereference links inside the tree (vnc_auto.html -> vnc_lite.html); a link out of it fails here.
cp -RL "$work/novnc-root/usr/share/novnc" "$bundle/novnc/share"
cp "$work/novnc-root/usr/share/doc/novnc/copyright" "$bundle/novnc/doc/copyright"
[ -f "$bundle/novnc/share/core/rfb.js" ] || { echo "novnc has no core/rfb.js" >&2; exit 65; }
if [ -n "$(find "$bundle/novnc" -type l)" ]; then
  echo "novnc contains symlinks" >&2
  find "$bundle/novnc" -type l >&2
  exit 65
fi

cp "$here/install.sh" "$bundle/install.sh"
{
  for deb in "$bundle"/repo/*.deb; do
    echo "$(dpkg-deb -f "$deb" Package) $(dpkg-deb -f "$deb" Version)"
  done
  echo "novnc $(dpkg-deb -f "$work"/novnc-deb/novnc_*.deb Version) (static files only)"
} | sort > "$bundle/MANIFEST"

mkdir -p "$out"
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --format=gnu \
  --mode=u+rw,go+r,go-w -C "$bundle" -cf - . | gzip -9 -n > "$out/$name.tar.gz"
digest=$(sha256sum "$out/$name.tar.gz" | cut -d ' ' -f 1)
echo "$digest  $name.tar.gz" > "$out/$name.sha256"
echo "$name.tar.gz $(stat -c %s "$out/$name.tar.gz") bytes $digest"
