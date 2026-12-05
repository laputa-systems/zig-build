#!/bin/sh
set -eu
verdict=$(gh run list --repo "$GITHUB_REPOSITORY" --commit "$SHA" --limit 100 --json name,status,conclusion --jq '
  [.[] | select(.name == "build" or .name == "lint")] |
  if (map(select(.name == "build")) | length) == 0 then "no build CI runs on this commit"
  elif (map(select(.name == "lint")) | length) == 0 then "no lint CI runs on this commit"
  elif any(.status != "completed" or .conclusion != "success") then "red or incomplete CI"
  else "green" end')
printf '%s\n' "$verdict"
test "$verdict" = green
