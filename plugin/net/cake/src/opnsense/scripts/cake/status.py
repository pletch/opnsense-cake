#!/usr/local/bin/python3

"""
    Copyright (c) 2026 Tim Pletcher
    All rights reserved.

    Redistribution and use in source and binary forms, with or without
    modification, are permitted provided that the following conditions are met:

    1. Redistributions of source code must retain the above copyright notice,
     this list of conditions and the following disclaimer.

    2. Redistributions in binary form must reproduce the above copyright
     notice, this list of conditions and the following disclaimer in the
     documentation and/or other materials provided with the distribution.

    THIS SOFTWARE IS PROVIDED ``AS IS'' AND ANY EXPRESS OR IMPLIED WARRANTIES,
    INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY
    AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
    AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY,
    OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
    SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
    INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
    CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
    ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
    POSSIBILITY OF SUCH DAMAGE.
    --------------------------------------------------------------------------------------
    CAKE kernel module status and the active CAKE schedulers, with their
    per-tin statistics, for the GUI.
"""
import json
import subprocess
import xml.etree.ElementTree as ET
from lib import cake_enabled, cake_pipes, dnctl_path, keep_tag_blockers, keep_tag_wanted, kmod_status, \
    rules_on_cake_pipes, set_active, shaper_pipes, st_status, subtick_settings, CONFIG, RELEASE_DEFAULT

# the shaper rules rc.d/dnctl hands the wrapper
SHAPER_RULES = '/usr/local/etc/dnctl.conf'

# tin names by diffserv mode, in the kernel's tin order, and the order
# tc(8) shows them in (by priority)
TINS = {
    0: (['Best Effort'], [0]),
    1: (['Best Effort', 'Bulk', 'Voice'], [1, 0, 2]),
    2: (['Best Effort', 'Bulk', 'Video', 'Voice'], [1, 0, 2, 3]),
    3: (['Tin %d' % i for i in range(8)], list(range(8))),
    4: (['Tin %d' % i for i in range(8)], list(range(8)))
}

# what a tin's line in the statistics always has; other lines are skipped
TIN_KEYS = {'sched', 'inst', 'diffserv', 'tin'}


def sysctl(name):
    """ read one sysctl, None if it can't be read
    :param name: sysctl name
    :return: str or None
    """
    out = subprocess.run(['/sbin/sysctl', '-n', name], capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else None


def tin_stats():
    """ per-tin statistics of every CAKE instance (cake-kmod 1.3 on)
    :return: {scheduler number: [instance: [tin: dict]]}, None without them
    """
    out = sysctl('net.inet.ip.dummynet.cake.stats')
    if out is None:
        return None
    result = dict()
    for line in out.split('\n'):
        parts = line.split()
        if len(parts) < 8 or len(parts) % 2 != 0:
            continue
        try:
            tin = {key: int(value) for key, value in zip(parts[0::2], parts[1::2])}
        except ValueError:
            continue
        if not TIN_KEYS <= tin.keys():
            continue  # not a tin's line
        names = TINS.get(tin['diffserv'], ([], []))[0]
        tin['name'] = names[tin['tin']] if tin['tin'] < len(names) else 'Tin %d' % tin['tin']
        result.setdefault(str(tin['sched']), dict()).setdefault(tin['inst'], dict())[tin['tin']] = tin
    # each instance's tins in display order
    for sched, instances in result.items():
        for inst, tins in instances.items():
            order = TINS.get(next(iter(tins.values()))['diffserv'], ([], sorted(tins)))[1]
            instances[inst] = [tins[i] for i in order if i in tins]
        result[sched] = [instances[inst] for inst in sorted(instances)]
    return result


def package_versions():
    """ the installed versions of the packages, {} when pkg does not answer (an update) """
    try:
        out = subprocess.run(['/usr/local/sbin/pkg', 'query', '%n %v', 'os-cake', 'cake-kmod', 'dummynet-st'],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return dict(line.split() for line in out.splitlines())


def sched_show(cake_loaded):
    """ what dnctl shows of the running schedulers, '' without any, None when it fails """
    try:
        out = subprocess.run([dnctl_path() if cake_loaded else '/sbin/dnctl', 'sched', 'show'],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    # it exits 0 without output also when its kernel query fails; the kernel's own count
    # tells (no such sysctl: dummynet is not loaded)
    if out.returncode != 0 or (not out.stdout.strip() and
                               sysctl('net.inet.ip.dummynet.schk_count') not in (None, '0')):
        return None
    return out.stdout


def running_pipes(shown, descriptions):
    """ what every pipe runs in the kernel, CAKE or not, and its rate in bit/s (0: none)
    :param shown: sched_show()
    :return: list of {pipe, description, scheduler, bandwidth}, None when dnctl failed; a
             bandwidth is None when its line is not understood
    """
    if shown is None:
        return None
    units = {'bit/s': 1, 'Kbit/s': 10 ** 3, 'Mbit/s': 10 ** 6, 'Gbit/s': 10 ** 9}
    result = []
    for line in shown.splitlines():
        parts = line.split()
        if parts and parts[0].endswith(':') and parts[0][:-1].isdigit():
            # dnctl pads the number to five digits
            pipe = str(int(parts[0][:-1]))
            rate = None
            if parts[1:2] == ['unlimited']:
                rate = 0
            elif len(parts) > 2 and parts[2] in units:
                rate = round(float(parts[1]) * units[parts[2]])
            result.append({'pipe': pipe, 'description': descriptions.get(pipe, ''),
                           'scheduler': None, 'bandwidth': rate})
        elif len(parts) > 3 and parts[0] == 'sched' and parts[2] == 'type' and result \
                and result[-1]['pipe'] == parts[1]:
            result[-1]['scheduler'] = parts[3]
    return result


def pipe_descriptions():
    """ traffic shaper pipe descriptions by pipe number
    :return: dict
    """
    result = dict()
    try:
        for pipe in ET.parse(CONFIG).getroot().findall('./OPNsense/TrafficShaper/pipes/pipe'):
            if (pipe.findtext('number') or '').isdigit():
                result[str(int(pipe.findtext('number')))] = pipe.findtext('description') or ''
    except (OSError, ET.ParseError):
        pass
    return result


def subtick_status():
    """ dummynet-st: whether it is wanted, usable and loaded, and its releases between ticks
    :return: dict
    """
    result = st_status()
    try:
        result['enabled'], result['release_us'], result['scope'] = subtick_settings()
    except (OSError, ET.ParseError):
        result['enabled'], result['release_us'], result['scope'] = False, RELEASE_DEFAULT, 'cake'
    if result['loaded']:
        for name in ['release_us', 'release_wakeups', 'release_pkts', 'release_late_us',
                     'release_late_max', 'release_catchups', 'release_keep_tag']:
            value = sysctl('net.inet.ip.dummynet.' + name)
            result['now_' + name] = int(value) if value is not None and value.isdigit() else None
    # "Skip ipfw on output for traffic shaped inbound": asked for, in effect, and what stops it now
    try:
        wanted = keep_tag_wanted()
        blockers = keep_tag_blockers() if wanted or result.get('now_release_keep_tag') else []
    except (OSError, ET.ParseError):
        wanted, blockers = False, []
    result['keep_tag'] = {'wanted': wanted, 'on': bool(result.get('now_release_keep_tag')),
                          'blockers': blockers}
    return result


if __name__ == '__main__':
    result = kmod_status()
    st = subtick_status()
    result['subtick'] = st
    if st['loaded']:
        # CAKE is built into the loaded dummynet, dn_cake.ko does not apply
        result['usable'], result['reason'] = True, ''
    result['status'] = 'ok'
    result['packages'] = package_versions()
    result['schedulers'] = []
    # dummynet times everything in clock ticks, and FreeBSD drops to 100 Hz
    # in a virtual machine
    hz = sysctl('kern.hz')
    result['hz'] = int(hz) if hz is not None and hz.isdigit() else None
    result['vm_guest'] = sysctl('kern.vm_guest')
    # CAKE entries the wrapper skips or changes, as it logs them
    result['warnings'] = []
    try:
        cake_pipes(result['warnings'])
    except (OSError, ET.ParseError):
        pass
    # shaper rules that bypass CAKE, which the wrapper cannot see from the pipes alone
    try:
        result['warnings'].extend(rules_on_cake_pipes())
    except (OSError, ET.ParseError):
        pass
    try:
        cake_on = cake_enabled() > 0
    except (OSError, ET.ParseError):
        cake_on = False
    # whether a CAKE entry is enabled: the page tells a module not loaded yet from one missing
    result['cake_on'] = cake_on
    # the fork is wanted for the CAKE pipes, or for all pipes if the shaper has any
    st_needed = cake_on or (st['scope'] == 'all' and shaper_pipes(SHAPER_RULES))
    # the page offers the retry action for a crash that keeps it out
    st['retry'] = st_needed and st['enabled'] and st['held']
    if st_needed and st['enabled'] and not st['loaded']:
        result['warnings'].append('dummynet-st is not in use: %s; %s used instead (see the system log)' % (
            st['reason'] or 'it did not load',
            "the kernel's built-in CAKE is" if st['builtin'] else 'the stock dummynet and dn_cake.ko are'))
    kt = st['keep_tag']
    if st['loaded'] and kt['wanted'] and not kt['on']:
        for blocker in kt['blockers'] or ['Apply has not run since it was ticked']:
            result['warnings'].append('released inbound packets do not skip ipfw on output: %s' % blocker)
    if st['loaded'] and kt['on'] and kt['blockers']:
        # a ruleset loaded since the last Apply (captive portal's) acts on output: the
        # service shows stopped until Apply turns the skip off
        for blocker in kt['blockers']:
            result['warnings'].append('released inbound packets skip ipfw on output, but %s: Apply on '
                                      'this page to stop that' % blocker)
        set_active(False)
    if st['loaded'] and st['current'] is False:
        result['warnings'].append('the loaded dummynet_st.ko is not the one installed: Apply replaces it')
    if result['current'] is False:
        result['warnings'].append('the loaded dn_cake.ko is not the one installed: Apply replaces it, '
                                  'unless a CAKE pipe the plugin does not manage holds it (see the system log)')
    cake_loaded = result['loaded'] or st['loaded']
    shown = sched_show(cake_loaded)
    if shown is None:
        result['warnings'].append('dnctl failed: what the pipes run is not known')
    if cake_loaded and shown is not None:
        sched = None
        for line in shown.split('\n'):
            parts = line.split()
            if len(parts) > 3 and parts[0] == 'sched' and parts[2] == 'type':
                sched = parts[1] if parts[3] == 'CAKE' else None
            elif sched is not None and parts and parts[0] == 'CAKE':
                result['schedulers'].append({'sched': sched, 'config': line.strip()})
                sched = None
    # None: the module has no statistics (cake-kmod before 1.3)
    stats = tin_stats() if cake_loaded else None
    result['stats_available'] = stats is not None
    descriptions = pipe_descriptions()
    result['pipes'] = running_pipes(shown, descriptions)
    for scheduler in result['schedulers']:
        scheduler['description'] = descriptions.get(scheduler['sched'], '')
        scheduler['instances'] = stats.get(scheduler['sched'], []) if stats else []
    print(json.dumps(result))
