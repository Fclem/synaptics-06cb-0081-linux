#!/usr/bin/python3 -I
"""Pipe-only capture for a pre-provisioned 57K0 FM-3297-004. No device defaults."""
import ctypes
import hashlib
import logging
import os
from pathlib import Path
import re
import resource
import signal
import stat
import struct
import sys
import time

import numpy as np

SIDE = 112
STRIDE = 120
BURST = 3
REPEATS = 2
LINES = SIDE * REPEATS
FRAME = LINES * STRIDE
HERE = Path(__file__).resolve().parent


class Refused(Exception):
    pass


def require(ok):
    if not ok:
        raise Refused


def decode(raw):
    # build_cmd_02 requests one line beyond the three complete frames. Accept
    # precisely either endpoint convention; never round a short burst down.
    require(raw is not None and len(raw) in (BURST * FRAME, BURST * FRAME + STRIDE))
    lines = np.frombuffer(raw, dtype=np.uint8, count=BURST * FRAME).reshape(
        BURST, SIDE, REPEATS, STRIDE)
    return lines[1:, :, :, 8:].mean(axis=(0, 2), dtype=np.float32)


def read_reference():
    # This is the blank stored when the device was originally provisioned.
    # Checking against it prevents a stationary finger at startup from
    # becoming the live blank. No host calibration file is read or written.
    from validitysensor.flash import read_flash
    head = read_flash(6, 0, 68)
    size = SIDE * STRIDE
    require(len(head) == 68 and head[:4] == struct.pack('<HH', 0x5002, size + 4)
            and head[36:] == bytes(32))
    body = bytearray()
    while len(body) < size + 4:
        count = min(4096, size + 4 - len(body))
        chunk = read_flash(6, 68 + len(body), count)
        require(len(chunk) == count)
        body.extend(chunk)
    require(hashlib.sha256(body).digest() == head[4:36]
            and body[:2] == struct.pack('<H', size) and body[-2:] == b'\0\0')
    return np.frombuffer(body, dtype=np.uint8, count=size, offset=2).reshape(
        SIDE, STRIDE)[:, 8:].astype(np.float32)


def capture_command(rom):
    from validitysensor.sensor import Sensor, CaptureMode, identify_sensor, get_factory_bits
    from validitysensor.table_types import SensorTypeInfo, SensorCaptureProg
    from validitysensor.timeslot import split_chunks
    sensor = Sensor()
    sensor.rom_info = rom
    sensor.device_info = identify_sensor()
    d = sensor.device_info
    require(d is not None and (d.major, d.version, d.type) == (0x190, 5, 0xb5))
    t = sensor.type_info = SensorTypeInfo.get_by_type(d.type)
    require(t is not None and (t.bytes_per_line, t.repeat_multiplier,
            t.lines_per_calibration_data, t.line_width) == (STRIDE, REPEATS, SIDE, SIDE))
    sensor.hardcoded_prog = SensorCaptureProg.get(rom, d.type, 0x18, 0x19)
    require(sensor.hardcoded_prog is not None)
    counts = [v for tag, v in split_chunks(sensor.hardcoded_prog) if tag == 0x2f]
    require(counts == [struct.pack('<I', SIDE)])
    sensor.factory_calibration_values = get_factory_bits(0x0e00)[3][4:]
    require(len(sensor.factory_calibration_values) == SIDE)
    # 0xb5 must never receive iterative (0x85) per-pixel calibration lines.
    sensor.calib_data = b''
    sensor.key_calibration_line = SIDE // 2
    sensor.bytes_per_line, sensor.lines_per_frame = STRIDE, LINES
    sensor.calibration_frames = BURST
    return sensor.build_cmd_02(CaptureMode.CALIBRATE)


def require_layout():
    from validitysensor.flash import get_flash_info
    expected = {(1, 4, 7, 0x1000, 0x1000), (2, 1, 2, 0x2000, 0x3e000),
                (5, 5, 3, 0x40000, 0x8000), (6, 6, 3, 0x48000, 0x8000),
                (4, 3, 5, 0x50000, 0x30000)}
    parts = get_flash_info().partitions
    require(len(parts) == len(expected) and
            {(p.id, p.type, p.access_lvl, p.offset, p.size) for p in parts} == expected)


def setup_session():
    from firmware_identity import FWINFO_SHA256
    from validitysensor.sensor import RomInfo
    from validitysensor.flash import read_tls_flash
    from validitysensor.tls import tls

    def check_identity():
        rom = RomInfo.get()
        require((rom.major, rom.minor, rom.build, rom.product) == (6, 7, 164, 0x30))
        fw = tls.cmd(b'\x43\x02')
        require(len(fw) == 84 and hashlib.sha256(fw).digest() == FWINFO_SHA256)
        return rom

    tls.trace_enabled = False
    check_identity()
    require_layout()
    # Only the pinned library handles the existing native pairing. It checks
    # the host-bound MAC and vendor signature. No cert/PSK import or fallback.
    tls.parse_tls_flash(read_tls_flash())
    # Upstream sets secure_rx at ChangeCipherSpec, before ServerFinished.
    # Require the library's transcript verification to actually run and pass.
    finished = False
    verify_finish = tls.handle_finish

    def record_finished(payload):
        nonlocal finished
        require(not finished and tls.secure_rx and tls.secure_tx)
        verify_finish(payload)
        finished = True

    tls.handle_finish = record_finished
    try:
        tls.open()
    finally:
        del tls.handle_finish
    require(finished and tls.secure_rx and tls.secure_tx)
    # Repeat identity checks under session record authentication before reading
    # calibration or issuing a capture. No send_init/clean-slate program.
    rom = check_identity()
    require_layout()
    return capture_command(rom), read_reference()


def normalized(diff):
    lo, hi = np.percentile(diff, [1, 99])
    require(hi > lo)
    return np.clip((diff - lo) * (255 / (hi - lo)), 0, 255).astype(np.uint8).tobytes()


def well_covered(diff):
    tiles = diff.reshape(SIDE // 8, 8, SIDE // 8, 8)
    return (tiles.std(axis=(1, 3)) > 10).mean() >= 0.60


def stream(get_frame, reference, pipe):
    # Require three stable, uncovered live frames BEFORE announcing readiness.
    # Do not adapt the blank while waiting for a touch or while covered.
    blanks = []
    for _ in range(80):
        f = get_frame()
        if (f - reference).std() < 8 and (not blanks or (f - blanks[0]).std() < 8):
            blanks.append(f)
            if len(blanks) == 3:
                break
        else:
            blanks.clear()
        time.sleep(0.05)
    require(len(blanks) == 3)
    blank = np.mean(blanks, axis=0)
    pipe.write(b'R')
    pipe.flush()
    down = False
    streak = 0
    previous = None
    while True:
        diff = get_frame() - blank
        c = diff.std()
        if down:
            streak = streak + 1 if c < 8 else 0
            if streak == 3:
                pipe.write(b'U')
                pipe.flush()
                down, streak = False, 0
        elif c > 25 and well_covered(diff):
            stable = previous is not None and (diff - previous).std() < 0.25 * c
            streak = streak + 1 if stable else 1
            if streak == 3:
                pipe.write(b'F' + normalized((diff + previous) * 0.5))
                pipe.flush()
                down, streak, previous = True, 0, None
            else:
                previous = diff
        else:
            streak, previous = 0, None
        time.sleep(0.03)


def main(pipe):
    import usb.core
    import usb.util
    require(sys.platform == 'linux' and sys.flags.isolated and len(sys.argv) == 3)
    require(all(re.fullmatch(r'[0-9]{1,3}', arg) for arg in sys.argv[1:]))
    bus, address = map(int, sys.argv[1:])
    require(0 < bus <= 255 and 0 < address <= 127)
    # Isolated Python does not add the helper directory. Do not fall back to
    # an unrelated system python-validity with the same top-level name.
    protocol = HERE / 'protocol'
    require((protocol / 'validitysensor' / '__init__.py').is_file()
            and (HERE / 'firmware_identity.py').is_file())
    sys.path[:0] = [str(protocol), str(HERE)]
    import validitysensor
    require(Path(validitysensor.__file__).resolve() == protocol / 'validitysensor' / '__init__.py')
    from validitysensor.usb import usb as transport
    from validitysensor.util import assert_status
    dev = usb.core.find(idVendor=0x06cb, idProduct=0x0081,
                        custom_match=lambda d: (d.bus, d.address) == (bus, address))
    require(dev is not None)
    try:
        config = dev.get_active_configuration()
        require(config.bConfigurationValue == 1)
        endpoints = {e.bEndpointAddress for e in config[(0, 0)] if
                     usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK}
        require({1, 0x81, 0x82} <= endpoints)
        usb.util.claim_interface(dev, 0)
        dev.default_timeout = 1500
        transport.dev, transport.trace_enabled = dev, False
        # Upstream silently substitutes a generic VM identity if DMI is
        # unavailable. Reject inaccessible/empty platform identity up front.
        for field in ('product_name', 'product_serial'):
            require((Path('/sys/class/dmi/id') / field).read_text('ascii').strip())
        cmd, reference = setup_session()
        from validitysensor.tls import tls

        def get_frame():
            assert_status(tls.app(cmd))
            # Request one more than the maximum valid length, so oversize
            # replies fail rather than masquerading as an exact-length burst.
            return decode(dev.read(0x82, BURST * FRAME + STRIDE + 1, timeout=1500))

        stream(get_frame, reference, pipe)
    finally:
        transport.dev = None
        usb.util.dispose_resources(dev)  # transport.close() would reset it


def terminate(signum, frame):
    raise SystemExit(0)  # requested stop: unwind the interface owner without a device command


if __name__ == '__main__':
    try:
        require(stat.S_ISFIFO(os.fstat(1).st_mode))
        with os.fdopen(os.dup(1), 'wb') as ipc, open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            require(ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) == 0)  # PR_SET_DUMPABLE
            logging.disable(logging.CRITICAL)
            sys.dont_write_bytecode = True
            signal.signal(signal.SIGTERM, terminate)
            main(ipc)
    except Exception:
        sys.exit(1)  # No vendor exceptions, identifiers, keys or image data in logs.
