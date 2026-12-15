#!/usr/bin/env bash
# The CI jobs `stack` and `compose-stack` ask the running server for the recovery sheet
# through the web, as a person would: set the server up with the installation code, set up
# two-step verification (a step of the setup for the first server admin: the sheet needs
# it), which signs in, POST createRecoverySheet.
#
# The setup's own session gets the sheet at once (re-review 2 R2-M6 of PR #145). Any other
# session needs a factor at least a day old (review C1): for 200 the script then signs in
# again in a new browser (password and a recovery code), sees 403 second_factor_too_new,
# moves the factor's confirmation back a day in the database (AGE_FACTOR_SQL, a command that
# runs one SQL statement as postgres), signs in once more with the password and a code, and
# gets the sheet.
#
#   SETUP_TOKEN=<code> recovery-sheet-check.sh 409     a ./brievie install: refused
#   SETUP_TOKEN=<code> MASTER_KEY_GROUPS="ab12 ..." AGE_FACTOR_SQL="docker exec ... psql ... -tAc" \
#     recovery-sheet-check.sh 200                      a compose install: the sheet, with the key
#
# The password is made here and never printed; neither is the sheet. Needs RUNNER_TEMP.
set -euo pipefail
umask 077

expected=${1:?usage: recovery-sheet-check.sh STATUS}
# WEB_PORT: the published https port (one-stack also runs the file's own 8443); the origin
# a browser sends then carries it.
origin=https://localhost
if [ "${WEB_PORT:-443}" != 443 ]; then origin="https://localhost:$WEB_PORT"; fi
base=$origin/api/v1
work=$(mktemp -d "${RUNNER_TEMP:?}/sheet-check.XXXXXX")
trap 'rm -rf "${work:?}"' EXIT
CI_PASSWORD=$(openssl rand -hex 16)
export CI_PASSWORD
echo "::add-mask::$CI_PASSWORD"
: "${SETUP_TOKEN:?set SETUP_TOKEN}"
export SETUP_TOKEN

curl_web() {
	curl --silent --show-error --insecure --cookie "$work/jar" --cookie-jar "$work/jar" \
		--header 'Content-Type: application/json' --header "Referer: $origin/" \
		--header "Origin: $origin" "$@"
}

jq -n '{setup_token: $ENV.SETUP_TOKEN, email: "ci@example.invalid", password: $ENV.CI_PASSWORD,
        name: "CI", workspace_name: "CI", workspace_kind: "home"}' > "$work/setup.json"
status=$(curl_web --output "$work/setup-answer.json" --write-out '%{http_code}' --data @"$work/setup.json" "$base/setup")
test "$status" = 202 || { echo "Setting the server up answered $status." >&2; exit 1; }
test "$(jq -r .step "$work/setup-answer.json")" = setup ||
	{ echo "The setup did not ask for two-step verification." >&2; exit 1; }

# Two-step verification, as the setup page does it: a secret for the app, then a code from
# it. The secret and the recovery codes stay in $work (removed on exit) and are never printed.
status=$(curl_web --request POST --output "$work/secret.json" --write-out '%{http_code}' \
	"$base/me/second-factor/setup")
test "$status" = 200 || { echo "Beginning two-step verification answered $status." >&2; exit 1; }
totp_code() {
	python3 - "$work/secret.json" "${1:-0}" <<'PY'
import base64, hashlib, hmac, json, struct, sys, time
text = json.load(open(sys.argv[1]))["secret"].replace(" ", "")
secret = base64.b32decode(text + "=" * (-len(text) % 8))
# $2: steps ahead of now (a used code never passes again; the window takes one step ahead).
step = int(time.time() // 30) + int(sys.argv[2])
digest = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
offset = digest[-1] & 0x0F
number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
print(str(number % 10**6).zfill(6))
PY
}
jq -n --arg code "$(totp_code)" '{code: $code}' > "$work/code.json"
status=$(curl_web --output "$work/codes.json" --write-out '%{http_code}' --data @"$work/code.json" \
	"$base/me/second-factor/setup/confirm")
test "$status" = 200 || { echo "Confirming two-step verification answered $status." >&2; exit 1; }

csrf() { awk '$6 == "csrftoken" { print $7 }' "$work/jar" | tail -n 1; }
sheet() {
	if [ -z "$(csrf)" ]; then
		curl_web --output /dev/null "$base/me" || true
	fi
	token=$(csrf)
	test -n "$token" || { echo "No CSRF cookie after signing in." >&2; exit 1; }
	curl_web --request POST --header "X-CSRFToken: $token" --dump-header "$work/headers" \
		--output "$work/body" --write-out '%{http_code}' "$base/server/recovery-sheet"
}

sign_in_again() {
	# $1: the JSON body of the second step. A new browser: an empty cookie jar.
	rm -f "$work/jar"
	jq -n '{email: "ci@example.invalid", password: $ENV.CI_PASSWORD}' > "$work/login.json"
	status=$(curl_web --output "$work/login-answer.json" --write-out '%{http_code}' \
		--data @"$work/login.json" "$base/auth/login")
	test "$status" = 202 || { echo "Signing in again answered $status." >&2; exit 1; }
	test "$(jq -r .step "$work/login-answer.json")" = code ||
		{ echo "Signing in again asked no code." >&2; exit 1; }
	printf '%s' "$1" > "$work/code.json"
	status=$(curl_web --output /dev/null --write-out '%{http_code}' --data @"$work/code.json" \
		"$base/auth/login/code")
	test "$status" = 200 || { echo "The second step at sign-in answered $status." >&2; exit 1; }
}

if [ "$expected" = 200 ]; then
	# The setup's own session: the sheet at once, the factor set up as a step of the setup.
	status=$(sheet)
	test "$status" = 200 || { echo "The setup's own session got no sheet: $status." >&2; exit 1; }
	# Any other session with a factor set up a moment ago: not yet (the attack of review C1
	# of PR #145). A recovery code, so the next code of the app stays unused.
	sign_in_again "$(jq '{recovery_code: .recovery_codes[0]}' "$work/codes.json")"
	status=$(sheet)
	test "$status" = 403 || { echo "A new factor gave the sheet: $status." >&2; exit 1; }
	test "$(jq -r .code "$work/body")" = second_factor_too_new ||
		{ echo "A new factor was refused with $(jq -r .code "$work/body")." >&2; exit 1; }
	# A day later, as far as the server knows; then a new sign-in with the code, in a new
	# browser (an empty cookie jar).
	: "${AGE_FACTOR_SQL:?set AGE_FACTOR_SQL}"
	moved=$($AGE_FACTOR_SQL "update accounts_secondfactor set confirmed_at = confirmed_at - interval '25 hours' returning 1")
	moved=$(printf '%s\n' "$moved" | grep -cx 1 || true)
	test "$moved" = 1 || { echo "Moving the factor back a day changed $moved rows, not one." >&2; exit 1; }
	sign_in_again "$(jq -n --arg code "$(totp_code 1)" '{code: $code}')"
fi

status=$(sheet)
if [ "$status" != "$expected" ]; then
	echo "The recovery sheet answered $status, expected $expected." >&2
	exit 1
fi
if [ "$expected" = 200 ]; then
	grep -qi '^cache-control: no-store' "$work/headers"
	grep -qi '^content-disposition: attachment' "$work/headers"
	grep -qF "${MASTER_KEY_GROUPS:?set MASTER_KEY_GROUPS}" "$work/body"
else
	# No key, no sheet: only the error sentence.
	test "$(jq -r .code "$work/body")" = recovery_sheet_not_here
fi
# The signed-in admin's cookies for a later check (routes-check.sh session), when asked.
if [ -n "${KEEP_JAR:-}" ]; then
	cp "$work/jar" "$KEEP_JAR"
fi
echo "Recovery sheet check passed ($expected)."
