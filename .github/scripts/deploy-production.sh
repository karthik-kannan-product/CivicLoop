#!/usr/bin/env bash
set -euo pipefail
set +x

target_commit="${1:-}"
if [[ "$#" -ne 1 || ( "$target_commit" != --verify && ! "$target_commit" =~ ^[0-9a-f]{40}$ ) ]]; then
  echo "Usage: $0 <40-character-git-commit> | --verify" >&2
  exit 1
fi

required_environment=(
  VULTR_API_KEY
  VULTR_FIREWALL_GROUP_ID
  CIVICLOOP_DEPLOY_SSH_PRIVATE_KEY
  CIVICLOOP_SSH_KNOWN_HOSTS
  CIVICLOOP_DEPLOY_HOST
  CIVICLOOP_DEPLOY_USER
)
for variable_name in "${required_environment[@]}"; do
  if [[ -z "${!variable_name:-}" ]]; then
    echo "Missing required deployment setting: $variable_name" >&2
    exit 1
  fi
done

runtime_dir="$(mktemp -d)"
private_key_file="$runtime_dir/deploy-key"
known_hosts_file="$runtime_dir/known_hosts"
firewall_response_file="$runtime_dir/firewall-response.json"
firewall_rule_id=""

cleanup() {
  local result=$?
  trap - EXIT

  if [[ -n "$firewall_rule_id" ]]; then
    if curl -4 --fail --silent --show-error --max-time 15 --output /dev/null \
      --request DELETE \
      --header "Authorization: Bearer $VULTR_API_KEY" \
      "https://api.vultr.com/v2/firewalls/$VULTR_FIREWALL_GROUP_ID/rules/$firewall_rule_id"; then
      echo "Removed temporary Vultr firewall rule $firewall_rule_id."
    else
      echo "WARNING: Could not remove temporary Vultr firewall rule $firewall_rule_id." >&2
      if [[ "$result" -eq 0 ]]; then
        result=1
      fi
    fi
  fi

  rm -f "$private_key_file" "$known_hosts_file" "$firewall_response_file"
  rmdir "$runtime_dir" 2>/dev/null || true
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf '%s\n' "$CIVICLOOP_DEPLOY_SSH_PRIVATE_KEY" | tr -d '\r' >"$private_key_file"
printf '%s\n' "$CIVICLOOP_SSH_KNOWN_HOSTS" | tr -d '\r' >"$known_hosts_file"
chmod 0600 "$private_key_file" "$known_hosts_file"
unset CIVICLOOP_DEPLOY_SSH_PRIVATE_KEY CIVICLOOP_SSH_KNOWN_HOSTS

runner_ip="$(curl -4 --fail --silent --show-error --max-time 10 --retry 3 https://api.ipify.org)"
python3 - "$runner_ip" <<'PY'
import ipaddress
import sys

address = ipaddress.ip_address(sys.argv[1])
if address.version != 4:
    raise SystemExit("The GitHub runner did not report an IPv4 address.")
PY

rule_note="civicloop-github-${GITHUB_RUN_ID:-manual}-${GITHUB_RUN_ATTEMPT:-1}"
firewall_payload="$(printf '{"ip_type":"v4","protocol":"tcp","port":"22","subnet":"%s","subnet_size":32,"notes":"%s"}' "$runner_ip" "$rule_note")"
http_status="$(
  curl -4 --silent --show-error --max-time 20 \
    --output "$firewall_response_file" --write-out '%{http_code}' \
    --request POST --header "Authorization: Bearer $VULTR_API_KEY" \
    --header "Content-Type: application/json" --data "$firewall_payload" \
    "https://api.vultr.com/v2/firewalls/$VULTR_FIREWALL_GROUP_ID/rules"
)"
if [[ ! "$http_status" =~ ^20[0-9]$ ]]; then
  echo "Vultr rejected the temporary SSH firewall rule (HTTP $http_status)." >&2
  if [[ "$http_status" == 401 || "$http_status" == 403 ]]; then
    python3 - "$firewall_response_file" <<'PY'
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as response:
        message = str(json.load(response).get("error", "")).casefold()
except (OSError, UnicodeError, ValueError, AttributeError):
    message = ""

if "ip" in message and any(term in message for term in ("allow", "restrict", "whitelist")):
    print("Vultr reports an API source IP restriction.", file=sys.stderr)
elif "expir" in message:
    print("Vultr reports an expired API credential.", file=sys.stderr)
elif "key" in message and any(term in message for term in ("invalid", "missing", "not found")):
    print("Vultr reports an invalid or missing API key.", file=sys.stderr)
else:
    print("Check the deploy service user's API key, firewall permissions and API access control.", file=sys.stderr)
PY
  fi
  exit 1
fi

firewall_rule_id="$(
  python3 - "$firewall_response_file" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as response:
    payload = json.load(response)
rule_id = payload.get("firewall_rule", {}).get("id")
if not isinstance(rule_id, int):
    raise SystemExit("Vultr did not return a firewall rule ID.")
print(rule_id)
PY
)"

ssh_options=(
  -4
  -o BatchMode=yes
  -o ConnectTimeout=10
  -o IdentitiesOnly=yes
  -o StrictHostKeyChecking=yes
  -o "UserKnownHostsFile=$known_hosts_file"
  -i "$private_key_file"
)

for attempt in {1..12}; do
  if timeout 5 bash -c 'exec 3<>"/dev/tcp/$1/22"' _ "$CIVICLOOP_DEPLOY_HOST"; then
    break
  fi
  if [[ "$attempt" -eq 12 ]]; then
    echo "SSH did not become reachable after adding the temporary firewall rule." >&2
    exit 1
  fi
  sleep 5
done

if [[ "$target_commit" == --verify ]]; then
  # The installed forced command rejects this request before it starts deploy.sh.
  probe_status=0
  probe_output="$(ssh "${ssh_options[@]}" -T \
    "$CIVICLOOP_DEPLOY_USER@$CIVICLOOP_DEPLOY_HOST" verify-connectivity 2>&1)" || probe_status=$?
  if [[ "$probe_status" -ne 64 || "$probe_output" != "Only 'deploy <40-character-git-commit>' is permitted." ]]; then
    echo "The pinned SSH host or the restricted deploy receiver did not pass verification (SSH status $probe_status)." >&2
    exit 1
  fi
  echo "Verified GitHub runner access to the pinned Vultr deploy receiver without a deployment."
  exit 0
fi

ssh "${ssh_options[@]}" "$CIVICLOOP_DEPLOY_USER@$CIVICLOOP_DEPLOY_HOST" deploy "$target_commit"

curl --fail --silent --show-error --location --max-time 20   "https://$CIVICLOOP_DEPLOY_HOST/api/v1/health/ready" >/dev/null
echo "Verified CivicLoop production readiness at commit $target_commit"
