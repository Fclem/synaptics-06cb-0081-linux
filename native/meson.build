project('synaptics-0081-native', 'c', default_options: ['c_std=c11', 'warning_level=2'])

# Deliberately no install target. The Ubuntu TOD loader already has a driver
# for this ID on the development host; staging must not register a second one.
shared_module('synaptics_0081_native', 'driver.c',
  c_args: ['-DCAPTURE_HELPER="/usr/libexec/synaptics-0081-native/capture.py"'],
  dependencies: [dependency('libfprint-2'), dependency('libfprint-2-tod-1'),
                 dependency('gusb'), dependency('gio-2.0')],
  install: false)
