# Native 06cb:0081 image driver — offline development only

**Not a replacement for the working `synatudor-0081` login driver.** This Ubuntu TOD module uses libfprint’s image enrollment and matching, with a Linux PyUSB helper for the 57K0 FM-3297-004 sensor. No Wine, Windows DLL, SGX runtime, vendor helper executable, or compatibility-host enrollment record is used. Do not install both TOD modules for the same USB ID.

## Preconditions and limits

The acquisition path is for an **already natively provisioned** device, on the matching machine, with the native peer credentials, firmware extension and calibration data in place. It has no provisioning, flash write, ownership reset, or enrollment migration path. A working synaTudor fingerprint enrollment does **not** establish those prerequisites. Even initialization programs whose side effects are unknown are not replayed. A reader that needs one will not capture. The known compatible extension is `6_07f_Lenovo.xpfwext` from the Lenovo `n1cgn08w.exe` package; neither file is part of this project. The metadata check in `firmware_identity.py` is derived from the firmware file; it is not a captured response or proof of authenticity.

The helper addresses the device by bus, address and USB ID, checks ROM and firmware metadata, completes the pinned protocol library’s secure handshake, and requires a valid stored blank reference before requesting frames. Touch images stay in memory and travel over a private pipe. It does not port the vendor's on-chip matcher; enrollment under this driver would create separate libfprint templates. The helper does not import desktop session credentials or keyring secrets.

## Build without installing

Use Ubuntu 26.04 amd64 with Meson, a C compiler, pkgconf, libfprint TOD development headers, libgusb and GLib development headers. The helper needs distribution Python 3, `python3-numpy`, `python3-usb` and `python3-cryptography`. From this directory:

```sh
git clone https://github.com/isaacmateosv/yoga920-fingerprint-macos.git /tmp/yoga-protocol
git -C /tmp/yoga-protocol checkout --detach 883e2a21c4ba3eb617948301185ca011d3626a78
./build-offline /tmp/yoga-protocol /tmp/yoga-native-stage
```

`build-offline` is unprivileged. It reads the selected protocol modules from the pinned commit into a new private staging tree, not `/usr`. It does not install the driver, open USB, or call `fprintd`. The staged tree is for local use; nothing from the external protocol checkout is committed here.

For a local smoke test with no USB devices or system D-Bus visible (requires `bubblewrap` and the Ubuntu GI bindings for FPrint, GUsb and Json):

```sh
stage=/tmp/yoga-native-stage
bwrap --ro-bind / / --dev /dev --tmpfs /sys --tmpfs /run --unshare-net \
  --overlay-src /usr --overlay-src "$stage/usr" --ro-overlay /usr \
  /usr/bin/python3 -IB test_missing_device.py /usr/lib/x86_64-linux-gnu/libfprint-2/tod-1/libsynaptics_0081_native.so
/usr/bin/python3 -IB test_capture.py
```

Offline checks cover frame lengths, row headers and repeats, finger/lift transitions and refused captures. The actual hardware session, image quality, native enrollment, genuine-match and wrong-finger rejection have **not** been validated. Keep this module out of PAM until those tests pass on a separately provisioned reader. The functioning Yoga login configuration is not a test fixture.
