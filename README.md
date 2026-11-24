# Synaptics 06cb:0081 on Linux

Ubuntu 26.04 amd64 packaging for the [Synaptics 0081 TOD compatibility driver](https://github.com/theaboutbox/synatudor-06cb-0081), plus independent native USB diagnostics for the Yoga 920-13IKB. The TOD driver runs the pinned Lenovo 5.5.2731.1050 DLLs in a restricted Linux host; the diagnostic scripts do not run Windows code.

The [experimental DLL-free image driver](native/) is a separate offline development target. It does not replace the packaged driver, import its enrollment or change login settings.

## Build, install and enroll

Clone the compatibility project and check out `56dcd295a5b6841324b4866a92ad22c890f19940`. Download [huy103af07m6.exe from Lenovo](https://download.lenovo.com/consumer/mobiles/huy103af07m6.exe). `build-deb` verifies both inputs, runs the Meson tests and builds a local package. Do not redistribute the embedded DLLs.

```sh
./build-deb /path/to/synatudor-06cb-0081 /path/to/huy103af07m6.exe ./synatudor-0081_amd64.deb
sudo apt install ./synatudor-0081_amd64.deb
sudo systemctl daemon-reload
sudo udevadm control --reload
synatudor-setup
```

Run setup as your desktop user, not root, with the sensor uncovered until prompted. Pairing may invalidate Windows Hello enrollment. Setup calibrates, enrolls and verifies; it does not change PAM. After a successful match, run `fprintd-verify` again with an unenrolled finger to check rejection. Removing the Ubuntu package does not undo sensor pairing.

## Read the firmware version

Use `/usr/bin/python3` with `python3-usb` and libusb. The account running the command needs read/write permission on the **individual reader** under `/dev/bus/usb` (the query sends a one-byte request). Do not make USB devices world-writable.

```sh
/usr/bin/python3 firmware_version.py
```

Observed on the Yoga: `Synaptics 06cb:0081 firmware 6.7, build 164`. This uses interface 0, bulk OUT `0x01` (one byte: `01`) and bulk IN `0x81`. It does not detach another driver or issue a USB reset. This exchange succeeds without enrollment or a secure session. The installed `fprintd` did not enumerate the reader.

## Recover the first vendor initialization request offline

```sh
innoextract -d /tmp/yoga-windows /path/to/fqy703af.exe
./extract_init.py /tmp/yoga-windows/app/Source/synaWudfBioUsb.dll /tmp/init-0081.bin
```

The extractor accepts only the matching DLL and writes a new file; it does **not** transmit it. No vendor blobs are included in this repository.

- Installer SHA-256: `3dcae0bee8daaf85459d6bbe0755edf408df9f625968eb61b1219cc0eec404d0`. `synaWudfBioLenovoLBGSGX.inf` explicitly binds `USB\VID_06CB&PID_0081`; `DriverVer=06/13/2017,5.5.2614.1050`.
- REA `inspect-pe-imports` identifies `synaWudfBioUsb.dll` as x86-64 PE; the INF installs it as the UMDF service. REA `inspect-native-exports` on `synaAdvAdapter.dll` identifies the Windows sensor, engine and storage adapter entry points. `vtp.dll` imports `sgx_urts.dll` and `sgx_uae_service.dll`; `synaTEE.signed.dll` exports `enclave_entry`. Those dependencies describe the Windows implementation, not proof that Linux must use SGX.
- The [public 0081 trace](https://github.com/uunicorn/python-validity/issues/41#issuecomment-725924283) contains VID/PID `06cb:0081`, `bcdDevice=0164`, firmware 6.7 build 164. After `01`, `19` and `43 02`, the fourth bulk OUT is `06` followed by 484 bytes from DLL **file offset** `0x12ed80`. The captured reply is `00 00`. The recovered request matches all 485 captured bytes; SHA-256 `854b90943a8b865ca237b686112381d15460f715c88147ff6d83d7b8d264b1db`.
- A successful reply in that trace does not establish safe replay, successful pairing, or fingerprint capture. The [same-model 009a substitution attempt](https://github.com/uunicorn/python-validity/issues/41#issuecomment-4486555533) returned status `04be`. Do not substitute another model’s flash layout, initialization data or calibration. Secure-session setup, enrollment and verification on this machine are unverified.

## Validity90 forks

[Fork inventory](validity90-forks.tsv): recursively listed the public GitHub network, enumerated all branch heads and tags for each reachable repository, deduplicated the tips, and compared fork-specific changes with upstream `master` and `9a`. Of 117 listed fork names, 113 were readable (233 branch heads, 40 distinct tips, one tag already covered by branch history). Four names returned 404 by both name and repository ID; their contents are unknown.

No inspected fork provided evidence of native enrollment and verification for `06cb:0081`. [Upstream](https://github.com/nmikhailov/Validity90/blob/8b80cfeae15487d5e13ff5ff3ab4f282eac765be/prototype/main.c#L82) explicitly sets `unsupported = 1`. [trobol’s rewrite](https://github.com/trobol/Validity90/tree/4810bfd4e96b7a3bb597841ece77158d53c0415f) retains that flag and reports a handshake failure. [Inokinoki’s `0094` branch](https://github.com/Inokinoki/Validity90/tree/cd383507) changes the Wireshark dissector, not 0081 support. These are protocol references, not drivers to install on the Yoga.
