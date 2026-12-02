set -u
B=$($DC -f compose.yml ps -q brievie)
for i in $(seq 1 120); do
  st=$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$B")
  s=$(docker exec "$B" cat /run/brievie/state 2>/dev/null || echo '?')
  echo "$((i*5))s  container=$st  state=$s"
  case "$st" in *healthy) [ "${st##* }" = healthy ] && break;; esac
  case "$s" in refused:*|failed:*) break;; esac
  sleep 5
done
$DC -f compose.yml ps -a
code=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 10 https://192.168.1.2:8443/ || echo fail)
echo "https://192.168.1.2:8443/ -> $code"
echo | openssl s_client -connect 192.168.1.2:8443 -noservername 2>&1 | grep -E 'subject=|issuer=|Verify|errno|alert' | head -5
[ "$code" = 200 ] || [ "$code" = 302 ] || { $DC -f compose.yml logs --no-color --tail 80; exit 1; }
