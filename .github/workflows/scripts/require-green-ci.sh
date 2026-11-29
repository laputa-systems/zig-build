#!/bin/sh
set -eu
verdict=$(gh run list --repo "$GITHUB_REPOSITORY" --commit "$SHA" --limit 100 --json name,status,conclusion --jq '
  [.[] | select(.name == "build")] |
  if length == 0 then "no build CI runs on this commit"
  elif any(.status != "completed" or .conclusion != "success") then "red or incomplete CI"
  else "green" end')
printf '%s\n' "$verdict"
test "$verdict" = green
