"""Rdzeń: zbieranie parametrów komputera (psutil + nvidia-smi). Tylko odczyt."""
import collections
import os
import platform
import shutil
import socket
import subprocess
import threading
import time

import psutil

NVSMI = shutil.which("nvidia-smi")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ---------------------------------------------------------------- info stała
def cpu_name():
    if os.name == "nt":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    return platform.processor() or "CPU"


def os_name():
    if os.name == "nt":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
            name = winreg.QueryValueEx(k, "ProductName")[0]
            build = int(winreg.QueryValueEx(k, "CurrentBuildNumber")[0])
            if build >= 22000:
                name = name.replace("Windows 10", "Windows 11")
            try:
                disp = winreg.QueryValueEx(k, "DisplayVersion")[0]
                name += f" {disp}"
            except OSError:
                pass
            return f"{name} (build {build})"
        except OSError:
            pass
    return f"{platform.system()} {platform.release()}"


def static_info():
    freq = _safe(psutil.cpu_freq, None)
    return {
        "hostname": socket.gethostname(),
        "os": os_name(),
        "cpu": cpu_name(),
        "cores": psutil.cpu_count(logical=False),
        "threads": psutil.cpu_count(logical=True),
        "cpu_max_mhz": round(freq.max) if freq and freq.max else None,
        "ram_total": psutil.virtual_memory().total,
        "boot_time": psutil.boot_time(),
        "python": platform.python_version(),
    }


# ---------------------------------------------------------------- GPU
GPU_FIELDS = ["name", "utilization.gpu", "utilization.memory", "temperature.gpu",
              "memory.used", "memory.total", "power.draw", "power.limit",
              "fan.speed", "clocks.gr", "clocks.max.gr", "clocks.mem"]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def read_gpus():
    """NVIDIA: pełne dane z nvidia-smi. Inne karty (AMD, Intel) albo brak nvidia-smi:
    obciążenie i pamięć z liczników Windows (gpu_generic)."""
    g = read_nvidia() if NVSMI else []
    if g:
        return g
    try:
        import gpu_generic
        return gpu_generic.read()
    except Exception:
        return []


def read_nvidia():
    try:
        out = subprocess.run(
            [NVSMI, "--query-gpu=" + ",".join(GPU_FIELDS), "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, creationflags=NO_WINDOW).stdout
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < len(GPU_FIELDS):
            continue
        gpus.append({
            "name": p[0], "util": num(p[1]), "mem_util": num(p[2]), "temp": num(p[3]),
            "mem_used": num(p[4]), "mem_total": num(p[5]),  # MiB
            "power": num(p[6]), "power_limit": num(p[7]), "fan": num(p[8]),
            "clock": num(p[9]), "clock_max": num(p[10]), "mem_clock": num(p[11]),
        })
    return gpus


# ---------------------------------------------------------------- próbkowanie
_NO_SWAP = collections.namedtuple("swap", "total used free percent sin sout")(0, 0, 0, 0.0, 0, 0)


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        return default



class Sampler(threading.Thread):
    def __init__(self, interval=1.0):
        super().__init__(daemon=True)
        self.interval = interval
        self.lock = threading.Lock()
        self.data = {}
        self.gpus = []
        self.procs = []
        self._last_net = _safe(lambda: psutil.net_io_counters(pernic=True), {}) or {}
        self._last_disk = _safe(psutil.disk_io_counters, None)
        self._last_t = time.time()
        self._tick = 0
        self.gpu_ready = threading.Event()
        # karta graficzna w osobnym wątku: zawieszony sterownik (np. okno błędu sterownika)
        # nie może zatrzymać pozostałych pomiarów
        threading.Thread(target=self._gpu_loop, daemon=True, name="gpu").start()
        psutil.cpu_percent(percpu=True)
        for p in psutil.process_iter():
            try:
                p.cpu_percent(None)
            except psutil.Error:
                pass

    def _gpu_loop(self):
        while True:
            t0 = time.time()
            try:
                self.gpus = read_gpus()
            except Exception:
                self.gpus = []
            self.gpu_ready.set()
            time.sleep(max(0.2, 2 * self.interval - (time.time() - t0)))

    def sample_procs(self):
        ncpu = psutil.cpu_count() or 1
        rows = []
        for p in psutil.process_iter(["pid", "name", "memory_info", "username"]):
            try:
                cpu = p.cpu_percent(None) / ncpu
                mi = p.info["memory_info"]
                if p.info["pid"] == 0 or not p.info["name"]:
                    continue
                rows.append({"pid": p.info["pid"], "name": p.info["name"] or "?",
                             "cpu": round(cpu, 1), "mem": mi.rss if mi else 0})
            except psutil.Error:
                continue
        # grupowanie po nazwie (jak w Menedżerze zadań)
        groups = {}
        for r in rows:
            g = groups.setdefault(r["name"].lower(), {"name": r["name"], "cpu": 0, "mem": 0, "count": 0, "pid": r["pid"]})
            g["cpu"] += r["cpu"]
            g["mem"] += r["mem"]
            g["count"] += 1
        groups = list(groups.values())
        for g in groups:
            g["cpu"] = round(g["cpu"], 1)
        return {
            "by_cpu": sorted(groups, key=lambda x: x["cpu"], reverse=True)[:25],
            "by_mem": sorted(groups, key=lambda x: x["mem"], reverse=True)[:25],
            "count": len(rows),
        }

    def sample(self):
        now = time.time()
        dt = max(now - self._last_t, 1e-3)
        self._last_t = now

        # Każda część osobno: jeśli na danym komputerze zawiedzie jedno zapytanie (np. wyłączone
        # liczniki dysków, nietypowa karta sieciowa), reszta pomiarów nadal działa.
        per_core = _safe(lambda: psutil.cpu_percent(percpu=True), None) or [0.0] * (psutil.cpu_count() or 1)
        freq = _safe(psutil.cpu_freq, None)
        vm = psutil.virtual_memory()
        sw = _safe(psutil.swap_memory, None) or _NO_SWAP

        # sieć
        net_now = _safe(lambda: psutil.net_io_counters(pernic=True), {}) or {}
        stats = _safe(psutil.net_if_stats, {}) or {}
        ifaces, up, down = [], 0.0, 0.0
        for name, c in net_now.items():
            prev = self._last_net.get(name)
            if not prev:
                continue
            tx = max(c.bytes_sent - prev.bytes_sent, 0) / dt
            rx = max(c.bytes_recv - prev.bytes_recv, 0) / dt
            st = stats.get(name)
            if st and st.isup and "loopback" not in name.lower():
                up += tx
                down += rx
                ifaces.append({"name": name, "up": tx, "down": rx, "speed": st.speed,
                               "sent": c.bytes_sent, "recv": c.bytes_recv})
        self._last_net = net_now
        ifaces.sort(key=lambda i: i["sent"] + i["recv"], reverse=True)

        # dyski
        dio = _safe(psutil.disk_io_counters, None)
        rd = wr = 0.0
        if dio and self._last_disk:
            rd = max(dio.read_bytes - self._last_disk.read_bytes, 0) / dt
            wr = max(dio.write_bytes - self._last_disk.write_bytes, 0) / dt
        self._last_disk = dio
        disks = []
        for part in _safe(lambda: psutil.disk_partitions(all=False), []):
            if "cdrom" in part.opts or not part.fstype:
                continue
            try:
                u = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            disks.append({"mount": part.mountpoint, "fs": part.fstype,
                          "total": u.total, "used": u.used, "free": u.free, "percent": u.percent})

        # bateria
        bat = None
        try:
            b = psutil.sensors_battery()
            if b:
                bat = {"percent": b.percent, "plugged": b.power_plugged,
                       "secs": b.secsleft if b.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) else None}
        except Exception:
            pass

        if self._tick % 2 == 0:
            self.procs = self.sample_procs()
        self._tick += 1

        data = {
            "t": now,
            "cpu": {
                "total": round(sum(per_core) / len(per_core), 1) if per_core else 0,
                "cores": per_core,
                "freq": round(freq.current) if freq else None,
                "freq_max": round(freq.max) if freq and freq.max else None,
            },
            "mem": {"total": vm.total, "used": vm.used, "available": vm.available, "percent": vm.percent},
            "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent},
            "net": {"up": up, "down": down, "ifaces": ifaces[:4]},
            "disk": {"read": rd, "write": wr, "parts": disks},
            "gpus": self.gpus,
            "procs": self.procs,
            "battery": bat,
            "uptime": now - psutil.boot_time(),
        }
        with self.lock:
            self.data = data

    def run(self):
        while True:
            t0 = time.time()
            try:
                self.sample()
            except Exception as e:  # nie zabijaj wątku przez jeden błąd
                print("Błąd próbkowania:", e)
            time.sleep(max(0.05, self.interval - (time.time() - t0)))

    def snapshot(self):
        with self.lock:
            return self.data


_SAMPLER = None
_STATIC = None


def sampler():
    """Jeden wspólny wątek próbkujący na cały proces (uruchamiany leniwie)."""
    global _SAMPLER
    if _SAMPLER is None:
        _SAMPLER = Sampler()
        _SAMPLER.start()
    return _SAMPLER


def info():
    global _STATIC
    if _STATIC is None:
        _STATIC = static_info()
        s = sampler()
        s.gpu_ready.wait(5)  # nie czekamy w nieskończoność na sterownik karty
        _STATIC["gpus"] = [g["name"] for g in s.gpus]
    return _STATIC


