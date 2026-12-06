---
name: renovate-review
description: Review a Renovate update or a hand-written pull request for changes that break the cluster, and rate the risk as low, medium or high. Use it when you must review or assess a Renovate PR or a version bump, or decide if a PR is safe to merge.
---

## Review the pull request

1. Identify the pull request with `gh pr view <number> --json author,title,body,headRefName,headRefOid`.
2. Inspect the change with `gh pr diff <number>`.
3. Follow the [Code Review Rules](../../../AGENTS.md#code-review-rules) for dependency updates and hand-written changes.

## Get the Flate evidence

1. Find the CI run for the current pull request head.
   ```sh
   gh run list --workflow ci.yaml --event pull_request --commit <headRefOid> --limit 1
   ```
2. Check the Flate Test job with `gh run view <run-id>`.
3. Wait for a running Flate Test job with `gh run watch <run-id>`.
4. Download the completed job's artifact into a new empty directory outside the repository.
   ```sh
   gh run download <run-id> --name flate --dir <directory>
   ```
5. Use the logs and patches listed in the Code Review Rules.
6. If CI skipped Flate Test or the artifact expired, record the missing evidence.

## Report the result

1. Use the fields in the [assessment schema](references/assessment.schema.json) for the review response.
2. Give the reason for the overall rating in twelve words or fewer.
3. Limit the summary to three short sentences.
4. List each dependency's old version, new version, risk, sources and up to two sentences of notes.
5. Give the trigger, affected file and fix for each finding.
6. Record each inapplicable breaking change or upgrade step under `ruled_out` with its reason.
7. Use empty lists for fields without entries, including `updates` for changes without dependency updates.
8. Set `fix_applied` to false and `fix_description` to an empty string when the review makes no edits.

## Prepare a local fix

For a verified high-risk compatibility fix, the Code Review Rules specify the allowed paths and version checks.

1. Check out the pull request with `gh pr checkout <number>` before editing.
2. Apply the verified fix within the allowed paths.
3. Show the owner the uncommitted diff.
