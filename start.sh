#!/bin/sh
set -eu
cd "$(dirname "$0")"
envdir=".acme-local/reviewer-venv"
if [ ! -x "$envdir/bin/python" ]; then python3 -m venv "$envdir"; fi
if ! cmp -s requirements.lock "$envdir/.installed"; then
  "$envdir/bin/python" -m pip install --disable-pip-version-check -r requirements.lock
  "$envdir/bin/python" -m pip check
  cp requirements.lock "$envdir/.installed"
fi
exec "$envdir/bin/python" -m acme.entrypoints.approval_demo "$@"
