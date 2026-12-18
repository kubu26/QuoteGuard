#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
root=$(pwd -P)
case "$1" in
    gateway) program="$root/bin/openshell-gateway" ;;
    cli) program="$root/bin/openshell" ;;
    *) exit 2 ;;
esac
shift
exec /usr/bin/env -i \
  HOME="$root/../home" PATH="$root/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
  XDG_CONFIG_HOME="$root/config" XDG_STATE_HOME="$root/state" \
  XDG_CACHE_HOME="$root/cache" XDG_DATA_HOME="$root/data" \
  XDG_RUNTIME_DIR="$root/run" TMPDIR="$root/tmp" \
  MKE2FS_CONFIG="$root/config/mke2fs.conf" \
  OPENSHELL_LOCAL_TLS_DIR="$root/tls" OPENSHELL_COLOR=never \
  "$program" "$@"
