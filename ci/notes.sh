#!/bin/bash
# notes.sh [base]: refuses a change of the app that comes without new release
# notes. The notes (release/notes.en.txt and release/notes.ru.txt) are what
# the update screen and the site say about the next release; without this
# check releases went out with the text of an old one.
#
# A pull request that changes the app rewrites both files, or adds to them
# when what they say is not released yet. A change that nobody using the app
# can notice says so in its last commit: "Release-notes: none".
#
# base is what the change is compared with: the first parent of the merge
# commit GitHub checks out for a pull request, unless given.
set -euo pipefail
cd "$(dirname "$0")/.."

base=${1:-HEAD^1}
changed=$(git diff --name-only "$base" HEAD --)
app=$(grep -vE '^(docs/|\.github/|release/)|\.md$|_test\.py$|^ci/notes\.sh$' <<<"$changed" || true)
if [ -z "$app" ]; then
	echo "notes: the change does not touch the app"
	exit 0
fi
last=HEAD
git rev-parse -q --verify 'HEAD^2' >/dev/null && last=HEAD^2
if git log -1 --format=%B "$last" | grep -qixE 'Release-notes: none[[:space:]]*'; then
	echo "notes: the last commit says that users will not notice the change"
	exit 0
fi
for f in release/notes.en.txt release/notes.ru.txt; do
	if ! grep -qxF "$f" <<<"$changed" || ! grep -q '[^[:space:]]' "$f"; then
		echo "::error::$f says nothing about this change. Write what is new for the people who use the app, in both languages, or end the last commit with \"Release-notes: none\" when they cannot notice it (README, Release notes)." >&2
		exit 1
	fi
done
echo "notes: both languages are new"
