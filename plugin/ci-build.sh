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

# Build the packages from scratch on FreeBSD (or OPNsense) of the series'
# release, as the CI does: for each kernel in build.conf, its kernel set,
# whose dummynet.ko must have the SHA256 given, and opnsense/src at the
# commit its version names; opnsense/plugins at the commit given. Writes the packages, SHA256SUMS and CONTENTS
# (the SHA256 of every file in each package) to the output directory.
#
#	ci-build.sh output-directory [release tag to compare with]
#
# With a tag, the published packages of that release are fetched and their
# contents compared with the build's: any difference fails.

set -e

HERE=$(cd "$(dirname "$0")" && pwd)
. "${HERE}/build.conf"
OUT=$(mkdir -p "$1" && cd "$1" && pwd)
TAG=${2:-}
REPO=${REPO:-pletch/opnsense-cake}
if [ "$(pkg config abi)" != "${ABI}" ]; then
	echo ">>> This is $(pkg config abi), the ${SERIES} packages need ${ABI}" >&2
	exit 1
fi
SETS=https://pkg.opnsense.org/${ABI}/${SERIES}/sets
WRK=$(mktemp -d -t cake-ci)
trap 'rm -rf "${WRK}"' EXIT

# each kernel of build.conf: its kernel set, whose dummynet.ko must have the
# SHA256 given, and whose version string ("FreeBSD 15.1-RELEASE-p6
# stable/26.7-n284176-c962f76493b6 SMP") must name the commit given; the
# packages record it. Its sources, at that commit, build its modules. One
# line per kernel in ${WRK}/sets for the package builds: a name (the kernel
# set's version), the source tree, the dummynet.ko, its version string's file
: > "${WRK}/sets"
echo "${KERNELS}" | awk 'NF == 3' > "${WRK}/kernels"
[ -s "${WRK}/kernels" ] || { echo ">>> build.conf lists no KERNELS" >&2; exit 1; }
I=0
while read -r KSET DUMMYNET_SHA256 COMMIT <&3; do
	I=$((I + 1))
	NAME=$(echo "${KSET}" | sed -n 's/^kernel-\(.*\)-[a-z0-9]*\.txz$/\1/p')
	[ -n "${NAME}" ] || { echo ">>> ${KSET}: not a kernel set name" >&2; exit 1; }
	K="${WRK}/kernel${I}"
	echo ">>> dummynet.ko from ${SETS}/${KSET}"
	mkdir "${K}"
	fetch -qo "${K}/${KSET}" "${SETS}/${KSET}"
	tar -xf "${K}/${KSET}" -C "${K}" ./boot/kernel/dummynet.ko ./boot/kernel/kernel
	rm "${K}/${KSET}"
	# the package records this dummynet.ko as one the modules match, so it
	# has to be the one the pinned sources are known to match
	DIGEST=$(sha256 -q "${K}/boot/kernel/dummynet.ko")
	if [ "${DIGEST}" != "${DUMMYNET_SHA256}" ]; then
		echo ">>> ${KSET} has dummynet.ko ${DIGEST}, build.conf expects ${DUMMYNET_SHA256}" >&2
		exit 1
	fi
	strings "${K}/boot/kernel/kernel" | grep -m 1 -E '^FreeBSD [0-9]+\.[0-9]+-[A-Z]+' > "${K}/version"
	KCOMMIT=$(sed -n 's/.*-n[0-9]*-\([0-9a-f]\{7,\}\) .*/\1/p' "${K}/version")
	echo ">>> ${KSET}: $(cat "${K}/version")"
	case "${KCOMMIT:-none}" in
	none)
		echo ">>> no source commit in ${KSET}'s kernel version" >&2
		exit 1
		;;
	esac
	case "${COMMIT}" in
	"${KCOMMIT}"*)
		;;
	*)
		echo ">>> ${KSET} is built from opnsense/src ${KCOMMIT}, build.conf pins ${COMMIT}" >&2
		exit 1
		;;
	esac
	echo ">>> opnsense/src ${COMMIT}"
	git clone -q --filter=blob:none --no-checkout --sparse -b "stable/${SERIES}" \
	    https://github.com/opnsense/src.git "${WRK}/src${I}"
	git -C "${WRK}/src${I}" sparse-checkout set sys sbin/ipfw share/mk
	git -C "${WRK}/src${I}" checkout -q "${COMMIT}"
	echo "${NAME} ${WRK}/src${I} ${K}/boot/kernel/dummynet.ko ${K}/version" >> "${WRK}/sets"
done 3< "${WRK}/kernels"

# dnctl and the licence texts from the newest kernel's source
SETS_FILE="${WRK}/sets" SRCDIR="${WRK}/src${I}" ST_ALSO_DUMMYNET="${ST_ALSO_DUMMYNET:-}" \
    SERIES="${SERIES}" PLUGINS_COMMIT="${PLUGINS_COMMIT}" \
    PLUGINS_TREE="${WRK}/plugins" sh "${HERE}/build.sh" "${OUT}"

# the SHA256 of every file of each package in a directory
contents() {
	for P in "$1"/*.pkg; do
		rm -rf "${WRK}/x" && mkdir "${WRK}/x"
		tar -xf "${P}" -C "${WRK}/x"
		(cd "${WRK}/x" && find . -type f | sort | xargs sha256 -r) |
		    sed "s| \./| $(basename "${P}"):|"
	done
}

cd "${OUT}"
sha256 -r *.pkg | sed 's/ /  /' > SHA256SUMS
contents "${OUT}" > CONTENTS
echo ">>> Built for ${SERIES} with plugins ${PLUGINS_COMMIT}, kernels:"
awk '{ print "    " $1 }' "${WRK}/sets"
cat SHA256SUMS
grep -E 'dn_cake.ko|dummynet_st.ko|libexec/cake/dnctl' CONTENTS

if [ -n "${TAG}" ]; then
	mkdir "${WRK}/release"
	for P in *.pkg; do
		fetch -qo "${WRK}/release/${P}" \
		    "https://github.com/${REPO}/releases/download/${TAG}/${P}"
	done
	contents "${WRK}/release" > "${WRK}/release.contents"
	if diff -u "${WRK}/release.contents" CONTENTS; then
		echo ">>> Same contents as the ${TAG} release packages"
	else
		echo ">>> Contents differ from the ${TAG} release packages" >&2
		exit 1
	fi
fi
