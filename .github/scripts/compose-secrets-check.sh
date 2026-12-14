#!/usr/bin/env bash
# The assertions of the CI job `one-stack` about the secrets of the one-container install.
#
#   compose-secrets-check.sh one <container>
#                                       no vault value in `docker inspect`, the log, any
#                                       process's command line, s6's copy of its environment,
#                                       the environment files or the state (also run by
#                                       one-check.sh)
#   compose-secrets-check.sh selftest   proves the detector finds a secret where it is planted
#
# Needs RUNNER_TEMP (and COMPOSE on the compose stack, for `$COMPOSE config`). The secrets are
# read into files of this run only (mode 0600, removed at the end) and masked in the log; the
# output of this script never holds a value, only names and counts. The modes of the
# nine-service file (`check`, `snapshot`) went with that form (final review I4 cut 1).
set -euo pipefail
umask 077

work=$(mktemp -d "${RUNNER_TEMP:?}/secrets-check.XXXXXX")
trap 'rm -rf "${work:?}"' EXIT

# Whether any line of the file $2 is, as a whole substring, a line of $1 (the secrets).
contains_secret() {
	grep -qFf "$1" "$2"
}

selftest() {
	printf 'planted-secret-value-0123456789\n' >"$work/values"
	printf 'a log line without it\n' >"$work/clean"
	printf 'a log line with planted-secret-value-0123456789 in it\n' >"$work/leaky"
	if contains_secret "$work/values" "$work/clean"; then
		echo "selftest: the detector reports a secret in a clean file." >&2
		exit 1
	fi
	if ! contains_secret "$work/values" "$work/leaky"; then
		echo "selftest: the detector misses a planted secret." >&2
		exit 1
	fi
	echo "selftest: the detector finds a planted secret and nothing else."
}

# The vault is inside the `brievie` container, root's alone.
read_vault_values() {
	local container=$1
	: >"$work/values"
	# Whatever the vault holds: the four of a fresh install, more on one moved from 0.6.0.
	names=$(docker exec "$container" ls /vault)
	for need in backup_password installation_id master_key secret_key; do
		case " $(echo $names) " in *" $need "*) ;; *) echo "The vault has no $need." >&2; exit 1 ;; esac
	done
	for name in $names; do
		value=$(docker exec "$container" cat "/vault/$name")
		echo "::add-mask::$value"
		printf '%s\n' "$value" >>"$work/values"
	done
	if awk 'length($0) < 16 { bad = 1 } END { exit !bad }' "$work/values"; then
		echo "A vault value is shorter than 16 characters." >&2
		exit 1
	fi
}

vault_check() {
	local container=$1
	read_vault_values "$container"
	docker inspect "$container" >"$work/inspect.txt"
	docker logs "$container" >"$work/log.txt" 2>&1
	# Every process's command line (world-readable in /proc, so this is what anyone sees).
	docker exec "$container" sh -c 'for f in /proc/[0-9]*/cmdline; do tr "\0" " " <"$f" 2>/dev/null; echo; done' \
		>"$work/processes.txt"
	# What the supervisor and the run scripts hold: s6's copy of the container's environment,
	# the environment per process and the state. Keys are files; none may be in these.
	docker exec "$container" sh -c 'cat /run/s6/container_environment/* 2>/dev/null; for f in /run/brievie/env/*; do tr "\0" "\n" <"$f"; echo; done; cat /run/brievie/state' \
		>"$work/environments.txt"
	# On the compose stack (one-stack), the file as Compose reads it too.
	: >"$work/config.txt"
	if [ -n "${COMPOSE:-}" ]; then
		$COMPOSE config >"$work/config.txt"
	fi
	for file in "$work/inspect.txt" "$work/log.txt" "$work/processes.txt" "$work/environments.txt" \
		"$work/config.txt"; do
		if contains_secret "$work/values" "$file"; then
			echo "A secret of the vault is in $(basename "$file")." >&2
			exit 1
		fi
	done
	test -s "$work/processes.txt"
	test -s "$work/environments.txt"
	echo "No secret of the vault is in docker inspect, the log, a command line, an environment or the state."
}

case ${1:-} in
one) vault_check "${2:?container name}" ;;
selftest) selftest ;;
*)
	echo "usage: compose-secrets-check.sh one <container>|selftest" >&2
	exit 2
	;;
esac
