<!-- SPDX-License-Identifier: MIT -->
# Deep sleep (SoC power-down, FlexPMU SLEEP): plan (caiman, zumapro / Tensor G4)

Status (2026-12-31): research done, nothing run. s2idle draws 300-350 mA because the SoC never
powers down (NOTES.md 2026-12-22). Stock sources: Google `soc/gs` (`G` = drivers/soc/google),
cal-if for **zuma (G3) only**; caiman is zumapro, so every stock value below is `[I]` for caiman
unless the caiman DTB confirms it (WAKEUP_INT_EN 0x1f0bf/0x1f0 and CPU_INFORM 4/6 do).

## Stock suspend path (zuma)

| Step | Writes | Source |
|---|---|---|
| secondaries hotplugged off | CPU_INFORM[cpu]=1 (C2), 2 for the last CPU of a cluster, SMC 0x82000504; OS-side core/cluster sequences empty | G/exynos-cpupm.c:1171-1195, cal-if/pmucal_cpu.c:54-70,181 |
| syscore_suspend: wake masks | EINT_WAKEUP_MASK 0x3a80/84/88 = pins without set_wake masked; WAKEUP_STAT 0x3950/0x3970=0; WAKEUP_INT_EN 0x3944=0x1f0bf, 0x3964=0x1f0 | G/exynos-pm.c:150-167, pinctrl-exynos.c:419-441 |
| cal_pm_enter(8 or 13 with PCIe up) | CPU_INFORM[cpu0] (0x860)=4 or 6; save 324 CMU regs; enter_sleep: INTR_BID GRP2_ENABLE bit0, GRP1 pending clear, PMU 0x1044 bit3 | cal-if/pmucal_system.c:27-70, flexpmu_cal_system_zuma.h |
| final call | generic PSCI SYSTEM_SUSPEND (no ACPM IPC on suspend) | debug/pixel-boot-metrics |
| resume | apdn_cnt unchanged → early wake path; else exit_sleep (WAKEUP_INT_EN=0, INTR_BID clears, 0x1044 bit3=0, PwrMgmtMode2, DRCG_EN, TOP_OUT 0x3920 bits 7,9,11-14), restore CMU regs, cal_cpu_enable clears CPU_INFORM | G/exynos-pm.c:234-275 |

## What our attempts missed (NOTES.md:304-332)

- EINT_WAKEUP_MASK never written: zumapro pinctrl has no `eint_wake_mask_reg`, 0x3a80-0x3a88 not in the
  zuma PMU regmap allowlist (hence "0x3a88 not readable"). Reset value masks every pin.
- CPU_INFORM 1/2 on offlined secondaries: never (no pmu_cpuhp hooks for zuma in gs101-pmu.c).
- exit_sleep and enter_sleep only partly; no CMU save/restore.
- SICD hint 3 written on all CPUs, stock writes it from the last CPU into C2 after its idle checks.

## Hypotheses

1. **SYSTEM_SUSPEND did power down and nothing could wake it** (every EINT masked). Fits the silent
   3/3 "hang" that ignored RTC and Power. Test: program EINT_WAKEUP_MASK with the PMIC and power-key
   pins unmasked, then deep. Can hang: recovery is a long Power+VolUp.
2. FlexPMU/TF-A expects CPU_INFORM 1/2 on offline secondaries. Test together with 1.
3. SICD reset after ~50 s is a watchdog (preconditions skipped). Read RST_STAT 0x3b44 and the EL3
   boot metrics (SRAM 0x02038000+0x880 on zuma, `[I]` on zumapro) after it.
4. Missing CMU save/restore or domains left on: only after 1-2.

## Order

1. Read-only: PMU regmap allowlist for the wake registers, CPU_INFORM, RST_STAT, 0x3920, 0x1044; a dump
   (debugfs) of them and of the EL3 metrics. Safe.
2. pinctrl zumapro: EINT wake masks from set_wake, written at suspend. Harmless in s2idle.
3. zuma CPU_INFORM 1/2 on CPU offline, 0 on online.
4. zuma syscore enter/exit sequence (mode 8, 13 with PCIe up) behind a runtime switch, off by default;
   deep is then tried with `echo deep > /sys/power/mem_sleep` without reflashing.
5. Only if still dead: CMU save/restore, power domains, MIF.

Each risky try: the owner next to the phone, slot B only, logs read after the reboot.

## Results (linux `omamobile-caiman-deepsleep` c4338be27, slot B)

| try | result |
|---|---|
| debugfs dump, s2idle 30 s, CPU_INFORM on hotplug | as expected (runtime offline needs `trusty_core.allow_cpu_offline=1`) |
| `pm_test=core`, deep_sleep=1 | passes; EINT masks written (0xfffbffff 0x02dfffdf) |
| deep, mode 8, WAKEUP_INT_EN 0x1f0bf | last kernel line "Suspending console(s)", cold boot ~12 s later |
| deep, mode 13 (`deep_sleep_pcie=1`) | same |
| deep, mode 8, WAKEUP_INT_EN 0x1 (RTC 60 s) | cold boot ~39 s after entry |

The bootloader's pre-log in console-ramoops names every reset: `[PRE] Reboot reason: 0xcbcd - APM
Watchdog`, `RST_STAT: 0x4 - APM_CPU_WDTRESET`. The APM hangs in its sleep sequence; Linux RST_STAT
read later shows 0x00180000 (cleared by the bootloader), so read the ramoops pre-log instead
(systemd-pstore moves it to /var/lib/systemd/pstore/).

Later tries (c4338be27..7e5445e7d):

- TCXO_DURATION (PMU 0x3cc8) is 0 after the bootloader, the other lpm_init durations match stock.
  Writing Google's 0x66c before sleep (`lpm_init=1`, write confirmed) changes nothing: APM watchdog at ~39 s.
- `caiman-flexpmu-dbg` after the APM-watchdog reboot: FLEXPMU_DBG (SRAM+0x29b28) holds boot values
  (counters 0, cur_pmd "RUN!"). ACPM is reloaded by the bootloader, so the APM state at the hang is lost.
- Never memcpy the whole APM SRAM window (0x15700000, 0x58000) from Linux: it hangs the boot.

Left: the ACPM "AP sleeps" messages stock drivers send (devfreq MIF/INT DATA_INIT/RELEASE,
TMU AP_SUSPEND), which mainline has no protocol for.
