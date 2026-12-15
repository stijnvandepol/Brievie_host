# Shell functions of the jobs that move an install to the one-container file (plan Task 9:
# one-switch, one-orphan). Sourced, never run; they read $OLD, $NEW, $FROM and $RUNNER_TEMP.

# The person's file (S 12.1) with their own values carried over, as S 8.2 says: the name, and
# 0.6.0's port 443 with BRIEVIE_HTTPS_PORT "443". $1 is the image (a tag built in the job).
new_file() {
  sed -e "s|^    image: .*|    image: $1|" \
    -e 's|:-verander-mij.local}|:-localhost}|' \
    -e 's|BRIEVIE_PORT:-8443}|BRIEVIE_PORT:-443}|' \
    -e 's|^      BRIEVIE_COMPOSE_REVISION: "3"$|&\n      BRIEVIE_TRUST_DOCKER_GATEWAY: "true"|' \
    deploy/brievie/docker-compose.yml > "$RUNNER_TEMP/new/docker-compose.yml"
  grep -qF "image: $1" "$RUNNER_TEMP/new/docker-compose.yml"
  grep -qF '"${BRIEVIE_PORT:-443}:8443"' "$RUNNER_TEMP/new/docker-compose.yml"
  grep -qF 'BRIEVIE_HTTPS_PORT: "${BRIEVIE_PORT:-443}"' "$RUNNER_TEMP/new/docker-compose.yml"
  grep -qF 'BRIEVIE_HOSTNAME: "${BRIEVIE_HOSTNAME:-localhost}"' "$RUNNER_TEMP/new/docker-compose.yml"
  # The jobs send their "home" requests from the runner, which Docker shows as its gateway.
  grep -qxF '      BRIEVIE_TRUST_DOCKER_GATEWAY: "true"' "$RUNNER_TEMP/new/docker-compose.yml"
}

# Every file of the project's volumes with owner, mode, size and the sha256 of its contents
# (PGDATA's cluster aside: a refusal of the check phase runs the server, S 6.2), to compare
# before and after. The lock file is left out: it is the one write before the gate (S 6.2,
# made when missing). Contents never change in any leg. From the nine-service form two owner
# and mode changes are allowed, and only there (docs/DECISIONS.md, Task 9 fix round 1): the
# key step gives the vault (the secrets volume's root and its files) to root before the gate,
# and Docker gives the empty update-backup volume the image's owner of its root on the first
# mount. Every other owner and mode is compared.
# The proof must not pass on two empty lists: fewer than VOLUMES_LIST_MIN volumes (the 0.6.0
# two-container file has eight, the nine-service file more), or a volume that lists nothing
# (even an empty volume lists its root), fails instead of printing.
VOLUMES_LIST_MIN=7
volumes_list() {
  local v loose listing count=0
  for v in $(docker volume ls -q --filter label=com.docker.compose.project=brievie | sort); do
    loose=none
    if [ "${FROM:-}" = nine-service ]; then
      case $v in
        brievie_secrets) loose=vault ;;
        brievie_update-backup) loose=root ;;
      esac
    fi
    listing=$(docker run --rm --user 0 --network none -v "$v:/v:ro" --entrypoint sh brievie/backend:ci -euc '
cd /v
find . -path ./18/docker -prune -o ! -path ./brievie.lock -printf "%P|%u:%g|%m|%s\n" > /tmp/listing
find . -path ./18/docker -prune -o ! -path ./brievie.lock -type f -print0 > /tmp/files
sort /tmp/listing
sort -z /tmp/files > /tmp/sorted
xargs -0 -r sha256sum < /tmp/sorted
' | awk -F'|' -v loose="$loose" '
      NF == 4 && loose == "vault" && $1 !~ /\// { print $1 "|" $4; next }
      NF == 4 && loose == "root" && $1 == "" { print $1 "|" $4; next }
      { print }')
    if [ -z "$listing" ]; then
      echo "volumes_list: volume $v listed nothing" >&2
      return 1
    fi
    echo "== $v"
    printf '%s\n' "$listing"
    count=$((count + 1))
  done
  if [ "$count" -lt "$VOLUMES_LIST_MIN" ]; then
    echo "volumes_list: $count volumes of the project, fewer than $VOLUMES_LIST_MIN" >&2
    return 1
  fi
}

# The cluster's own postgresql.conf (the claim line lives there).
conf() {
  docker run --rm --user 0 --network none -v brievie_pgdata:/p:ro --entrypoint cat \
    brievie/backend:ci /p/18/docker/postgresql.conf
}

# The 0.6.0 file up again, healthy.
old_up() {
  if [ "$FROM" = nine-service ]; then
    $OLD up -d --remove-orphans --wait --wait-timeout 600
  else
    $OLD up -d --remove-orphans
    .github/scripts/one-check.sh healthy "$($OLD ps -q brievie)"
  fi
}
