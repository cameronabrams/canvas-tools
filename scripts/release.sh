#!/usr/bin/env bash
# Release canvas-tools at a given version.
#
# Usage: ./scripts/release.sh <version> [--yes]
# Example: ./scripts/release.sh 0.1.0
#
# Prerequisites (checked automatically):
#   - Working tree clean, on main, in sync with origin
#   - CHANGELOG.md has an "## [Unreleased]" section with something under it
#   - The tag does not already exist, locally or on origin
#   - The test suite passes here (if there is one)
#
# What it does:
#   1. Rotates CHANGELOG.md: [Unreleased] -> [<version>] - <date>, and inserts a
#      fresh empty [Unreleased] above it
#   2. Updates the version in pyproject.toml
#   3. Commits both as "Release v<version>"
#   4. Creates tag v<version>
#   5. Pushes the commit and the tag to origin
#
# The pushed tag triggers .github/workflows/release.yaml, which runs the tests,
# builds the package, publishes it to PyPI as drexel-canvas-tools, creates a
# GitHub Release with the CHANGELOG notes, and triggers a ReadTheDocs build.
# PUSHING THE TAG IS THE OUTWARD-FACING STEP: it needs a human's decision, not
# a session's.

set -euo pipefail

ASSUME_YES=0
ARGS=()
for arg in "$@"; do
    case "$arg" in
        --yes|-y) ASSUME_YES=1 ;;
        *) ARGS+=("$arg") ;;
    esac
done
set -- ${ARGS[@]+"${ARGS[@]}"}

VERSION="${1:?Usage: scripts/release.sh <version> [--yes]  (e.g. 0.1.0)}"
VERSION="${VERSION#v}"
TODAY="$(date +%Y-%m-%d)"

if ! [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-.][0-9A-Za-z.]+)?$ ]]; then
    echo "ERROR: '$VERSION' is not a semantic version (e.g. 0.1.0)" >&2
    exit 1
fi

# ── Preconditions ─────────────────────────────────────────────────────────────

cd "$(git rev-parse --show-toplevel)"

if ! git diff --quiet || ! git diff --cached --quiet; then
    echo "ERROR: working tree has uncommitted changes — commit or stash them first" >&2
    exit 1
fi

BRANCH="$(git branch --show-current)"
if [ "$BRANCH" != "main" ]; then
    echo "ERROR: must be on main branch (currently on '$BRANCH')" >&2
    exit 1
fi

git fetch --quiet origin
if ! git rev-parse --verify --quiet origin/main >/dev/null; then
    echo "ERROR: origin/main does not exist — push main once before releasing" >&2
    exit 1
fi
if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
    echo "ERROR: main and origin/main differ — push or pull first, so the tag names" >&2
    echo "       a commit that exists on origin" >&2
    exit 1
fi

if ! grep -q "^## \[Unreleased\]" CHANGELOG.md; then
    echo "ERROR: no '## [Unreleased]' section found in CHANGELOG.md" >&2
    exit 1
fi

if git rev-parse "v$VERSION" >/dev/null 2>&1; then
    echo "ERROR: tag v$VERSION already exists locally" >&2
    exit 1
fi

if git ls-remote --tags origin "refs/tags/v$VERSION" | grep -q .; then
    echo "ERROR: tag v$VERSION already exists on origin" >&2
    exit 1
fi

# An [Unreleased] section with nothing under it produces a release whose notes are
# blank -- which reads as "this release changed nothing" rather than "the section
# was never written".
PENDING="$(awk '/^## \[Unreleased\]/{f=1; next} /^## \[/{f=0} f' CHANGELOG.md)"
if [ -z "$(printf '%s' "$PENDING" | tr -d '[:space:]')" ]; then
    echo "ERROR: '## [Unreleased]' is empty — write the notes for this release first" >&2
    exit 1
fi

# ── Confirm the bump against what is actually pending ─────────────────────────
# Non-interactive (CI, a pipe): --yes is REQUIRED, so the confirmation is not
# decorative.

LAST="$(git tag --sort=-v:refname | head -1)"
echo
echo "  Pending entries for v$VERSION (last release: ${LAST:-none}):"
echo "  ------------------------------------------------------------"
printf '%s\n' "$PENDING" | sed 's/^/  /'
echo "  ------------------------------------------------------------"
echo

if [ "$ASSUME_YES" != "1" ]; then
    if [ ! -t 0 ]; then
        echo "ERROR: not a terminal, so the bump cannot be confirmed. Re-run with --yes" >&2
        echo "       once you have checked the entries above." >&2
        exit 1
    fi
    printf "  Is %s the right number for these changes? [y/N] " "$VERSION"
    read -r reply
    case "$reply" in
        y|Y|yes|YES) ;;
        *) echo "  stopped; nothing has been changed." >&2; exit 1 ;;
    esac
fi

# ── Tests ─────────────────────────────────────────────────────────────────────
# Run before tagging: a pushed tag is the one thing here that cannot be taken
# back quietly.
#   - Skip (you have decided a failure is not a blocker): SKIP_TESTS=1

if [ "${SKIP_TESTS:-0}" != "1" ] && [ -d tests ]; then
    echo "Running the test suite (skip with SKIP_TESTS=1)..."
    if ! python3 -m pytest -q; then
        echo "ERROR: tests failed; not releasing." >&2
        exit 1
    fi
fi

# ── CHANGELOG rotation ────────────────────────────────────────────────────────

echo "Rotating CHANGELOG.md: [Unreleased] -> [$VERSION] - $TODAY"
sed -i "s/^## \[Unreleased\]/## [Unreleased]\n\n## [$VERSION] - $TODAY/" CHANGELOG.md

# ── Version bump ──────────────────────────────────────────────────────────────

echo "Bumping pyproject.toml version to $VERSION"
sed -i "s/^version = \".*\"/version = \"$VERSION\"/" pyproject.toml

ACTUAL="$(grep '^version = ' pyproject.toml | sed 's/version = "\(.*\)"/\1/')"
if [ "$ACTUAL" != "$VERSION" ]; then
    echo "ERROR: version in pyproject.toml is '$ACTUAL' after sed — check the file" >&2
    git checkout pyproject.toml CHANGELOG.md
    exit 1
fi

# ── Commit, tag, push ─────────────────────────────────────────────────────────

git add pyproject.toml CHANGELOG.md
git commit -m "Release v$VERSION"
git tag -a "v$VERSION" -m "canvas-tools v$VERSION"

echo "Pushing commit and tag v$VERSION to origin..."
git push origin main
git push origin "v$VERSION"

echo ""
echo "Done. v$VERSION is tagged and pushed."
echo "  https://github.com/cameronabrams/canvas-tools/releases/tag/v$VERSION"
