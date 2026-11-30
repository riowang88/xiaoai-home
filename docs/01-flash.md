# 1. Flash the LX06

Tested on an LX06 with a Micro USB debug port (older board; the case has to be
opened — newer units have a Type-C port underneath and do not). Tools come
from open-xiaoai's `packages/flash-tool` (macOS, universal binary, needs
`brew install libusb-compat`).

## Back up everything first

Power the speaker off, connect the board's Micro USB port, start this loop,
then power it on — it stops once the bootloader answers:

```sh
cd open-xiaoai/packages/flash-tool
while true; do ./macos/update identify 7 && break; sleep 0.3; done
```

Dump every partition. **The macOS tool only accepts decimal sizes**; hex
fails with `Err args in mread`. On this unit `system0` is 40 MiB, not the
`0x2820000` other notes give.

```sh
for p in bootloader:2097152 tpl:8388608 boot0:6291456 boot1:6291456 \
         system0:41943040 system1:41943040 data:20840448; do
  ./macos/update mread store ${p%%:*} normal ${p#*:} backup/lx06_${p%%:*}.img
done
```

`data` holds the device identity and Wi-Fi: keep it, never share it.

## Pick the image

Read the version of each slot from the dumps
(`unsquashfs -cat lx06_system1.img /usr/share/mico/version`). The patched image
must match the running version exactly. Ours: slot B (`system1`) was 1.94.13,
byte-identical (sha256) to open-xiaoai's release `LX06_1.94.13.squashfs`.

What `LX06_1.94.13_patched.squashfs` changes, read from a diff of both
images: OTA disabled (`ota`, `flash.sh`, `wireless`), dropbear always on,
root password set, a root shell on the serial console, PAM on plain password
auth, `rc.local` runs `/data/init.sh`, and the mic shared through dsnoop
(6 bytes in `libxaudio_engine.so`: `hw:0,3` → `noop`). Nothing added.

## Write slot A, keep slot B

The upstream guide writes the patch to `system0` and boots `boot0` — which on
this unit held the 1.88.221 kernel. Copy the matching kernel over first:

```sh
./flash system boot0   backup/lx06_boot1.img
./flash system system0 LX06_1.94.13_patched.squashfs
./flash delay 15
./flash switch boot0
```

Read each partition back and compare hashes before power-cycling. To return to
stock at any time: enter the bootloader the same way and `./flash switch boot1`.
