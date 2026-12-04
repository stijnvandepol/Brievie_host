# Shell functions of the jobs that move an install to the one-container file (plan Task 9:
# one-switch, one-orphan). Sourced, never run; they read $OLD, $NEW, $FROM and $RUNNER_TEMP.

# The person's file (S 12.1) with their own values carried over, as S 8.2 says: the name, and
# 0.6.0's port 443 with BRIEVIE_HTTPS_PORT "443". $1 is the image (a tag built in the job).
new_file() {
  sed -e "s|^    image: .*|    image: $1|" \
    -e 's|BRIEVIE_HOSTNAME: verander-mij.local|BRIEVIE_HOSTNAME: localhost|' \
    -e 's|BRIEVIE_HTTPS_PORT: "8443"|BRIEVIE_HTTPS_PORT: "443"|' \
    -e 's|ports: \["8443:8443"\]|ports: ["443:8443"]|' \
    deploy/brievie/docker-compose.yml > "$RUNNER_TEMP/new/docker-compose.yml"
  grep -qF "image: $1" "$RUNNER_TEMP/new/docker-compose.yml"
  grep -qF 'ports: ["443:8443"]' "$RUNNER_TEMP/new/docker-compose.yml"
}

# Every file of the project's volumes with owner, mode and size (PGDATA's cluster aside: a
# refusal of the check phase runs the server, S 6.2), to compare before and after. The lock
# file is left out: it is the one write before the gate (S 6.2, made when missing). From the
# nine-service form the key step (2C S 7.3, before the gate) gives the vault to root and
# makes update-backup its own: there only names and sizes are compared (Task 9 report).
volumes_list() {
  local v format
  for v in $(docker volume ls -q --filter label=com.docker.compose.project=brievie | sort); do
    echo "== $v"
    format='%P %u:%g %m %s\n'
    if [ "${FROM:-}" = nine-service ] && { [ "$v" = brievie_secrets ] || [ "$v" = brievie_update-backup ]; }; then
      format='%P %s\n'
    fi
    docker run --rm --user 0 --network none -v "$v:/v:ro" --entrypoint find brievie/backend:ci \
      /v -path /v/18/docker -prune -o ! -path /v/brievie.lock -printf "$format" | sort
  done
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
