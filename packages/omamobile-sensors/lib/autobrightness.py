#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Set the panel backlight from the ambient light.

A client of net.hadess.SensorProxy (iio-sensor-proxy's API, served by
omamobile-sensor-proxy): it claims the light sensor for its whole life and,
on every LightLevel change (unit lux), picks a backlight percentage from a
log-like curve. A new target is taken only when it differs enough from the
current one (hysteresis), and the backlight moves to it in small steps, so
it neither flickers nor jumps. brightnessctl sets it (through logind, so no
root); nothing is written while the panel is off (brightness 0 or
bl_power not 0).

Manual changes: the backlight is watched every second. When it is not where
this service left it (slider, keys), auto-brightness pauses, and every
further manual move restarts the wait; RESUME_S (OMAMOBILE_AUTOBRIGHTNESS_RESUME_S
or --resume, default 45) after the last one it takes over again and ramps
to the light's target. Only stopping the service (the tile) ends it for good.

The backlight is the first /sys/class/backlight entry, or $OMAMOBILE_BACKLIGHT
or --device.

  omamobile-autobrightness [--device NAME] [--dry-run]
"""
import argparse
import math
import os
import signal
import subprocess
import sys
import time

NAME = 'net.hadess.SensorProxy'
PATH = '/net/hadess/SensorProxy'

MIN_PCT = 3          # never darker than this: a black panel looks off
MAX_PCT = 100
LUX_FULL = 30000.0   # direct daylight: full brightness
GAMMA = 2.0          # keeps indoor light (~500 lux) mid-range, not near 70 %
HYST_PCT = 3         # smallest target change that is acted on
HYST_REL = 0.10      # or this fraction of the current target, if larger
STEP_MS = 100
STEP_FRAC = 0.25     # each step covers this fraction of the distance, at least 1 point
YIELD_PCT = 3        # backlight this far from where it was left: the user moved it
WATCH_S = 1          # how often the backlight is compared with where it was left
RESUME_S = 45.0      # quiet time after the last manual change before taking over again


class Pause:
    """Manual-change pause: starts on a move, is extended by each further one."""

    def __init__(self, resume_s):
        self.resume_s = resume_s
        self.until = None
        self.seen = None

    @property
    def active(self):
        return self.until is not None

    def observe(self, cur, shown, now):
        """True when cur is a manual change (it starts or extends the pause)."""
        if self.until is None:
            if shown is None or abs(cur - shown) <= YIELD_PCT:
                return False
        elif cur == self.seen:
            return False
        self.until = now + self.resume_s
        self.seen = cur
        return True

    def expired(self, now):
        return self.until is not None and now >= self.until

    def clear(self):
        self.until = self.seen = None


def percent_for_lux(lux):
    """Backlight percent for an illuminance: log-like, MIN_PCT..MAX_PCT."""
    if not lux or lux <= 0:
        return MIN_PCT
    x = min(1.0, math.log1p(lux) / math.log1p(LUX_FULL))
    return round(MIN_PCT + (MAX_PCT - MIN_PCT) * x ** GAMMA)


def retarget(current, wanted):
    """Hysteresis: keep the current target unless wanted differs enough."""
    if current is None or abs(wanted - current) >= max(HYST_PCT, HYST_REL * current):
        return wanted
    return current


def step(current, target):
    """One smoothed step from current towards target (both percent)."""
    d = target - current
    if d == 0:
        return current
    s = max(1, round(abs(d) * STEP_FRAC))
    return current + (s if d > 0 else -s) if abs(d) > s else target


def clamp(pct):
    return max(MIN_PCT, min(MAX_PCT, pct))


def log(msg):
    print(f'omamobile-autobrightness: {msg}', file=sys.stderr, flush=True)


def find_backlight(name=None):
    name = name or os.environ.get('OMAMOBILE_BACKLIGHT')
    if name:
        return name
    try:
        devs = sorted(os.listdir('/sys/class/backlight'))
    except OSError:
        return None
    return devs[0] if devs else None


def panel_on(dev):
    try:
        with open(f'/sys/class/backlight/{dev}/bl_power') as f:
            return f.read().strip() == '0'
    except OSError:
        return True     # no bl_power attribute: the brightness check decides


def brightness(dev):
    """Current backlight percent, or None when unreadable or the panel is dark."""
    try:    # sysfs is world-readable and cheap enough to poll every second
        base = f'/sys/class/backlight/{dev}/'
        with open(base + 'brightness') as f, open(base + 'max_brightness') as m:
            cur, top = int(f.read()), int(m.read())
        return round(100 * cur / top) if cur > 0 and top > 0 else None
    except (OSError, ValueError):
        pass
    r = subprocess.run(['brightnessctl', f'--device={dev}', '--machine-readable', 'info'],
                       capture_output=True, text=True)
    parts = r.stdout.strip().split(',')
    # device,class,current,percent%,max
    if r.returncode != 0 or len(parts) < 5 or not parts[2].isdigit() or int(parts[2]) == 0:
        return None
    return int(parts[3].rstrip('%'))


def run(args):
    import gi
    gi.require_version('Gio', '2.0')
    gi.require_version('GLibUnix', '2.0')
    from gi.repository import Gio, GLib, GLibUnix

    dev = find_backlight(args.device)
    if dev is None:
        log('no backlight')
        return 1
    bus = Gio.bus_get_sync(Gio.BusType.SESSION if args.session else Gio.BusType.SYSTEM, None)
    st = {'target': None, 'shown': None, 'base': None, 'pause': Pause(args.resume), 'timer': 0, 'claimed': False}

    def call(method):
        try:
            bus.call_sync(NAME, PATH, NAME, method, None, None, Gio.DBusCallFlags.NONE, 5000, None)
            return True
        except GLib.Error as e:
            log(f'{method}: {e.message}')
            return False

    def prop(p):
        try:
            v = bus.call_sync(NAME, PATH, 'org.freedesktop.DBus.Properties', 'Get',
                              GLib.Variant('(ss)', (NAME, p)), GLib.VariantType.new('(v)'),
                              Gio.DBusCallFlags.NONE, 5000, None)
            return v.unpack()[0]
        except GLib.Error:
            return None

    def write(pct):
        st['shown'] = pct
        if args.dry_run:
            log(f'would set {dev} to {pct}%')
            return
        subprocess.run(['brightnessctl', f'--device={dev}', '--quiet', 'set', f'{pct}%'])

    def check_manual():
        """Pause on a manual change; True while paused."""
        if args.dry_run:
            return False
        cur = brightness(dev)
        if cur is not None and st['pause'].observe(cur, st['shown'], time.monotonic()):
            if st['timer']:
                GLib.source_remove(st['timer'])
                st['timer'] = 0
            st['shown'] = cur
            log(f'manual change to {cur}%, paused for {args.resume:g} s')
        return st['pause'].active

    def start_ramp():
        if st['shown'] != st['target'] and not st['timer']:
            st['timer'] = GLib.timeout_add(STEP_MS, tick)

    def tick():
        if not panel_on(dev) or (not args.dry_run and brightness(dev) is None):
            st['timer'] = 0
            return False
        if check_manual():
            st['timer'] = 0
            return False
        nxt = step(st['shown'], st['target'])
        write(nxt)
        if nxt == st['target']:
            st['timer'] = 0
            return False
        return True

    def watch():
        if st['claimed'] and panel_on(dev) and st['shown'] is not None:
            check_manual()
            if st['pause'].expired(time.monotonic()):
                st['pause'].clear()
                cur = brightness(dev)
                if cur is not None:
                    st['shown'] = cur
                if st['target'] is not None:
                    log(f'resuming, target {st["target"]}%')
                    start_ramp()
        return True

    def light(lux):
        if not panel_on(dev):
            return
        st['base'] = retarget(st['base'], percent_for_lux(lux))
        target = clamp(st['base'])
        if target != st['target']:
            log(f'{lux:g} lux: target {target}%')
        st['target'] = target
        if st['shown'] is None:
            cur = None if args.dry_run else brightness(dev)
            if cur is None and not args.dry_run:
                return
            st['shown'] = cur if cur is not None else st['target']
        if not check_manual():
            start_ramp()

    def changed(conn, sender, path, iface, sig, params):
        _i, props, _ = params.unpack()
        if 'LightLevel' in props and st['claimed']:
            light(props['LightLevel'])

    def appeared(conn, name, owner):
        if not prop('HasAmbientLight'):
            log('the sensor proxy has no light sensor')
            return
        if prop('LightLevelUnit') != 'lux':
            log('the light level is not in lux')
            return
        st['claimed'] = call('ClaimLight')
        lux = prop('LightLevel') if st['claimed'] else None
        if lux:     # 0 is the proxy's value before the first sample, not darkness
            light(lux)

    bus.signal_subscribe(NAME, 'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                         PATH, None, Gio.DBusSignalFlags.NONE, changed)
    Gio.bus_watch_name_on_connection(bus, NAME, Gio.BusNameWatcherFlags.NONE,
                                     appeared, lambda c, n: st.update(claimed=False))
    GLib.timeout_add_seconds(WATCH_S, watch)
    loop = GLib.MainLoop()
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, loop.quit)
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, loop.quit)
    loop.run()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--device', help='backlight name in /sys/class/backlight (default: the first)')
    ap.add_argument('--dry-run', action='store_true', help='log the brightness changes instead of making them')
    ap.add_argument('--resume', type=float, metavar='SECONDS',
                    default=float(os.environ.get('OMAMOBILE_AUTOBRIGHTNESS_RESUME_S', RESUME_S)),
                    help='quiet time after a manual change before auto-brightness resumes (default %(default)g)')
    ap.add_argument('--session', action='store_true', help='use the session bus (testing)')
    return run(ap.parse_args(argv))


if __name__ == '__main__':
    sys.exit(main())
