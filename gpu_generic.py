"""Karta graficzna dowolnego producenta (AMD, Intel, NVIDIA) bez uprawnień administratora.

* lista kart, nazwa i całkowita pamięć VRAM - jądro grafiki Windows (D3DKMT, bez sterowników),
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


# D3DKMT (gdi32) - odczyt prosto z jądra grafiki, BEZ ładowania sterownika trybu użytkownika.
# (DXGI potrafi załadować DLL-e sterownika; stare sterowniki AMD pokazują wtedy okno
#  „LoadLibrary failed with error 87” i blokują wątek do kliknięcia OK.)
class _ADAPTERINFO(ctypes.Structure):
    _fields_ = [("hAdapter", wintypes.UINT), ("AdapterLuid", _LUID), ("NumOfSources", wintypes.ULONG),
                ("bPrecisePresentRegionsPreferred", wintypes.BOOL)]


class _ENUMADAPTERS2(ctypes.Structure):
    _fields_ = [("NumAdapters", wintypes.ULONG), ("pAdapters", ctypes.POINTER(_ADAPTERINFO))]


class _QUERYADAPTERINFO(ctypes.Structure):
    _fields_ = [("hAdapter", wintypes.UINT), ("Type", ctypes.c_int),
                ("pPrivateDriverData", ctypes.c_void_p), ("PrivateDriverDataSize", wintypes.UINT)]


class _REGINFO(ctypes.Structure):
    _fields_ = [("AdapterString", wintypes.WCHAR * 260), ("BiosString", wintypes.WCHAR * 260),
                ("DacType", wintypes.WCHAR * 260), ("ChipType", wintypes.WCHAR * 260)]


class _SEGSIZE(ctypes.Structure):
    _fields_ = [("Dedicated", ctypes.c_ulonglong), ("DedicatedSystem", ctypes.c_ulonglong), ("Shared", ctypes.c_ulonglong)]


KMT_SEGMENTSIZE, KMT_REGISTRYINFO, KMT_ADAPTERTYPE = 3, 8, 15


def _vendor(name):
    n = name.lower()
    for key, v in (("nvidia", "NVIDIA"), ("geforce", "NVIDIA"), ("radeon", "AMD"), ("amd", "AMD"),
                   ("intel", "Intel"), ("arc", "Intel"), ("qualcomm", "Qualcomm"), ("adreno", "Qualcomm")):
        if key in n:
            return v
    return ""


def adapters():
    """Fizyczne karty graficzne: nazwa, producent, VRAM (MiB), LUID w formacie liczników Windows."""
    if not IS_WIN:
        return []
    out = []
    try:
        g = ctypes.windll.gdi32
        g.D3DKMTEnumAdapters2.argtypes = [ctypes.POINTER(_ENUMADAPTERS2)]
        g.D3DKMTQueryAdapterInfo.argtypes = [ctypes.POINTER(_QUERYADAPTERINFO)]
        g.D3DKMTCloseAdapter.argtypes = [ctypes.POINTER(wintypes.UINT)]
        e = _ENUMADAPTERS2(0, None)
        if g.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0 or not e.NumAdapters:
            return []
        arr = (_ADAPTERINFO * e.NumAdapters)()
        e.pAdapters = arr
        if g.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0:
            return []
        for a in arr[:e.NumAdapters]:
            try:
                def q(typ, buf):
                    qi = _QUERYADAPTERINFO(a.hAdapter, typ, ctypes.cast(ctypes.byref(buf), ctypes.c_void_p), ctypes.sizeof(buf))
                    return g.D3DKMTQueryAdapterInfo(ctypes.byref(qi)) == 0
                kind = wintypes.UINT(0)
                if q(KMT_ADAPTERTYPE, kind) and (not (kind.value & 1) or kind.value & 4):  # bez renderowania / programowa
                    continue
                reg, seg = _REGINFO(), _SEGSIZE()
                name = reg.AdapterString.strip() if q(KMT_REGISTRYINFO, reg) else ""
                if not q(KMT_SEGMENTSIZE, seg) or not name or "microsoft basic" in name.lower():
                    continue
                out.append({"name": name, "vendor": _vendor(name), "vram": seg.Dedicated / 1048576,
                            "shared": seg.Shared / 1048576,
                            "luid": "0x%08X_0x%08X" % (a.AdapterLuid.HighPart & 0xFFFFFFFF, a.AdapterLuid.LowPart)})
            finally:
                h = wintypes.UINT(a.hAdapter)
                g.D3DKMTCloseAdapter(ctypes.byref(h))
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
