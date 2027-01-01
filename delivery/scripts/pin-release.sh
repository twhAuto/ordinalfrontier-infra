#!/usr/bin/env bash
# Opens the pull request that deploys one release by pinning it. The release is the
# reference that a main build of the application prints and archives in
# artifacts/release/reference.txt; an earlier one goes back to that release. The pin is on
# the release branch of this repository. No working tree is touched.

set -Eeuo pipefail

if [[ "$#" -ne 1 || ! "$1" =~ ^[a-z0-9][a-z0-9._:/-]*:([0-9a-f]{40})@sha256:[0-9a-f]{64}$ ]]; then
  echo "Usage: $0 <repository>:<revision>@sha256:<digest>" >&2
  exit 1
fi
reference="$1"
revision="${BASH_REMATCH[1]}"
: "${BATTLEFIELD_APPLICATION_DIR:?Name a checkout of the application}"
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=delivery/lib/application-files.sh
source "${project_dir}/delivery/lib/application-files.sh"
cd -- "${project_dir}"

git -C "${application_dir}" fetch --quiet origin main
git fetch --quiet origin release
if ! git -C "${application_dir}" merge-base --is-ancestor "${revision}" origin/main; then
  echo "${revision} is not in the history of the application's main." >&2
  exit 1
fi
current="$(git show origin/release:release)"
if [[ "${current}" == "${reference}" ]]; then
  echo "Production is already pinned to this release."
  exit 0
fi
current_revision="${current%@*}"
current_revision="${current_revision##*:}"

# Lists the application's merges between two releases, linked to its repository from here.
merges() {
  git -C "${application_dir}" log --first-parent --format='- twhAuto/autonomous_battlefield@%h %s' "$1..$2" |
    sed -E 's~(^|[ (])#([0-9]+)~\1twhAuto/autonomous_battlefield#\2~g'
}

if git -C "${application_dir}" merge-base --is-ancestor "${current_revision}" "${revision}"; then
  action="Release"
  summary="Merged into the application's \`main\` since the current pin:"
  changes="$(merges "${current_revision}" "${revision}")"
else
  action="Go back to"
  summary="This removes from production:"
  changes="$(merges "${revision}" "${current_revision}")"
fi

task_protocol() {
  git -C "${application_dir}" show "$1:${application_task_protocol}" 2>/dev/null | sed -nE 's/^const ProtocolVersion = ([0-9]+)$/\1/p' || true
}

# The CLI worker moves to a release only after the delivery, and the gateway refuses a worker of
# another protocol. This compares the two pins, not what the worker runs at the moment.
current_protocol="$(task_protocol "${current_revision}")"
protocol="$(task_protocol "${revision}")"
update="\`battlefield-platform/cli\` with \`apply\`"
if [[ -z "${current_protocol}" || -z "${protocol}" ]]; then
  worker="The task protocol of the two releases could not be compared, because \`${application_task_protocol}\` does not state it in both. The AI gateway refuses a CLI worker of another protocol than this release has; then run ${update} after the delivery."
elif [[ "${current_protocol}" != "${protocol}" ]]; then
  worker="**The CLI worker must follow.** The task protocol is ${protocol} in this release and ${current_protocol} in the one pinned before, and the AI gateway refuses a worker of another protocol. Run ${update} right after the delivery. Until then, CLI models answer nothing, unless the worker already runs a release with protocol ${protocol}."
else
  worker="Both releases use task protocol ${protocol}, so the AI gateway accepts a CLI worker of the release pinned before. If this release changes the model catalog, also run ${update} after the delivery. Until then, the changed models can be unavailable."
fi

index="$(mktemp -d)"
trap 'rm -rf -- "${index}"' EXIT
export GIT_INDEX_FILE="${index}/index"
git read-tree origin/release
blob="$(printf '%s\n' "${reference}" | git hash-object -w --stdin)"
git update-index --add --cacheinfo "100644,${blob},release"
title="${action} ${revision:0:12}"
commit="$(git commit-tree "$(git write-tree)" -p origin/release -m "${title}")"
branch="pin/${revision:0:12}-$(date -u +%Y%m%d%H%M%S)"
git push --quiet origin "${commit}:refs/heads/${branch}"
gh pr create --base release --head "${branch}" --title "${title}" --body "Merging this deploys \`${revision}\` to production; the pin was \`${current_revision}\`.

${worker}

${summary}

${changes:-- no merges}"
