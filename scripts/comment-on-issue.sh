#!/usr/bin/env bash
#
# Posts one comment on the issue that triggered the workflow.
# Usage: ./scripts/comment-on-issue.sh "comment text"
#
# Written for the Claude issue-triage workflow, which runs on issues opened by
# anyone. To keep that safe:
#   - the issue number comes from the workflow event, never from arguments;
#   - the text is limited to 2000 characters;
#   - "@" is followed by a zero-width space, so a comment can't notify
#     (ping) other GitHub users even if an issue tries to trick Claude into it.
#

set -euo pipefail

ISSUE=$(jq -r '.issue.number // empty' "${GITHUB_EVENT_PATH:?GITHUB_EVENT_PATH not set}")
if ! [[ "$ISSUE" =~ ^[0-9]+$ ]]; then
  echo "Error: no issue number in event payload" >&2
  exit 1
fi

if [[ $# -ne 1 || -z "$1" ]]; then
  echo "Error: pass the comment text as exactly one argument" >&2
  exit 1
fi

BODY="$1"
if [[ ${#BODY} -gt 2000 ]]; then
  echo "Error: comment is longer than 2000 characters" >&2
  exit 1
fi

BODY="${BODY//@/@$'​'}"

gh issue comment "$ISSUE" --body "$BODY"
echo "Commented on issue #$ISSUE"
