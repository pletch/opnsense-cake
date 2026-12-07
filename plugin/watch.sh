#!/bin/sh

# Copyright (c) 2026 Tim Pletcher
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright
#    notice, this list of conditions and the following disclaimer in the
#    documentation and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED ``AS IS'' AND ANY EXPRESS OR IMPLIED WARRANTIES,
# INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY
# AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
# AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY,
# OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

# For the daily opnsense-watch workflow: do the latest published release's
# packages have modules for the kernel firewalls run, and for the next one
# (kernels.sh)? Needs gh, logged in to the repository.
#
# - The released kernel missing: firewalls that update OPNsense lose CAKE
#   (each pipe falls back to its own scheduler) until a new release. Opens
#   an issue and fails.
# - A newer kernel, published but not released yet, missing: OPNsense
#   uploads kernel sets some days before the release that installs them,
#   which leaves time to add it to build.conf's KERNELS and release, so
#   firewalls keep CAKE on either side of the update. Opens an issue and
#   warns (::warning::), but passes.
#
# Writes a summary to GITHUB_STEP_SUMMARY if set. With DRY_RUN=1, opens no
# issue and says what it would open.
#
#	watch.sh

set -e

HERE=$(cd "$(dirname "$0")" && pwd)
. "${HERE}/build.conf"
WRK=$(mktemp -d -t cake-watch.XXXXXX)
trap 'rm -rf "${WRK}"' EXIT
SUMMARY=${GITHUB_STEP_SUMMARY:-/dev/null}

say() {
	echo "$1" | tee -a "${SUMMARY}"
}
# every way this can break says so, as a failure of the check rather
# than a compatibility change
fail() {
	echo "::error::$1"
	echo "Check failed: $1" >> "${SUMMARY}"
	exit 1
}
# open an issue with this title and body, unless one is open
issue() {
	if gh issue list --state open --search "in:title \"$1\"" --json number -q '.[].number' | grep -q .; then
		say "Issue already open: $1"
	elif [ "${DRY_RUN:-}" = 1 ]; then
		say "Would open an issue: $1"
	else
		gh issue create --title "$1" --body "$2"
	fi
}

OUT=$(sh "${HERE}/kernels.sh") || fail "cannot tell which kernels OPNsense ${SERIES} runs (kernels.sh)"
set -- $(echo "${OUT}" | awk '$1 == "released"')
RKSET=$2 RSHA=$3 CORE=$4
set -- $(echo "${OUT}" | awk '$1 == "newest"')
NKSET=$2 NSHA=$3

# the dummynet.ko files the latest release's modules match: from 1.5.19 one
# dummynet.sha256 per kernel's set, before that one for the package
TAG=$(gh release view --json tagName -q .tagName) || fail "no published release found"
for P in cake-kmod dummynet-st; do
	gh release download "${TAG}" --pattern "${P}-*.pkg" --dir "${WRK}" ||
	    fail "release ${TAG} has no ${P} package"
	tar --zstd -tf "${WRK}"/${P}-*.pkg 2> /dev/null | grep '/dummynet\.sha256$' > "${WRK}/${P}.files" ||
	    fail "the ${P} of ${TAG} records no dummynet.ko (no dummynet.sha256)"
	while read -r F; do
		tar --zstd -xOf "${WRK}"/${P}-*.pkg "${F}" 2> /dev/null
	done < "${WRK}/${P}.files" | sort -u > "${WRK}/${P}.known"
done
# CAKE needs cake-kmod's match; sub-tick release dummynet-st's too
covers() {
	grep -qx "$1" "${WRK}/cake-kmod.known" && grep -qx "$1" "${WRK}/dummynet-st.known"
}
PINNED=$(echo "${KERNELS}" | awk 'NF == 3 { print $2 }')

say "OPNsense ${CORE} (released) runs ${RKSET}: dummynet.ko ${RSHA}"
[ "${NSHA}" = "${RSHA}" ] || say "Published, not released yet: ${NKSET}: dummynet.ko ${NSHA}"
say "The ${TAG} packages have modules for: $(cat "${WRK}/cake-kmod.known" | tr '\n' ' ')"
say "plugin/build.conf KERNELS: $(echo "${PINNED}" | tr '\n' ' ')"

STATUS=0
if covers "${RSHA}"; then
	say "Released kernel: covered, CAKE keeps working on OPNsense ${CORE}."
else
	issue "OPNsense ${CORE} (${RKSET}) changes dummynet.ko: the packages need a release for it" \
	    "OPNsense ${CORE}, the release firmware updates install, runs \`${RKSET}\`, whose \`dummynet.ko\` has SHA256 \`${RSHA}\`. The latest release, ${TAG}, has no modules for it: on firewalls running it, each pipe keeps its own scheduler on the stock dummynet. Add \`${RKSET} ${RSHA} <its opnsense/src commit>\` to \`KERNELS\` in \`plugin/build.conf\` (ci-build.sh checks the commit against the kernel's version string), then release."
	echo "::error::the ${TAG} packages have no modules for OPNsense ${CORE}'s dummynet.ko"
	STATUS=1
fi
if [ "${NSHA}" != "${RSHA}" ]; then
	if covers "${NSHA}"; then
		say "Next kernel: covered, CAKE keeps working after the update to ${NKSET}."
	else
		issue "OPNsense ${NKSET} (not released yet) changes dummynet.ko: release before it does" \
		    "OPNsense has published \`${NKSET}\`, whose \`dummynet.ko\` has SHA256 \`${NSHA}\`, ahead of the release that installs it (firmware updates still install OPNsense ${CORE}). The latest release, ${TAG}, has no modules for it: firewalls updating to it would lose CAKE. Add \`${NKSET} ${NSHA} <its opnsense/src commit>\` to \`KERNELS\` in \`plugin/build.conf\`, keeping \`${RKSET}\`'s line, and release before OPNsense does, so firewalls keep CAKE on either side of the update. The kernel set can still change before its release: if it does, this issue's title changes too."
		echo "::warning::the ${TAG} packages have no modules for ${NKSET}, published but not released yet"
	fi
fi
for S in "${RSHA}" "${NSHA}"; do
	echo "${PINNED}" | grep -qx "${S}" ||
	    echo "::warning::plugin/build.conf's KERNELS has no line for dummynet.ko ${S}: add it for the next release"
done
exit ${STATUS}
