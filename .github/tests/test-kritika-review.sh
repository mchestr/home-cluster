#!/usr/bin/env bash
set -euo pipefail

repo_root=$(git rev-parse --show-toplevel)
parser="${repo_root}/.github/scripts/kritika-review.jq"
fixtures="${repo_root}/.github/tests/kritika-review-fixtures.json"
failed=0

while IFS= read -r fixture; do
  name=$(jq -r '.name' <<< "$fixture")
  expected=$(jq -r '.expected' <<< "$fixture")
  expected_id=$(jq -r '.expected_id // "null"' <<< "$fixture")
  result=$(jq -c '.statuses' <<< "$fixture" | jq -c -f "$parser")
  actual=$(jq -r '.verdict' <<< "$result")
  actual_id=$(jq -r '.status.id // "null"' <<< "$result")

  if [[ "$actual" != "$expected" || "$actual_id" != "$expected_id" ]]; then
    echo "FAIL: ${name}: expected ${expected}/${expected_id}, got ${actual}/${actual_id}" >&2
    failed=1
  else
    echo "PASS: ${name}"
  fi
done < <(jq -c '.[]' "$fixtures")

exit "$failed"
