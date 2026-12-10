"""Wolnozmienne informacje o systemie do zakładki Zalecenia + bezpieczne akcje.

Wszystko tutaj tylko ODCZYTUJE stan systemu. Jedyne "akcje" to otwieranie
wbudowanych narzędzi Windows z zamkniętej listy (OPEN_TOOLS) - nic nie jest
usuwane, zamykane ani zmieniane automatycznie.
"""
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import hwextra

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
IS_WIN = os.name == "nt"


# ------------------------------------------------------------------ pomiary
def folder_size(path, time_limit=6.0, max_files=400_000):
    """Rozmiar folderu (rekurencyjnie), z limitem czasu. Zwraca (bajty, pliki, kompletne)."""
    total = files = 0
    stack = [path]
    t0 = time.time()
    while stack:
        if time.time() - t0 > time_limit or files > max_files:
            return total, files, False
        p = stack.pop()
        try:
            with os.scandir(p) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, True


def recycle_bin():
    if not IS_WIN:
        return None
    import ctypes

    class SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    try:
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return {"size": info.i64Size, "items": info.i64NumItems}
    except Exception:
        pass
    return None


def startup_items():
    """Programy uruchamiane razem z Windows (rejestr Run + foldery Autostart)."""
    if not IS_WIN:
        return []
    import winreg
    items = {}
    approved = {}
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for sub in ("Run", "Run32", "StartupFolder"):
            try:
                k = winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved" + "\\" + sub)
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    if isinstance(val, bytes) and val:
                        approved[name.lower()] = val[0] in (2, 6)
            except OSError:
                pass
    runs = [(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run")]
    for hive, path in runs:
        try:
            k = winreg.OpenKey(hive, path)
        except OSError:
            continue
        i = 0
        while True:
            try:
                name, _, _ = winreg.EnumValue(k, i)
            except OSError:
                break
            i += 1
            items[name.lower()] = {"name": name, "enabled": approved.get(name.lower(), True)}
    folders = [os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
               os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")]
    for f in folders:
        try:
            for e in os.scandir(f):
                if e.name.lower() == "desktop.ini":
                    continue
                items[e.name.lower()] = {"name": os.path.splitext(e.name)[0], "enabled": approved.get(e.name.lower(), True)}
        except OSError:
            pass
    return sorted(items.values(), key=lambda x: (not x["enabled"], x["name"].lower()))


def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
        enc = "utf-8"
        if IS_WIN:
            import ctypes
            enc = f"cp{ctypes.windll.kernel32.GetOEMCP()}"
        return r.stdout.decode(enc, errors="replace").strip()
    except Exception:
        return ""


def power_plan():
    out = _run(["powercfg", "/getactivescheme"])
    if "(" in out and ")" in out:
        return out[out.rfind("(") + 1:out.rfind(")")]
    return None


def nvidia_driver():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    out = _run([exe, "--query-gpu=driver_version", "--format=csv,noheader"])
    return out.splitlines()[0].strip() if out else None


# Stały skrypt (bez danych z zewnątrz) - tylko odczyt stanu zabezpieczeń
_SEC_PS = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$o=@{}
$o.av=@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { @{name=$_.displayName; state=[int]$_.productState} })
$m=Get-MpComputerStatus
if($m){ $o.mp=@{rt=$m.RealTimeProtectionEnabled; sig=$m.AntivirusSignatureAge; quick=$m.QuickScanAge; full=$m.FullScanAge; mode=[string]$m.AMRunningMode; tamper=$m.IsTamperProtected} }
try{
 $s=(New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
 $n=$s.GetTotalHistoryCount()
 $u=$s.QueryHistory(0,[Math]::Min($n,200)) | Where-Object { $_.ResultCode -eq 2 -and $_.Title -match 'KB\d+' -and $_.Title -notmatch 'Defender|analizy zabezpiecze|Security Intelligence|KB2267602|Windows Security platform' } | Select-Object -First 1
 if($u){ $o.wu=@{title=$u.Title; days=[int]((Get-Date)-$u.Date).TotalDays} }
}catch{}
$o | ConvertTo-Json -Depth 4 -Compress
"""


def security_status():
    """Antywirus, zapora, aktualizacje, UAC, Secure Boot, pulpit zdalny - tylko odczyt."""
    if not IS_WIN:
        return None
    import base64
    import json
    import winreg
    sec = {}
    try:
        enc = base64.b64encode(_SEC_PS.encode("utf-16-le")).decode()
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                           capture_output=True, timeout=40, creationflags=NO_WINDOW)
        sec = json.loads(r.stdout.decode("utf-8", errors="replace").strip() or "{}")
    except Exception:
        sec = {}
    av = sec.get("av") or []
    if isinstance(av, dict):
        av = [av]
    for a in av:  # productState: bajt środkowy 0x10 = włączony, ostatni bajt 0x00 = aktualne sygnatury
        st = int(a.get("state") or 0)
        a["enabled"] = bool((st >> 8) & 0x10)
        a["uptodate"] = (st & 0xFF) == 0
    sec["av"] = av

    def reg(hive, path, name):
        try:
            return winreg.QueryValueEx(winreg.OpenKey(hive, path), name)[0]
        except OSError:
            return None
    HK = winreg.HKEY_LOCAL_MACHINE
    fw = {}
    for prof, key in (("Prywatny", "StandardProfile"), ("Publiczny", "PublicProfile"), ("Domena", "DomainProfile")):
        v = reg(HK, r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy" + "\\" + key, "EnableFirewall")
        if v is not None:
            fw[prof] = bool(v)
    sec["firewall"] = fw
    sec["uac"] = reg(HK, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "EnableLUA")
    sb = reg(HK, r"SYSTEM\CurrentControlSet\Control\SecureBoot\State", "UEFISecureBootEnabled")
    sec["secureboot"] = None if sb is None else bool(sb)
    rdp = reg(HK, r"SYSTEM\CurrentControlSet\Control\Terminal Server", "fDenyTSConnections")
    sec["rdp"] = None if rdp is None else (rdp == 0)
    try:
        winreg.OpenKey(HK, r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired")
        sec["reboot_pending"] = True
    except OSError:
        sec["reboot_pending"] = False
    return sec


def known_dirs():
    home = os.path.expanduser("~")
    temp = os.environ.get("TEMP") or os.path.join(home, "AppData", "Local", "Temp")
    return {"temp": temp, "downloads": os.path.join(home, "Downloads")}


# ------------------------------------------------------------------ cache w tle
class Insights(threading.Thread):
    PERIOD = 300  # co 5 min

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.data = {"ready": False}
        self._wake = threading.Event()

    def collect(self):
        """Wszystkie pomiary równolegle; każdy wynik trafia do interfejsu, gdy tylko jest gotowy."""
        dirs = known_dirs()

        def size(path, **kw):
            r = folder_size(path, **kw)
            return {"size": r[0], "files": r[1], "complete": r[2]}
        jobs = {
            "temp": lambda: size(dirs["temp"]),
            "downloads": lambda: size(dirs["downloads"], time_limit=4.0),
            "recycle": recycle_bin,
            "startup": startup_items,
            "power_plan": power_plan,
            "driver": nvidia_driver,
            "security": security_status,
            "disks": lambda: hwextra.disks() or hwextra.disk_health(),  # z modułu: pełny SMART
        }
        with self.lock:
            self.data = {**self.data, "busy": True}
        with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
            futs = {ex.submit(f): k for k, f in jobs.items()}
            for fut in as_completed(futs):
                try:
                    val = fut.result()
                except Exception as e:
                    print("Błąd analizy:", futs[fut], e)
                    val = None
                with self.lock:  # poprzednie wartości zostają, dopóki nie ma nowych - bez migania
                    self.data = {**self.data, futs[fut]: val, "ready": True}
        with self.lock:
            self.data = {**self.data, "busy": False, "t": time.time()}

    def run(self):
        while True:
            try:
                self.collect()
            except Exception as e:
                print("Błąd analizy:", e)
            self._wake.wait(self.PERIOD)
            self._wake.clear()

    def refresh(self):
        self._wake.set()

    def snapshot(self):
        with self.lock:
            return dict(self.data)


_INS = None


def insights():
    global _INS
    if _INS is None:
        _INS = Insights()
        _INS.start()
    return _INS


# ------------------------------------------------------------------ bezpieczne akcje
# Zamknięta lista: klucz -> co otworzyć. Z JS przychodzi tylko klucz.
OPEN_TOOLS = {
    "taskmgr":   ("exe", "taskmgr.exe"),
    "resmon":    ("exe", "resmon.exe"),
    "cleanmgr":  ("exe", "cleanmgr.exe"),
    "defrag":    ("exe", "dfrgui.exe"),
    "perf":      ("exe", "SystemPropertiesPerformance.exe"),
    "storage":   ("uri", "ms-settings:storagesense"),
    "startup":   ("uri", "ms-settings:startupapps"),
    "power":     ("uri", "ms-settings:powersleep"),
    "powerplan": ("uri", "powercfg.cpl"),
    "update":    ("uri", "ms-settings:windowsupdate"),
    "gamemode":  ("uri", "ms-settings:gaming-gamemode"),
    "graphics":  ("uri", "ms-settings:display-advancedgraphics"),
    "recycle":   ("explorer", "shell:RecycleBinFolder"),
    "defender":  ("uri", "windowsdefender:"),
    "firewall":  ("uri", "windowsdefender://network"),
    "uac":       ("exe", "UserAccountControlSettings.exe"),
    "rdp":       ("uri", "ms-settings:remotedesktop"),
    "temp":      ("folder", "temp"),
    "downloads": ("folder", "downloads"),
}


def open_tool(key):
    if not IS_WIN or key not in OPEN_TOOLS:
        return False
    kind, target = OPEN_TOOLS[key]
    try:
        if kind == "exe":
            subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", target)])
        elif kind == "uri":
            os.startfile(target)
        elif kind == "explorer":
            subprocess.Popen(["explorer.exe", target])
        elif kind == "folder":
            path = known_dirs()[target]
            if os.path.isdir(path):
                os.startfile(path)
        return True
    except OSError:
        return False
