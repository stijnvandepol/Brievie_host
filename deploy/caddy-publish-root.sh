#!/bin/sh
# Runs Caddy and copies the public root certificate of its internal CA to /ca,
# a volume the api mounts read-only. Caddy's private keys stay in /data, which
# only this container mounts. The root appears once Caddy has created its CA.
#
# It also copies the CA (certificates and keys) to /authority. That copy exists only
# for the back-up: only the keeper (read-only) and the one-off admin container mount
# it, never the api or the worker. The keeper runs as uid 10001, so the copy is its.
#
# The places and owners are parameters with the proxy image's values as defaults. The
# two-container image runs it as its own service `publish` (uid caddy, group authority),
# beside Caddy rather than in front of it (apps.installer.entry, FIXED_VALUES["publish"]).
set -u

ca=${BRIEVIE_PUBLISH_PKI:-/data/caddy/pki/authorities/local}
copy=${BRIEVIE_PUBLISH_CA:-/ca}
authority=${BRIEVIE_PUBLISH_AUTHORITY:-/authority}
owner=${BRIEVIE_PUBLISH_OWNER:-10001:10001}
file_mode=${BRIEVIE_PUBLISH_FILE_MODE:-0600}
directory_mode=${BRIEVIE_PUBLISH_DIRECTORY_MODE:-0700}
run_caddy=${BRIEVIE_PUBLISH_RUN_CADDY:-true}
root=$ca/root.crt

mkdir -p "$authority" && chown "$owner" "$authority" && chmod "$directory_mode" "$authority"

if [ "$run_caddy" = true ]; then
	caddy run --config /etc/caddy/Caddyfile --adapter caddyfile &
	caddy_pid=$!
	trap 'kill -TERM "$caddy_pid" 2>/dev/null' TERM INT
	running() { kill -0 "$caddy_pid" 2>/dev/null; }
else
	trap 'exit 0' TERM INT
	running() { true; }
fi

while running; do
	if [ -f "$root" ] && ! cmp -s "$root" "$copy/root.crt"; then
		cp "$root" "$copy/root.crt.tmp" && chmod 0644 "$copy/root.crt.tmp" && mv "$copy/root.crt.tmp" "$copy/root.crt"
	fi
	for f in root.crt root.key intermediate.crt intermediate.key; do
		if [ -f "$ca/$f" ] && ! cmp -s "$ca/$f" "$authority/$f"; then
			# umask 077: a key copy is never readable by others, not even before chmod.
			rm -f "$authority/$f.tmp" \
				&& (umask 077 && cp "$ca/$f" "$authority/$f.tmp") \
				&& chown "$owner" "$authority/$f.tmp" \
				&& chmod "$file_mode" "$authority/$f.tmp" \
				&& mv "$authority/$f.tmp" "$authority/$f"
		fi
	done
	sleep 2 &
	wait $!
done

if [ "$run_caddy" = true ]; then
	wait "$caddy_pid"
fi
