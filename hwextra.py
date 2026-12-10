"""Czujniki rozszerzone - tylko odczyt.

Moduł pomiarowy (MonitorSystemu.exe --sensors) działa w tle jako zadanie systemowe z uprawnieniami
SYSTEM, uruchamiane z chronionego folderu Program Files. Mierzy:
* temperaturę i moc procesora oraz czujniki kart graficznych - LibreHardwareMonitor (+ sterownik PawnIO),
* FPS gier - Intel PresentMon,
* szczegóły SMART dysków.
Wyniki wystawia przez potok nazwany TYLKO DO ODCZYTU (PIPE_ACCESS_OUTBOUND): moduł nigdy nie czyta
niczego od klientów, więc zwykłe programy nie mogą nim sterować. Okno aplikacji działa bez uprawnień
administratora i tylko pobiera te dane.
"""
import collections
import ctypes
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0


def resource(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


# ------------------------------------------------------------------ uprawnienia
def is_admin():
    if not IS_WIN:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def pawnio_installed():
    if not IS_WIN:
        return False
    import winreg
    try:
        winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\PawnIO")
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ proces potomny zamykany razem z aplikacją
class _Job:
    """Obiekt zadania Windows: gdy aplikacja się zamknie (nawet awaryjnie), PresentMon też."""

    def __init__(self):
        self.h = None
        if not IS_WIN:
            return
        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        self.h = k32.CreateJobObjectW(None, None)

        class BASIC(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                        ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

        class IOC(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IOC), ("p1", ctypes.c_size_t), ("p2", ctypes.c_size_t),
                        ("p3", ctypes.c_size_t), ("p4", ctypes.c_size_t)]
        info = EXT()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.SetInformationJobObject(self.h, 9, ctypes.byref(info), ctypes.sizeof(info))

    def add(self, proc):
        if self.h:
            k32 = ctypes.windll.kernel32
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k32.AssignProcessToJobObject(self.h, wintypes.HANDLE(int(proc._handle)))


# ------------------------------------------------------------------ czujniki sprzętowe (LibreHardwareMonitor)
_LHM_LOCK = threading.Lock()
_LHM = {}


def _lhm_computer():
    """Ładuje LibreHardwareMonitorLib (raz na proces) i zwraca klasę Computer."""
    with _LHM_LOCK:
        if "Computer" not in _LHM:
            lib = resource("vendor", "lhm")
            import clr  # pythonnet
            from System import AppDomain
            from System.Reflection import Assembly, AssemblyName

            def resolve(_s, args):  # zależności tylko z naszego (chronionego) folderu
                p = os.path.join(lib, AssemblyName(args.Name).Name + ".dll")
                return Assembly.LoadFrom(p) if os.path.exists(p) else None
            AppDomain.CurrentDomain.AssemblyResolve += resolve
            clr.AddReference(os.path.join(lib, "LibreHardwareMonitorLib.dll"))
            from LibreHardwareMonitor.Hardware import Computer
            _LHM["Computer"] = Computer
        return _LHM["Computer"]


class HwSensors(threading.Thread):
    """Temperatura/moc procesora (part="cpu") albo czujniki kart graficznych (part="gpu").
    Osobne wątki: sterownik karty, który się zawiesi, nie zatrzyma odczytu procesora."""
    PERIOD = 1.5
    CPU_TEMP = ("Core (Tctl/Tdie)", "CPU Package", "Core (Tctl)", "Tdie", "Core Average", "CPU Core")

    def __init__(self, part="cpu"):
        super().__init__(daemon=True)
        self.part = part
        self.lock = threading.Lock()
        self.data = {"cpu": {"status": "starting"}, "gpus": []}
        self.stop_evt = threading.Event()

    def snapshot(self):
        with self.lock:
            return {"cpu": dict(self.data["cpu"]), "gpus": [dict(g) for g in self.data["gpus"]]}

    def _cpu(self, status, **kw):
        with self.lock:
            self.data["cpu"] = {"status": status, **kw}

    def run(self):
        if not IS_WIN:
            return self._cpu("unsupported")
        if not is_admin():
            return self._cpu("admin")
        try:
            comp = _lhm_computer()()
            comp.IsCpuEnabled = self.part == "cpu"
            comp.IsGpuEnabled = self.part == "gpu"
            comp.Open()
        except Exception as e:
            return self._cpu("error", error=str(e)[:200])
        misses = 0
        try:
            while not self.stop_evt.is_set():
                temp = power = None
                gpus = []
                for hw in comp.Hardware:
                    ht = str(hw.HardwareType)
                    try:
                        hw.Update()
                    except Exception:
                        continue
                    sens = {}
                    for sn in hw.Sensors:
                        if sn.Value is not None:
                            sens[(str(sn.SensorType), str(sn.Name))] = float(sn.Value)
                    if ht == "Cpu":
                        temps = {n: v for (t, n), v in sens.items() if t == "Temperature" and v > 0}
                        temp = next((temps[n] for n in self.CPU_TEMP if n in temps), max(temps.values()) if temps else None)
                        power = sens.get(("Power", "Package"))
                    elif ht.startswith("Gpu"):
                        def pick(t, *names):
                            for n in names:
                                v = sens.get((t, n))
                                if v is not None:
                                    return round(v, 1)
                            return None
                        gpus.append({"name": str(hw.Name), "vendor": ht[3:],
                                     "temp": pick("Temperature", "GPU Core", "GPU Temperature", "GPU VR SoC", "GPU Package"),
                                     "hotspot": pick("Temperature", "GPU Hot Spot", "GPU Junction"),
                                     "power": pick("Power", "GPU Package", "GPU Power", "GPU Core", "GPU Total"),
                                     "fan": pick("Control", "GPU Fan", "GPU Fan 1"),
                                     "fan_rpm": pick("Fan", "GPU Fan", "GPU Fan 1"),
                                     "clock": pick("Clock", "GPU Core", "GPU Shader"),
                                     "mem_clock": pick("Clock", "GPU Memory")})
                with self.lock:
                    self.data["gpus"] = gpus
                if self.part != "cpu":
                    pass
                elif temp is None:
                    misses += 1
                    if misses >= 3:
                        self._cpu("driver" if not pawnio_installed() else "nodata")
                else:
                    misses = 0
                    self._cpu("ok", temp=round(temp, 1), power=None if power is None else round(power, 1))
                self.stop_evt.wait(self.PERIOD)
        finally:
            try:
                comp.Close()
            except Exception:
                pass


# ------------------------------------------------------------------ FPS
class FpsMonitor(threading.Thread):
    """Czyta strumień klatek z PresentMon i liczy FPS + 1% low dla aplikacji na pierwszym planie."""
    IGNORE = {"dwm.exe", "msedgewebview2.exe", "explorer.exe", "<unknown>", "<error>"}

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.status = "starting"
        self.frames = collections.defaultdict(lambda: collections.deque(maxlen=4000))  # pid -> (t, ms)
        self.names = {}
        self.proc = None
        self.job = _Job()
        self.dbg = {"lines": 0, "rows": 0, "header": None, "err": [], "starts": 0, "skip": 0}
        self.stop_evt = threading.Event()

    def run(self):
        if not IS_WIN:
            self.status = "unsupported"
            return
        if not is_admin():
            self.status = "admin"
            return
        exe = resource("vendor", "PresentMon.exe")
        if not os.path.exists(exe):
            self.status = "missing"
            return
        fails = 0
        while not self.stop_evt.is_set() and fails < 5:
            cmd = [exe, "--output_stdout", "--no_console_stats", "--v1_metrics", "--no_track_input",
                   "--no_track_gpu", "--session_name", "MonitorSystemu", "--stop_existing_session"]
            for n in ("dwm.exe", "msedgewebview2.exe"):
                cmd += ["--exclude", n]
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                self.job.add(self.proc)
                self.dbg["starts"] += 1
                threading.Thread(target=self._errs, args=(self.proc.stderr,), daemon=True).start()
                self.status = "ok"
                self._read(self.proc.stdout)
            except Exception:
                pass
            if self.stop_evt.is_set():
                break
            fails += 1
            self.status = "error"
            self.stop_evt.wait(5)

    def _errs(self, err):
        for raw in err:
            t = raw.decode("utf-8", "replace").strip()
            if t:
                self.dbg["err"] = (self.dbg["err"] + [t[:200]])[-6:]

    def _read(self, out):
        idx = None
        for raw in out:
            if self.stop_evt.is_set():
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not line:
                continue
            cols = line.split(",")
            self.dbg["lines"] += 1
            if idx is None:
                if self.dbg["header"] is None:
                    self.dbg["header"] = line[:300]
                low = [c.strip().lower() for c in cols]  # wielkość liter różni się między wersjami PresentMon
                if "application" in low and "processid" in low and "msbetweenpresents" in low:
                    idx = (low.index("application"), low.index("processid"), low.index("msbetweenpresents"))
                continue
            try:
                name, pid, ms = cols[idx[0]], int(cols[idx[1]]), float(cols[idx[2]])
            except (ValueError, IndexError):
                continue
            if ms <= 0 or ms > 1000 or name.lower() in self.IGNORE:
                self.dbg["skip"] += 1
                continue
            self.dbg["rows"] += 1
            with self.lock:
                self.frames[pid].append((time.monotonic(), ms))
                self.names[pid] = name

    def snapshot(self):
        """Klatki wszystkich aplikacji, które coś ostatnio rysowały - wyboru gry dokonuje okno aplikacji
        (zna okno na pierwszym planie; moduł systemowy go nie widzi)."""
        st = self.status
        if st != "ok":
            return {"status": st, "apps": [], "dbg": self.dbg}
        now = time.monotonic()
        apps = []
        with self.lock:
            for pid in [p for p, q in self.frames.items() if not q or now - q[-1][0] > 3]:
                self.frames.pop(pid, None)
                self.names.pop(pid, None)
            items = [(p, list(q), self.names.get(p, "")) for p, q in self.frames.items() if now - q[-1][0] < 1.5]
        for pid, q, name in items:
            last = [ms for t, ms in q if now - t < 1.0] or [q[-1][1]]
            win = sorted((ms for t, ms in q if now - t < 10.0), reverse=True)
            low = 1000.0 / win[max(0, int(len(win) * 0.01) - 1)] if len(win) >= 30 else None
            apps.append({"pid": pid, "app": name, "fps": round(1000.0 * len(last) / max(1e-3, sum(last))),
                         "low1": None if low is None else round(low), "ft": round(sum(last) / len(last), 1),
                         "n": len(last)})
        return {"status": "ok", "apps": apps, "dbg": self.dbg}

    def stop(self):
        self.stop_evt.set()
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
        except Exception:
            pass


# ------------------------------------------------------------------ stan dysków (SMART)
_DISK_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$o=@()
foreach($d in Get-PhysicalDisk){
 $r=$null; try{ $r = $d | Get-StorageReliabilityCounter -ErrorAction Stop }catch{}
 $o += [pscustomobject]@{ name=[string]$d.FriendlyName; media=[string]$d.MediaType; bus=[string]$d.BusType;
   health=[string]$d.HealthStatus; op=[string]($d.OperationalStatus -join ', '); size=[double]$d.Size;
   detail=[bool]$r; temp=$r.Temperature; tmax=$r.TemperatureMax; wear=$r.Wear; hours=$r.PowerOnHours;
   rerr=$r.ReadErrorsUncorrected; werr=$r.WriteErrorsUncorrected; starts=$r.StartStopCycleCount }
}
ConvertTo-Json -InputObject @($o) -Compress
"""


def disk_health():
    if not IS_WIN:
        return None
    import base64
    import json
    try:
        enc = base64.b64encode(_DISK_PS.encode("utf-16-le")).decode()
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                           capture_output=True, timeout=40, creationflags=NO_WINDOW)
        disks = json.loads(r.stdout.decode("utf-8", errors="replace").strip() or "[]")
        if isinstance(disks, dict):
            disks = [disks]
        for d in disks:  # zero w liczniku temperatury = brak odczytu
            if d.get("temp") in (0, None):
                d["temp"] = None
        return {"admin": is_admin(), "disks": disks}
    except Exception:
        return None


def _foreground_pid():
    if not IS_WIN:
        return None
    u = ctypes.windll.user32
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
    return pid.value or None


# ------------------------------------------------------------------ moduł pomiarowy (serwer)
PIPE = r"\\.\pipe\MonitorSystemu.Sensors"
SERVICE_TASK = r"\MonitorSystemu\Czujniki"


def serve():
    """Główna pętla modułu pomiarowego (MonitorSystemu.exe --sensors)."""
    import json
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    except Exception:
        pass
    hw, hwg, fps = HwSensors("cpu"), HwSensors("gpu"), FpsMonitor()
    hw.start()
    hwg.start()
    fps.start()
    disks = {"v": None}

    def disk_loop():
        while True:
            disks["v"] = disk_health()
            time.sleep(120)
    threading.Thread(target=disk_loop, daemon=True).start()

    k32 = ctypes.windll.kernel32
    k32.CreateNamedPipeW.restype = wintypes.HANDLE
    k32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    k32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    INVALID = wintypes.HANDLE(-1).value
    # PIPE_ACCESS_OUTBOUND (tylko zapis po naszej stronie) + FILE_FLAG_FIRST_PIPE_INSTANCE (nikt nie podszyje się
    # pod potok, zanim go utworzymy); domyślne zabezpieczenia: SYSTEM/Administratorzy - pełne, reszta - odczyt.
    h = None
    for _ in range(30):
        h = k32.CreateNamedPipeW(PIPE, 0x2 | 0x80000, 0x0, 1, 1 << 16, 0, 0, None)
        if h and h != INVALID:
            break
        time.sleep(2)  # poprzednia instancja jeszcze się zamyka
    else:
        return 1
    started = time.time()
    while True:
        ok = k32.ConnectNamedPipe(h, None) or ctypes.GetLastError() == 535  # ERROR_PIPE_CONNECTED
        if ok:
            snap = {"v": 1, "up": round(time.time() - started), "admin": is_admin(), "pawnio": pawnio_installed(),
                    "cpu": hw.snapshot()["cpu"], "gpus": hwg.snapshot()["gpus"],
                    "fps": fps.snapshot(), "disks": disks["v"]}
            data = json.dumps(snap).encode()
            n = wintypes.DWORD(0)
            k32.WriteFile(h, data, len(data), ctypes.byref(n), None)
            # czekamy, aż klient odbierze dane - ale najwyżej 2 s, żeby zawieszony klient nie zablokował modułu
            guard = threading.Timer(2.0, k32.DisconnectNamedPipe, (h,))
            guard.start()
            k32.FlushFileBuffers(h)
            guard.cancel()
        k32.DisconnectNamedPipe(h)


# ------------------------------------------------------------------ odczyt w oknie aplikacji (klient)
_CACHE = {"t": 0.0, "v": None}
_CLOCK = threading.Lock()


def _read_pipe():
    import json
    for _ in range(10):
        try:
            with open(PIPE, "rb", buffering=0) as f:
                chunks = []
                while True:
                    try:
                        b = f.read(65536)
                    except OSError:
                        if chunks:  # moduł rozłączył potok po wysłaniu danych = koniec
                            break
                        raise
                    if not b:
                        break
                    chunks.append(b)
            d = json.loads(b"".join(chunks) or b"null")
            return d if isinstance(d, dict) else None
        except FileNotFoundError:
            return None  # moduł nie działa
        except OSError:
            time.sleep(0.05)  # potok zajęty przez inne okno (nakładkę) - spróbuj ponownie
        except ValueError:
            return None
    return None


def service():
    """Dane z modułu pomiarowego (bufor ~0,8 s, wspólny dla okna i nakładki)."""
    with _CLOCK:
        if time.monotonic() - _CACHE["t"] > 0.8:
            _CACHE["v"] = _read_pipe()
            _CACHE["t"] = time.monotonic()
        return _CACHE["v"]


def _pick_fps(fps):
    apps = (fps or {}).get("apps") or []
    if not apps:
        return None
    fg = _foreground_pid()
    a = next((x for x in apps if x["pid"] == fg), None) or max(apps, key=lambda x: x.get("n", 0))
    return a


def snapshot():
    """Dla interfejsu: {"svc": bool, "cpu": {...}, "fps": {...}, "gpus": [...]}."""
    s = service()
    if not s:
        return {"svc": False, "cpu": {"status": "service"}, "fps": {"status": "service"}, "gpus": []}
    f = s.get("fps") or {}
    out_fps = {"status": f.get("status", "error")}
    a = _pick_fps(f) if out_fps["status"] == "ok" else None
    if a:
        out_fps.update(fps=a["fps"], low1=a.get("low1"), ft=a.get("ft"), app=a.get("app", ""), pid=a["pid"])
    else:
        out_fps["fps"] = None
    return {"svc": True, "cpu": s.get("cpu") or {"status": "error"}, "fps": out_fps, "gpus": s.get("gpus") or []}


def disks():
    s = service()
    return s.get("disks") if s else None


def status():
    s = service()
    return {"svc": bool(s), "admin": bool(s and s.get("admin")), "pawnio": bool(s and s.get("pawnio")) or pawnio_installed(),
            "cpu": (s.get("cpu") or {}).get("status") if s else "service",
            "fps": (s.get("fps") or {}).get("status") if s else "service",
            "installed": task_installed(), "protected": in_protected_dir()}


def task_installed():
    """Zadanie z kontem SYSTEM jest niewidoczne dla zwykłego użytkownika - sprawdzamy wpis instalatora."""
    if not IS_WIN:
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                       r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MonitorSystemu"))
        return True
    except OSError:
        return False


def app_dir():
    return os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))


def in_protected_dir():
    """Moduł z uprawnieniami SYSTEM wolno uruchamiać tylko z folderu, do którego zwykły użytkownik nie może pisać."""
    d = os.path.normcase(app_dir())
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    return any(d.startswith(os.path.normcase(r) + os.sep) for r in roots if r)


def install_service():
    """Uruchamia (z oknem UAC) skrypt instalujący moduł pomiarowy. True = użytkownik się zgodził."""
    if not IS_WIN or not in_protected_dir():
        return False
    script = os.path.join(app_dir(), "install.ps1")
    if not os.path.exists(script):
        return False
    sh = ctypes.windll.shell32.ShellExecuteW
    sh.restype = ctypes.c_ssize_t
    sh.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    params = subprocess.list2cmdline(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-SensorsOnly"])
    return sh(None, "runas", "powershell.exe", params, None, 0) > 32
