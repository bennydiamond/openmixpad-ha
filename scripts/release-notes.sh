#!/usr/bin/env bash
# Prints the notes of a release: its commits since the previous one, then the link to the whole difference.
#
#   scripts/release-notes.sh VERSION PREVIOUS REPOSITORY [COMMIT]
#
# PREVIOUS is the tag of the release before (empty: none, every commit is listed); REPOSITORY is OWNER/NAME on GitHub;
# COMMIT is what is released (default: HEAD).
set -euo pipefail
version="$1" previous="$2" repository="$3" commit="${4:-HEAD}"

echo "## Commits"
echo
git log --no-merges --format='- %s (%h)' "${previous:+$previous..}$commit" --
if [ -n "$previous" ]; then
	echo
	echo "**Full Changelog**: https://github.com/$repository/compare/$previous...$version"
fi
