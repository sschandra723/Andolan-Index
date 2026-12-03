#!/usr/bin/env bash
# Print "<status> <path>" for every data/inbox/*.json file that pull request $1 adds, changes or removes; a renamed
# file also gets its old path: "renamed <path> <old path>".
#
# GitHub's diff refuses pull requests with more than 300 files, so this lists the files page by page instead.
# That list stops at 3,000 files, so the count is checked against the pull request's own total: if any file
# is missing, this fails rather than print a short list, and a caller never mistakes it for the whole review.
set -euo pipefail
pr="$1"
repo="${GITHUB_REPOSITORY:?set GITHUB_REPOSITORY to owner/name}"
files=$(gh api --paginate "repos/$repo/pulls/$pr/files?per_page=100" --jq '.[] | [.status, .filename, (.previous_filename // empty)] | join(" ")')
total=$(gh api "repos/$repo/pulls/$pr" --jq .changed_files)
listed=$(printf '%s\n' "$files" | grep -c . || true)
if [ "$listed" -ne "$total" ]; then
  echo "Pull request #$pr changes $total files, but GitHub listed only $listed." >&2
  exit 1
fi
printf '%s\n' "$files" | grep -E '^[a-z]+ data/inbox/[^/ ]+\.json( [^ ]+)?$' || true
