"""Exercise TOD activation failure with no physical USB bus or system fprintd."""

import ctypes
import os
import sys

import gi

gi.require_version('FPrint', '2.0')
gi.require_version('GUsb', '1.0')
from gi.repository import FPrint, GLib, GObject, GUsb, Json


def main(module):
    if any(os.path.exists(p) for p in ('/sys/bus/usb', '/dev/bus/usb',
                                       '/run/dbus/system_bus_socket')):
        sys.exit('run only in the hardware-isolated mount namespace')
    lib = ctypes.CDLL(module)
    register = lib.fpi_tod_shared_driver_get_type
    register.restype = ctypes.c_size_t
    register()
    context = GUsb.Context.new()
    parser = Json.Parser.new()
    parser.load_from_data('{"UsbDevices":[{"PlatformId":"usb:offline",'
                          '"IdVendor":1739,"IdProduct":129}]}', -1)
    context.load(parser.get_root().get_object())
    usb = context.find_by_vid_pid(0x06cb, 0x0081)
    dev = GObject.new(GObject.type_from_name('YogaImageDevice'), fpi_usb_device=usb)
    for attempt in range(2):
        dev.open_sync(None)
        try:
            dev.capture_sync(True, None)
        except GLib.Error as error:
            if not error.matches(FPrint.DeviceError.quark(), FPrint.DeviceError.PROTO):
                raise
        else:
            raise AssertionError('capture succeeded without a sensor')
        finally:
            dev.close_sync(None)
    print('Absent USB device: both captures rejected; reopened and closed cleanly.')


if __name__ == '__main__':
    main(sys.argv[1])
