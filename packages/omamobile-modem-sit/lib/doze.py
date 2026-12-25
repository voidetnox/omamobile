#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""omamobile-doze: a network Doze for a phone whose modem wakes the AP.

With the screen off the phone goes through a ladder of wake windows. Between
windows cellular data is held off (omamobile-sit-data drops its route and
resets its flows) and the AP sleeps; calls and SMS are the modem's and
omamobile-sitd's business and still wake it at once. Each window turns data
on for a few seconds. Quiet windows climb the ladder (15 s sleeps, then 30 s,
60 s, 120 s, 15 min, 30 min); traffic in a window, an SMS or a call, the
screen, or a hold (SSH, a download, music, a sleep inhibitor) puts it back at
the start with data on.

One state file (RUN/state.json) is read and written under a lock by the
daemon (a tick a second) and by the sleep hook (pre arms the RTC for the next
window, post opens it when that alarm woke the phone), so neither needs the
other to be alive. omamobile-sleepd still decides when to suspend; it only
waits while RUN/window-until is in the future.

Data is never held off with the screen on: omamobile-sit-data ignores the
gate then, whatever this process does.
"""
import fcntl
import glob
import json
import math
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

import paths
from data_network import screen_off

LIVE = ('ringing-in', 'waiting', 'active', 'dialing', 'ringing-out', 'held')
COLUMNS = 'time\tevent\trung\tplanned_s\tslept_s\treason\trx_bytes\thold\tdecision'


def parse_ladder(text, window):
    """'15:8*3 30:8*2 900:60' -> [(sleep, window), ...]; the last rung
    repeats for ever. 'sleep[:window][*count]' per word."""
    rungs = []
    for word in text.split():
        count = 1
        if '*' in word:
            word, n = word.split('*', 1)
            count = int(n)
        sleep, _, win = word.partition(':')
        if not 1 <= count <= 100 or int(sleep) < 1:
            raise ValueError(word)
        rungs += [(int(sleep), int(win) if win else window)] * count
    if not rungs:
        raise ValueError('empty ladder')
    return rungs


def new_state():
    return dict(state='active', rung=0, idle_since=None, next_wake=0, window_end=0, reason='', base={},
                planned=0, alarm_set=False, alarm_at=0, slept_from=0, unread=None, hold='', hold_at=0,
                samples=[], dozing=False, windows=0)


class Host:
    """Everything that touches the system; tests replace it."""

    def __init__(self, env=os.environ):
        self.run = Path(env.get('OMAMOBILE_DOZE_RUN', '/run/omamobile-doze'))
        self.log_dir = Path(env.get('OMAMOBILE_DOZE_STATE', '/var/lib/omamobile-doze'))
        self.sys = Path(env.get('OMAMOBILE_DOZE_SYSFS', '/sys'))
        self.proc = Path(env.get('OMAMOBILE_DOZE_PROCFS', '/proc'))
        self.users = Path(env.get('OMAMOBILE_DOZE_USERS', '/run/user'))
        self._config = None

    def config(self):
        return paths.config()

    def screen_off(self):
        return screen_off()

    def sit_state(self):
        """Live call and unread SMS count from the world-readable state.json
        (no numbers in it); both unknown while sitd is away."""
        try:
            data = json.loads((paths.RUN / 'state.json').read_text())
            live = any(c.get('state') in LIVE for c in data.get('calls', []))
            return dict(live=live, unread=int((data.get('sms') or {}).get('unread', 0)))
        except (OSError, ValueError, TypeError):
            return dict(live=False, unread=None)

    def rx(self, patterns):
        found = {}
        for pattern in patterns:
            for p in glob.glob(str(self.sys / 'class/net' / pattern / 'statistics/rx_bytes')):
                try:
                    found[p.split('/')[-3]] = int(Path(p).read_text())
                except (OSError, ValueError):
                    pass
        return found

    def data_block(self, on):
        gate = paths.RUN / 'data-doze'
        try:
            if on:
                gate.touch()
            else:
                gate.unlink(missing_ok=True)
        except OSError:
            pass    # sitd is not up: nothing to gate

    def window_until(self, until):
        self.run.mkdir(parents=True, exist_ok=True)
        (self.run / 'window-until').write_text('%d\n' % math.ceil(until) if until else '0\n')

    def ap_active(self, path, value):
        try:
            Path(path).write_text(str(value))
        except OSError as error:
            print('ap_active not written:', error, flush=True)

    def alarm(self, rtc, seconds):
        node = self.sys / 'class/rtc' / rtc / 'wakealarm'
        try:
            node.write_text('0')
            if seconds:
                node.write_text('+%d' % seconds)
        except OSError as error:
            print('RTC alarm not set:', error, flush=True)

    def command(self, line):
        if not line.strip():
            return
        try:
            subprocess.run(shlex.split(line), capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as error:
            print('Command failed:', line.split()[0], type(error).__name__, flush=True)

    def wake_irq(self):
        try:
            irq = (self.sys / 'power/pm_wakeup_irq').read_text().strip()
            for line in (self.proc / 'interrupts').read_text().splitlines():
                fields = line.split()
                if fields and fields[0] == irq + ':':
                    return 'IRQ %s %s' % (irq, fields[-1])
            return 'IRQ ' + irq
        except OSError:
            return ''

    def probe(self, argv, timeout=5):
        """Output of a command, or None if it could not run."""
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None
        return p.stdout if p.returncode == 0 else None

    def holds(self, d):
        """Why Doze must stay out of the way, or ''. The same refusals as
        omamobile-sleepd's where they matter for data, plus the downloads."""
        for pattern in d['hold_files'].split():
            if glob.glob(pattern):
                return 'file ' + os.path.basename(pattern)
        ports = d['hold_ports'].split()
        if ports:
            expr = ' or '.join('sport = :%s or dport = :%s' % (p, p) for p in ports)
            out = self.probe(['ss', '-Htn', 'state', 'established', '( %s )' % expr])
            if out is None:
                return 'ss failed'      # the costly mistake is sleeping under an SSH user's feet
            if out.strip():
                return 'port ' + '/'.join(ports)
        for unit in d['hold_units'].split():
            if self.probe(['systemctl', 'is-active', '--quiet', unit]) is not None:
                return 'unit ' + unit
        for name in d['hold_processes'].split():
            if self.probe(['pgrep', '-x', name]) is not None:
                return 'process ' + name
        if d.getboolean('hold_inhibitors', True):
            out = self.probe(['busctl', '--system', '--json=short', 'call', 'org.freedesktop.login1',
                              '/org/freedesktop/login1', 'org.freedesktop.login1.Manager', 'ListInhibitors'])
            try:
                for item in json.loads(out or '{}').get('data', [[]])[0]:
                    if item[3] == 'block' and 'sleep' in item[0].split(':'):
                        return 'inhibitor ' + item[1]
            except (ValueError, IndexError, KeyError, TypeError, AttributeError):
                pass
        if d.getboolean('hold_audio', True):
            for sock in sorted(self.users.glob('*/pulse/native')):
                out = self.probe(['pactl', '--server', 'unix:' + str(sock), 'list', 'short', 'sinks'])
                if out and any(line.split('\t')[-1] == 'RUNNING' for line in out.splitlines()):
                    return 'audio playing'
        return ''

    def load(self):
        try:
            return json.loads((self.run / 'state.json').read_text())
        except (OSError, ValueError):
            return None

    def save(self, s):
        tmp = self.run / 'state.tmp'
        tmp.write_text(json.dumps(s))
        tmp.chmod(0o644)
        tmp.replace(self.run / 'state.json')

    def row(self, *fields):
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log = self.log_dir / 'windows.tsv'
            if log.exists() and log.stat().st_size > 1_000_000:
                log.replace(log.with_suffix('.tsv.1'))
            new = not log.exists()
            with log.open('a') as out:
                if new:
                    out.write(COLUMNS + '\n')
                out.write('\t'.join(str(f) for f in fields) + '\n')
        except OSError:
            pass


class Doze:
    def __init__(self, host=None):
        self.h = host or Host()

    # -- outputs ----------------------------------------------------------
    def say(self, s, now, event, reason='', rx='', hold='', decision='', slept='', planned=''):
        print('%s: rung %d %s%s%s' % (event, s['rung'], reason,
                                       (' rx=%s' % rx) if rx != '' else '', (' -> ' + decision) if decision else ''),
              flush=True)
        self.h.row(time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(now)), event, s['rung'], planned, slept,
                   reason, rx, hold, decision)

    def ladder(self, d):
        try:
            return parse_ladder(d['ladder'], d.getint('window', 8))
        except ValueError:
            return parse_ladder(paths.DEFAULTS['doze']['ladder'], 8)

    def sleep_for(self, d, s):
        rungs = self.ladder(d)
        return max(rungs[min(s['rung'], len(rungs) - 1)][0], d.getint('min_sleep', 5))

    def window_for(self, d, s):
        rungs = self.ladder(d)
        return rungs[min(s['rung'], len(rungs) - 1)][1]

    # -- transitions ------------------------------------------------------
    def awake(self, s, now, why):
        """Data on, the ladder at its start, no alarm: what a lit screen or a hold means."""
        d = self.h.config()['doze']
        s['idle_since'] = None
        if s['state'] == 'active' and not s['dozing']:
            return
        was = s['state']
        self.h.data_block(False)
        self.h.window_until(0)
        if d['ap_active']:
            self.h.ap_active(d['ap_active'], 1)
        if s['alarm_set']:
            self.h.alarm(d['rtc'], None)
            s['alarm_set'] = False
        self.h.command(d['active_cmd'])
        s.update(state='active', rung=0, dozing=False, samples=[], window_end=0)
        self.say(s, now, 'awake', why + ' (was %s)' % was)

    def enter_sleep(self, s, now, d):
        s['state'] = 'sleep'
        s['dozing'] = True
        s['planned'] = self.sleep_for(d, s)
        s['next_wake'] = now + s['planned']
        s['samples'] = []
        self.h.data_block(True)
        self.h.window_until(0)
        if d['ap_active']:
            self.h.ap_active(d['ap_active'], 0)
        self.h.command(d['doze_cmd'])

    def open_window(self, s, now, d, reason):
        s['state'] = 'window'
        s['reason'] = reason
        s['window_end'] = now + (d.getint('activity_window', 20) if reason == 'activity' else self.window_for(d, s))
        s['base'] = self.h.rx(d['interfaces'].split())
        s['windows'] += 1
        self.h.data_block(False)
        self.h.window_until(s['window_end'])
        self.say(s, now, 'window', reason, planned=s['planned'])

    def close_window(self, s, now, d, why):
        rx = self.h.rx(d['interfaces'].split())
        used = sum(v - s['base'].get(k, 0) if v >= s['base'].get(k, 0) else v for k, v in rx.items())
        busy = used >= d.getint('traffic_bytes', 65536)
        rungs = self.ladder(d)
        if s['reason'] == 'activity' or busy:
            s['rung'] = 0
            decision = 'start' if busy else 'ladder start after activity'
        else:
            s['rung'] = min(s['rung'] + 1, len(rungs) - 1)
            decision = 'quiet, next rung'
        self.say(s, now, 'close', '%s (%s)' % (s['reason'], why), rx=used, decision=decision)
        self.enter_sleep(s, now, d)

    def reset(self, s, now, d, why):
        s['rung'] = 0
        self.open_window(s, now, d, 'activity')
        self.say(s, now, 'reset', why)

    # -- the tick ---------------------------------------------------------
    def hold(self, s, now, d, force):
        rate = self.rate_hold(s, now, d)
        if force or now - s['hold_at'] >= d.getint('hold_every', 10) or now < s['hold_at']:
            s['hold'] = self.h.holds(d)
            s['hold_at'] = now
        return s['hold'] or ('download' if rate else '')

    def rate_hold(self, s, now, d):
        """Sustained throughput on the watched interfaces: a download is
        under way. Only counted while data is on."""
        if s['state'] == 'sleep':
            s['samples'] = []
            return False
        secs = d.getint('hold_rate_secs', 5)
        total = sum(self.h.rx(d['interfaces'].split()).values())
        s['samples'] = [x for x in s['samples'] if now - x[0] <= secs * 3 and x[0] <= now] + [[now, total]]
        old = [x for x in s['samples'] if x[0] <= now - secs]
        if not old:
            return False
        delta = total - old[-1][1]
        return delta > 0 and delta / (now - old[-1][0]) >= d.getint('hold_rate_kbps', 200) * 1000

    def step(self, s, now, force_idle=False):
        cfg = self.h.config()
        d = cfg['doze']
        if not d.getboolean('enabled', True):
            return self.awake(s, now, 'disabled')
        sit = self.h.sit_state()
        event = None
        if sit['unread'] is not None:
            if s['unread'] is not None and sit['unread'] > s['unread']:
                event = 'SMS'
            s['unread'] = sit['unread']
        if not self.h.screen_off():
            return self.awake(s, now, 'screen on')
        hold = 'call' if sit['live'] else self.hold(s, now, d, force_idle)
        if hold:
            return self.awake(s, now, 'hold: ' + hold)
        if s['state'] == 'active':
            if s['idle_since'] is None:
                s['idle_since'] = now
            if not force_idle and now - s['idle_since'] < d.getint('idle_after', 30):
                return
            self.enter_sleep(s, now, d)
            self.say(s, now, 'doze', 'screen off, idle', planned=s['planned'])
        if event:
            return self.reset(s, now, d, event)
        if s['state'] == 'sleep' and now >= s['next_wake']:
            self.open_window(s, now, d, 'awake')
        elif s['state'] == 'window' and now >= s['window_end']:
            self.close_window(s, now, d, 'window over')

    # -- entry points -----------------------------------------------------
    def locked(self):
        self.h.run.mkdir(parents=True, exist_ok=True)
        lock = os.open(self.h.run / 'lock', os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def tick(self, now=None):
        lock = self.locked()
        try:
            s = self.h.load() or new_state()
            self.step(s, time.time() if now is None else now)
            self.h.save(s)
        finally:
            os.close(lock)

    def pre(self, now=None):
        """Before a sleep: arm the RTC for the next window. Nothing without a running daemon."""
        now = time.time() if now is None else now
        if self.h.load() is None:
            return
        lock = self.locked()
        try:
            s = self.h.load() or new_state()
            d = self.h.config()['doze']
            self.step(s, now, force_idle=True)
            if s['state'] == 'window':
                self.close_window(s, now, d, 'sleep requested')
            if s['state'] == 'sleep':
                delay = max(2, math.ceil(s['next_wake'] - now))
                self.h.alarm(d['rtc'], delay)
                s.update(alarm_set=True, alarm_at=now + delay, slept_from=now)
            elif s['alarm_set']:
                self.h.alarm(d['rtc'], None)
                s['alarm_set'] = False
            self.h.save(s)
        finally:
            os.close(lock)

    def post(self, now=None):
        """After a sleep: log the wake; the RTC alarm opens the next window."""
        now = time.time() if now is None else now
        if self.h.load() is None:
            return
        lock = self.locked()
        try:
            s = self.h.load() or new_state()
            d = self.h.config()['doze']
            timer = s['alarm_set'] and now >= s['alarm_at'] - 2
            if s['alarm_set']:
                self.h.alarm(d['rtc'], None)
                s['alarm_set'] = False
            if s['dozing'] or timer:
                self.say(s, now, 'wake', 'timer' if timer else 'other', slept=round(now - s['slept_from']),
                         planned=s['planned'], hold=self.h.wake_irq())
            if timer and s['state'] == 'sleep':
                self.open_window(s, now, d, 'timer')
            self.h.save(s)
        finally:
            os.close(lock)

    def release(self):
        """Everything this process holds goes back: data on, AP active, no alarm."""
        d = self.h.config()['doze']
        lock = self.locked()
        try:
            self.h.data_block(False)
            self.h.window_until(0)
            if d['ap_active']:
                self.h.ap_active(d['ap_active'], 1)
            self.h.alarm(d['rtc'], None)
            self.h.command(d['active_cmd'])
            s = self.h.load() or new_state()
            s.update(state='active', dozing=False, alarm_set=False, rung=0, idle_since=None)
            self.h.save(s)
        finally:
            os.close(lock)
        print('Doze released: data on, no alarm', flush=True)


def main(argv):
    doze = Doze()
    cmd = argv[0] if argv else ''
    if cmd == 'run':
        stopping = []
        signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
        signal.signal(signal.SIGINT, lambda *_: stopping.append(1))
        print('omamobile-doze running', flush=True)
        doze.release()      # a gate or alarm left by a run that was killed
        failing = None
        while not stopping:
            try:
                doze.tick()
                failing = None
            except (OSError, ValueError, KeyError, TypeError) as error:
                if type(error) is not type(failing):
                    print('Doze tick failed, retrying:', type(error).__name__, error, flush=True)
                failing = error
            time.sleep(1)
        doze.release()
        return 0
    if cmd in ('pre', 'post'):
        # systemd-sleep: never blocks or fails a sleep.
        try:
            getattr(doze, cmd)()
        except Exception as error:
            print('omamobile-doze', cmd, 'failed:', type(error).__name__, error, flush=True)
        return 0
    if cmd == 'release':
        doze.release()
        return 0
    if cmd == 'status':
        s = doze.h.load()
        if s is None:
            print('omamobile-doze is not running')
            return 1
        left = max(0, round(s['next_wake'] - time.time())) if s['state'] == 'sleep' else 0
        print('state %s, rung %d, windows %d, next window in %d s, data %s' % (
            s['state'], s['rung'], s['windows'], left, 'off' if s['state'] == 'sleep' else 'on'))
        return 0
    print('Usage: omamobile-doze run|release|status|pre|post', file=sys.stderr)
    return 2
