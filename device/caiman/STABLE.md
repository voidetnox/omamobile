# Pixel 9 Pro (caiman): the stable build

The last build verified end to end on the phone, to go back to when a test
build breaks it. Branch `caiman-stable` here, `omamobile-caiman-stable` in
linux-omamobile; both carry the tag `caiman-good-2026-12-30b`.

## What it is

| Part | Source |
|---|---|
| Kernel | linux-omamobile `omamobile-caiman-stable` b5d5b3107, release `7.3.0-rc6-omamobile-push1-gb5d5b31072e1`: 0cd37c849 (the board file matched to upstream, AoC sensor supplies) + PCIe link down/retrain in sleep, BCM4390 resume, host-wake line and WoWLAN, the unicast wake filter, ASPM L1 on the Wi-Fi link |
| Overlays | `device/caiman/overlays/*.dtso` on this branch; each compiles byte for byte to the dtbo on the phone |
| Packages | this branch; `omamobile-device-caiman` 0.0.10 (boot-success, Wi-Fi WoWLAN sleep hook), `omamobile-modem-sit` 0.3.57 |
| Root image | the 2026.12.17 root with the kernel's modules and device-caiman 0.0.10 put in (`omamobile-rootfs-caiman-2026.12.30c`) |
| Bootloader | stock `ripcurrentpro-17.0-15819938`; slot A untouched, Omamobile on slot B |

Verified on 2026-12-30: boots from slot B and marks it successful; display
(gs-decon, panthor), Bluetooth, battery, AoC sensors, Wi-Fi; 10 of 10 60 s
sleeps keep the Wi-Fi association with WoWLAN "any", and a ping from the LAN
wakes the phone. Not working: the modem (keep_link, see NOTES.md
2026-12-23), the USB network link on a macOS host (open).

## Build it again

    K=~/git/linux-omamobile
    git -C $K worktree add .worktrees/stable omamobile-caiman-stable
    for s in kernel modules initramfs images; do
      DEVICE=caiman KERNEL_DIR=$K/.worktrees/stable KERNEL_OUT=$K/.out/stable bin/omamobile $s
    done

Run from this branch, so `images` takes its overlays. The images were built
with Ubuntu clang 20.1.2 (the arm64 build image). Expected sha256:

    544d157544e809fa4e0ed72cee39d4358ebf22b2289141804393ae5564b3355d  boot.img
    a6f857b05452e4581c75d57fd3695f1a0a9c42318023342ea423880faa7eb8db  vendor_boot.img
    b9a6db51cfbb192d5d42fbbaecd27f1d0fea3fa58a5094fb9bd601da92567755  vendor_kernel_boot.img
    7fee526b3e591d3aa9260b467c49c3356a2841674ee1b4e686254bfd314ce8a9  init_boot.img
    3b59c0228b1c7c20bf29e9ac4a5678f2f80f935e712a2fcea326e437ec4c8829  dtbo.img
    08c943be0ec7a637676259292d0db667576f5875890f167a15f4a7bc7dd0cc31  modules-7.3.0-rc6-omamobile-push1-gb5d5b31072e1.tar.zst
    439f11617b75888b163404500559dcc0d5e20567df85939a72af918f979bf175  omamobile-rootfs-caiman-2026.12.30c-aarch64.img.zst

A rebuild need not match these byte for byte (build timestamps); the
owner keeps the built set, the one these sums describe.

## Put it back on the phone

Over SSH, the phone running from slot B: `bin/omamobile push` with the
`KERNEL_OUT` above writes the five images to slot B and the modules.

From scratch (phone in fastboot, `userdata` replaced):

    tools/install-phone --reinstall --device caiman \
      --bootloader-slots-match ripcurrentpro-17.0-15819938 \
      --images IMAGES --rootfs omamobile-rootfs-caiman-2026.12.30c-aarch64.img.zst

Before any reboot after that, `systemctl status omamobile-boot-success`
must say slot b is marked successful: a slot B that runs out of retries
falls back to slot A, and stock Android there formats `userdata`.

Google's files are not in the image; after the first boot:

- the AoC and Wi-Fi/Bluetooth firmware from the factory image into
  `/usr/lib/firmware/updates` and the AoC sensor registry
  (`tools/extract-vendor-firmware -d caiman -r G6BB_V27_CM4`), then
  `systemctl enable omamobile-caiman-aoc`;
- `echo 2 > /etc/omamobile/caiman-gs-decon` for the gs-decon display;
- the package key: `pacman-key --add keys/caiman/public.asc` and
  `--lsign-key` its fingerprint;
- the modem's vendor tree (`tools/extract-vendor-chroot -d caiman -p modem`),
  this phone's NV checksums and `props.conf` (`tools/nv-backup -d caiman`
  first: after any stock Android boot the NV differs from an older backup).

## The daily build, 2027-01-01

Branch `caiman-daily` here, `omamobile-caiman-daily` (d43b92452) in
linux-omamobile: the stable kernel plus the Type-C port controller and the
WoWLAN unicast wake filter, release `7.3.0-rc6-omamobile-push1-gd43b92452d33`,
the stable overlays (no `pmu-sleep`). Packages: device-caiman 0.0.18, sensors
0.2.5, modem-sit 0.3.60, shell 0.2.189.

Verified on 2027-01-01 after a push to slot B: slot marked successful; gs-decon
session confirmed, panthor; Wi-Fi; USB gadget configured; Bluetooth powered
(`omamobile-bt-addr@hci0` still fails, "hci0 never finished its setup"); the
sensor proxy (accel, light, proximity, compass, gyro) and auto-brightness.
Not working: audio (no ALSA card), camera, vibration, the modem.
