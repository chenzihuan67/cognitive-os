"""Enumerate DXGI adapters in the documented DirectML order. Local diagnostic only."""

import sys


def adapters():
    import ctypes as c
    from uuid import UUID

    if sys.platform != "win32":
        return []

    class Desc(c.Structure):
        _fields_ = [
            ("description", c.c_wchar * 128),
            ("vendor", c.c_uint32),
            ("device", c.c_uint32),
            ("subsys", c.c_uint32),
            ("revision", c.c_uint32),
            ("video", c.c_size_t),
            ("system", c.c_size_t),
            ("shared", c.c_size_t),
            ("luid", c.c_uint32 * 2),
        ]

    ptr = c.c_void_p

    def method(obj, index, *args):
        table = c.cast(obj, c.POINTER(c.POINTER(ptr))).contents
        return c.WINFUNCTYPE(c.c_uint32, ptr, *args)(table[index])

    def release(obj):
        method(obj, 2)(obj)

    create = c.WinDLL("dxgi.dll", winmode=0x00000800).CreateDXGIFactory1
    create.argtypes = [ptr, c.POINTER(ptr)]
    create.restype = c.c_uint32
    factory = ptr()
    iid = UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
    if create(c.create_string_buffer(iid), c.byref(factory)) or not factory:
        raise OSError("DXGI unavailable")
    try:
        enum = method(factory, 7, c.c_uint32, c.POINTER(ptr))
        rows = []
        for i in range(32):
            obj = ptr()
            hr = enum(factory, i, c.byref(obj))
            if hr == 0x887A0002:
                return rows
            if hr or not obj:
                raise OSError("DXGI enumeration")
            try:
                d = Desc()
                if method(obj, 8, c.POINTER(Desc))(obj, c.byref(d)):
                    raise OSError("DXGI description")
                rows.append(
                    (
                        i,
                        d.vendor,
                        d.description.strip().casefold(),
                        d.video // (1 << 20),
                    )
                )
            finally:
                release(obj)
        raise OSError("adapter budget")
    finally:
        release(factory)


def select(rows):
    matches = [
        index
        for index, vendor, name, mib in rows
        if vendor == 0x10DE and name == "nvidia geforce rtx 3090" and mib >= 22000
    ]
    if len(matches) != 1:
        raise ValueError("unique RTX 3090 required")
    return matches[0]
