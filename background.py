"""Działanie w tle: ikona w zasobniku, powiadomienia Windows, skrót globalny,
pojedyncza instancja i pomocnicze funkcje okna nakładki (Windows API przez ctypes)."""
import collections
import ctypes
import os
import threading
import time
from ctypes import wintypes

IS_WIN = os.name == "nt"
gdi32 = ctypes.windll.gdi32 if IS_WIN else None
if IS_WIN:
    gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
    gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
user32 = ctypes.windll.user32 if IS_WIN else None
kernel32 = ctypes.windll.kernel32 if IS_WIN else None
if IS_WIN:
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


# ------------------------------------------------------------------ pojedyncza instancja
_MUTEX = None


def ensure_single_instance(main_title, wait=0):
    """True = jesteśmy pierwszą instancją. Inaczej pokazuje istniejące okno i zwraca False.
    wait - ile sekund czekać, aż poprzednia instancja się zamknie (restart jako administrator)."""
    global _MUTEX
    if not IS_WIN:
        return True
    deadline = time.time() + wait
    while True:
        _MUTEX = kernel32.CreateMutexW(None, False, "Local\\MonitorSystemu_SingleInstance")
        if kernel32.GetLastError() != 183 or time.time() >= deadline:
            break
        kernel32.CloseHandle(_MUTEX)
        _MUTEX = None
        time.sleep(0.25)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = user32.FindWindowW(None, main_title)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.SetForegroundWindow(hwnd)
        return False
    return True


def release_single_instance():
    global _MUTEX
    if IS_WIN and _MUTEX:
        kernel32.CloseHandle(_MUTEX)
        _MUTEX = None


# ------------------------------------------------------------------ okno nakładki
GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_APPWINDOW = 0x80000, 0x20, 0x80, 0x08000000, 0x40000

if IS_WIN:
    _GetLong = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    _SetLong = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    _GetLong.restype = ctypes.c_ssize_t
    _GetLong.argtypes = [wintypes.HWND, ctypes.c_int]
    _SetLong.restype = ctypes.c_ssize_t
    _SetLong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]


def find_window(title):
    return user32.FindWindowW(None, title) if IS_WIN else 0


def make_overlay(title, click_through=True, opacity=1.0, radius=0):
    """Nakładka: przezroczysta dla myszy, bez ikony na pasku zadań, nie kradnie fokusu."""
    hwnd = find_window(title)
    if not hwnd:
        return False
    ex = _GetLong(hwnd, GWL_EXSTYLE)
    ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
    ex = ex | WS_EX_TRANSPARENT if click_through else ex & ~WS_EX_TRANSPARENT
    _SetLong(hwnd, GWL_EXSTYLE, ex)
    # krycie całości (bez klucza koloru: ten zostawiał ciemną obwódkę na wygładzonych krawędziach)
    user32.SetLayeredWindowAttributes(hwnd, 0, int(max(0.2, min(1.0, opacity)) * 255), 0x2)
    # zaokrąglony kształt okna: wszystko poza nim jest po prostu wycięte
    rc = wintypes.RECT()
    if radius and user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rc)):
        w, h = rc.right - rc.left, rc.bottom - rc.top
        try:
            scale = (user32.GetDpiForWindow(wintypes.HWND(hwnd)) or 96) / 96
        except Exception:
            scale = 1.0
        d = int(min(radius * scale, h / 2, w / 2) * 2)
        rgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d)
        if rgn and not user32.SetWindowRgn(wintypes.HWND(hwnd), wintypes.HRGN(rgn), True):
            gdi32.DeleteObject(rgn)  # po udanym SetWindowRgn region należy do systemu
    # utrzymaj na wierzchu bez aktywacji
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)  # HWND_TOPMOST, NOSIZE|NOMOVE|NOACTIVATE|SHOWWINDOW
    return True


def foreground_window():
    return user32.GetForegroundWindow() if IS_WIN else 0


def restore_foreground(hwnd):
    """Oddaj pierwszy plan oknu, które go miało (np. grze) - nakładka nie może go zabierać."""
    if IS_WIN and hwnd and user32.IsWindow(hwnd) and user32.GetForegroundWindow() != hwnd:
        user32.SetForegroundWindow(hwnd)


def show_no_activate(title, show=True):
    """Pokaż/ukryj okno bez aktywowania go. False = okna jeszcze nie ma."""
    hwnd = find_window(title)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 4 if show else 0)  # SW_SHOWNOACTIVATE / SW_HIDE
    return True


def own_window(title):
    """Okno najwyższego poziomu o tym tytule należące do NASZEGO procesu (inne programy mogą mieć ten sam tytuł)."""
    if not IS_WIN:
        return 0
    pid = os.getpid()
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        p = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == title:
                found.append(hwnd)
                return False
        return True
    user32.EnumWindows(proto(cb), 0)
    return found[0] if found else 0


def begin_native_drag(hwnd):
    """Zapasowe przesuwanie okna (gdy WebView2 nie obsługuje app-region): osobny wątek śledzi kursor, dopóki lewy przycisk jest wciśnięty,
    i przesuwa okno bezpośrednio przez Windows (SetWindowPos) - ok. 120 razy na sekundę,
    bez przechodzenia przez stronę i JavaScript, więc płynnie nawet na słabym komputerze."""
    if not IS_WIN or not hwnd:
        return False
    h = wintypes.HWND(hwnd)
    pt, r = wintypes.POINT(), wintypes.RECT()
    if not (user32.GetCursorPos(ctypes.byref(pt)) and user32.GetWindowRect(h, ctypes.byref(r))):
        return False
    dx, dy = pt.x - r.left, pt.y - r.top

    def loop():
        last = None
        t_end = time.time() + 600
        while user32.GetAsyncKeyState(0x01) & 0x8000 and time.time() < t_end:  # VK_LBUTTON
            if user32.GetCursorPos(ctypes.byref(pt)):
                pos = (pt.x - dx, pt.y - dy)
                if pos != last:
                    # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
                    user32.SetWindowPos(h, None, pos[0], pos[1], 0, 0, 0x0001 | 0x0004 | 0x0010 | 0x4000)
                    last = pos
            time.sleep(0.008)
    threading.Thread(target=loop, daemon=True, name="drag").start()
    return True


def on_screen(title):
    """True, jeśli okno leży choć częściowo na którymś monitorze (False też, gdy okna nie ma)."""
    hwnd = find_window(title)
    if not IS_WIN or not hwnd:
        return False
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    return bool(user32.MonitorFromWindow(hwnd, 0))  # MONITOR_DEFAULTTONULL


def is_foreground(title):
    hwnd = find_window(title)
    return bool(hwnd) and user32.GetForegroundWindow() == hwnd


# ------------------------------------------------------------------ globalny skrót klawiszowy
# Nazwy klawiszy (kody wirtualne Windows) - wspólne dla skrótu w Ustawieniach i w zasobniku
_VK_NAMES = {0x13: "Pause", 0x91: "Scroll Lock", 0x2D: "Insert", 0x2E: "Delete", 0x24: "Home", 0x23: "End",
             0x21: "Page Up", 0x22: "Page Down", 0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓",
             0x20: "Spacja", 0x0D: "Enter", 0x08: "Backspace", 0x09: "Tab", 0xC0: "`", 0xBD: "-", 0xBB: "=",
             0xDB: "[", 0xDD: "]", 0xDC: "\\", 0xBA: ";", 0xDE: "'", 0xBC: ",", 0xBE: ".", 0xBF: "/",
             0x6A: "Num *", 0x6B: "Num +", 0x6D: "Num -", 0x6E: "Num .", 0x6F: "Num /"}
_NOT_ALONE = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0x1B}  # same modyfikatory, Win, Esc


def vk_name(vk):
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return "F%d" % (vk - 0x6F)
    if 0x60 <= vk <= 0x69:
        return "Num %d" % (vk - 0x60)
    return _VK_NAMES.get(vk, "0x%02X" % vk)


def parse_hotkey(spec):
    """'mods:vk' (np. '6:121' = Ctrl+Shift+F10) -> (mods, vk) albo None, gdy niepoprawny."""
    try:
        m, v = (int(x) for x in str(spec).split(":"))
    except (ValueError, TypeError):
        return None
    if not (0 <= m <= 7 and 1 <= v <= 254) or v in _NOT_ALONE:
        return None
    return m, v


def hotkey_label(spec):
    p = parse_hotkey(spec)
    if not p:
        return "—"
    m, v = p
    parts = [n for bit, n in ((2, "Ctrl"), (1, "Alt"), (4, "Shift")) if m & bit]
    return "+".join(parts + [vk_name(v)])


class HotKeys(threading.Thread):
    """Jeden skrót systemowy (RegisterHotKey) z możliwością zmiany w locie.
    Rejestracja musi się odbywać w wątku, który odbiera komunikaty - dlatego zmiany
    przekazujemy temu wątkowi komunikatem i czekamy na wynik."""
    MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
    WM_HOTKEY, WM_SET = 0x0312, 0x8000 + 1  # WM_APP + 1

    def __init__(self, spec, callback):
        super().__init__(daemon=True)
        self.callback = callback
        self.spec = spec
        self.ok = False           # czy aktualny skrót jest zarejestrowany
        self._tid = 0
        self._ready = threading.Event()
        self._pending = None
        self._done = threading.Event()
        self._result = False

    def _register(self, spec):
        p = parse_hotkey(spec)
        return bool(p) and bool(user32.RegisterHotKey(None, 1, p[0] | self.MOD_NOREPEAT, p[1]))

    def run(self):
        if not IS_WIN:
            return self._ready.set()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # tworzy kolejkę komunikatów wątku
        self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        self.ok = self._register(self.spec)
        self._ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY and msg.wParam == 1:
                try:
                    self.callback()
                except Exception as e:
                    print("Błąd skrótu:", e)
            elif msg.message == self.WM_SET:
                new = self._pending
                if self.ok:
                    user32.UnregisterHotKey(None, 1)
                if self._register(new):
                    self.spec, self.ok, self._result = new, True, True
                else:  # zajęty przez inny program - wracamy do poprzedniego
                    self.ok = self._register(self.spec)
                    self._result = False
                self._done.set()

    def change(self, spec):
        """Zmienia skrót. Zwraca True, gdy nowy skrót działa; False, gdy zajęty (stary zostaje)."""
        if not IS_WIN or not parse_hotkey(spec):
            return False
        self._ready.wait(3)
        if spec == self.spec and self.ok:
            return True
        self._pending = spec
        self._done.clear()
        user32.PostThreadMessageW(self._tid, self.WM_SET, 0, 0)
        return self._result if self._done.wait(3) else False


# ------------------------------------------------------------------ język (zasobnik, powiadomienia)
LANGS = ("auto", "pl", "en", "de", "es")
HOTKEY_LABEL = ["Ctrl+Shift+F10"]  # aktualny skrót nakładki (do menu w zasobniku)
_TXT = {
    "show": ("Pokaż okno", "Show window", "Fenster anzeigen", "Mostrar ventana"),
    "overlay": ("Nakładka na ekranie  ({0})", "On-screen overlay  ({0})",
                "Bildschirm-Overlay  ({0})", "Superposición en pantalla  ({0})"),
    "quit": ("Zakończ", "Quit", "Beenden", "Salir"),
    "cpu_t": ("Procesor mocno obciążony", "CPU under heavy load", "Prozessor stark ausgelastet", "Procesador muy cargado"),
    "cpu_x": ("Średnio {0}% przez ostatnie 30 s", "{0}% average over the last 30 s", "Ø {0} % in den letzten 30 s", "Media del {0} % en los últimos 30 s"),
    "ram_t": ("Dużo zajętej pamięci RAM", "High RAM usage", "Viel Arbeitsspeicher belegt", "Mucha RAM ocupada"),
    "ram_x": ("{0}% zajęte", "{0}% used", "{0} % belegt", "{0} % en uso"),
    "gt_t": ("Wysoka temperatura GPU", "High GPU temperature", "Hohe GPU-Temperatur", "Temperatura alta de la GPU"),
    "ct_t": ("Wysoka temperatura procesora", "High CPU temperature", "Hohe CPU-Temperatur", "Temperatura alta del procesador"),
    "t_x": ("{0} °C (próg {1} °C)", "{0} °C (limit {1} °C)", "{0} °C (Grenze {1} °C)", "{0} °C (umbral {1} °C)"),
    "disk_t": ("Mało miejsca na {0}", "Low space on {0}", "Wenig Platz auf {0}", "Poco espacio en {0}"),
    "disk_x": ("Zajęte {0}%", "{0}% used", "{0} % belegt", "{0} % ocupado"),
}
_LANG = ["pl"]


def _system_lang():
    try:
        prim = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return {0x15: "pl", 0x07: "de", 0x0A: "es"}.get(prim, "en")
    except Exception:
        return "en"


def set_lang(value):
    _LANG[0] = value if value in LANGS[1:] else _system_lang()


def t(key, *args):
    row = _TXT[key]
    s = row[("pl", "en", "de", "es").index(_LANG[0])]
    return s.format(*args) if args else s


# ------------------------------------------------------------------ alerty w tle
class BackgroundAlerts(threading.Thread):
    """Gdy okno jest schowane w zasobniku - sprawdza progi i wysyła powiadomienie Windows."""
    COOLDOWN = 300

    def __init__(self, sampler, settings, notify, is_hidden, cpu_temp=lambda: None):
        super().__init__(daemon=True)
        self.sampler, self.settings, self.notify, self.is_hidden = sampler, settings, notify, is_hidden
        self.cpu_temp = cpu_temp
        self.cpu = collections.deque(maxlen=30)
        self.last = {}

    def fire(self, key, title, text):
        now = time.time()
        if now - self.last.get(key, 0) < self.COOLDOWN:
            return
        self.last[key] = now
        self.notify(title, text)

    def run(self):
        while True:
            time.sleep(1.0)
            d = self.sampler.snapshot()
            if not d or "cpu" not in d:
                continue
            self.cpu.append(d["cpu"]["total"])
            s = self.settings
            if not s.get("notify") or not self.is_hidden():
                continue
            try:
                if len(self.cpu) >= 25 and sum(self.cpu) / len(self.cpu) >= s["thr_cpu"]:
                    self.fire("cpu", t("cpu_t"), t("cpu_x", f"{sum(self.cpu)/len(self.cpu):.0f}"))
                if d["mem"]["percent"] >= s["thr_ram"]:
                    self.fire("ram", t("ram_t"), t("ram_x", f"{d['mem']['percent']:.0f}"))
                for g in d.get("gpus") or []:
                    if g.get("temp") and g["temp"] >= s["thr_gtemp"]:
                        self.fire("gtemp", t("gt_t"), t("t_x", f"{g['temp']:.0f}", s["thr_gtemp"]))
                ct = self.cpu_temp()
                if ct and ct >= s.get("thr_ctemp", 90):
                    self.fire("ctemp", t("ct_t"), t("t_x", f"{ct:.0f}", s.get("thr_ctemp", 90)))
                for p in d["disk"]["parts"]:
                    if p["percent"] >= s["thr_disk"]:
                        self.fire("disk" + p["mount"], t("disk_t", p["mount"]), t("disk_x", f"{p['percent']:.0f}"))
            except (KeyError, TypeError):
                pass


# ------------------------------------------------------------------ zasobnik
class Tray:
    def __init__(self, icon_path, title, on_show, on_overlay, overlay_state, on_quit):
        import pystray
        from PIL import Image
        self._pystray = pystray
        img = Image.open(icon_path)
        M = pystray.MenuItem
        menu = pystray.Menu(
            M(lambda *_: t("show"), lambda *_: on_show(), default=True),
            M(lambda *_: t("overlay", HOTKEY_LABEL[0]), lambda *_: on_overlay(), checked=lambda *_: overlay_state()),
            pystray.Menu.SEPARATOR,
            M(lambda *_: t("quit"), lambda *_: on_quit()),
        )
        self.icon = pystray.Icon("MonitorSystemu", img, title, menu)

    def start(self):
        self.icon.run_detached()

    def notify(self, title, text):
        try:
            self.icon.notify(text, title)
        except Exception:
            pass

    def refresh(self):
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass
