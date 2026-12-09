#!/usr/bin/env bash
# `$COMPOSE up -d "$@"` that survives a host port that is still held for a moment.
#
# The route checks speak to https://localhost (port 443, ci.override.yml publishes it next to
# the file's 8443). On a runner the start sometimes fails with "address already in use": the
# proxy of the container that was stopped a second ago has not let go of the port yet. That is
# not a fault of the code under test, so only that one error is retried (up to 6 times, 5 s
# apart); any other failure, and the sixth one, fails the step at once with the output shown.
# $COMPOSE is the job's own command line (word splitting is meant).
set -uo pipefail

: "${COMPOSE:?COMPOSE is the docker compose command of the job}"

attempts=6
for attempt in $(seq 1 "$attempts"); do
	out=$(mktemp)
	# shellcheck disable=SC2086
	if $COMPOSE up -d "$@" >"$out" 2>&1; then
		cat "$out"
		rm -f "$out"
		exit 0
	fi
	cat "$out"
	if ! grep -qiE 'address already in use|port is already allocated' "$out" || [ "$attempt" = "$attempts" ]; then
		rm -f "$out"
		exit 1
	fi
	rm -f "$out"
	echo "A published port is still in use (attempt $attempt of $attempts); trying again in 5 s." >&2
	sleep 5
done
