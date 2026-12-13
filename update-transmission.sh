#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")" && pwd -P)
exec /usr/bin/python3 "$root/macos-updater/update.py" "$@"
