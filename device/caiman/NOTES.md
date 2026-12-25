# caiman (Google Pixel 9 Pro): stock facts

Read from a retail unit (hardware revision MP1.0) and from the matching
factory image. No identifiers here; raw captures stay outside git.

## Stock build

| Fact | Value | Source |
|---|---|---|
| Build | `CP4A.261205.008.B2`, Android 17, SPL 2026-12-05 | `ro.build.id`, factory zip |
| Bootloader | `ripcurrentpro-17.0-16433847` | `ro.bootloader`, factory zip |
| Radio | `g5400c-260818-261007-b-16536938` | factory zip |
| init_boot header | v4, `os_version 17.0.0`, `os_patch_level 2026-12` | `unpack_bootimg` |
| AVB | `SHA256_RSA4096` | `avbtool info_image init_boot.img` |

## SoC and board

| Fact | Value | Source |
|---|---|---|
| Platform | `zumapro` (`ro.boot.hardware.platform`), `product_id 0x9875` | getprop, base DTB `/soc_compatible` |
| CPUs | 4 × 0xd80, 3 × 0xd81, 1 × 0xd82 | `/proc/cpuinfo` |
| RAM | 16 GB (`MemTotal` 15957120 kB) | `/proc/meminfo` |
| Boot device | `13200000.ufs` | `ro.boot.bootdevice` |
| `ro.boot.dtbo_idx` | 49 | getprop |
| dtbo entry 49 | `board_id 0x60906`, `board_rev 0x10000` | `mkdtboimg dump dtbo.img` |
| dtbo entries | 60; caiman's family is `0x609xx` (tegu uses `0x60b06`) | same |
| vendor_kernel_boot DTBs | 8 concatenated: 0–3 `google,zuma`, 4–7 `google,zumapro` | `unpack_bootimg` |

So `DTBO_BOARD_ID=0x60906`, `DTBO_BOARD_REV=0x10000`.

## Partitions

A/B, dynamic partitions. Boot set per slot: `boot init_boot vendor_boot
vendor_kernel_boot dtbo`, plus `vbmeta vbmeta_system vbmeta_vendor`. Same
names as tegu, so tegu's `BOOT_IMAGES` and `UFS_RW` apply unchanged.

## Live device tree (stock, root)

| Fact | Value | Source |
|---|---|---|
| Model | `ZUMA PRO CAIMAN MP board based on ZUMA PRO` | live DT |
| Panel | `google,gs-cm4` (`panel-gs-cm4.ko`), DSI `19440000.drmdsim` | live DT, dmesg |
| Panel modes | 1280x2856 and 960x2142 at 120 Hz; DECON starts at 1280x2856, Android then switches to 960x2142 | dmesg |
| Touch | Synaptics S3908 (`synaptics,tcm-spi`) on `spi20` CS0, 10 MHz, mode 0 | live DT |
| Touch IRQ / reset | gpn0 pin 0 level-low / gpp1 pin 1 active-low | live DT |
| Touch supplies | avdd S2MPG14 LDO4M, vdd LDO25M | live DT |
| `abl@f8800000` | size `0x1000000` (tegu carries `0x2000000`) | live DT |
| Splash | no `splash`/`framebuffer` node; `0xfac00000` is plain System RAM under Android | live DT, `/proc/iomem` |

Touch wiring matches tegu's `touchscreen@0` (same bus, pins and rails), and
mainline's `syna,s3908` driver covers it. No mainline driver for the cm4
panel, so first light is ABL's simple-framebuffer.

`pkvm_guest_firmware`, `sec_pt` and `sec_dram` are in the live DT but not in
`zumapro-reserved-memory.dtsi`: ABL adds them at boot.

## First boot (M1, slot B), 2026-12-17

Our kernel (7.3.0-rc6, `zumapro-caiman.dts`) boots from slot B: USB NCM
gadget and SSH from the initramfs, UFS at HS-G4 behind the storage guard,
`gpio-keys` registered. The panel keeps ABL's Google logo.

Three display registers, read once each from the SSH shell with the logo up:

| Register | Value |
| --- | --- |
| DPP0 `RDMA_BASEADDR_P0` (0x19900040) | `0xfac00000` |
| DECON0 `GLOBAL_CON` (0x19470020) | `0x00000133` |
| DECON0 `TRIG_CON` (0x19470030) | `0x00003070` |

Husky's and akita's values. ABL's splash is at 0xfac00000, and the trigger
is masked (`HW_TRIG_MASK_DECON` set, `HW_TRIG_EN` clear), so the cm4 panel
runs in command mode: a console needs `SIMPLEFB_TRIG_CON="0x19470030 0x3061"`
and a `simple-framebuffer` node, as on akita. No `/dev/fb0` yet: the board
DTS has no such node, and `exynos-drm` is a module the initramfs doesn't load.

## Second boot (M1, slot B): console and touch

With a `simple-framebuffer` node (1280x2856, stride 5120, `a8r8g8b8`) over
`framebuffer@fac00000` and `SIMPLEFB_TRIG_CON="0x19470030 0x3061"`, the init
draws on the panel: `/dev/fb0` is `simpledrmdrmfb`, virtual size 1280,2856.
The full-screen console confirms the splash size `0xdf2000`.

Touch: `synaptics-tcm spi0.0: S3908GA1B0-15.0, TouchComm v1`, 12800x28560,
10 objects; input device "Synaptics TouchComm Touchscreen".

`arch: cannot mount /dev/sda34` is expected: userdata still holds stock's
f2fs, no Omamobile root is installed yet.

Observed on the host and the phone:

- `reboot-to bootloader` over SSH hung the phone (SSH gone, gadget still
  enumerated, no fastboot); after a long black screen ABL fell back to stock
  on slot A. Reflash from there with `omamobile flash --from-slot-a`.
- The gadget's link-local IPv6 address changed between boots. IPv4 to
  172.16.42.1 from macOS still gets no ARP reply; SSH works over link-local.

## M2: Omarchy root on userdata, slot B, 2026-12-17

The M2 root image (`omamobile-device-caiman` plus the published packages)
was written to `userdata` (`sda34`) over SSH from the initramfs (`dd` from a
gzip stream, read back by SHA-256), because fastboot by the buttons was
unreliable on this unit. It boots to sddm, autologin, Hyprland under uwsm on
simpledrm with llvmpipe: 1280x2856@60, scale 2.67, touch as `event1`,
`systemctl is-system-running` = running. The first boot grows the root to
460G.

**Slot fallback costs userdata.** As on tegu, ABL gives slot B three tries
after `fastboot --set-active=b` and spends one on every boot while B isn't
marked successful. At zero it boots stock on slot A, and stock formats
`userdata` (it happened once here: the next slot B boot said
`arch: cannot mount /dev/sda34`). A `reboot -f` from the initramfs shell
spends a try too.

**devinfo is version 3.19** (`sdd1`, 8 KiB, magic `DEVI`). The slot bytes at
0x30 and 0x34 decode exactly to `fastboot getvar`:

| Slot | Bytes | Decoded | getvar |
|---|---|---|---|
| a | `02 1a 00 00` | successful, fastboot-ok, retry 2 | successful yes, retry 2 |
| b | `02 14 00 00` | active, retry 2 | current b, successful no, retry 2 |

So the package builds cheetah's `omamobile-bootctl` with
`OMAMOBILE_DEVINFO_EXTRA_MINOR=19` and ships `omamobile-boot-success`.
Its first run on the phone planned and wrote one byte, `0x35: 14 -> 16`;
the partition's SHA-256 afterwards equals the backup's with that byte set,
and `sdd` and `sdd1` read `ro=1` again.

**USB data switch.** The Type-C chip is tegu's: I2C reads at 0x25 on
`108d0000.i2c` (`i2c-0`) give `0x00=0x56 0x01=0x04 0x02=0x79` (MAX77779),
`0x1e=0x0d` (VBUS present), `0x93=0x09` (switch closed); no driver binds it.
After one boot the gadget read `configured` but macOS never brought its NCM
link up, and after a replug the phone left the bus; the kernel logged no
dwc3 or Type-C event. tegu's usb-rescue, renamed, is in the package for that.
Replug test with it running: the gadget still read `configured`, the
watcher found `USBSW_CTRL 0x00` with VBUS present and wrote `0x09` back,
and SSH over the same link-local address answered on the first try.

**Idle and heat.** The phone runs warmer than on stock. `cpuidle`'s driver
is `none` (no idle states in the DT), schedutil holds the clusters at 1.7,
0.65 and 1.9 GHz with almost nothing running, and llvmpipe composites on the
CPU. Five minutes after boot: big and mid 43 °C, little and GPU 42 °C,
thermal zones on step_wise.

## GPU (panthor) through the `gpu` overlay, 2026-12-17

The board DTS had `&gpu` and its OPP table disabled and no `&cmu_g3d` at
all, so the GPU had no clock provider and no platform device.
`overlays/gpu.dtso` turns on `cmu_g3d`, `gpu` and the OPP table with
tegu's 13 levels; only `vendor_kernel_boot` changed (pushed to slot B over
SSH). With panthor still blacklisted, `1f000000.gpu` appeared and nothing
was deferred. `modprobe panthor` then:

    Mali-G715 id 0xb8a2 major 0x1 minor 0x3 status 0x0
    shader_present=0x1110055 l2_present=0x1 tiler_present=0x1
    CSF FW using interface v2.8.0
    Initialized panthor 1.9.0 for 1f000000.gpu on minor 1

plus `_opp_set_regulators: no regulator (mali) found`, harmless as on
cheetah (ACPM owns the voltage). devfreq lists 150-890 MHz, simple_ondemand;
the GPU runtime-suspends and resumes on its own.

Hyprland on simpledrm then renders on it through Mesa's kmsro (mesa 26.2.4,
no Mesa change): aquamarine says `Renderer: Mali-G715 MC7 (Panfrost)` (GLES
3.2 is refused, 3.0 used). Idle temperatures dropped from 43 to 38-40 °C.
Smoother than llvmpipe, still far from stock: every frame is a linear
buffer that simpledrm copies with the CPU (14.6 MB a full frame, no page
flip), at 60 Hz. The fix is the real display controller (`gs_decon`).

## Battery through the `battery` overlay

`overlays/battery.dtso` adds tegu's `fuel-gauge@36` and `charger@69` (MAX77779,
shunt 2 mOhm) to `hsi2c6`; the TCPC at 0x25 stays disabled. Read-only on the
phone: 0x36 DEVNAME 0x5100, RepSOC 0x08c0; 0x69 reg 0x00 0xbb. Neither
driver (`max77779_battery`, `max77779_charger`) takes an interrupt or charge
limits: the charger keeps its OTP current and voltage and writes nothing at
bind. Only `vendor_kernel_boot` changes (the overlaid DTB); both modules are
already built (`omamobile.config`), loaded by hand on the boot that tests it.

The charger bound at boot charged the battery at 51 C with no temperature
guard in the driver. `omamobile-caiman-charge-guard` (unit enabled by
omamobile-device-caiman, polls every 20 s, logs state changes only) writes
`inhibit-charge` to `max77779-charger/charge_behaviour` from 45.0 C and `auto`
again at 40.0 C or below, by `max77779-battery/temp` (0.1 C). The gauge is no
longer blacklisted, so udev loads it with the overlay's node. No temperature
reading: charging stays as it is, logged once. It releases only an inhibit it
set, so a later charge limit (tegu's `omamobile-tegu-charge-limit` style, also
`charge_behaviour`) is not fought; the two must not write one file blindly,
so such a limit has to take over the 45 C rule instead of running beside it.

The gauge has no battery model after a power-on reset: capacity is unreliable
until one is loaded. The 2 mOhm shunt is tegu's, not verified for caiman.

## Real display (gs_decon), opt-in

`decon0` is already `okay` in the board DTS and gs_decon removes simpledrm
by aperture at stage 2, so there is no display overlay (tegu has none).
gs_decon stays blacklisted (modprobe by name ignores it).
`omamobile-caiman-graphics-start` loads it, marker first; the unit runs
only when `/etc/omamobile/caiman-gs-decon` exists, its content the stage:

| stage | does |
| --- | --- |
| 0 | logs DECON/DPP0 state, read only |
| 1 | also counts frame interrupts (sysfs `stats`), starts the trigger |
| 2 | registers the DRM device, takes the screen from simpledrm (default) |

Stage 2 writes `/run/omamobile-caiman-display-card`; the uwsm env uses it,
else the simpledrm card. Not run on the phone yet.

Stage 2 recovers by itself. A start sets `panic_on_oops=1`, `panic=10` and
`softlockup_panic=1`, then leaves the marker in phase `session` instead of
clearing it. `omamobile-caiman-graphics-confirm` (timer, 90 s after the display
manager) clears it only if dmesg has no oops, Hyprland holds the display's card
and `stats` `frame_done` advances, and resets the sysctls. Otherwise the marker
stays and the next boot stays on simpledrm, marking it `skipped`; the boot
after that tries gs_decon again, with no limit (`--retry` tries it now). A
reset unrelated to gs_decon (the APM watchdog of a deep-sleep test) thus costs
one simpledrm boot, and a gs_decon hang alternates instead of bootlooping.
The recovery has to live in the system: caiman's ABL ignores the boot.img
cmdline on `fastboot boot`, so a one-shot kernel argument cannot do it.

## Wi-Fi at boot

`omamobile-caiman-wifi` runs by default, independent of the display flag.
With the `wifi` overlay (PCIe host `13120000` okay, `wifi-dma-pool`) and the
BCM4390 B1 firmware staged it loads `phy_zuma_pcie`, `pcie_gs201`, waits for
`0000:01:00.0` (about 1 s), then `brcmfmac` (`wlp1s0` in about 2 s). The same
sequence worked by hand on the phone. The modules stay blacklisted; the marker
`/var/lib/omamobile/caiman-wifi-started` is synced before the first load, and a
leftover one skips Wi-Fi for that boot (`omamobile-caiman-wifi-start --retry`).
`/etc/omamobile/caiman-no-wifi` turns it off.

## Bluetooth at boot

`omamobile-caiman-bt` runs by default, before the display manager: the shell
binds org.bluez once and never retries. With the `bt` overlay and
`BCM.google,zumapro-caiman.hcd` staged it loads `hci_uart` (hci0 in about 4 s,
patch download), then starts bluetoothd, which waits behind
`omamobile-bt-addr@hci0` (tegu's, shared: address from `chosen/config/bt_addr`).
Same marker, `--retry` and blacklist rules as Wi-Fi; opt-out
`/etc/omamobile/caiman-no-bt`. The load worked by hand on the phone.

## CPU idle

The `cpuidle` overlay adds stock's C2 states (`psci-suspend-param 0x10000`,
core power-down, `local-timer-stop`) and `cpu-idle-states` on every core: the
A520 cores 0-3 (70/160/2000 us entry/exit/min-residency), the A720 cores 4-6
(150/190/2500) and the X4 core 7 (235/220/3500), copied from
`~/android/reference/caiman-factory/dtb.dts:694-735`. Stock's DT lists nine
cores (the X4 at `0x800`); the mainline DT has eight, so the X4's state goes
to cpu7 by capacity. No cluster or domain state: powering down cluster 0
resets the phone (tegu NOTES). `CONFIG_ARM_PSCI_CPUIDLE=y` is in the running
kernel; `omamobile.config` does not set it. Not yet tested on the phone; the
sleep must disable `cpuidle/state1` (tegu's hook) before any s2idle, because
tegu's C2 never woke from s2idle.

## Still open


## 2026-12-21: panel brightness, SoC power domains, battery power

- Panel (CM4): overlay `panel` enables DSIM0 and `panel@0`; kernel
  `panel-google-cm4` (branch `omamobile-caiman-panel`) registers
  `/sys/class/backlight/19440000.dsi.0`, max 3271 (top of the normal DBV
  range, HBM closed), default 1209. dmesg: `19440000.dsi.0 attached: 4 lanes`;
  gs-decon still runs flip-only at 60 Hz, its port unlinked. With
  `gs_dsim_cmd.allow_tx=1` the shell slider moves the brightness end to end
  and `bl_power` 4/0 blanks and restores the panel (owner watched both).
- Power domains: overlay `pd` turns `pd_bw` (BigWave, PMU 0x2380) on and
  drops `pd_ignore_unused`; kernel branch `omamobile-caiman-pd` whitelists
  0x2380/0x2384 in the zuma PMU regmap. `pm_genpd_summary`: `bw off-0`, no
  SMC or SError. The stock domain list is in the factory DTB
  (`zumapro-pm-domains.dtsi` upstream of it): 21 `samsung,exynos-pd`.
- Idle drain before any domain off: about 500 mA with CPUs idle in C2;
  panel 30-100 mA, modem about 50 mA, Wi-Fi power save nothing measurable,
  MIF 2028 to 421 MHz awake nothing measurable.
- Battery: `power_now` gives UPower its energy rate (2.0-2.3 W idle);
  `charge_control_end_threshold` stops charging at the threshold and 100
  resumes it (branch `omamobile-caiman-battery2`).

## 2026-12-22: s2idle, Wi-Fi ASPM, idle drain

- s2idle works with an RTC alarm as the wake source. It needs four pieces:
  - the main PMIC interrupt in the DT (`pmic-1`, SPI 74, branch `omamobile-caiman-sleep`);
  - C2 off for the sleep (the `cpuidle` hook in device-caiman 0.0.5);
  - brcmfmac unloaded across the sleep (0.0.6): it stays loaded and its
    firmware queries time out after the resume, as on tegu;
  - tailscaled frozen (cgroup freezer) across the sleep (0.0.10), by the same hook before brcmfmac goes:
    otherwise it redials control and the DERP servers over rmnet0 while Wi-Fi is down, and the modem's
    incoming packets cut a 60 s sleep to 3-7 s (about 6400 packets per series);
  - no VT switch at suspend on zumapro gs-decon (`vt_switch_fbdev_only`, now
    gs101 only, set for zumapro too). Without it the kernel switches to VT 63
    and hangs on some cycles.
- 30 of 30 cycles of 60 s without the modem: wake by `s2mpg14-pmic`,
  `suspend_stats` 30 ok and 0 failures, Wi-Fi back each time, `fgconsole` 1.
- Wi-Fi PCIe ASPM L1 cuts 22-37 mA.
- Drain, screen off, charger off (mA):

  | State | No modem | Modem on |
  |---|---|---|
  | Awake | 421 | 478 |
  | s2idle | 353 | 512 (modem wakes every 2-4 s) |

  The 350 mA left in s2idle is the SoC staying powered: no system power-down
  (SICD over ACPM) and no PMU wakeup mask.
- MIF at 421 MHz for the sleep (`caiman-mif-cap`, branch `omamobile-caiman-mif`,
  loaded by a system-sleep hook at pre, unloaded at post): 298 mA asleep
  against 353, the 55 mA tegu measured.
- FlexPMU never powers the SoC down in s2idle. Its counters in ACPM SRAM
  (`FLEXPMU_DBG`, read by `caiman-flexpmu-dbg`, branch `omamobile-caiman-flexpmu`)
  stay 0 for SLEEP and SICD, AP and MIF, after 32 sleeps. Stock asks for it
  with a hint and wake masks, no ACPM command: `CPU_INFORM` (PMU 0x860 + 4 x
  cpu, 4 SLEEP, 6 SLEEP with PCIe on) and `WAKEUP_INT_EN` 0x3944/0x3964
  (0x1f0bf/0x1f0), written through SMC 0x82000504 (Google `exynos-pm.c`,
  `flexpmu_cal_system_zuma.h`; values from the stock DTB).
- The SICD hint resets the phone. `caiman-sysidle-hint mode=3` (CPU_INFORM 3
  on cpu0-7, WAKEUP_INT_EN 0x0ff00000, the GIC wakes of clusters 0-1) with C2
  kept for the sleep: two of two sleeps ended in a reset about 50 s after
  `PM: suspend entry`, pstore empty, with the hint written at
  PM_SUSPEND_PREPARE and again in suspend_noirq. C2 in the sleep without the
  hint woke fine (1 of 1) and left the FlexPMU counters at 0. Before any hint
  the PMU holds WAKEUP_INT_EN 0/0 and CPU_INFORM 0 on every core; 0x3a88 is
  not readable through the SMC. Stock keeps SICD disabled from boot
  (`disable-on-boot`) and sleeps through syscore suspend (SLEEP, mode 8/13).
- `mem_sleep=deep` (PSCI SYSTEM_SUSPEND) does not wake yet. Secondary CPU
  hotplug works without a PMU hint (10 of 10 rounds of cpu1-7 off and on),
  and `pm_test=core` returns, with and without the hint written from
  syscore. The real SYSTEM_SUSPEND hung three of three times, no reset, the
  RTC alarm and the Power key ignored, until a long Power+VolUp:
  `caiman-sysidle-hint deep=1 ncpu=1`, WAKEUP_INT_EN 0x1ff1f0bf/0x401f0,
  - CPU_INFORM(cpu0) 4;
  - 4 plus stock's enter_sleep (GRP2 bit 0, GRP1 clear, CLUSTER0_CPU0_INT_EN
    bit 3) and exit_sleep without DRCG and PwrMgmtMode2 (TOP_OUT bits 7, 9,
    11-14);
  - 6 (SLEEP_HSI1ON) with the same.
  No trace: pstore keeps nothing across any reboot (a pmsg write is gone
  after `systemctl reboot`), and the FlexPMU counters start at 0 each boot.

## 2026-12-22: modem at boot

- [V] `omamobile-modem-boot.target` enabled on the phone (kernel
  `caiman-2026.12.22`; keep_link was in fact off, see 2026-12-23). After a reboot, at 2 min uptime:
  eSIM ready, home LTE, the internet bearer on `rmnet0`, a ping through it
  answers. IMS still fails ("data call did not become active", sitd serves
  data only), so no calls or SMS.

## 2026-12-23: N1 again, keep_link was off

- [V] Two hangs overnight with the modem up at boot: 6267 link cycles in
  2 h, then the watchdog reset; the modem start's hang guard then kept the
  modem off. No `keep_link:` line in either boot.
- [V] Cause: `/etc/modprobe.d/x-cpif-keep-link.conf` (`options cpif
  keep_link=0`), written 2026-12-19 09:38, six minutes after b31829501;
  every run since had the link cycling. Removed.
- [V] keep_link=Y from module load: one `PHY stays up` 5 s after ONLINE,
  then no cp2ap_wakeup and no link cycles, and SIT never answers (`No ready
  USIM within 120 s (no answer)`). The AP-side wake of a held link doesn't
  reach the CP; the modem is off until that is fixed.
- [V] Separate: omamobile-sitd started 2 s before the CP reached ONLINE,
  its `omamobile-modem-cp state` ExecStartPre failed, and with Restart=no
  it stayed failed.

## 2026-12-26: network Doze (omamobile-doze, omamobile-modem-sit 0.3.60)

Design. [I] = not measured yet; the runbook below measures it.

- **Where.** `omamobile-doze` in omamobile-modem-sit (`lib/doze.py`, root system
  service `omamobile-doze.service`, not enabled by the package, plus the
  system-sleep hook `omamobile-doze`). The device-specific part is
  `/usr/lib/omamobile/modem-sit.conf.d/10-omamobile-caiman.conf` (device-caiman
  0.0.11): `active_cmd` thaws tailscaled when the screen comes on; `ap_active`
  is a commented line.
- **Who does what.** Doze owns the schedule, the data gate, the RTC alarm and
  the log. `omamobile-sleepd` (user) still decides whether to suspend and
  calls `systemctl suspend`; it only refuses while `/run/omamobile-doze/window-until`
  is in the future (sleepd 0.2.183), so a window is never cut by the 5 s
  dark-resume grace and the next sleep follows within a 2 s poll of its end.
  Doze never suspends. Without sleepd's toggle on, Doze still gates data but
  nothing sleeps.
- **State.** One file, `/run/omamobile-doze/state.json`, read and written under
  `flock` by the daemon (1 s tick) and by the hook, so a hook works with a
  stalled daemon and the daemon with a skipped hook. Time is CLOCK_REALTIME
  (counts the sleep). The hook is inert when the service is stopped (no state file).
- **Ladder** (`[doze] ladder`, default `15:8*3 30:8*2 60:8 120:8 900:60 1800:60`:
  sleep:window in s, last rung repeats). Screen off and no hold for `idle_after`
  (30 s) -> rung 0. A window opens when `next_wake` passes (the RTC alarm woke the
  phone, or the clock says so if the phone never slept); a quiet window
  (< `traffic_bytes`, 64 KiB, summed over `rmnet* wlp*`, counter resets after a
  Wi-Fi reload counted from 0) climbs a rung; a busy one, an SMS, or an
  activity window resets to rung 0. An early wake (modem, key) changes
  nothing: the next `pre` re-arms the remaining time.
- **RTC.** `pre` (sleep hook, root) writes `/sys/class/rtc/rtc0/wakealarm`
  `+N`; `post` clears it and, if it fired (now >= alarm - 2 s), opens the window
  before logind announces the resume (so sleepd sees the window before its grace
  runs out). `pre` evaluates the screen and holds itself, so a power-key sleep
  before `idle_after` still dozes; with the screen on or a hold, no alarm.
- **Data off/on.** The gate is the file `/run/omamobile-sit/data-doze`,
  watched by `omamobile-sit-data` (0.5 s): route removed, established TCP flows
  to the bearer's address reset while the route still carries the RST (the
  0.3.59 mechanism), resolver restored; the bearer, IMS and sitd's SIT channels
  are untouched, so calls and SMS don't depend on it. A window removes the gate
  and the route returns at once if nothing else leads out (Wi-Fi, reloaded by the
  device-caiman hook on every wake, takes about 10 s: a window shorter than that is
  cellular only); behind Wi-Fi the 700 route stays away until Wi-Fi drops. The gate
  is ignored while the screen is on (`dozing()` reads the backlight/DPMS), whatever
  Doze or its state file says.
- **Call/SMS reset.** sitd's world-readable `/run/omamobile-sit/state.json`
  (numbers-free): a call in `LIVE` states is a hold (data on, no Doze); an
  increase of `sms.unread` while dozing is an SMS: rung 0 and a 20 s window.
  A deleted message is not an arrival. No second subscriber on sitd's socket.
- **Holds** (data on, rung 0, Doze waits; `[doze] hold_*`): an established TCP
  flow on port 22 either way, `rsync aria2c wget curl pacman` running, units
  (`hold_units`), Stay awake, a logind block-sleep inhibitor (call, GNSS), a
  RUNNING PipeWire sink (read through each user's pulse socket), sustained
  rx >= 200 KB/s over 5 s. `ss` failing counts as a hold (the cost of sleeping
  under an SSH user is higher than staying up).
- **ap_active.** `[doze] ap_active = /sys/devices/platform/cpif/modem/ap_active`
  gets 0 while dozing (also during windows) and 1 whenever Doze lets go.
  Off by default: [I] whether the CP still wakes the AP for a CS call/SMS
  with it low. Enable only after runbook step 5.
- **Failure modes.** Daemon exit or stop: `ExecStopPost=omamobile-doze release`
  removes the gate, clears the alarm, writes ap_active 1, runs `active_cmd`
  (thaw); a start does the same first (a killed run). `enabled = no`
  does it within 1 s. A hung daemon with the screen on: sit-data ignores the gate.
  A hung daemon with the screen off: data stays off and the phone keeps its
  last alarm (a missed window, not a lost call: the modem wakes for calls and
  SMS). tailscaled is thawed by `active_cmd` on any transition to awake.
  RTC alarm write failure is logged and the window opens at the next wake.
- **Log.** journal (`journalctl -u omamobile-doze`) and
  `/var/lib/omamobile-doze/windows.tsv`: `time event rung planned_s slept_s
  reason rx_bytes hold decision` (`wake` rows: slept vs planned, wake IRQ in
  `hold`; `close` rows: bytes and the decision; `awake`/`doze`/`reset` rows).
  Tune `ladder`, `window`, `traffic_bytes`, `hold_*` from it. No adaptive
  rule yet: with the data, a rule such as "three busy windows at rung <= 1
  with no screen or SMS -> raise traffic_bytes" is a small step.
- **Not in this version.** Deactivating the internet bearer itself (the
  modem's PDN): [I] it can detach an LTE-only registration and take SMS with
  it; the route gate is the safe first step. If the runbook shows the CP still
  wakes the AP for downlink on a gated bearer, that is the next design.

### Conflicts with the premise

- sitd's incoming-call handling is IMS-only (`IND_AIMS_CALL_RING` 0x0d01);
  there is no CS call path in sitd, and these notes (2026-12-22) say IMS
  fails on caiman. A CS call wakes the AP through the CP (`cp2ap_wakeup`) but
  nothing presents it, and Doze sees no `ringing-in` for it: only a wake
  that is not the alarm. Incoming SMS has CS (0x010c/0x010d) and IMS paths.
  Doze is unaffected (it never touches the SIT channels) but the call test
  below will fail until a CS call path exists.

### Runbook (on the phone, with the owner's consent)

Install: `tools/phone-install-package omamobile-modem-sit omamobile-device-caiman omamobile-shell`
(or the usual build), `omarchy-toggle omamobile-sleep on`, restart the
user session for sleepd. Nothing else changes until step 1.

1. Baseline, 10 min, screen off, Doze off: `sudo journalctl -f -u omamobile-sitd`
   aside, note `grep -c . /proc/interrupts` line of `cp2ap_wakeup` (IRQ 74)
   before and after, and the sleep lengths from `journalctl -u omamobile-sleepd`.
2. Enable: `sudo systemctl enable --now omamobile-doze`. Screen on: check
   `omamobile-doze status` says `active, data on` and `ip route` has the
   metric-700 default (if no Wi-Fi) within 2 s of lighting the panel.
3. 40 min idle: lock, screen off, hands off, no SSH (use the serial/USB
   console or reconnect afterwards; an SSH session is a hold). Afterwards:
   `awk -F'\t' '$2=="wake"||$2=="close"' /var/lib/omamobile-doze/windows.tsv`.
   Expect: rungs 0..8 in about the first 6 min then 15 min and 30 min sleeps;
   `wake` rows with `reason=timer` and `slept_s` within 3 s of `planned_s`;
   `close` rows with rx_bytes below 65536. Early wakes (`reason=other`) with
   the IRQ in the last-but-one column show what still wakes it: count them and
   compare IRQ 74 with step 1. A rung that keeps resetting (rx_bytes high) names
   the chatty window; raise `traffic_bytes` or add a hold, then edit
   `/etc/omamobile/modem-sit.conf` (applies in 1 s).
4. SMS during a long sleep (after the 15 min rung): send one from another
   phone. Expect the phone to wake within seconds, a `reset` row with `SMS`,
   an `activity` window, ladder at rung 0, the message in `omamobile-sit sms list`.
5. Call during a long sleep: ring the number. Expect a wake; with IMS failing
   (see above) there is no ring UI, but the wake and the log row should
   appear. Only if 4 and 5 hold at ap_active unset: uncomment `ap_active` in
   a `[doze]` section of `/etc/omamobile/modem-sit.conf`, repeat 3-5, compare
   IRQ 74 counts and the `rx`/wake rows.
6. Data back on the lit screen: press power during a long sleep and during
   a window; `date +%s.%N; ip route | grep 700` until the route returns, and
   `systemctl is-active tailscaled`/`systemctl show -p FreezerState tailscaled`
   thawed. Expect under 3 s on cellular, Wi-Fi in about 10-20 s.
7. Holds: open an SSH session during sleep 3 (it can only open in a window:
   try from the phone, `ssh` out to the laptop, in a window); `rsync` a large
   file; play audio. Expect `awake ... hold: ...` and data on until it ends.
8. Disable instantly (any of): `sudo systemctl disable --now omamobile-doze`
   (releases data, ap_active and the alarm), `sudo sed -i 's/^enabled = yes/enabled = no/' /etc/omamobile/modem-sit.conf`
   (within 1 s), or lighting the screen (data is never gated then).
   Manual cleanup if ever needed: `sudo rm -f /run/omamobile-sit/data-doze`,
   `echo 0 | sudo tee /sys/class/rtc/rtc0/wakealarm`.
