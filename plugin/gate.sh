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

# The release gate: refuse to release packages without modules for the
# kernel of the OPNsense release firewalls run (kernels.sh), which would
# leave every firewall that installs them without CAKE until OPNsense's
# next release. The packages' kernels are build.conf's KERNELS, so this
# checks build.conf, before the build. A kernel that is published but not
# released yet (staged) only gets a warning if it is missing.
#
#	gate.sh

set -e

HERE=$(cd "$(dirname "$0")" && pwd)
. "${HERE}/build.conf"
KNOWN=$(echo "${KERNELS}" | awk 'NF == 3 { print $2 }')
OUT=$(sh "${HERE}/kernels.sh")
echo "${OUT}"
set -- $(echo "${OUT}" | awk '$1 == "released"')
RKSET=$2 RSHA=$3 CORE=$4
set -- $(echo "${OUT}" | awk '$1 == "newest"')
NKSET=$2 NSHA=$3

if ! echo "${KNOWN}" | grep -qx "${RSHA}"; then
	echo ">>> gate: OPNsense ${CORE} runs ${RKSET}, whose dummynet.ko (${RSHA}) is not in build.conf's KERNELS:" \
	    "the packages would not load CAKE on it. Add it, or wait for the release." >&2
	exit 1
fi
echo ">>> gate: the packages have modules for OPNsense ${CORE} (${RKSET})"
if [ "${NSHA}" != "${RSHA}" ]; then
	if echo "${KNOWN}" | grep -qx "${NSHA}"; then
		echo ">>> gate: and for the next kernel, ${NKSET}, not released yet"
	else
		echo ">>> gate: warning: not for ${NKSET}, published but not released yet, whose dummynet.ko" \
		    "(${NSHA}) differs: firewalls updating to it will need the next release" >&2
	fi
fi
