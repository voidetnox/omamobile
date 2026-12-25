# SPDX-License-Identifier: MIT
import env  # noqa: F401  (paths and sys.path first)
import configparser
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import data_network
import doze
import paths
from doze import Doze, Host, parse_ladder


class Fake(Host):
    """A Host with the system replaced by attributes."""
    def __init__(self, root):
        super().__init__(dict(os.environ, OMAMOBILE_DOZE_RUN=str(root / 'run'), OMAMOBILE_DOZE_STATE=str(root / 'log'),
                              OMAMOBILE_DOZE_SYSFS=str(root / 'sys'), OMAMOBILE_DOZE_PROCFS=str(root / 'proc'),
                              OMAMOBILE_DOZE_USERS=str(root / 'users')))
        self.off = True
        self.hold = ''
        self.sit = dict(live=False, unread=0)
        self.counters = {'rmnet0': 0}
        self.settings = {}
        self.events = []
        self.gate = False
        self.until = 0
        (root / 'sys/class/rtc/rtc0').mkdir(parents=True)
        (root / 'sys/power').mkdir(parents=True)
        (root / 'proc').mkdir()

    def config(self):
        c = configparser.ConfigParser(interpolation=None)
        c.read_dict(paths.DEFAULTS)
        c.read_dict({'doze': self.settings})
        return c

    def screen_off(self): return self.off
    def sit_state(self): return dict(self.sit)
    def holds(self, d): return self.hold
    def rx(self, patterns): return dict(self.counters)
    def command(self, line):
        if line.strip():
            self.events.append('cmd ' + line)
    def data_block(self, on):
        self.gate = on
        self.events.append('gate ' + ('on' if on else 'off'))
    def window_until(self, until): self.until = until
    def ap_active(self, path, value): self.events.append('ap_active %s' % value)

    @property
    def alarm_value(self): return (self.sys / 'class/rtc/rtc0/wakealarm').read_text()


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.h = Fake(self.dir)
        self.z = Doze(self.h)
        self.s = doze.new_state()
        self.now = 1000.0
        patcher = patch('builtins.print')
        patcher.start()
        self.addCleanup(patcher.stop)

    def step(self, seconds=0, **kw):
        self.now += seconds
        self.z.step(self.s, self.now, **kw)

    def idle(self):
        """Screen off, idle long enough to enter the first sleep."""
        self.step()
        self.step(31)
        self.assertEqual(self.s['state'], 'sleep')


class LadderTests(unittest.TestCase):
    def test_default_ladder_is_the_ladder_the_owner_described(self):
        rungs = parse_ladder(paths.DEFAULTS['doze']['ladder'], 8)
        self.assertEqual([r[0] for r in rungs], [15, 15, 15, 30, 30, 60, 120, 900, 1800])
        self.assertEqual(rungs[-2:], [(900, 60), (1800, 60)])
        # the first five minutes: windows every 15 s, 30 s, 60 s, then one at about minute 5
        self.assertAlmostEqual(sum(r[0] + r[1] for r in rungs[:7]) / 60, 6, delta=1)

    def test_bad_ladders_are_refused(self):
        for text in ('', 'x', '0', '5*0', '5:a'):
            with self.assertRaises(ValueError):
                parse_ladder(text, 8)


class ClimbTests(Case):
    def test_quiet_windows_climb_to_the_last_rung_and_stay(self):
        self.idle()
        self.assertTrue(self.h.gate)
        planned = []
        for _ in range(12):
            planned.append(self.s['planned'])
            self.step(self.s['planned'] + 1)      # the window opens
            self.assertEqual(self.s['state'], 'window')
            self.assertFalse(self.h.gate)
            self.step(self.s['window_end'] - self.now + 1)
            self.assertEqual(self.s['state'], 'sleep')
            self.assertTrue(self.h.gate)
        self.assertEqual(planned, [15, 15, 15, 30, 30, 60, 120, 900, 1800, 1800, 1800, 1800])

    def test_traffic_in_a_window_starts_the_ladder_over(self):
        self.idle()
        for _ in range(4):
            self.step(self.s['planned'] + 1)
            self.step(self.s['window_end'] - self.now + 1)
        self.assertEqual(self.s['rung'], 4)
        self.step(self.s['planned'] + 1)
        self.h.counters['rmnet0'] += 200_000
        self.step(self.s['window_end'] - self.now + 1)
        self.assertEqual((self.s['rung'], self.s['planned']), (0, 15))

    def test_small_traffic_below_the_threshold_is_quiet(self):
        self.idle()
        self.step(self.s['planned'] + 1)
        self.h.counters['rmnet0'] += 3000
        self.step(self.s['window_end'] - self.now + 1)
        self.assertEqual(self.s['rung'], 1)

    def test_an_interface_reloaded_in_the_window_counts_from_zero(self):
        self.h.counters = {'rmnet0': 0, 'wlp1s0': 900_000}
        self.idle()
        self.step(self.s['planned'] + 1)
        self.h.counters = {'rmnet0': 0, 'wlp1s0': 4000}     # brcmfmac came back with fresh counters
        self.step(self.s['window_end'] - self.now + 1)
        self.assertEqual(self.s['rung'], 1)

    def test_an_sms_resets_and_gives_the_activity_window(self):
        self.idle()
        for _ in range(3):
            self.step(self.s['planned'] + 1)
            self.step(self.s['window_end'] - self.now + 1)
        self.h.sit['unread'] = 1
        self.step(2)
        self.assertEqual((self.s['state'], self.s['reason'], self.s['rung']), ('window', 'activity', 0))
        self.assertFalse(self.h.gate)
        self.assertEqual(self.s['window_end'], self.now + 20)
        self.step(21)
        self.assertEqual((self.s['state'], self.s['rung'], self.s['planned']), ('sleep', 0, 15))

    def test_a_deleted_sms_is_not_one_that_arrived(self):
        self.h.sit['unread'] = 2
        self.idle()
        self.h.sit['unread'] = 1
        self.step(3)
        self.assertEqual(self.s['state'], 'sleep')


class AwakeTests(Case):
    def test_the_screen_puts_everything_back_at_once(self):
        self.idle()
        self.step(self.s['planned'] + 1)
        self.step(self.s['window_end'] - self.now + 1)
        self.h.settings.update(ap_active='/x/ap', active_cmd='/usr/bin/thaw now')
        self.h.off = False
        self.h.events.clear()
        self.step(1)
        self.assertEqual((self.s['state'], self.s['rung'], self.s['dozing']), ('active', 0, False))
        self.assertFalse(self.h.gate)
        self.assertEqual(self.h.until, 0)
        self.assertEqual(self.h.events, ['gate off', 'ap_active 1', 'cmd /usr/bin/thaw now'])

    def test_every_hold_keeps_doze_out_and_data_on(self):
        for why in ('port 22', 'inhibitor GNSS', 'audio playing', 'file stay-awake', 'process rsync'):
            with self.subTest(why):
                self.setUp()
                self.idle()
                self.h.hold = why
                self.step(11)
                self.assertEqual(self.s['state'], 'active')
                self.assertFalse(self.h.gate)
                self.h.hold = ''
                self.step(11)
                self.step(31)
                self.assertEqual(self.s['state'], 'sleep')
                self.assertEqual(self.s['rung'], 0)

    def test_a_call_in_progress_holds(self):
        self.idle()
        self.h.sit['live'] = True
        self.step(1)
        self.assertEqual(self.s['state'], 'active')
        self.assertFalse(self.h.gate)

    def test_a_sustained_download_holds_and_extends_the_window(self):
        self.idle()
        self.step(self.s['planned'] + 1)
        for _ in range(8):
            self.h.counters['rmnet0'] += 1_000_000     # 1 MB/s
            self.step(1)
        self.assertEqual(self.s['state'], 'active')
        self.assertFalse(self.h.gate)
        self.h.sit['unread'] = 0
        for _ in range(8):
            self.step(1)      # the download stopped
        self.step(31)
        self.assertEqual((self.s['state'], self.s['rung']), ('sleep', 0))

    def test_the_kill_switch_gives_everything_back(self):
        self.idle()
        self.h.settings['enabled'] = 'no'
        self.step(1)
        self.assertEqual(self.s['state'], 'active')
        self.assertFalse(self.h.gate)
        self.step(100)
        self.assertEqual(self.s['state'], 'active')


class HookTests(Case):
    def hook(self, name, seconds=0):
        self.now += seconds
        os.environ['OMAMOBILE_DOZE_RUN'] = str(self.h.run)
        getattr(self.z, name)(self.now)
        self.s = self.h.load()

    def test_nothing_without_a_running_daemon(self):
        self.z.pre(self.now)
        self.assertFalse((self.h.sys / 'class/rtc/rtc0/wakealarm').exists())

    def test_pre_arms_the_rtc_and_the_timer_wake_opens_the_window(self):
        self.h.run.mkdir(parents=True)
        self.h.save(self.s)
        self.z.tick(self.now)
        self.z.tick(self.now + 5)     # screen off 5 s: the power key sleeps now, not after idle_after
        self.now += 5
        self.hook('pre')
        self.assertEqual(self.h.alarm_value, '+15')
        self.assertTrue(self.s['alarm_set'])
        self.assertTrue(self.h.gate)
        self.hook('post', 15)
        self.assertEqual((self.s['state'], self.s['reason']), ('window', 'timer'))
        self.assertEqual(self.h.alarm_value, '0')
        self.assertEqual(self.h.until, self.now + 8)
        rows = (self.h.log_dir / 'windows.tsv').read_text().splitlines()
        self.assertTrue(rows[0].startswith('time\tevent'))
        self.assertTrue(any('\twake\t' in r and 'timer' in r for r in rows))

    def test_an_early_wake_keeps_the_schedule_and_rearms_the_rest(self):
        self.h.run.mkdir(parents=True)
        self.h.save(self.s)
        self.z.tick(self.now)
        self.now += 5
        self.hook('pre')
        self.hook('post', 6)      # a modem or key wake long before the alarm
        self.assertEqual(self.s['state'], 'sleep')
        self.hook('pre', 2)
        self.assertEqual(self.h.alarm_value, '+7')
        self.assertEqual(self.s['rung'], 0)

    def test_a_sleep_with_the_screen_on_gets_no_alarm(self):
        self.h.run.mkdir(parents=True)
        self.h.off = False
        self.h.save(self.s)
        self.hook('pre')
        self.assertEqual(self.s['state'], 'active')
        self.assertFalse((self.h.sys / 'class/rtc/rtc0/wakealarm').exists())

    def test_pre_in_a_window_closes_it_first(self):
        self.h.run.mkdir(parents=True)
        self.h.save(self.s)
        self.idle()
        self.step(self.s['planned'] + 1)
        self.h.save(self.s)
        self.hook('pre', 2)
        self.assertEqual((self.s['state'], self.s['rung']), ('sleep', 1))
        self.assertEqual(self.h.alarm_value, '+15')

    def test_release_puts_everything_back(self):
        self.h.run.mkdir(parents=True)
        self.h.settings['ap_active'] = '/x/ap'
        self.h.save(self.s)
        self.z.tick(self.now)
        self.hook('pre', 40)
        self.h.events.clear()
        self.z.release()
        self.assertEqual(self.h.alarm_value, '0')
        self.assertEqual(self.h.events, ['gate off', 'ap_active 1'])
        self.assertEqual(self.h.load()['state'], 'active')

    def test_wake_irq_is_named_from_proc_interrupts(self):
        (self.h.sys / 'power/pm_wakeup_irq').write_text('74\n')
        (self.h.proc / 'interrupts').write_text('  74:  5  0  GIC  cp2ap_wakeup\n  75: 1 0 GIC other\n')
        self.assertEqual(Host.wake_irq(self.h), 'IRQ 74 cp2ap_wakeup')


class HostTests(unittest.TestCase):
    def test_holds_of_the_real_host(self):
        with tempfile.TemporaryDirectory() as t:
            h = Host(dict(os.environ, OMAMOBILE_DOZE_USERS=t))
            d = paths.config()['doze']
            d['hold_files'] = ''
            answers = {}

            def probe(argv, timeout=5):
                return answers.get(argv[0])
            with patch.object(h, 'probe', probe):
                answers.update(ss='', busctl='{"data":[[]]}')
                self.assertEqual(h.holds(d), '')
                answers['ss'] = 'ESTAB 0 0 172.16.42.1:22 172.16.42.2:5\n'
                self.assertEqual(h.holds(d), 'port 22')
                del answers['ss']
                self.assertEqual(h.holds(d), 'ss failed')      # can't see SSH: stay out of the way
                answers.update(ss='', pgrep='1\n')
                self.assertEqual(h.holds(d), 'process rsync')
                del answers['pgrep']
                answers['busctl'] = json.dumps({'data': [[['sleep', 'Omamobile GNSS', 'x', 'block', 0, 7],
                                                          ['sleep', 'NetworkManager', 'x', 'delay', 0, 8]]]})
                self.assertEqual(h.holds(d), 'inhibitor Omamobile GNSS')
                answers['busctl'] = json.dumps({'data': [[['sleep', 'NetworkManager', 'x', 'delay', 0, 8]]]})
                self.assertEqual(h.holds(d), '')
                sock = Path(t) / '1000/pulse'
                sock.mkdir(parents=True)
                (sock / 'native').touch()
                answers['pactl'] = '50\talsa\tPipeWire\ts16le\tRUNNING\n'
                self.assertEqual(h.holds(d), 'audio playing')
                answers['pactl'] = '50\talsa\tPipeWire\ts16le\tSUSPENDED\n'
                self.assertEqual(h.holds(d), '')

    def test_data_gate_file_and_the_screen(self):
        gate = paths.RUN / 'data-doze'
        Host().data_block(True)
        self.assertTrue(gate.exists())
        with patch('data_network.screen_off', return_value=False):
            self.assertFalse(data_network.dozing())      # a lit screen overrides a stuck gate
        self.assertTrue(data_network.dozing(off=True))
        Host().data_block(False)
        self.assertFalse(gate.exists())
        self.assertFalse(data_network.dozing(off=True))
        Host().data_block(False)       # twice is fine

    def test_device_defaults_reach_the_doze_section(self):
        os.makedirs(paths.DEVICE_DEFAULTS, exist_ok=True)
        (paths.DEVICE_DEFAULTS / '10-test.conf').write_text('[doze]\nap_active = /sys/x/ap_active\n[network]\napn = no\n')
        try:
            c = paths.config()
            self.assertEqual(c['doze']['ap_active'], '/sys/x/ap_active')
            self.assertEqual(c['network']['apn'], 'auto')
            paths.CONFIG.write_text('[doze]\nap_active =\n')
            self.assertEqual(paths.config()['doze']['ap_active'], '')
        finally:
            shutil.rmtree(paths.DEVICE_DEFAULTS, ignore_errors=True)
            paths.CONFIG.unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()
