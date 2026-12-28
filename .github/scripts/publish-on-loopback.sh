#!/usr/bin/env bash
# Lets the compose jobs publish port 443 on a GitHub runner that already uses it.
#
# On part of the hosted runners GitHub runs its own egress proxy (/opt/hca/outbound-proxy),
# which listens on 127.0.0.2:443 for the whole job. A port published without an address binds
# 0.0.0.0, which overlaps with every address: "failed to bind host port 0.0.0.0:443/tcp:
# address already in use". 127.0.0.1:443 is free, and the only address the checks speak to.
# So the runner's Docker publishes on 127.0.0.1 by default. The compose files (the user's,
# and those of older releases) stay as they are, and GitHub's proxy is left alone.
#
# Do not retry a start that failed on a port: Docker 29 then starts the container with no
# published port at all and reports success (docs/DECISIONS.md, 2026-12-23).
#
# Run it before the job makes a network: the setting counts for new networks only.
set -euo pipefail

test "${RUNNER_ENVIRONMENT:-}" = github-hosted # it changes and restarts the Docker daemon

option=com.docker.network.bridge.host_binding_ipv4
config=/etc/docker/daemon.json
new=$(mktemp)
# Not every runner image has the file; what is in it (GitHub's DNS) stays.
if sudo test -s "$config"; then sudo cat "$config"; else echo '{}'; fi |
	jq --arg option "$option" '."default-network-opts".bridge[$option] = "127.0.0.1"' > "$new"
sudo install -D -m 0644 "$new" "$config"
rm -f "$new"
sudo systemctl restart docker

# The daemon took it: a new network carries the address.
docker network create loopback-check > /dev/null
address=$(docker network inspect --format "{{index .Options \"$option\"}}" loopback-check)
docker network rm loopback-check > /dev/null
test "$address" = 127.0.0.1
echo "Docker publishes on $address. Already on port 443 of this runner:"
sudo ss -H -ltnp 'sport = :443'
