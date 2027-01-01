#!/usr/bin/env python3
"""
Unit tests for the os-cake wrapper's handling of config.xml
(plugin/net/cake/src/opnsense/scripts/cake/lib): which pipes get CAKE,
with which arguments, and which are skipped or changed, with the message
the wrapper logs and the CAKE page shows; and whether the loaded dn_cake.ko
is the installed one. Runs anywhere with Python 3.

    python3 test/plugin-lib.py
"""
import os
import sys
import tempfile
import unittest
import unittest.mock

# no __pycache__ in the plugin's source tree, which is packaged as it is
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'plugin', 'net', 'cake',
                                'src', 'opnsense', 'scripts', 'cake'))
import lib  # noqa: E402
import status  # noqa: E402

# the tests below that do not set up module sets see none: the single-module layout
lib.KMOD_SETS = lib.ST_SETS = os.path.join(tempfile.gettempdir(), 'cake-test-no-sets', 'none')


def config(shaper_pipes, cake_pipes, queues=(), rules=()):
    """ a config.xml with traffic shaper pipes (uuid, number, mask), queues (uuid, pipe uuid), rules
    (uuid, target uuid, fields) and CAKE entries (uuid, pipe, fields) """
    xml = '<opnsense><OPNsense><TrafficShaper><pipes>'
    for uuid, number, mask in shaper_pipes:
        xml += '<pipe uuid="%s"><number>%s</number>%s</pipe>' % (
            uuid, number, '' if mask is None else '<mask>%s</mask>' % mask)
    xml += '</pipes><queues>'
    for uuid, pipe in queues:
        xml += '<queue uuid="%s"><pipe>%s</pipe></queue>' % (uuid, pipe)
    xml += '</queues><rules>'
    for uuid, target, fields in rules:
        xml += '<rule uuid="%s"><target>%s</target>%s</rule>' % (
            uuid, target, ''.join('<%s>%s</%s>' % (k, v, k) for k, v in fields.items()))
    xml += '</rules></TrafficShaper><Cake><pipes>'
    for uuid, pipe, fields in cake_pipes:
        xml += '<pipe uuid="%s"><pipe>%s</pipe>%s</pipe>' % (
            uuid, pipe, ''.join('<%s>%s</%s>' % (k, v, k) for k, v in fields.items()))
    xml += '</pipes></Cake></OPNsense></opnsense>'
    f = tempfile.NamedTemporaryFile('w', suffix='.xml', delete=False)
    f.write(xml)
    f.close()
    return f.name


class KmodHeld(unittest.TestCase):
    """ dn_cake.ko stays out after a panic or two unclean ends in a row with it in use """
    NAMES = ('KMOD_LOADING', 'KMOD_ACTIVE', 'KMOD_ACTIVE_BOOT', 'KMOD_UNCLEAN', 'KMOD_HELD')

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(lib, n) for n in self.NAMES + ('previous_boot_end', 'crash_saved_since')}
        for n in self.NAMES:
            setattr(lib, n, os.path.join(self.dir.name, n))
        self.end, self.dump = None, False
        lib.previous_boot_end = lambda: self.end
        lib.crash_saved_since = lambda path: self.dump

    def tearDown(self):
        for n, value in self.saved.items():
            setattr(lib, n, value)
        self.dir.cleanup()

    def boot(self, end=None, dump=False):
        """ the next boot: /var/run is empty """
        self.end, self.dump = end, dump
        if os.path.exists(lib.KMOD_ACTIVE_BOOT):
            os.unlink(lib.KMOD_ACTIVE_BOOT)

    def judge(self):
        """ as the wrapper's runs in one boot do
        :return: why it stays out, None when it may be loaded
        """
        lib.kmod_judge()
        held = lib.kmod_held()
        lib.kmod_judge()
        self.assertEqual(lib.kmod_held(), held)
        return held

    def markers(self):
        return sorted(os.listdir(self.dir.name))

    def test_first_load(self):
        self.assertIsNone(self.judge())
        self.assertTrue(lib.kmod_active(True))
        self.assertIsNone(self.judge())         # this boot's own marker
        self.assertEqual(self.markers(), ['KMOD_ACTIVE', 'KMOD_ACTIVE_BOOT'])

    def test_panic_and_retry(self):
        lib.kmod_active(True)
        self.boot('panic')
        self.assertIn('panicked', self.judge())
        self.boot('reboot')                     # held across clean boots
        self.assertIn('panicked', self.judge())
        self.assertEqual(self.markers(), ['KMOD_HELD'])
        os.unlink(lib.KMOD_HELD)                # the retry action
        self.assertIsNone(self.judge())

    def test_unclean_ends(self):
        lib.kmod_active(True)
        self.boot(None)
        self.assertIsNone(self.judge())         # one power cut
        self.boot(None)
        self.assertIsNone(self.judge())         # not in use in that boot
        lib.kmod_active(True)
        self.assertTrue(lib.kmod_active(False))     # a reload does not reset the count
        lib.kmod_active(True)
        self.boot(None)
        self.assertIn('two boots in a row', self.judge())
        self.assertEqual(self.markers(), ['KMOD_HELD'])

    def test_orderly_reboot(self):
        """ reboot(8), without the shutdown scripts, resets the count """
        for in_use in [True, False]:
            lib.kmod_active(True)
            self.boot(None)
            self.assertIsNone(self.judge())
            lib.kmod_active(in_use)
            self.boot('reboot')
            self.assertIsNone(self.judge())
            self.assertEqual(self.markers(), [])

    def test_dump_without_message_buffer(self):
        for end in [None, 'reboot']:
            lib.kmod_active(True)
            self.boot(end, dump=True)
            self.assertIn('panicked', self.judge())
            os.unlink(lib.KMOD_HELD)

    def test_down_while_loading(self):
        lib.kmod_active(True)
        self.assertTrue(lib.kmod_loading(True))
        self.boot(None)
        self.assertTrue(lib.kmod_loading(False))    # not this boot's: stays
        self.assertIn('while it was loading', self.judge())
        self.assertEqual(self.markers(), ['KMOD_HELD'])

    def test_loaded(self):
        lib.kmod_active(True)
        lib.kmod_loading(True)
        self.assertTrue(lib.kmod_loading(False))
        self.assertEqual(self.markers(), ['KMOD_ACTIVE', 'KMOD_ACTIVE_BOOT'])

    def test_unloaded(self):
        lib.kmod_active(True)
        self.assertTrue(lib.kmod_active(False))
        self.boot('panic')
        self.assertIsNone(self.judge())

    def test_no_marker_no_load(self):
        lib.KMOD_ACTIVE = os.path.join(self.dir.name, 'missing', 'active')
        self.assertFalse(lib.kmod_active(True))

    def test_marker_not_synced(self):
        sync_dir, lib.sync_dir = lib.sync_dir, lambda path: False
        try:
            self.assertFalse(lib.kmod_active(True))
            self.assertFalse(lib.kmod_active(True))     # nor at the next call
        finally:
            lib.sync_dir = sync_dir
        self.assertTrue(lib.kmod_active(True))

    def test_status_changes_nothing(self):
        lib.kmod_active(True)
        for end in ['reboot', 'panic']:
            self.boot(end)
            before = sorted(os.listdir(self.dir.name))
            self.assertIsNone(lib.kmod_held())
            self.assertEqual(sorted(os.listdir(self.dir.name)), before)
        self.assertIn('panicked', self.judge())

    def test_down_again_while_judging(self):
        lib.kmod_active(True)
        self.boot('panic')
        remove_file, lib.remove_file = lib.remove_file, lambda path: None
        try:
            self.assertIn('panicked', self.judge())
        finally:
            lib.remove_file = remove_file
        self.boot('reboot')
        self.assertIn('panicked', self.judge())
        self.assertEqual(self.markers(), ['KMOD_HELD'])

    def test_verdict_not_readable_once(self):
        lib.kmod_active(True)
        self.boot('panic')
        os.mkdir(lib.KMOD_HELD)                 # open() fails
        self.assertRaises(OSError, lib.kmod_judge)
        self.assertIn('cannot be read', lib.kmod_held())
        os.rmdir(lib.KMOD_HELD)
        self.assertIn('panicked', self.judge())

    def test_judged_not_synced(self):
        for end, left in [('panic', 'KMOD_ACTIVE'), (None, 'KMOD_UNCLEAN')]:
            lib.kmod_active(True)
            self.boot(end)
            sync_dir, lib.sync_dir = lib.sync_dir, lambda path: False
            try:
                self.assertRaises(OSError, lib.kmod_judge)
            finally:
                lib.sync_dir = sync_dir
            self.assertEqual(self.markers(), [left])

    def test_marker_file_not_synced(self):
        fsync = os.fsync

        def fail(fd):
            raise OSError('fsync')
        os.fsync = fail
        try:
            self.assertFalse(lib.kmod_active(True))
        finally:
            os.fsync = fsync
        self.assertFalse(os.path.exists(lib.KMOD_ACTIVE))

    def test_unload(self):
        run = lib.subprocess.run
        for answer, kept in [(0, True), (71, True), (1, False)]:
            lib.kmod_active(True)
            lib.subprocess.run = lambda args, **kw: lib.subprocess.CompletedProcess(args, answer)
            try:
                lib.kmod_unload()
            finally:
                lib.subprocess.run = run
            self.assertEqual(os.path.exists(lib.KMOD_ACTIVE), kept)


class RulesOnCakePipes(unittest.TestCase):
    """ a rule aimed at a pipe goes through its FIFO: the CAKE page warns of those on CAKE pipes """
    def run_lib(self, rules, cake_enabled='1'):
        lib.CONFIG = config([('p1', '1', 'none'), ('p2', '2', 'none')],
                            [('c1', 'p1', {'enabled': cake_enabled})], [('q1', 'p1')], rules)
        try:
            return lib.rules_on_cake_pipes()
        finally:
            os.unlink(lib.CONFIG)

    def test_rule_on_cake_pipe(self):
        self.assertEqual(self.run_lib([('r1', 'p1', {'enabled': '1', 'description': 'download'})]), [
            "shaper rule download points at pipe 1 itself, so its traffic goes through the pipe's FIFO, "
            "not CAKE: point the rule at a queue on the pipe"])

    def test_no_description(self):
        self.assertEqual(len(self.run_lib([('r1', 'p1', {'enabled': '1', 'sequence': '3'})])), 1)
        self.assertIn('rule with sequence 3 ', self.run_lib([('r1', 'p1', {'sequence': '3'})])[0])

    def test_rule_on_queue(self):
        self.assertEqual(self.run_lib([('r1', 'q1', {'enabled': '1'})]), [])

    def test_rule_on_other_pipe(self):
        self.assertEqual(self.run_lib([('r1', 'p2', {'enabled': '1'})]), [])

    def test_disabled(self):
        self.assertEqual(self.run_lib([('r1', 'p1', {'enabled': '0'})]), [])
        self.assertEqual(self.run_lib([('r1', 'p1', {'enabled': '1'})], cake_enabled='0'), [])


class KeepTag(unittest.TestCase):
    """ "Skip ipfw on output for traffic shaped inbound": only for a ruleset with no rule acting
    on output, and no captive portal zone """
    BASE = """flush
add 100 allow pfsync from any to any
add 110 allow carp from any to any
add 120 pass layer2 mac-type arp,rarp
add 130 pass layer2 mac-type 0x888e,0x88c7
add 140 pass layer2 mac-type 0x8863,0x8864
add 150 deny layer2 not mac-type ip,ipv6

# allow traffic send from localhost
add 200 skipto 60000 ipv6 from ::1 to any
add 201 skipto 60000 ipv4 from 127.0.0.0/8 to any
add 202 skipto 60000 ipv6 from any to ::1
add 203 skipto 60000 ipv4 from any to 127.0.0.0/8
%s
add 60000 return via any
%s
# pass authorized
add 65533 pass ip from any to any

# block all unmatched
add 65534 deny all from any to any
"""
    IN1 = ('add 60001 queue 1 ip from 192.0.2.20 to 192.0.2.10 src-port  any dst-port any in   via re0 '
           '// b97b11e1 lan: down')
    IN2 = ('add 60002 queue 2 ip from any to any src-port  any dst-port any in tcp tcpflags ack  '
           'via igb0 // c5340511 wan: acks')

    def run_lib(self, shaper, cp_rules='', zone=False, keep_tag=None):
        f = tempfile.NamedTemporaryFile('w', suffix='.rules', delete=False)
        f.write(self.BASE % (cp_rules, shaper))
        f.close()
        c = tempfile.NamedTemporaryFile('w', suffix='.xml', delete=False)
        c.write('<opnsense><OPNsense>%s%s</OPNsense></opnsense>' % (
            '<captiveportal><zones><zone uuid="z1"><enabled>0</enabled></zone></zones></captiveportal>'
            if zone else '',
            '' if keep_tag is None else '<Cake><general><keep_tag>%s</keep_tag></general></Cake>' % keep_tag))
        c.close()
        lib.CONFIG = c.name
        try:
            return lib.keep_tag_blockers(f.name) if keep_tag is None else lib.keep_tag_wanted()
        finally:
            os.unlink(f.name)
            os.unlink(c.name)

    def test_in_rules(self):
        self.assertEqual(self.run_lib(self.IN1), [])
        self.assertEqual(self.run_lib(self.IN1 + '\n' + self.IN2), [])

    def test_out_rule(self):
        out = self.IN2.replace(' in ', ' out ')
        self.assertEqual(self.run_lib(self.IN1 + '\n' + out), [
            'shaper rule acks also acts on output (direction out or both, or two interfaces)'])

    def test_both_directions(self):
        self.assertEqual(len(self.run_lib(self.IN1.replace(' in ', ' '))), 1)

    def test_two_interfaces(self):
        two = ('add 60003 pipe 3 ip from any to any src-port  any dst-port any recv re0  xmit re1 '
               '// 1234 lan -> wan: both ways')
        self.assertEqual(self.run_lib(self.IN1 + '\n' + two), [
            'shaper rule both ways also acts on output (direction out or both, or two interfaces)'])

    def test_captive_portal(self):
        cp = ('add 3001 skipto tablearg ip from table(1) to any via re0\n'
              'add 3001 skipto tablearg ip from any to table(1) via re0')
        self.assertEqual(len(self.run_lib(self.IN1, cp_rules=cp)), 2)
        # a zone, even disabled (no rules yet): enabling it later reloads ipfw without Apply here
        self.assertEqual(self.run_lib(self.IN1, zone=True), [
            'captive portal has a zone, and its accounting counts traffic on output'])

    def test_unknown_rule(self):
        self.assertEqual(self.run_lib(self.IN1 + '\nadd 60010 deny ip from any to any in via re0'), [
            'ipfw rule 60010 is neither OPNsense\'s own nor an "in" shaper rule'])
        self.assertEqual(len(self.run_lib(self.IN1, cp_rules='add 1000 count ip from any to any')), 1)

    def test_comment_words(self):
        # words after // are the rule's description, not its options
        self.assertEqual(self.run_lib(self.IN1.replace('lan: down', 'lan: out xmit')), [])

    def test_missing_file(self):
        lib.CONFIG = config([], [])
        try:
            self.assertEqual(lib.keep_tag_blockers('/nonexistent/ipfw.rules'), [
                'the ipfw ruleset (/nonexistent/ipfw.rules) cannot be read'])
        finally:
            os.unlink(lib.CONFIG)

    def test_wanted(self):
        self.assertTrue(self.run_lib('', keep_tag='1'))
        self.assertFalse(self.run_lib('', keep_tag='0'))
        self.assertFalse(self.run_lib('', keep_tag=''))


class CakePipes(unittest.TestCase):
    def run_lib(self, shaper_pipes, cake_pipes):
        lib.CONFIG = config(shaper_pipes, cake_pipes)
        try:
            errors = []
            return lib.cake_pipes(errors), errors
        finally:
            os.unlink(lib.CONFIG)

    def test_defaults(self):
        pipes, errors = self.run_lib([('p1', '1', 'none')], [('c1', 'p1', {'enabled': '1'})])
        self.assertEqual(pipes, {'1': ['diffserv3', 'triple-isolate', 'noecn', 'nowash', 'egress',
                                       'no-ack-filter']})
        self.assertEqual(errors, [])

    def test_options(self):
        pipes, errors = self.run_lib([('p1', '10000', 'none')], [('c1', 'p1', {
            'enabled': '1', 'diffserv': 'diffserv4', 'isolation': 'dual-dsthost', 'ecn': '1',
            'wash': '1', 'ingress': '1', 'ack_filter': 'ack-filter-aggressive', 'link': 'docsis',
            'overhead': '18', 'mpu': '64', 'framing': 'ptm', 'memlimit': '32'})])
        self.assertEqual(pipes, {'10000': ['diffserv4', 'dual-dsthost', 'ecn', 'wash', 'ingress',
                                           'ack-filter-aggressive', 'docsis', 'overhead', '18',
                                           'mpu', '64', 'ptm', 'memlimit', '32m']})
        self.assertEqual(errors, [])

    def test_disabled_and_unknown_pipe(self):
        pipes, errors = self.run_lib([('p1', '1', 'none')], [
            ('c1', 'p1', {'enabled': '0'}), ('c2', 'gone', {'enabled': '1'})])
        self.assertEqual((pipes, errors), ({}, []))

    def test_enabled_count(self):
        # the services list shows CAKE stopped unless every enabled entry got CAKE,
        # so an entry whose pipe is gone counts
        lib.CONFIG = config([('p1', '1', 'none'), ('p2', '2', 'dst-ip')], [
            ('c1', 'p1', {'enabled': '1'}), ('c2', 'p2', {'enabled': '1'}),
            ('c3', 'gone', {'enabled': '1'}), ('c4', 'p1', {'enabled': '0'})])
        try:
            self.assertEqual((len(lib.cake_pipes()), lib.cake_enabled()), (1, 3))
        finally:
            os.unlink(lib.CONFIG)

    def test_active(self):
        # the placeholder process starts when CAKE becomes active and stops when not,
        # once each: commands faked, with pgrep reporting whether it runs
        saved = lib.subprocess.run
        calls, state = [], {'running': False}

        def run(args, **kwargs):
            calls.append(args[0])
            if args[0] == '/usr/sbin/daemon':
                state['running'] = True
            elif args[0] == '/bin/pkill':
                state['running'] = False
            rc = 0 if args[0] != '/bin/pgrep' or state['running'] else 1
            return lib.subprocess.CompletedProcess(args, rc, '', '')
        lib.subprocess.run = run
        try:
            for active in (True, True, False, False, True):
                lib.set_active(active)
        finally:
            lib.subprocess.run = saved
        self.assertEqual(calls, ['/bin/pgrep', '/usr/sbin/daemon', '/bin/pgrep', '/bin/pgrep', '/bin/pkill',
                                 '/bin/pgrep', '/bin/pgrep', '/usr/sbin/daemon'])

    def test_mask_refused(self):
        for mask in ('src-ip', 'dst-ip', 'src-ip6', 'dst-ip6'):
            pipes, errors = self.run_lib([('p1', '1', mask), ('p2', '2', 'none')], [
                ('c1', 'p1', {'enabled': '1'}), ('c2', 'p2', {'enabled': '1'})])
            self.assertEqual(list(pipes), ['2'], mask)
            self.assertEqual(len(errors), 1)
            self.assertIn('pipe 1 has a mask (%s)' % mask, errors[0])

    def test_no_mask_element(self):
        pipes, errors = self.run_lib([('p1', '1', None)], [('c1', 'p1', {'enabled': '1'})])
        self.assertEqual((list(pipes), errors), (['1'], []))

    def test_memlimit(self):
        for value, want, warned in (('1', '1m', False), ('256', '256m', False),
                                    ('257', '256m', True), ('4096', '256m', True)):
            pipes, errors = self.run_lib([('p1', '1', 'none')], [('c1', 'p1', {'enabled': '1', 'memlimit': value})])
            self.assertEqual(pipes['1'][-2:], ['memlimit', want], value)
            self.assertEqual(len(errors), 1 if warned else 0, value)
            if warned:
                self.assertIn('pipe 1: memory limit %s MB lowered to 256 MB' % value, errors[0])

    def test_invalid_values_skipped(self):
        for field, value in (('diffserv', 'diffserv9'), ('isolation', 'x; rm -rf /'), ('overhead', '300'),
                             ('overhead', '-65'), ('mpu', 'abc'), ('memlimit', '0'), ('memlimit', '4097'),
                             ('link', 'cable'), ('framing', 'adsl'), ('ack_filter', 'yes')):
            pipes, errors = self.run_lib([('p1', '1', 'none')], [('c1', 'p1', {'enabled': '1', field: value})])
            self.assertEqual(pipes, {}, (field, value))
            self.assertEqual(errors, ['invalid CAKE settings for pipe 1, skipped'], (field, value))


class LoadedModule(unittest.TestCase):
    """ kmod_current: whether the loaded dn_cake.ko is the installed one, with kldstat,
    sysctl and the module file faked """
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = lib.KMOD, lib.KMOD_LOADED, lib.subprocess.run
        lib.KMOD = os.path.join(self.dir.name, 'dn_cake.ko')
        lib.KMOD_LOADED = os.path.join(self.dir.name, 'cake-kmod.loaded')
        self.install(b'module 1')
        self.kld_id, self.boot, self.path = 7, 1793050555, '/boot/modules/dn_cake.ko'
        lib.subprocess.run = self.run_cmd

    def tearDown(self):
        lib.KMOD, lib.KMOD_LOADED, lib.subprocess.run = self.saved
        self.dir.cleanup()

    def install(self, data):
        with open(lib.KMOD, 'wb') as f:
            f.write(data)

    def run_cmd(self, args, **kwargs):
        if args[0] == '/sbin/kldstat':
            out = 'Id Refs Address                Size Name\n'
            if self.kld_id is not None:
                out += '%2d    1 0xffffffff8305f000     7954 dn_cake.ko (%s)\n' % (self.kld_id, self.path)
                out += '        Contains modules:\n                 Id Name\n                 77 dn_cake\n'
            return lib.subprocess.CompletedProcess(args, 0 if self.kld_id is not None else 1, out, '')
        if args[:3] == ['/sbin/sysctl', '-n', 'kern.boottime']:
            out = '{ sec = %d, usec = 314159 } Mon Oct 26 15:02:35 2026\n' % self.boot
            return lib.subprocess.CompletedProcess(args, 0, out, '')
        raise AssertionError(args)

    def test_not_loaded(self):
        self.kld_id = None
        self.assertIsNone(lib.kmod_current())

    def test_no_record(self):
        # loaded by kldload, or by an os-cake before 1.3.4
        self.assertIs(lib.kmod_current(), False)

    def test_recorded(self):
        lib.kmod_record()
        self.assertIs(lib.kmod_current(), True)

    def test_upgraded(self):
        lib.kmod_record()
        self.install(b'module 2')
        self.assertIs(lib.kmod_current(), False)

    def test_loaded_again(self):
        # unloaded and loaded by other means since, with a new kld id
        lib.kmod_record()
        self.kld_id = 8
        self.assertIs(lib.kmod_current(), False)

    def test_other_file(self):
        # loaded by hand from another file, which took the same kld id
        lib.kmod_record()
        self.path = '/root/work/dn_cake.ko'
        self.assertIs(lib.kmod_current(), False)

    def test_rebooted(self):
        # a record from before a reboot, with the kld id taken again
        lib.kmod_record()
        self.boot += 3600
        self.assertIs(lib.kmod_current(), False)

    def test_module_missing(self):
        lib.kmod_record()
        os.unlink(lib.KMOD)
        self.assertIs(lib.kmod_current(), False)



class CakeBuiltin(unittest.TestCase):
    """ a kernel whose own dummynet has CAKE: told from dn_cake.ko and the fork, and usable without
    the checks on dn_cake.ko; kldstat and kldload faked """
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = lib.DUMMYNET, lib.DNCTL, lib.BASE_DNCTL, lib.KMOD, lib.subprocess.run
        d = self.dir.name
        lib.DUMMYNET, lib.DNCTL, lib.BASE_DNCTL, lib.KMOD = (os.path.join(d, n) for n in (
            'dummynet.ko', 'dnctl', 'base-dnctl', 'dn_cake.ko'))
        self.write(lib.DUMMYNET, b'stock dummynet')
        self.write(lib.BASE_DNCTL, b'stock dnctl')
        # what kldstat reports
        self.modules, self.files = set(), set()
        self.kldload = []
        lib.subprocess.run = self.run_cmd

    def tearDown(self):
        lib.DUMMYNET, lib.DNCTL, lib.BASE_DNCTL, lib.KMOD, lib.subprocess.run = self.saved
        self.dir.cleanup()

    def write(self, path, data, mode=0o644):
        with open(path, 'wb') as f:
            f.write(data)
        os.chmod(path, mode)

    def run_cmd(self, args, **kwargs):
        rc = 1
        if args[:3] == ['/sbin/kldstat', '-q', '-m']:
            rc = 0 if args[3] in self.modules else 1
        elif args[:3] == ['/sbin/kldstat', '-q', '-n']:
            rc = 0 if args[3] in self.files else 1
        elif args[0] == '/sbin/kldload':
            self.kldload.append(args[-1])
            self.modules |= {'dummynet', 'dn_cake'} if b'dn_cake' in open(lib.DUMMYNET, 'rb').read() else {'dummynet'}
            rc = 0
        return lib.subprocess.CompletedProcess(args, rc, '', '')

    def builtin_kernel(self):
        self.write(lib.DUMMYNET, b'dummynet with dn_cake inside')

    def test_stock_not_loaded(self):
        self.assertFalse(lib.cake_builtin())

    def test_builtin_not_loaded(self):
        self.builtin_kernel()
        self.assertTrue(lib.cake_builtin())

    def test_builtin_loaded(self):
        self.modules = {'dummynet', 'dn_cake'}
        self.assertTrue(lib.cake_builtin())

    def test_module_loaded(self):
        self.modules, self.files = {'dummynet', 'dn_cake'}, {'dummynet.ko', 'dn_cake.ko'}
        self.assertFalse(lib.cake_builtin())

    def test_fork_loaded(self):
        self.modules, self.files = {'dummynet', 'dn_cake'}, {'dummynet_st.ko'}
        self.assertFalse(lib.cake_builtin())

    def test_old_dummynet_still_loaded(self):
        """ the new kernel is installed, but runs after the next reboot """
        self.builtin_kernel()
        self.modules, self.files = {'dummynet'}, {'dummynet.ko'}
        self.assertFalse(lib.cake_builtin())

    def test_dnctl_base_knows_cake(self):
        self.builtin_kernel()
        self.write(lib.BASE_DNCTL, b'... triple-isolate ...')
        self.assertEqual(lib.dnctl_path(), lib.BASE_DNCTL)

    def test_dnctl_base_older_than_kernel(self):
        self.builtin_kernel()
        self.assertEqual(lib.dnctl_path(), lib.DNCTL)

    def test_dnctl_stock_kernel(self):
        self.write(lib.BASE_DNCTL, b'... triple-isolate ...')
        self.assertEqual(lib.dnctl_path(), lib.DNCTL)

    def test_status_ignores_module_checks(self):
        self.builtin_kernel()
        self.write(lib.DNCTL, b'', 0o755)
        status = lib.kmod_status()
        self.assertTrue(status['builtin'])
        self.assertTrue(status['usable'])
        self.assertEqual(status['reason'], '')
        self.assertEqual(self.kldload, [])

    def test_status_load(self):
        self.builtin_kernel()
        self.write(lib.DNCTL, b'', 0o755)
        status = lib.kmod_status(load=True)
        self.assertEqual(self.kldload, ['dummynet'])
        self.assertTrue(status['loaded'])
        self.assertTrue(status['usable'])

    def test_status_no_dnctl(self):
        self.builtin_kernel()
        status = lib.kmod_status(load=True)
        self.assertFalse(status['usable'])
        self.assertIn('does not know it', status['reason'])
        self.assertEqual(self.kldload, [])

    def fork_status(self, general, listed=True):
        """ st_status on a kernel with CAKE built in, with a dummynet-st built for this FreeBSD
        release, and this kernel's dummynet.ko in its list or not """
        names = ('ST_KMOD', 'ST_KERNEL', 'ST_KERNEL_VERSION', 'ST_DUMMYNET', 'ST_TRYING', 'ST_ACTIVE', 'ST_ACTIVE_BOOT',
                 'ST_UNCLEAN', 'ST_HELD', 'ST_CHECKED', 'CRASH_DIR', 'CONFIG')
        saved = [getattr(lib, n) for n in names]
        for n in names:
            setattr(lib, n, os.path.join(self.dir.name, n))
        try:
            self.builtin_kernel()
            self.write(lib.ST_KMOD, b'')
            self.write(lib.ST_KERNEL, os.uname().release.split('-')[0].encode())
            self.write(lib.ST_KERNEL_VERSION, b'FreeBSD 15.1-RELEASE stable/26.7-n1-abc SMP\n')
            self.write(lib.ST_DUMMYNET, ((lib.file_digest(lib.DUMMYNET) if listed else 'another') + '\n').encode())
            self.write(lib.CONFIG, ('<opnsense><OPNsense><Cake><general>%s</general></Cake></OPNsense></opnsense>'
                                    % general).encode())
            return lib.st_status()
        finally:
            for n, v in zip(names, saved):
                setattr(lib, n, v)

    def test_fork_lists_this_kernel(self):
        status = self.fork_status('')
        self.assertTrue(status['builtin'])
        self.assertTrue(status['usable'])

    def test_fork_other_kernel(self):
        status = self.fork_status('', listed=False)
        self.assertFalse(status['usable'])
        self.assertIn('its built-in CAKE is used', status['reason'])

    def test_status_cake_kmod_absent_base_knows(self):
        self.builtin_kernel()
        self.write(lib.BASE_DNCTL, b'... triple-isolate ...')
        self.assertTrue(lib.kmod_status()['usable'])


class DummynetCheck(unittest.TestCase):
    """ dummynet_check: which dummynet.ko is compared with the one cake-kmod is built against,
    with kldstat faked """
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = lib.DUMMYNET, lib.KMOD_DUMMYNET, lib.KMOD_KERNEL_VERSION, lib.subprocess.run
        d = self.dir.name
        lib.DUMMYNET = os.path.join(d, 'dummynet.ko')
        lib.KMOD_DUMMYNET = os.path.join(d, 'dummynet.sha256')
        lib.KMOD_KERNEL_VERSION = os.path.join(d, 'kernel.version')
        with open(lib.DUMMYNET, 'wb') as f:
            f.write(b'stock dummynet')
        self.known(lib.file_digest(lib.DUMMYNET))
        # what is loaded: a file name, or the module alone when it is in the kernel
        self.file, self.path, self.module = None, None, False
        lib.subprocess.run = self.run_cmd

    def tearDown(self):
        lib.DUMMYNET, lib.KMOD_DUMMYNET, lib.KMOD_KERNEL_VERSION, lib.subprocess.run = self.saved
        self.dir.cleanup()

    def known(self, digest):
        with open(lib.KMOD_DUMMYNET, 'w') as f:
            f.write(digest + '\n')

    def run_cmd(self, args, **kwargs):
        self.assertEqual(args[0], '/sbin/kldstat')
        if args[1:] == ['-q', '-m', 'dummynet']:
            return lib.subprocess.CompletedProcess(args, 0 if self.module else 1, '', '')
        wanted = args[-1]
        out = ''
        if wanted == self.file:
            out = '%2d    1 0xffffffff8305f000     7954 %s (%s)\n' % (7, self.file, self.path)
        return lib.subprocess.CompletedProcess(args, 0 if wanted == self.file else 1, out, '')

    def test_not_loaded(self):
        self.assertEqual(lib.dummynet_check(), ('match', ''))

    def test_stock_loaded(self):
        self.file, self.path, self.module = 'dummynet.ko', lib.DUMMYNET, True
        self.assertEqual(lib.dummynet_check(), ('match', ''))

    def test_built_into_kernel(self):
        self.module = True
        state, reason = lib.dummynet_check()
        self.assertEqual(state, 'mismatch')
        self.assertIn('built into this kernel', reason)

    def test_fork_loaded(self):
        # it provides the dummynet module, which is not dummynet in the kernel: the stock file counts
        self.file, self.path, self.module = 'dummynet_st.ko', '/boot/modules/dummynet_st.ko', True
        self.assertEqual(lib.dummynet_check(), ('match', ''))

    def test_fork_loaded_other_kernel(self):
        self.file, self.path, self.module = 'dummynet_st.ko', '/boot/modules/dummynet_st.ko', True
        self.known('0' * 64)
        state, reason = lib.dummynet_check()
        self.assertEqual(state, 'mismatch')
        self.assertIn('is not the one cake-kmod is built for', reason)


class Subtick(unittest.TestCase):
    """ dummynet-st: the setting, and whether the package can be used """
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = (lib.CONFIG, lib.ST_KMOD, lib.ST_KERNEL, lib.ST_KERNEL_VERSION, lib.ST_DUMMYNET,
                      lib.ST_LOADED, lib.ST_TRYING, lib.ST_ACTIVE, lib.ST_ACTIVE_BOOT, lib.ST_UNCLEAN,
                      lib.ST_HELD, lib.ST_CHECKED, lib.CRASH_DIR, lib.DUMMYNET, lib.subprocess.run)
        d = self.dir.name
        lib.CONFIG = os.path.join(d, 'config.xml')
        lib.ST_KMOD = os.path.join(d, 'dummynet_st.ko')
        lib.ST_KERNEL = os.path.join(d, 'kernel')
        lib.ST_KERNEL_VERSION = os.path.join(d, 'kernel.version')
        lib.ST_DUMMYNET = os.path.join(d, 'dummynet.sha256')
        lib.ST_LOADED = os.path.join(d, 'dummynet-st.loaded')
        lib.ST_TRYING = os.path.join(d, 'dummynet-st.loading')
        lib.ST_ACTIVE = os.path.join(d, 'dummynet-st.active')
        lib.ST_ACTIVE_BOOT = os.path.join(d, 'run-dummynet-st.active')
        lib.ST_UNCLEAN = os.path.join(d, 'dummynet-st.unclean')
        lib.ST_HELD = os.path.join(d, 'dummynet-st.held')
        lib.ST_CHECKED = os.path.join(d, 'run-dummynet-st.checked')
        lib.CRASH_DIR = os.path.join(d, 'crash')
        os.mkdir(lib.CRASH_DIR)
        lib.DUMMYNET = os.path.join(d, 'dummynet.ko')
        self.loaded = False
        # the kernel's message buffer: a power cut's, which keeps no earlier boot
        self.msgbuf = '[1] FreeBSD 15.1-RELEASE\n'
        lib.subprocess.run = self.run_cmd

    def tearDown(self):
        (lib.CONFIG, lib.ST_KMOD, lib.ST_KERNEL, lib.ST_KERNEL_VERSION, lib.ST_DUMMYNET, lib.ST_LOADED,
         lib.ST_TRYING, lib.ST_ACTIVE, lib.ST_ACTIVE_BOOT, lib.ST_UNCLEAN, lib.ST_HELD, lib.ST_CHECKED,
         lib.CRASH_DIR, lib.DUMMYNET, lib.subprocess.run) = self.saved
        self.dir.cleanup()

    def run_cmd(self, args, **kwargs):
        if args[:3] == ['/sbin/sysctl', '-n', 'kern.msgbuf']:
            return lib.subprocess.CompletedProcess(args, 0, self.msgbuf, '')
        # kldstat -q -n dummynet_st.ko
        return lib.subprocess.CompletedProcess(args, 0 if self.loaded else 1, '', '')

    def general(self, fields):
        with open(lib.CONFIG, 'w') as f:
            f.write('<opnsense><OPNsense><Cake>%s<pipes/></Cake></OPNsense></opnsense>' % (
                '' if fields is None else '<general>%s</general>' % ''.join(
                    '<%s>%s</%s>' % (k, v, k) for k, v in fields.items())))

    def install(self, release=None, stock=b'stock dummynet', known=None):
        for path, data in [(lib.ST_KMOD, b'fork'), (lib.DUMMYNET, stock)]:
            with open(path, 'wb') as f:
                f.write(data)
        with open(lib.ST_KERNEL, 'w') as f:
            f.write((release or os.uname().release.split('-')[0]) + '\n')
        with open(lib.ST_DUMMYNET, 'w') as f:
            f.write((known or lib.file_digest(lib.DUMMYNET)) + '\n')

    def test_settings_default_off(self):
        # a config.xml from before the settings, or without this one: off, the default interval
        self.general(None)
        self.assertEqual(lib.subtick_settings(), (False, lib.RELEASE_DEFAULT, 'cake'))
        self.general({'release_us': '250'})
        self.assertEqual(lib.subtick_settings(), (False, 250, 'cake'))

    def test_settings(self):
        self.general({'subtick': '0', 'release_us': '100'})
        self.assertEqual(lib.subtick_settings(), (False, 100, 'cake'))
        self.general({'subtick': '1', 'release_us': '250', 'subtick_scope': 'all'})
        self.assertEqual(lib.subtick_settings(), (True, 250, 'all'))
        # anything else is the default, CAKE pipes
        self.general({'subtick': '1', 'release_us': '250', 'subtick_scope': 'every'})
        self.assertEqual(lib.subtick_settings()[2], 'cake')

    def test_settings_invalid_interval(self):
        for value in ['5', '20000', 'x', '']:
            self.general({'subtick': '1', 'release_us': value})
            self.assertEqual(lib.subtick_settings()[:2], (True, lib.RELEASE_DEFAULT), value)

    def test_shaper_pipes(self):
        rules = os.path.join(self.dir.name, 'dnctl.conf')
        for text, expected in [('pipe 10000 config bw 50Mbit/s type fq_codel\n', True),
                               ('# define dummynet pipes\nqueue 1 config pipe 1\n', False),
                               ('', False)]:
            with open(rules, 'w') as f:
                f.write(text)
            self.assertEqual(lib.shaper_pipes(rules), expected, text)
        self.assertFalse(lib.shaper_pipes(os.path.join(self.dir.name, 'missing')))

    def test_not_installed(self):
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertEqual(st['reason'], 'dummynet-st is not installed')

    def test_other_release(self):
        self.install(release='14.3')
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertIn('built for FreeBSD 14.3', st['reason'])

    def test_other_dummynet(self):
        self.install(known='0' * 64)
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertIn('is not the one dummynet-st is built for (an earlier kernel)', st['reason'])
        self.assertIn('the stock dummynet is used until dummynet-st is updated', st['reason'])

    def test_other_dummynet_named(self):
        # a dummynet-st that records its kernel names it, and this one
        self.install(known='0' * 64)
        with open(lib.ST_KERNEL_VERSION, 'w') as f:
            f.write('FreeBSD 15.1-RELEASE-p6 stable/26.7-n284176-c962f76493b6 SMP\n')
        reason = lib.st_status()['reason']
        self.assertIn('(15.1-RELEASE-p6 stable/26.7-n284176-c962f76493b6)', reason)
        self.assertIn('this kernel (%s)' % lib.running_version(), reason)

    def test_short_version(self):
        self.assertEqual(lib.short_version('FreeBSD 15.1-RELEASE-p6 stable/26.7-n284176-c962f76493b6 SMP\n'),
                         '15.1-RELEASE-p6 stable/26.7-n284176-c962f76493b6')
        self.assertEqual(lib.short_version('15.1-RELEASE'), '15.1-RELEASE')
        self.assertIsNone(lib.short_version(''))
        self.assertIsNone(lib.built_version(os.path.join(self.dir.name, 'missing')))

    def test_usable(self):
        self.install()
        st = lib.st_status()
        self.assertTrue(st['usable'])
        self.assertEqual((st['loaded'], st['current'], st['held']), (False, None, False))

    def test_crash_marker(self):
        # left behind by a crash while loading: not used until the retry action removes it
        self.install()
        lib.st_trying(True)
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertTrue(st['held'])
        self.assertIn('went down while dummynet-st was loading', st['reason'])
        self.assertIn('Try again after the crash', st['reason'])
        lib.st_trying(False)
        self.assertTrue(lib.st_status()['usable'])

    def test_active_this_boot(self):
        # in use this boot: still usable, and gone once the stock dummynet is back
        self.install()
        lib.st_active(True)
        self.assertTrue(os.path.exists(lib.ST_ACTIVE))
        self.assertFalse(lib.st_crashed())
        self.assertTrue(lib.st_status()['usable'])
        lib.st_active(False)
        self.assertFalse(os.path.exists(lib.ST_ACTIVE) or os.path.exists(lib.ST_ACTIVE_BOOT))

    def boot(self, msgbuf):
        # a new boot, after one that ended as msgbuf says: /var/run is cleared
        for path in [lib.ST_ACTIVE_BOOT, lib.ST_CHECKED]:
            if os.path.exists(path):
                os.unlink(path)
        self.msgbuf = msgbuf

    def test_active_after_unclean(self):
        # a power cut, a reset or a hang (no orderly end in the message buffer): once is
        # let through, the second time in a row keeps the stock dummynet until the retry action
        self.install()
        lib.st_active(True)
        self.boot('[1] FreeBSD\n')
        self.assertTrue(lib.st_status()['usable'])
        self.assertTrue(lib.st_status()['usable'])  # decided once a boot
        self.assertEqual(lib.read_count(lib.ST_UNCLEAN), 1)
        lib.st_active(True)
        self.boot('[1] FreeBSD\n')
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertIn('2 boots in a row ended without a clean shutdown', st['reason'])
        lib.st_active(False)
        self.assertFalse(lib.st_status()['usable'])
        # the retry action (configd cake retry)
        for path in [lib.ST_ACTIVE, lib.ST_UNCLEAN, lib.ST_HELD, lib.ST_CHECKED]:
            os.unlink(path)
        self.assertTrue(lib.st_status()['usable'])

    def test_held_across_boots(self):
        # kept out after a panic: still out after the next boot ends unexplained, or cleanly
        self.install()
        lib.st_active(True)
        self.boot('[66] panic: x\n[66] Uptime: 1m6s\n---<<BOOT>>---\n[1] FreeBSD\n')
        self.assertIn('ended in a panic', lib.st_status()['reason'])
        lib.st_active(False)
        self.boot('[1] FreeBSD\n')
        self.assertIn('ended in a panic', lib.st_status()['reason'])
        self.boot('[60] Uptime: 1m\n---<<BOOT>>---\n[1] FreeBSD\n')
        self.assertFalse(lib.st_status()['usable'])
        for path in [lib.ST_ACTIVE, lib.ST_HELD, lib.ST_CHECKED]:
            if os.path.exists(path):
                os.unlink(path)
        self.assertTrue(lib.st_status()['usable'])

    def test_unclean_count_cleared(self):
        # a clean shutdown (the stop hook) or an orderly reboot starts the count again
        self.install()
        lib.st_active(True)
        self.boot('[1] FreeBSD\n')
        self.assertTrue(lib.st_status()['usable'])
        lib.st_active(True)
        self.boot('[60] Uptime: 1m\n---<<BOOT>>---\n[1] FreeBSD\n')
        self.assertTrue(lib.st_status()['usable'])
        self.assertEqual(lib.read_count(lib.ST_UNCLEAN), 0)
        lib.st_active(True)
        self.boot('[1] FreeBSD\n')
        self.assertTrue(lib.st_status()['usable'])

    def test_active_after_reboot(self):
        # reboot(8) skips the shutdown scripts, but the kernel logged an orderly reboot
        self.install()
        lib.st_active(True)
        os.unlink(lib.ST_ACTIVE_BOOT)
        self.msgbuf = '[5] dummynet_st loaded\n[130] Uptime: 2m10s\n---<<BOOT>>---\n[1] FreeBSD\n'
        self.assertTrue(lib.st_status()['usable'])
        self.assertFalse(os.path.exists(lib.ST_ACTIVE))

    def test_active_after_panic(self):
        # a panic logs its uptime too, after the panic
        self.install()
        lib.st_active(True)
        os.unlink(lib.ST_ACTIVE_BOOT)
        self.msgbuf = '[90] panic: page fault\n[90] Uptime: 1m30s\n---<<BOOT>>---\n[1] FreeBSD\n'
        self.assertEqual(lib.previous_boot_end(), 'panic')
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertIn('ended in a panic', st['reason'])
        # only the boot before this one counts
        self.msgbuf = '[90] panic: x\n---<<BOOT>>---\n[60] Uptime: 1m\n---<<BOOT>>---\n[1] FreeBSD\n'
        self.assertEqual(lib.previous_boot_end(), 'reboot')

    def test_boot_end_lines(self):
        # only the kernel's own lines count, with or without their uptime first
        for text, end in [('panic: x\nUptime: 1m\n', 'panic'), ('[90.123456] panic: x\n', 'panic'),
                          ('[60] Uptime: 1m\n', 'reboot'), ('Uptime: 1m\n', 'reboot'),
                          # in the middle of a line, or from log(9) or userland on the console
                          ('[5] pf: no panic: here\n', None), ('<118>[5] panic: logger\n', None),
                          ('<118>[5] Uptime: logger\n', None), ('[5] x Uptime: 1m\n', None),
                          ('<118>[5] panic: logger\n[60] Uptime: 1m\n', 'reboot')]:
            self.msgbuf = text + '---<<BOOT>>---\n[1] FreeBSD\n'
            self.assertEqual(lib.previous_boot_end(), end, text)

    def test_memory_cleared(self):
        # no earlier boot in the buffer: this boot's mount of a UFS root tells
        ufs = '[1] Trying to mount root from ufs:/dev/ufs/OPNsense_Nano [rw,noatime]...\n'
        dirty = '[1] WARNING: / was not properly dismounted\n'
        glued = '[1] uhub6WARNING: / was not properly dismounted\n'
        zfs = '[1] Trying to mount root from zfs:zroot/ROOT/default []...\n'
        for this_boot, end in [(ufs, 'reboot'), (ufs + dirty, None), (ufs + glued, None),
                               (zfs, None), ('', None),
                               ('<118>[9] Trying to mount root from ufs:x\n', None)]:
            self.msgbuf = '---<<BOOT>>---\n[1] FreeBSD\n' + this_boot
            self.assertEqual(lib.previous_boot_end(), end, this_boot)
        # an orderly halt -p, then a cold start: clean, the count starts again
        self.install()
        lib.st_active(True)
        self.boot('[1] FreeBSD\n')
        self.assertTrue(lib.st_status()['usable'])
        lib.st_active(True)
        self.boot('---<<BOOT>>---\n[1] FreeBSD\n' + ufs)
        self.assertTrue(lib.st_status()['usable'])
        self.assertEqual(lib.read_count(lib.ST_UNCLEAN), 0)
        # then a panic with no dump device, or a power cut: once is let through
        lib.st_active(True)
        self.boot('---<<BOOT>>---\n[1] FreeBSD\n' + ufs + dirty)
        self.assertTrue(lib.st_status()['usable'])
        self.assertEqual(lib.read_count(lib.ST_UNCLEAN), 1)

    def crash_dump(self, age):
        # what savecore saved, age seconds after the marker was written
        info = os.path.join(lib.CRASH_DIR, 'info.0')
        with open(info, 'w') as f:
            f.write('Dump header from device: /dev/gpt/swapfs\n')
        when = os.stat(lib.ST_ACTIVE).st_mtime + age
        os.utime(info, (when, when))

    def test_panic_crash_dump(self):
        # memory cleared at boot, so no message buffer: a dump saved since says panic
        self.install()
        lib.st_active(True)
        self.crash_dump(60)
        self.boot('[1] FreeBSD\n')
        st = lib.st_status()
        self.assertFalse(st['usable'])
        self.assertTrue(st['held'])
        self.assertIn('ended in a panic', st['reason'])

    def test_crash_dump_clean_root(self):
        # a panic after the root went clean, late in a shutdown: the dump says so
        self.install()
        lib.st_active(True)
        self.crash_dump(60)
        self.boot('---<<BOOT>>---\n[1] Trying to mount root from ufs:/dev/ada0p2 [rw]...\n')
        self.assertIn('ended in a panic', lib.st_status()['reason'])

    def test_old_crash_dump(self):
        # one from before the marker is an earlier panic's: unexplained, as without one
        self.install()
        lib.st_active(True)
        self.crash_dump(-60)
        self.boot('[1] FreeBSD\n')
        self.assertTrue(lib.st_status()['usable'])
        self.assertEqual(lib.read_count(lib.ST_UNCLEAN), 1)

    def test_active_after_clean_shutdown(self):
        # the stop hook removed the marker; the boot cleared its twin
        self.install()
        lib.st_active(True)
        os.unlink(lib.ST_ACTIVE)
        os.unlink(lib.ST_ACTIVE_BOOT)
        self.assertTrue(lib.st_status()['usable'])

    def test_active_loaded(self):
        # a stale marker does not make a loaded fork unusable
        self.install()
        lib.st_active(True)
        os.unlink(lib.ST_ACTIVE_BOOT)
        self.loaded = True
        self.assertTrue(lib.st_status()['usable'])

    def test_loaded_current_and_upgraded(self):
        self.install()
        self.loaded = True
        with open(lib.ST_LOADED, 'w') as f:
            f.write(lib.file_digest(lib.ST_KMOD) + '\n')
        self.assertTrue(lib.st_status()['current'])
        with open(lib.ST_KMOD, 'wb') as f:
            f.write(b'fork, upgraded')
        self.assertFalse(lib.st_status()['current'])
        os.unlink(lib.ST_LOADED)
        self.assertFalse(lib.st_status()['current'])


class WrapperComplete(unittest.TestCase):
    """ dnctl.py -t, which etc/rc.conf.d/dnctl asks before it uses the wrapper """
    SCRIPTS = os.path.dirname(os.path.abspath(status.__file__))

    def answer(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'dnctl.py')
            with open(path, 'w') as f_out:
                f_out.write(text)
            return lib.subprocess.run([sys.executable, path, '-t'], capture_output=True, text=True,
                                      env=dict(os.environ, PYTHONPATH=self.SCRIPTS, PYTHONDONTWRITEBYTECODE='1')).stdout.strip()

    def test_complete_only(self):
        with open(os.path.join(self.SCRIPTS, 'dnctl.py')) as f_in:
            lines = f_in.readlines()
        self.assertEqual(self.answer(''.join(lines)), 'complete')
        for n in [0, *range(20, len(lines), 20), len(lines) - 2, len(lines) - 1]:
            self.assertEqual(self.answer(''.join(lines[:n])), '', '%d lines' % n)


class WrapperLock(unittest.TestCase):
    """ one run of dnctl.py at a time, without waiting for good on a hung one """
    def setUp(self):
        import dnctl
        self.dnctl = dnctl
        self.dir = tempfile.TemporaryDirectory()
        self.saved = (dnctl.LOCK, dnctl.LOCK_WAIT)
        dnctl.LOCK = os.path.join(self.dir.name, 'cake-dnctl.lock')
        dnctl.LOCK_WAIT = 0.5

    def tearDown(self):
        self.dnctl.LOCK, self.dnctl.LOCK_WAIT = self.saved
        self.dir.cleanup()

    def held(self, f_lock):
        import fcntl
        with open(self.dnctl.LOCK, 'a') as f_other:
            try:
                fcntl.flock(f_other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return False
            except BlockingIOError:
                return True

    def test_free(self):
        f_lock = self.dnctl.lock_run()
        self.assertTrue(self.held(f_lock))
        f_lock.close()
        self.assertFalse(self.held(None))

    def test_waits_then_gives_up(self):
        import time
        first = self.dnctl.lock_run()
        start = time.monotonic()
        second = self.dnctl.lock_run()
        self.assertGreaterEqual(time.monotonic() - start, 0.5)
        self.assertIsNone(second)
        first.close()

    def test_without_the_lock(self):
        """ the rules as they are, no module and no marker touched """
        import builtins
        import runpy
        calls, saved = [], (lib.subprocess.run, lib.kmod_judge, lib.set_active, sys.argv)
        lib.subprocess.run = lambda args, **kw: calls.append(args) or lib.subprocess.CompletedProcess(args, 0)
        lib.kmod_judge = lambda: self.fail('judged without the lock')
        lib.set_active = lambda active: None
        sys.argv = ['dnctl.py', 'rules']
        real_open = open
        builtins.open = lambda path, *a, **kw: self.no_lock(real_open, path, *a, **kw)
        try:
            with self.assertRaises(SystemExit) as result:
                runpy.run_path(self.dnctl.__file__, run_name='__main__')
        finally:
            builtins.open = real_open
            lib.subprocess.run, lib.kmod_judge, lib.set_active, sys.argv = saved
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(calls, [['/sbin/dnctl', 'rules']])

    @staticmethod
    def no_lock(real_open, path, *args, **kw):
        if path == '/var/run/cake-dnctl.lock':
            raise PermissionError(path)
        return real_open(path, *args, **kw)

    def test_waits_for_release(self):
        import threading
        import time
        self.dnctl.LOCK_WAIT = 10
        first = self.dnctl.lock_run()
        threading.Timer(0.3, first.close).start()
        start = time.monotonic()
        second = self.dnctl.lock_run()
        self.assertLess(time.monotonic() - start, 5)
        self.assertTrue(self.held(second))
        second.close()


class KernelSets(unittest.TestCase):
    """ cake-kmod 1.5.19 and dummynet-st 1.0.19 on: a module set per kernel, the one
    listing the dummynet.ko in use picked, with kldstat and kldload faked """
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        names = ('KMOD_SETS', 'ST_SETS', 'DUMMYNET', 'DNCTL', 'KMOD_KERNEL', 'ST_KERNEL', 'ST_LOADED',
                 'ST_TRYING', 'KMOD_LOADED', 'KMOD_LOADING', 'KMOD_ACTIVE', 'KMOD_ACTIVE_BOOT', 'KMOD_UNCLEAN',
                 'KMOD_HELD')
        self.saved = {n: getattr(lib, n) for n in names}
        self.saved_run = lib.subprocess.run
        d = self.dir.name
        for n in names:
            setattr(lib, n, os.path.join(d, n.lower()))
        self.write(lib.DUMMYNET, b'dummynet B')
        self.write(lib.DNCTL, b'dnctl')
        os.chmod(lib.DNCTL, 0o755)
        release = os.uname().release.split('-')[0] + '\n'
        self.write(lib.KMOD_KERNEL, release.encode())
        self.write(lib.ST_KERNEL, release.encode())
        self.loads = []
        lib.subprocess.run = self.run_cmd

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(lib, n, v)
        lib.subprocess.run = self.saved_run
        self.dir.cleanup()

    @staticmethod
    def write(path, data):
        with open(path, 'wb') as f:
            f.write(data)

    def run_cmd(self, args, **kwargs):
        # nothing loaded; every kldload works
        if args[0] == '/sbin/kldload':
            self.loads.append(args[-1])
            return lib.subprocess.CompletedProcess(args, 0, '', '')
        return lib.subprocess.CompletedProcess(args, 1, '', '')

    def digest(self, data):
        return lib.hashlib.sha256(data).hexdigest()

    def make_set(self, base, name, module, stock, kernel):
        """ a set built for the dummynet.ko files with these contents """
        path = os.path.join(base, name)
        os.makedirs(path)
        self.write(os.path.join(path, module), ('%s for %s' % (module, name)).encode())
        self.write(os.path.join(path, 'dummynet.sha256'),
                   ''.join(self.digest(s) + '\n' for s in stock).encode())
        self.write(os.path.join(path, 'kernel.version'),
                   ('FreeBSD 15.1-RELEASE-p%s stable/26.7-n1-abc SMP\n' % kernel).encode())
        return os.path.join(path, module)

    def two_kmod_sets(self):
        a = self.make_set(lib.KMOD_SETS, '26.7.8', 'dn_cake.ko', [b'dummynet A'], 6)
        b = self.make_set(lib.KMOD_SETS, '26.7.11', 'dn_cake.ko', [b'dummynet B'], 8)
        return a, b

    def test_kmod_file_matching_set(self):
        a, b = self.two_kmod_sets()
        self.assertEqual(lib.kmod_file(), b)
        self.write(lib.DUMMYNET, b'dummynet A')
        self.assertEqual(lib.kmod_file(), a)

    def test_kmod_file_no_set(self):
        self.two_kmod_sets()
        self.write(lib.DUMMYNET, b'dummynet C')
        self.assertIsNone(lib.kmod_file())
        self.assertIsNone(lib.kmod_digest())

    def test_check_with_sets(self):
        self.two_kmod_sets()
        self.assertEqual(lib.dummynet_check(), ('match', ''))
        self.write(lib.DUMMYNET, b'dummynet C')
        state, reason = lib.dummynet_check()
        self.assertEqual(state, 'mismatch')
        self.assertIn('is not one of the kernels cake-kmod is built for', reason)
        self.assertIn('15.1-RELEASE-p8 stable/26.7-n1-abc; 15.1-RELEASE-p6 stable/26.7-n1-abc', reason)

    def test_installed(self):
        os.makedirs(lib.KMOD_SETS)
        self.assertFalse(lib.kmod_installed())
        self.two_kmod_sets()
        self.assertTrue(lib.kmod_installed())

    def test_status_loads_the_matching_set(self):
        a, b = self.two_kmod_sets()
        result = lib.kmod_status(load=True)
        self.assertTrue(result['usable'], result['reason'])
        self.assertEqual(self.loads, [b])
        self.assertTrue(os.path.exists(lib.KMOD_ACTIVE))

    def test_loading_marker(self):
        """ there from before the load until the first rules are in, whatever comes of them """
        import dnctl
        self.two_kmod_sets()
        seen = []

        def see(result):
            seen.append(os.path.exists(lib.KMOD_LOADING))
            return result

        lib.subprocess.run = lambda args, **kw: see(self.run_cmd(args)) if 'kldload' in args[0] else self.run_cmd(args)
        stubs = {'lock_run': lambda: True, 'cake_pipes': lambda errors: {'10000': []}, 'cake_enabled': lambda: 1,
                 'rules_on_cake_pipes': list, 'subtick_settings': lambda: (False, 100, 'cake'),
                 'st_status': lambda: {'usable': False}, 'load_dummynet': lambda fork: True,
                 'st_active': lambda active: None, 'set_active': lambda active: None}
        for result, left in [(0, True), (1, False), (None, False)]:
            stubs['load_cake'] = lambda rules, pipes: see(result + 0)   # None: an exception
            with unittest.mock.patch.multiple(dnctl, **stubs), self.assertRaises(SystemExit):
                dnctl.main()
            self.assertEqual(os.path.exists(lib.KMOD_ACTIVE), left, result)
            self.assertFalse(os.path.exists(lib.KMOD_LOADING), result)
        self.assertEqual(seen, [True] * 5)

    def test_status_held(self):
        self.two_kmod_sets()
        self.write(lib.KMOD_HELD, b'the system panicked while it was in use')
        result = lib.kmod_status(load=True)
        self.assertFalse(result['usable'])
        self.assertTrue(result['held'])
        self.assertIn('panicked', result['reason'])
        self.assertEqual(self.loads, [])

    def test_status_no_matching_set(self):
        self.two_kmod_sets()
        self.write(lib.DUMMYNET, b'dummynet C')
        result = lib.kmod_status(load=True)
        self.assertFalse(result['usable'])
        self.assertIn('is not one of the kernels', result['reason'])
        self.assertEqual(self.loads, [])

    def test_st_file_extra_dummynet(self):
        # build.conf's ST_ALSO_DUMMYNET: a set also listing another dummynet.ko
        a = self.make_set(lib.ST_SETS, '26.7.8', 'dummynet_st.ko', [b'dummynet A', b'test kernel'], 6)
        b = self.make_set(lib.ST_SETS, '26.7.11', 'dummynet_st.ko', [b'dummynet B'], 8)
        self.assertEqual(lib.st_file(), b)
        self.write(lib.DUMMYNET, b'test kernel')
        self.assertEqual(lib.st_file(), a)
        self.write(lib.DUMMYNET, b'dummynet C')
        self.assertIsNone(lib.st_file())
        status = lib.st_status()
        self.assertFalse(status['usable'])
        self.assertIn('is not one of the kernels dummynet-st is built for', status['reason'])

    def test_load_fork_from_its_set(self):
        self.make_set(lib.ST_SETS, '26.7.8', 'dummynet_st.ko', [b'dummynet A'], 6)
        b = self.make_set(lib.ST_SETS, '26.7.11', 'dummynet_st.ko', [b'dummynet B'], 8)
        self.assertTrue(lib.st_status()['usable'])
        self.assertTrue(lib.load_dummynet(True))
        self.assertEqual(self.loads, [b])
        with open(lib.ST_LOADED) as f:
            self.assertEqual(f.read().strip(), lib.file_digest(b))


class TinStats(unittest.TestCase):
    """ the CAKE page's reading of net.inet.ip.dummynet.cake.stats: the tin lines, and no others """
    TINS = ('sched 2 inst 0 diffserv 1 tin 0 rate 1000 pkts 10 drops 1\n'
            'sched 2 inst 0 diffserv 1 tin 1 rate 1000 pkts 20 drops 2\n'
            'sched 2 inst 0 diffserv 1 tin 2 rate 1000 pkts 30 drops 3\n')
    COUNTS = 'pkts 5 bytes 500 drops 0 marks 0 shared 0\n'

    def stats(self, out):
        saved = status.sysctl
        status.sysctl = lambda name: out
        try:
            return status.tin_stats()
        finally:
            status.sysctl = saved

    def test_tins(self):
        stats = self.stats(self.TINS)
        self.assertEqual(list(stats), ['2'])
        self.assertEqual([(tin['name'], tin['pkts']) for tin in stats['2'][0]],
                         [('Bulk', 20), ('Best Effort', 10), ('Voice', 30)])

    def test_unreadable(self):
        self.assertIsNone(self.stats(None))
        self.assertEqual(self.stats(''), {})

    def test_host_lines_skipped(self):
        hosts = ''.join('host %s fmt 1 sched 2 inst 0 tin 0 slot %s dir src gen 1 %s' % (addr, slot, self.COUNTS)
                        for addr, slot in (('192.0.2.1', '3'), ('2001:db8::1', '4'), ('-', '5'), ('retired', '-')))
        self.assertEqual(self.stats(self.TINS + hosts), self.stats(self.TINS))

    def test_numeric_line_without_a_tin_key_skipped(self):
        for key in ('sched', 'inst', 'diffserv', 'tin'):
            keys = [k for k in ('sched', 'inst', 'diffserv', 'tin') if k != key]
            line = ' '.join('%s 0' % k for k in keys) + ' ' + self.COUNTS
            for out in (line + self.TINS, self.TINS + line):
                with self.subTest(missing=key, first=out.startswith(line)):
                    self.assertEqual(self.stats(out), self.stats(self.TINS))


class RunningPipes(unittest.TestCase):
    SHOWN = """10000:   1.001 Mbit/s    0 ms burst 0
q75536  50 sl. 0 flows (1 buckets) sched 10000 weight 0 lmax 0 pri 0 droptail
 sched 10000 type CAKE flags 0x0 0 buckets 0 active
00007: unlimited         0 ms burst 0
 sched 7 type WF2Q+ flags 0x0 0 buckets 0 active
00008:  12.000 parsec    0 ms burst 0
"""

    def test_pipes(self):
        self.assertEqual(
            [tuple(p.values()) for p in status.running_pipes(self.SHOWN, {'7': 'seven'})],
            [('10000', '', 'CAKE', 1001000), ('7', 'seven', 'WF2Q+', 0), ('8', '', None, None)])

    def test_sched_show(self):
        run, sysctl = lib.subprocess.run, status.sysctl
        try:
            for returncode, stdout, count, expected in [
                    (0, self.SHOWN, '6', self.SHOWN),
                    (0, '', '0', ''),       # no pipes
                    (0, '', None, ''),      # dummynet is not loaded
                    (0, '', '6', None),     # dnctl's kernel query failed
                    (1, '', '0', None)]:
                lib.subprocess.run = lambda args, **kw: lib.subprocess.CompletedProcess(args, returncode, stdout, '')
                status.sysctl = lambda name: count
                self.assertEqual(status.sched_show(False), expected, (returncode, stdout, count))
        finally:
            lib.subprocess.run, status.sysctl = run, sysctl

    def test_dnctl_failed(self):
        self.assertIsNone(status.running_pipes(None, {}))
        self.assertEqual(status.running_pipes('', {}), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
