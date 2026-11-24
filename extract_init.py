#!/usr/bin/env python3
"""Recover the captured 0081 initialization request from the owner's Lenovo DLL."""

import argparse
import hashlib
from pathlib import Path


DRIVER_SHA256 = '4cf1c9c912e72fe66017b5704c563a771b09a127d407445c7fac64d70c6a54c6'
REQUEST_SHA256 = '854b90943a8b865ca237b686112381d15460f715c88147ff6d83d7b8d264b1db'


def init_request(driver):
    # File offset in the exact 5.5.2614.1050 PE, not an RVA. The USB opcode
    # precedes the embedded 484-byte payload on the wire, not in the file.
    if hashlib.sha256(driver).hexdigest() != DRIVER_SHA256:
        raise ValueError('expected synaWudfBioUsb.dll from fqy703af.exe (5.5.2614.1050)')
    request = b'\x06' + driver[0x12ed80:0x12ed80 + 484]
    if hashlib.sha256(request).hexdigest() != REQUEST_SHA256:
        raise ValueError('request differs from the observed 06cb:0081 transfer')
    return request


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('driver', type=Path)
    parser.add_argument('output', type=Path, help='new output file (never overwritten)')
    args = parser.parse_args()
    try:
        packet = init_request(args.driver.read_bytes())
        with args.output.open('xb') as out:
            out.write(packet)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
