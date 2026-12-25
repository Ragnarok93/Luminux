# SPDX-License-Identifier: GPL-3.0-or-later
"""Load the final driver inside a clean catalog rootfs without a GPU device."""
import ctypes as c
import os
import sys


class Extension(c.Structure):
    _fields_ = [("name", c.c_char * 256), ("version", c.c_uint32)]


path = sys.argv[1]
driver = c.CDLL(path, mode=os.RTLD_NOW | os.RTLD_LOCAL)
lookup = driver.vk_icdGetInstanceProcAddr
lookup.argtypes = (c.c_void_p, c.c_char_p)
lookup.restype = c.c_void_p
assert lookup(None, b"vkCreateInstance")
address = lookup(None, b"vkEnumerateInstanceExtensionProperties")
assert address
enumerate_extensions = c.CFUNCTYPE(c.c_int32, c.c_char_p, c.POINTER(c.c_uint32),
                                   c.POINTER(Extension))(address)
count = c.c_uint32()
assert enumerate_extensions(None, c.byref(count), None) == 0
assert 0 < count.value < 4096
properties = (Extension * count.value)()
assert enumerate_extensions(None, c.byref(count), properties) == 0
names = {item.name for item in properties}
for extension in [b"VK_KHR_surface", b"VK_KHR_xcb_surface", b"VK_KHR_wayland_surface"]:
    assert extension in names, (extension, sorted(names))
print(path, "loaded with XCB and Wayland instance extensions. No GPU was required.")
