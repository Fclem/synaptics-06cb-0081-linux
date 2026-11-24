#!/usr/bin/env python3
"""Query the Synaptics 06cb:0081 firmware over USB, without pairing."""

import struct
import sys

import usb.core
import usb.util


class ProtocolError(Exception):
    pass


def firmware_version(device):
    """Return (major, minor, build). Do not reset or reconfigure the device."""
    # Validate the active configuration rather than calling set_configuration(),
    # which would reset interface state on an already configured reader.
    interface = device.get_active_configuration()[(0, 0)]
    bulk = {ep.bEndpointAddress for ep in interface if
            usb.util.endpoint_type(ep.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK}
    if not {0x01, 0x81} <= bulk:
        raise ProtocolError("interface 0 lacks the expected bulk endpoints")

    usb.util.claim_interface(device, 0)
    try:
        if device.write(0x01, b'\x01', timeout=1500) != 1:
            raise ProtocolError("incomplete GET_VERSION request")
        reply = device.read(0x81, 256, timeout=1500)
    finally:
        usb.util.release_interface(device, 0)

    if len(reply) < 2:
        raise ProtocolError("missing GET_VERSION status")
    status, = struct.unpack_from('<H', reply)
    if status:
        raise ProtocolError(f"GET_VERSION returned status 0x{status:04x}")
    # LE16 status, LE32 build timestamp, LE32 build number, u8 major, u8 minor.
    if len(reply) < 12:
        raise ProtocolError("truncated GET_VERSION reply")
    build, major, minor = struct.unpack_from('<IBB', reply, 6)
    return major, minor, build


def main():
    device = usb.core.find(idVendor=0x06cb, idProduct=0x0081)
    if device is None:
        raise ProtocolError("Synaptics 06cb:0081 not found")
    try:
        major, minor, build = firmware_version(device)
        print(f"Synaptics 06cb:0081 firmware {major}.{minor}, build {build}")
    finally:
        usb.util.dispose_resources(device)


if __name__ == '__main__':
    try:
        main()
    except (usb.core.USBError, ProtocolError) as exc:
        sys.exit(str(exc))
