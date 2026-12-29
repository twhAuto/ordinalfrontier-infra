#!/usr/bin/env bash
# Clones the application into BATTLEFIELD_APPLICATION_DIR for a job that reads its files.
#
#   checkout-application.sh pinned   at the release that the pin on the release branch names
#   checkout-application.sh main     at main, for delivery, which checks the pin itself first

set -Eeuo pipefail

if [[ "$#" -ne 1 || ! "$1" =~ ^(pinned|main)$ ]]; then
  echo "Usage: $0 pinned | main" >&2
  exit 2
fi
directory="${BATTLEFIELD_APPLICATION_DIR:?Name the folder for the checkout}"

# Not a Jenkins checkout, which would report the build on the application's commit.
git clone --quiet --single-branch --branch main https://github.com/twhAuto/autonomous_battlefield.git "${directory}"
if [[ "$1" == pinned ]]; then
  pin="$(git show origin/release:release)"
  if [[ ! "${pin}" =~ :([0-9a-f]{40})@sha256:[0-9a-f]{64}$ ]]; then
    echo 'The release branch holds no valid pin.' >&2
    exit 1
  fi
  revision="${BASH_REMATCH[1]}"
  if ! git -C "${directory}" merge-base --is-ancestor "${revision}" HEAD; then
    echo "The pinned release ${revision} is not in the history of the application's main." >&2
    exit 1
  fi
  git -C "${directory}" checkout --quiet --detach "${revision}"
fi
echo "Files of the application: $1 at $(git -C "${directory}" rev-parse HEAD)"
