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

# Build the cake-kmod package on an OPNsense machine of the target series.
# SRCDIR must hold the opnsense/src tree of that series with sys, sbin/ipfw
# and share/mk; its dummynet must be the stock one. It builds dnctl, and
# dn_cake.ko for the running kernel; with SETS_FILE (ci-build.sh), a
# dn_cake.ko for each kernel listed there instead, one line each: a name,
# its source tree, its dummynet.ko, and a file with its version string.
#
#	build.sh [output directory]

set -e

VERSION=1.5.19
# where the sources of the package are published
WWW=${WWW:-https://github.com/pletch/opnsense-cake}
SRCDIR=${SRCDIR:-/usr/src}
TOP=$(cd "$(dirname "$0")/../.." && pwd)
OUT=$(mkdir -p "${1:-.}" && cd "${1:-.}" && pwd)
WRK=$(mktemp -d -t cake-kmod)
STAGE=${WRK}/stage
trap 'rm -rf "${WRK}"' EXIT

for FILE in sys/netpfil/ipfw/ip_dn_private.h sbin/ipfw/Makefile share/mk/src.opts.mk; do
	if [ ! -f "${SRCDIR}/${FILE}" ]; then
		echo ">>> ${SRCDIR}/${FILE} is missing" >&2
		exit 1
	fi
done
if grep -q DN_WIRE_LEN "${SRCDIR}/sys/netpfil/ipfw/dn_sched.h"; then
	echo ">>> ${SRCDIR} has a patched dummynet, cake-kmod is for the stock one" >&2
	exit 1
fi

# the kernels: by default the running one, with SRCDIR's sources
if [ -z "${SETS_FILE:-}" ]; then
	SETS_FILE=${WRK}/sets
	sysctl -n kern.version | head -1 > "${WRK}/version"
	echo "local ${SRCDIR} ${DUMMYNET:-/boot/kernel/dummynet.ko} ${WRK}/version" > "${SETS_FILE}"
fi

# per kernel, in /usr/local/libexec/cake/kernels/<name>/: dn_cake.ko, the version
# string of the kernel it is built for (for the CAKE page to name), and the
# SHA256 of the dummynet.ko it is built against. The module depends on
# dummynet's internal structures, which only show in that file (OPNsense
# builds its kernels reproducibly, so it changes only when dummynet or a
# header it uses does); os-cake loads the one listing the dummynet.ko in use,
# by its path. Not under /boot/modules: kldxref, at boot and after installs,
# would write a linker.hints into every directory there, which no package owns
mkdir -p "${STAGE}/usr/local/libexec/cake/kernels" \
    "${STAGE}/usr/local/share/licenses/cake-kmod"
while read -r NAME SRC DN VERSION_FILE <&3; do
	echo ">>> Building dn_cake.ko for ${NAME}: $(cat "${VERSION_FILE}")"
	if grep -q DN_WIRE_LEN "${SRC}/sys/netpfil/ipfw/dn_sched.h"; then
		echo ">>> ${SRC} has a patched dummynet, cake-kmod is for the stock one" >&2
		exit 1
	fi
	SET=${STAGE}/usr/local/libexec/cake/kernels/${NAME}
	mkdir -p "${SET}"
	rm -rf "${WRK}/kmod"
	cp -R "${TOP}/sys" "${WRK}/kmod"
	make -C "${WRK}/kmod/modules/dn_sched_cake" SYSDIR="${SRC}/sys" \
	    > "${WRK}/kmod.log" 2>&1 || { tail -20 "${WRK}/kmod.log"; exit 1; }
	install -m 555 "${WRK}/kmod/modules/dn_sched_cake/dn_cake.ko" "${SET}/dn_cake.ko"
	head -1 "${VERSION_FILE}" > "${SET}/kernel.version"
	sha256 -q "${DN}" > "${SET}/dummynet.sha256"
	# the FreeBSD release, the same for all, checked before any is loaded
	RELEASE=$(awk '{ print $2 }' "${VERSION_FILE}" | cut -d- -f1)
	if [ -f "${STAGE}/usr/local/libexec/cake/kernel" ] &&
	    [ "$(cat "${STAGE}/usr/local/libexec/cake/kernel")" != "${RELEASE}" ]; then
		echo ">>> ${NAME} is FreeBSD ${RELEASE}, the others $(cat "${STAGE}/usr/local/libexec/cake/kernel")" >&2
		exit 1
	fi
	echo "${RELEASE}" > "${STAGE}/usr/local/libexec/cake/kernel"
done 3< "${SETS_FILE}"

echo ">>> Building dnctl"
mkdir -p "${WRK}/src/sbin"
cp -R "${SRCDIR}/sbin/ipfw" "${SRCDIR}/sbin/Makefile.inc" "${WRK}/src/sbin/"
patch -s -d "${WRK}/src" -p1 < "${TOP}/patches/ipfw-cake.patch"
# no separate debug file: its CRC, in the binary, would depend on the
# build directory, and the build should be reproducible
IPFW_MAKE="make -C ${WRK}/src/sbin/ipfw -m ${SRCDIR}/share/mk SRCTOP=${SRCDIR} MK_TESTS=no MK_DEBUG_FILES=no"
${IPFW_MAKE} > "${WRK}/ipfw.log" 2>&1 || { tail -20 "${WRK}/ipfw.log"; exit 1; }

echo ">>> Staging files"
strip -o "${STAGE}/usr/local/libexec/cake/dnctl" "$(${IPFW_MAKE} -V .OBJDIR)/ipfw"
chmod 555 "${STAGE}/usr/local/libexec/cake/dnctl"
sed -n '/^\/\*-/,/^ \*\//p' "${TOP}/sys/netpfil/ipfw/dn_sched_cake.c" \
    > "${STAGE}/usr/local/share/licenses/cake-kmod/LICENSE"

cat > "${WRK}/+MANIFEST" <<EOM
name: cake-kmod
version: "${VERSION}"
origin: net/cake-kmod
comment: "CAKE scheduler kernel module for dummynet"
maintainer: "Tim Pletcher"
www: "${WWW}"
prefix: "/"
abi: "$(pkg config abi)"
arch: "$(pkg config abi | tr '[:upper:]' '[:lower:]')"
licenselogic: "single"
licenses: [ "BSD3CLAUSE" ]
desc: <<EOD
$(cat "$(dirname "$0")/pkg-descr")
EOD
scripts: {
  post-install: "rm -f /boot/modules/dn_cake.ko; kldxref /boot/modules; if [ -f /usr/local/opnsense/scripts/cake/dnctl.py -a -x /usr/local/sbin/configctl ]; then echo Reloading traffic shaper; /usr/local/sbin/configctl shaper reload; fi"
  post-deinstall: "kldunload -n dn_cake.ko 2> /dev/null; kldxref /boot/modules"
}
EOM
(cd "${STAGE}" && find . -type f | sed 's,^\./,/,' | sort) > "${WRK}/plist"
# and the package's own directories, so a delete removes them once empty
(cd "${STAGE}" && find ./usr/local/libexec/cake -type d | sed 's,^\./,@dir /,' | sort -r) >> "${WRK}/plist"

# reproducible: every file at SOURCE_DATE_EPOCH, if set (plugin/build.sh
# sets it), as pkg records the files' own times
EPOCH=
if [ -n "${SOURCE_DATE_EPOCH:-}" ]; then
	find "${STAGE}" -exec env TZ=UTC touch -h \
	    -t "$(TZ=UTC date -r "${SOURCE_DATE_EPOCH}" +%Y%m%d%H%M.%S)" {} +
	EPOCH="-t ${SOURCE_DATE_EPOCH}"
fi
pkg create ${EPOCH} -M "${WRK}/+MANIFEST" -r "${STAGE}" -p "${WRK}/plist" -o "${OUT}"
echo ">>> Created ${OUT}/cake-kmod-${VERSION}.pkg for FreeBSD $(cat "${STAGE}/usr/local/libexec/cake/kernel"), kernels: $(ls "${STAGE}/usr/local/libexec/cake/kernels" | tr '\n' ' ')"
