"""Karta graficzna dowolnego producenta (AMD, Intel, NVIDIA) bez uprawnień administratora.

* lista kart, nazwa i całkowita pamięć VRAM - DirectX (DXGI),
* obciążenie i zajęta pamięć - liczniki wydajności Windows (te same, których używa Menedżer zadań).

Temperatura, moc i wentylatory kart innych niż NVIDIA przychodzą z modułu pomiarowego
(LibreHardwareMonitor), bo Windows ich nie udostępnia.
"""
import ctypes
import os
from ctypes import wintypes

IS_WIN = os.name == "nt"


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _DESC1(ctypes.Structure):
    _fields_ = [("Description", wintypes.WCHAR * 128), ("VendorId", wintypes.UINT), ("DeviceId", wintypes.UINT),
                ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT), ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", _LUID), ("Flags", wintypes.UINT)]


class _GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]


VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel", 0x5143: "Qualcomm", 0x1414: "Microsoft"}


def _vcall(obj, index, restype, argtypes=(), *args):
    """Wywołanie metody COM z tablicy wirtualnej."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(obj, *args)


def adapters():
    """Fizyczne karty graficzne: nazwa, producent, VRAM (MiB), LUID w formacie liczników Windows."""
    if not IS_WIN:
        return []
    out = []
    try:
        dxgi = ctypes.windll.dxgi
        iid = _GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
        factory = ctypes.c_void_p()
        dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        dxgi.CreateDXGIFactory1.restype = ctypes.c_long
        if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
            return []
        try:
            i = 0
            while i < 16:
                ad = ctypes.c_void_p()
                if _vcall(factory, 12, ctypes.c_long, (wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)), i, ctypes.byref(ad)) != 0:  # EnumAdapters1
                    break
                try:
                    d = _DESC1()
                    if (_vcall(ad, 10, ctypes.c_long, (ctypes.POINTER(_DESC1),), ctypes.byref(d)) == 0  # GetDesc1
                            and not (d.Flags & 2) and d.VendorId != 0x1414):  # bez kart programowych/zdalnych
                        out.append({"name": d.Description.strip(), "vendor": VENDORS.get(d.VendorId, ""),
                                    "vram": d.DedicatedVideoMemory / 1048576, "shared": d.SharedSystemMemory / 1048576,
                                    "luid": "0x%08X_0x%08X" % (d.AdapterLuid.HighPart & 0xFFFFFFFF, d.AdapterLuid.LowPart)})
                finally:
                    _vcall(ad, 2, ctypes.c_ulong)  # Release
                i += 1
        finally:
            _vcall(factory, 2, ctypes.c_ulong)
    except Exception:
        return []
    return out


class _FMT(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("pad", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _ITEM(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _FMT)]


class GpuCounters:
    """Obciążenie (najbardziej zajęty silnik, jak w Menedżerze zadań) i zajęta pamięć dla każdej karty."""
    PATHS = {"eng": r"\GPU Engine(*)\Utilization Percentage", "ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
             "sh": r"\GPU Adapter Memory(*)\Shared Usage"}

    def __init__(self):
        self.ok = False
        if not IS_WIN:
            return
        self.pdh = ctypes.windll.pdh
        self.q = wintypes.HANDLE()
        if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.q)) != 0:
            return
        self.c = {}
        for k, p in self.PATHS.items():
            h = wintypes.HANDLE()
            if self.pdh.PdhAddEnglishCounterW(self.q, p, 0, ctypes.byref(h)) == 0:
                self.c[k] = h
        self.ok = "eng" in self.c
        if self.ok:
            self.pdh.PdhCollectQueryData(self.q)

    def _array(self, h):
        size, n = wintypes.DWORD(0), wintypes.DWORD(0)
        self.pdh.PdhGetFormattedCounterArrayW(h, 0x200, ctypes.byref(size), ctypes.byref(n), None)  # PDH_FMT_DOUBLE
        if not size.value:
            return []
        buf = (ctypes.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(h, 0x200, ctypes.byref(size), ctypes.byref(n), buf) != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_ITEM))
        return [(items[i].szName or "", items[i].FmtValue.doubleValue) for i in range(n.value)]

    def sample(self):
        """{luid: {"util": %, "mem_used": MiB}}"""
        if not self.ok or self.pdh.PdhCollectQueryData(self.q) != 0:
            return {}
        res = {}
        eng = {}
        for name, v in self._array(self.c["eng"]):
            if "luid_" not in name or "engtype_" not in name:
                continue
            luid = name.split("luid_")[1].split("_phys")[0]
            key = (luid, name.split("_eng_")[1].split("_engtype")[0] if "_eng_" in name else name.split("engtype_")[1])
            eng[key] = eng.get(key, 0.0) + v
        for (luid, _), v in eng.items():
            r = res.setdefault(luid, {"util": 0.0})
            r["util"] = max(r["util"], min(100.0, v))
        for k, field in (("ded", "mem_used"), ("sh", "shared_used")):
            for name, v in self._array(self.c[k]) if k in self.c else []:
                if "luid_" in name:
                    luid = name.split("luid_")[1].split("_phys")[0]
                    res.setdefault(luid, {"util": 0.0})[field] = v / 1048576
        return res


_ADAPTERS = None
_COUNTERS = None


def read():
    """Karty w tym samym formacie co odczyt z nvidia-smi (brakujące pola = None).
    Najpierw karta z największą pamięcią VRAM (zwykle ta do gier)."""
    global _ADAPTERS, _COUNTERS
    if _ADAPTERS is None:
        _ADAPTERS = sorted(adapters(), key=lambda a: -a["vram"])
        _COUNTERS = GpuCounters()
    s = _COUNTERS.sample() if _COUNTERS else {}
    out = []
    for a in _ADAPTERS:
        c = s.get(a["luid"], {})
        integrated = a["vram"] < 512  # karta zintegrowana korzysta z pamięci RAM
        out.append({"name": a["name"], "vendor": a["vendor"], "util": round(c.get("util", 0.0), 1),
                    "integrated": integrated, "mem_util": None, "temp": None,
                    "mem_used": (c.get("shared_used") if integrated else c.get("mem_used")) or 0.0,
                    "mem_total": (a["shared"] if integrated else a["vram"]) or None,
                    "power": None, "power_limit": None, "fan": None, "clock": None, "clock_max": None,
                    "mem_clock": None, "source": "windows"})
    return [g for g in out if g["mem_total"]]  # karty bez własnej pamięci (np. zdalne/wirtualne) pomijamy
