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

# Which OPNsense kernels of the series in build.conf firewalls run, and
# which comes next, for the opnsense-watch workflow and the release gate
# (gate.sh). Two lines, each the kernel set, the SHA256 of its dummynet.ko
# and a version:
#
#	released kernel-26.7.10-amd64.txz <sha256> 26.7.10p2
#	newest kernel-26.7.11-amd64.txz <sha256> 26.7.11
#
# "released" is the kernel of the OPNsense release that firmware updates
# install: the newest kernel set no newer than the opnsense package in the
# series' update repository (its version is the third field). "newest" is
# the newest kernel set published, which OPNsense uploads some days before
# the release that installs it: until then it is staged, not released.
# A kernel set with a suffix (26.7.8_4) is a test or hotfix build, skipped.
# Needs curl, tar with zstd and xz, and sha256sum or sha256. Exits 1, with
# the reason on stderr, if the layout is not as expected.
#
#	kernels.sh

set -e

HERE=$(cd "$(dirname "$0")" && pwd)
. "${HERE}/build.conf"
BASE=https://pkg.opnsense.org/${ABI}/${SERIES}
ARCH=${ABI##*:}
WRK=$(mktemp -d -t cake-kernels.XXXXXX)
trap 'rm -rf "${WRK}"' EXIT

fail() {
	echo "kernels.sh: $1" >&2
	exit 1
}
digest() {
	if command -v sha256sum > /dev/null; then
		sha256sum "$1" | cut -d' ' -f1
	else
		sha256 -q "$1"
	fi
}
# the SHA256 of a kernel set's dummynet.ko
dummynet() {
	curl -fsSLo "${WRK}/$1" --retry 3 "${BASE}/sets/$1" || fail "cannot download ${BASE}/sets/$1"
	tar -xOf "${WRK}/$1" ./boot/kernel/dummynet.ko > "${WRK}/dummynet.ko" 2> /dev/null &&
	    [ -s "${WRK}/dummynet.ko" ] || fail "$1 has no ./boot/kernel/dummynet.ko (layout changed?)"
	rm "${WRK}/$1"
	digest "${WRK}/dummynet.ko"
}

# the kernel sets of the series, as versions, oldest first
curl -fsSL --retry 3 "${BASE}/sets/" > "${WRK}/listing" || fail "cannot list ${BASE}/sets/"
grep -oE "kernel-${SERIES}(\.[0-9]+)*-${ARCH}\.txz" "${WRK}/listing" |
    sed "s/^kernel-//; s/-${ARCH}\.txz\$//" | sort -u -V > "${WRK}/versions"
[ -s "${WRK}/versions" ] || fail "no kernel-${SERIES}*-${ARCH}.txz in ${BASE}/sets/ (layout changed?)"

# the opnsense package firmware updates install, e.g. 26.7.10p2 or 26.7.10_2
curl -fsSLo "${WRK}/packagesite.pkg" --retry 3 "${BASE}/latest/packagesite.pkg" ||
    fail "cannot download ${BASE}/latest/packagesite.pkg"
tar -xOf "${WRK}/packagesite.pkg" packagesite.yaml 2> /dev/null > "${WRK}/packagesite.yaml" ||
    fail "${BASE}/latest/packagesite.pkg has no packagesite.yaml (layout changed?)"
CORE=$(grep -o '"name":"opnsense","origin":"opnsense/opnsense","version":"[^"]*"' "${WRK}/packagesite.yaml" |
    head -1 | sed 's/.*"version":"\([^"]*\)"/\1/')
[ -n "${CORE}" ] || fail "no opnsense package in ${BASE}/latest (layout changed?)"
CORE_BASE=$(echo "${CORE}" | sed 's/[_p][0-9]*$//')

# the newest kernel set not newer than that release
RELEASED=$( (cat "${WRK}/versions"; echo "${CORE_BASE}") | sort -V |
    awk -v core="${CORE_BASE}" '$0 == core { print prev; exit } { prev = $0 }')
grep -qx "${CORE_BASE}" "${WRK}/versions" && RELEASED=${CORE_BASE}
[ -n "${RELEASED}" ] || fail "no kernel set for OPNsense ${CORE} in ${BASE}/sets/"
NEWEST=$(tail -1 "${WRK}/versions")

echo "released kernel-${RELEASED}-${ARCH}.txz $(dummynet "kernel-${RELEASED}-${ARCH}.txz") ${CORE}"
echo "newest kernel-${NEWEST}-${ARCH}.txz $(dummynet "kernel-${NEWEST}-${ARCH}.txz") ${NEWEST}"
