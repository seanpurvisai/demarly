#!/bin/sh
# Install Demarly's screen tools (x11vnc, websockify, noVNC) from this extracted bundle, as root,
# with no network access. Built by build-bundle.sh. Safe to run again: installed tools are kept.
#
# apt reads only this bundle's flat repository (own source list, lists and archive directories),
# so the VM's sources, lists and caches are untouched, nothing is downloaded, and packages the VM
# already has at the same or a newer version are not reinstalled or downgraded.
set -eu
here=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" -eq 0 ] || { echo "install.sh must run as root" >&2; exit 77; }
. /etc/os-release
if [ "${VERSION_CODENAME:-}" != noble ] || [ "$(dpkg --print-architecture)" != amd64 ]; then
  echo "the screen tools bundle is for Ubuntu 24.04 (amd64)" >&2
  exit 78
fi
export DEBIAN_FRONTEND=noninteractive LC_ALL=C

if ! command -v x11vnc >/dev/null 2>&1 || ! command -v websockify >/dev/null 2>&1; then
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  mkdir -p "$work/lists/partial" "$work/parts" "$work/archives/partial"
  echo "deb [trusted=yes] file:$here/repo ./" > "$work/sources.list"
  set -- \
    -o "Dir::Etc::SourceList=$work/sources.list" -o "Dir::Etc::SourceParts=$work/parts" \
    -o "Dir::State::Lists=$work/lists" -o "Dir::Cache::Archives=$work/archives" \
    -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache= -o Acquire::Languages=none \
    -o APT::Sandbox::User=root -o APT::Get::List-Cleanup=false -o DPkg::Lock::Timeout=120
  # Finish a previous run that was cut off mid-way, as apt would ask before installing.
  dpkg --configure -a >/dev/null 2>&1 || true
  apt-get "$@" -qq update
  apt-get "$@" -qq -y --no-install-recommends install x11vnc websockify
fi

if [ ! -f /usr/share/novnc/core/rfb.js ]; then
  install -d -m 0755 /usr/share/novnc /usr/share/doc/novnc
  cp -R "$here/novnc/share/." /usr/share/novnc/
  chmod -R u+rwX,go+rX,go-w /usr/share/novnc
  [ -f /usr/share/doc/novnc/copyright ] || install -m 0644 "$here/novnc/doc/copyright" /usr/share/doc/novnc/copyright
fi

if ! command -v x11vnc >/dev/null 2>&1 || ! command -v websockify >/dev/null 2>&1 \
  || [ ! -f /usr/share/novnc/core/rfb.js ]; then
  echo "the screen tools are still missing" >&2
  exit 70
fi
echo installed
