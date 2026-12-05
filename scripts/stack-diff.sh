#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  ./scripts/stack-diff.sh <region> [stack-name]

Compares cloudformation/uptime-bootstrap.yaml with the live stack using a
CloudFormation change set that is never executed, then deletes it.
Records the result in the admin console ("Stack deploy needed" banner) by
invoking the management Lambda with action record_stack_diff.
Parameters are handled like deploy-cf-template.sh with no overrides.
EOF
}

if [[ "${1:-}" == "" || "${1:-}" == "help" || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

REGION="$1"
STACK_NAME="${2:-uptime}"
FUNCTION_NAME="${DEPLOY_FUNCTION_NAME:-uptime-management}"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHANGE_SET="diff-$(date +%s)"
SHA="${GITHUB_SHA:-$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || true)}"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/uptime-diff.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

EXISTING_PARAM_KEYS="$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK_NAME" --query 'Stacks[0].Parameters[].ParameterKey' --output text)"
python3 - "$TMP_DIR/params.json" "$EXISTING_PARAM_KEYS" <<'PY'
import json, sys
keep = {"AdminApiKey", "AdminAllowedIpCidrs", "CloudflareOriginSecret"} & set(sys.argv[2].split())
json.dump([{"ParameterKey": k, "UsePreviousValue": True} for k in sorted(keep)], open(sys.argv[1], "w"))
PY

aws cloudformation create-change-set \
  --region "$REGION" \
  --stack-name "$STACK_NAME" \
  --change-set-name "$CHANGE_SET" \
  --template-body "file://${REPO_ROOT}/cloudformation/uptime-bootstrap.yaml" \
  --parameters "file://$TMP_DIR/params.json" \
  --capabilities CAPABILITY_NAMED_IAM >/dev/null
trap 'aws cloudformation delete-change-set --region "$REGION" --stack-name "$STACK_NAME" --change-set-name "$CHANGE_SET" >/dev/null 2>&1 || true; rm -rf "$TMP_DIR"' EXIT

aws cloudformation wait change-set-create-complete --region "$REGION" --stack-name "$STACK_NAME" --change-set-name "$CHANGE_SET" 2>/dev/null || true
aws cloudformation describe-change-set --region "$REGION" --stack-name "$STACK_NAME" --change-set-name "$CHANGE_SET" --output json >"$TMP_DIR/change-set.json"

python3 - "$TMP_DIR/change-set.json" "$SHA" >"$TMP_DIR/payload.json" <<'PY'
import json, sys
cs = json.load(open(sys.argv[1]))
reason = cs.get("StatusReason") or ""
if cs["Status"] == "FAILED" and "didn't contain changes" not in reason and "No updates are to be performed" not in reason:
    sys.exit(f"change set failed: {reason}")
changes = [
    f'{c["ResourceChange"]["Action"]} {c["ResourceChange"]["ResourceType"]} {c["ResourceChange"]["LogicalResourceId"]}'
    for c in cs.get("Changes", [])
]
json.dump({"action": "record_stack_diff", "changes": changes, "sha": sys.argv[2]}, sys.stdout)
PY

aws lambda invoke --region "$REGION" --function-name "$FUNCTION_NAME" \
  --cli-binary-format raw-in-base64-out --payload "file://$TMP_DIR/payload.json" "$TMP_DIR/out.json" >/dev/null

CHANGES="$(python3 -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["changes"]))' "$TMP_DIR/payload.json")"
if [[ -z "$CHANGES" ]]; then
  echo "✓ Stack ${STACK_NAME} matches the template"
  [[ -n "${GITHUB_STEP_SUMMARY:-}" ]] && echo "### Stack ${STACK_NAME} matches the template" >>"$GITHUB_STEP_SUMMARY"
  exit 0
fi

echo "! Stack deploy needed — run ./scripts/deploy-cf-template.sh ${REGION} ${STACK_NAME}"
echo "$CHANGES" | sed 's/^/  /'
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### ⚠️ Stack deploy needed"
    echo "Run \`./scripts/deploy-cf-template.sh ${REGION} ${STACK_NAME}\` with admin AWS access."
    echo "$CHANGES" | sed 's/^/- /'
  } >>"$GITHUB_STEP_SUMMARY"
  echo "::warning title=Stack deploy needed::$(echo "$CHANGES" | wc -l | tr -d ' ') resource change(s) pending; see the run summary"
fi
