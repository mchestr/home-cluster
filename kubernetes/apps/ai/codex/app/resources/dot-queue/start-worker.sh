#!/bin/sh
set -eu

umask 077
mkdir -p /tmp/dot-queue /home/codex/.local/state/dot-queue
cp /dot-queue-source/* /tmp/dot-queue/
cd /tmp/dot-queue
npm ci \
  --cache /tmp/dot-queue-npm --ignore-scripts --no-audit --no-fund
exec flock /home/codex/.local/state/dot-queue/worker.lock node worker.mjs
