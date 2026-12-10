"""Monitor Systemu - aplikacja desktopowa.

Okno natywne (Edge WebView2) bez ramki, interfejs w ui/index.html.
Dane trafiają do interfejsu bezpośrednio przez most JS<->Python:
żaden port sieciowy nie jest otwierany, nic nie wychodzi poza komputer.

Uruchom:  python app.py   (albo zbudowany MonitorSystemu.exe)
"""
import json
import os
import sys
import threading
import time

if __name__ == "__main__" and "--sensors" in sys.argv:  # moduł pomiarowy - bez okna i bez pywebview
    import hwextra
    sys.exit(hwextra.serve())

import webview

import background as bg
import hwextra as hx
import insights as ins
import monitor_core as core

APP_NAME = "Monitor Systemu"
SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "MonitorSystemu")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")


def _screen():
    """Skala DPI oraz obszar roboczy ekranu głównego (początek i rozmiar) w pikselach LOGICZNYCH.
    pywebview sam mnoży pozycje i rozmiary okien przez skalę DPI, więc wszystko, co mu
    przekazujemy, musi być logiczne (inaczej przy 125-150% okna lądują poza ekranem)."""
    scale, work, origin = 1.0, (1920, 1040), (0, 0)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        try:
            scale = ctypes.windll.user32.GetDpiForSystem() / 96.0
        except Exception:
            pass
        try:
            r = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
            work = (int((r.right - r.left) / scale), int((r.bottom - r.top) / scale))
            origin = (int(r.left / scale), int(r.top / scale))  # pasek zadań z lewej/u góry
        except Exception:
            pass
    return scale, work, origin


SCALE, WORK, ORIGIN = _screen()
px = lambda v: int(round(v))  # piksele CSS = piksele logiczne pywebview
DEFAULTS = {"width": min(px(1400), int(WORK[0] * .92)), "height": min(px(880), int(WORK[1] * .92)),
            "x": None, "y": None, "maximized": False,
            "interval": 1000, "window": 120, "view": "overview",
            "accent": "ocean", "aurora": True, "notify": True, "sound": False,
            "thr_cpu": 85, "thr_ram": 85, "thr_gtemp": 80, "thr_disk": 90, "thr_ctemp": 90,
            "theme": "dark", "lang": "auto",
            "close_to_tray": True, "start_hidden": False,
            "overlay": False, "overlay_pos": "tr", "overlay_opacity": 95, "overlay_style": "panel",
            "hotkey": "6:121",  # Ctrl+Shift+F10 (mody:kod klawisza)
            "dismissed": {}}

# Preferencje, które interfejs może zmieniać: typ + dozwolony zakres
PREFS = {
    "interval": (int, 250, 10000), "window": (int, 30, 3600), "view": (str, 32), "accent": (str, 16),
    "aurora": (bool,), "notify": (bool,), "sound": (bool,),
    "thr_cpu": (int, 40, 100), "thr_ram": (int, 40, 100), "thr_gtemp": (int, 55, 100), "thr_disk": (int, 50, 100), "thr_ctemp": (int, 60, 105),
    "theme": (str, 5), "lang": (str, 4),
    "close_to_tray": (bool,), "start_hidden": (bool,),
    "overlay": (bool,), "overlay_pos": (str, 2), "overlay_opacity": (int, 30, 100), "overlay_style": (str, 8),
    "hotkey": (str, 8),
    "dismissed": (dict,),
}
OVERLAY_TITLE = "Monitor Systemu - nakladka"
OVERLAY_SIZES = {"panel": (px(212), px(86)), "bar": (px(372), px(28))}
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "MonitorSystemu"
VERSION = "3.0.6"
MIN_SIZE = (px(980), px(640))   # minimalny rozmiar pełnego widoku (pilnowany w resize_by)
WINDOW_MIN = MIN_SIZE


def resource(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8-sig") as f:
            data = json.load(f)
        s = {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}
        if not (MIN_SIZE[0] <= s["width"] <= WORK[0] and MIN_SIZE[1] <= s["height"] <= WORK[1]):
            s.update(width=DEFAULTS["width"], height=DEFAULTS["height"], x=None, y=None)
        if s["x"] is not None and not (-50 <= s["x"] <= WORK[0] - 100 and -50 <= s["y"] <= WORK[1] - 60):
            s.update(x=None, y=None)
        return s
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(s):
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)
    except OSError:
        pass


class Api:
    """Metody dostępne z JavaScriptu jako window.pywebview.api.*

    Odczyt danych + sterowanie własnym oknem + otwieranie narzędzi Windows
    z zamkniętej listy. Brak metod, które zabijają procesy, usuwają pliki
    czy uruchamiają dowolne polecenia.
    """

    def __init__(self, settings):
        self._settings = settings
        self._window = None
        self._maximized = False
        self._normal_geom = None
        self._lock = threading.Lock()
        self._app = None

    # --- dane
    def get_stats(self):
        return stats()

    def get_info(self):
        return core.info()

    def get_settings(self):
        out = {k: self._settings[k] for k in PREFS}
        out["autostart"] = self.get_autostart()
        out["can_autostart"] = bool(getattr(sys, "frozen", False))
        out["version"] = VERSION
        out["overlay"] = self._app.overlay_on if self._app else False
        out["has_tray"] = bool(self._app and self._app.tray)
        out["hx"] = hx.status()
        hk = self._app.hotkeys if self._app else None
        out["hotkey_label"] = bg.hotkey_label(self._settings["hotkey"])
        out["hotkey_ok"] = bool(hk and hk.ok)
        return out

    def set_hotkey(self, spec):
        """Nowy skrót nakładki. Zapisywany tylko wtedy, gdy Windows go przyjął (nie jest zajęty)."""
        if not isinstance(spec, str) or not bg.parse_hotkey(spec):
            return {"ok": False, "error": "invalid"}
        hk = self._app.hotkeys if self._app else None
        if not hk or not hk.change(spec):
            return {"ok": False, "error": "busy", "label": bg.hotkey_label(spec)}
        self._settings["hotkey"] = spec
        save_settings(self._settings)
        bg.HOTKEY_LABEL[0] = bg.hotkey_label(spec)
        if self._app.tray:
            self._app.tray.refresh()
        return {"ok": True, "label": bg.HOTKEY_LABEL[0]}

    def install_sensors(self):
        """Instalacja/naprawa modułu pomiarowego (okno UAC). Tylko dla wersji w Program Files."""
        return hx.install_service()

    def set_pref(self, key, value):
        spec = PREFS.get(key)
        if not spec:
            return False
        typ = spec[0]
        if typ is bool:
            if not isinstance(value, bool):
                return False
        elif typ is int:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False
            value = int(value)
            if not spec[1] <= value <= spec[2]:
                return False
        elif typ is str:
            if not isinstance(value, str) or len(value) > spec[1]:
                return False
            if key == "overlay_pos" and value not in ("tl", "tr", "bl", "br"):
                return False
            if key == "overlay_style" and value not in OVERLAY_SIZES:
                return False
            if key == "theme" and value not in ("dark", "light", "auto"):
                return False
            if key == "lang" and value not in bg.LANGS:
                return False
            if key == "hotkey":  # zmiana skrótu tylko przez set_hotkey (sprawdza, czy nie jest zajęty)
                return False
        elif typ is dict:
            if not isinstance(value, dict) or len(value) > 100:
                return False
            value = {str(k)[:64]: float(v) for k, v in value.items() if isinstance(v, (int, float))}
        self._settings[key] = value
        save_settings(self._settings)
        if self._app:
            if key == "overlay":
                self._app.set_overlay(value)
            elif key == "lang":
                bg.set_lang(value)
                if self._app.tray:
                    self._app.tray.refresh()
            elif key in ("overlay_pos", "overlay_opacity", "overlay_style"):
                self._app.place_overlay()
        return True

    def reset_prefs(self):
        for k in PREFS:
            self._settings[k] = DEFAULTS[k] if not isinstance(DEFAULTS[k], dict) else {}
        save_settings(self._settings)
        bg.set_lang(self._settings.get("lang", "auto"))
        if self._app and self._app.hotkeys:
            self._app.hotkeys.change(DEFAULTS["hotkey"])
            bg.HOTKEY_LABEL[0] = bg.hotkey_label(DEFAULTS["hotkey"])
        return self.get_settings()

    # --- analiza i zalecenia
    def get_insights(self):
        return ins.insights().snapshot()

    def refresh_insights(self):
        ins.insights().refresh()
        return True

    def open_tool(self, key):
        """Otwiera wbudowane narzędzie Windows - tylko z listy insights.OPEN_TOOLS."""
        return ins.open_tool(str(key))

    # --- autostart (tylko wersja .exe, wpis w rejestrze użytkownika)
    def get_autostart(self):
        if os.name != "nt":
            return False
        import winreg
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY)
            winreg.QueryValueEx(k, AUTOSTART_NAME)
            return True
        except OSError:
            return False

    def set_autostart(self, value):
        if os.name != "nt" or not getattr(sys, "frozen", False):
            return False
        import winreg
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE)
            if value:
                winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ, f'"{sys.executable}" --background')
            else:
                try:
                    winreg.DeleteValue(k, AUTOSTART_NAME)
                except OSError:
                    pass
        except OSError:
            pass
        return self.get_autostart()

    # --- raport: zapis do pliku wybranego przez użytkownika
    def save_report(self, html, suggested="raport.html"):
        if not isinstance(html, str) or len(html) > 5_000_000:
            return {"ok": False}
        name = "".join(c for c in str(suggested) if c.isalnum() or c in "-_. ")[:80] or "raport.html"
        try:
            res = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=name,
                                                  file_types=("Strona HTML (*.html)",))
        except Exception:
            return {"ok": False}
        if not res:
            return {"ok": False, "cancelled": True}
        path = res if isinstance(res, str) else res[0]
        if not path.lower().endswith((".html", ".htm")):
            path += ".html"
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(html)
        except OSError:
            return {"ok": False}
        return {"ok": True, "path": path}

    def reveal(self, path):
        """Pokazuje zapisany raport w Eksploratorze (tylko istniejący plik .html)."""
        if isinstance(path, str) and path.lower().endswith((".html", ".htm")) and os.path.isfile(path):
            import subprocess
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
            return True
        return False

    # --- powiadomienie: mignięcie ikoną na pasku zadań
    def flash(self):
        if os.name != "nt":
            return False
        import ctypes
        from ctypes import wintypes
        hwnd = ctypes.windll.user32.FindWindowW(None, APP_NAME)
        if not hwnd or ctypes.windll.user32.GetForegroundWindow() == hwnd:
            return False

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
        fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)  # FLASHW_ALL | FLASHW_TIMERNOFG
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(fi))
        return True

    # --- okno
    def minimize(self):
        self._window.minimize()

    def begin_drag(self):
        """Pasek tytułu: przesuwanie okna przekazane Windows (zamiast setek wywołań z JS)."""
        if self._maximized:
            return False
        if not getattr(self, "_hwnd", 0):
            self._hwnd = bg.own_window(APP_NAME)
        return bg.begin_native_drag(self._hwnd)

    def toggle_maximize(self):
        try:  # stan mógł zmienić sam Windows (dwuklik w pasek, przeciągnięcie do krawędzi)
            self._maximized = str(self._window.native.WindowState) == "Maximized"
        except Exception:
            pass
        if self._maximized:
            self._window.restore()
        else:
            self._window.maximize()
        self._maximized = not self._maximized
        return self._maximized

    def close(self):
        """Krzyżyk: chowa do zasobnika (jeśli włączone), inaczej zamyka aplikację."""
        self._remember_geometry()
        if self._app and self._app.can_hide():
            self._app.hide_main()
        else:
            self._app.quit() if self._app else self._window.destroy()

    def quit(self):
        self._remember_geometry()
        self._app.quit() if self._app else self._window.destroy()

    def resize_by(self, dw, dh, start_w, start_h):
        """Zmiana rozmiaru okna z uchwytu w rogu (okno bez ramki). dw/dh w pikselach CSS."""
        if self._maximized:
            return
        minw, minh = MIN_SIZE
        nw = min(max(minw, int(start_w + px(dw))), WORK[0])
        nh = min(max(minh, int(start_h + px(dh))), WORK[1])
        self._window.resize(nw, nh)

    def get_size(self):
        return {"w": self._window.width, "h": self._window.height}

    # --- pomocnicze (nie są wołane z JS - prywatne)
    def _remember_geometry(self):
        w = self._window
        if self._maximized or w is None:
            return
        try:
            self._settings.update(width=w.width, height=w.height, x=w.x, y=w.y)
            save_settings(self._settings)
        except Exception:
            pass


GPU_FILL = ("temp", "power", "fan", "clock", "mem_clock")


def stats():
    """Pomiary + dane modułu pomiarowego. Brakujące czujniki karty (np. AMD/Intel bez nvidia-smi)
    uzupełniamy odczytami z LibreHardwareMonitor."""
    d = dict(core.sampler().snapshot() or {})
    x = hx.snapshot()
    d["hx"] = x
    hg = x.get("gpus") or []
    if hg and d.get("gpus"):
        gpus = []
        for g in d["gpus"]:
            g = dict(g)
            words = [w for w in g.get("name", "").lower().replace("(tm)", "").split() if len(w) > 2]
            m = next((h for h in hg if words and all(w in h["name"].lower() for w in words[-2:])), None)
            if m is None and len(hg) == 1 and len(d["gpus"]) == 1:
                m = hg[0]
            if m:
                for k in GPU_FILL:
                    if g.get(k) is None and m.get(k) is not None:
                        g[k] = m[k]
            gpus.append(g)
        d["gpus"] = gpus
    return d


def fps_available():
    s = hx.service()
    return bool(s and (s.get("fps") or {}).get("status") == "ok")


class OverlayApi:
    """Nakładka dostaje wyłącznie odczyt parametrów i swojego stylu."""

    def __init__(self, settings):
        self._s = settings

    def get_data(self):
        s = self._s
        return {"d": stats(), "style": s.get("overlay_style", "panel"), "lang": bg._LANG[0],
                "thr": {"cpu": s["thr_cpu"], "ram": s["thr_ram"], "gtemp": s["thr_gtemp"], "ctemp": s["thr_ctemp"]}}


class App:
    """Kontroler: okno główne, nakładka, zasobnik, skróty i alerty w tle."""

    def __init__(self, settings, api):
        self.s = settings
        self.api = api
        self.main = None
        self.overlay = None
        self.tray = None
        self.hotkeys = None
        if bg.parse_hotkey(settings.get("hotkey")):
            bg.HOTKEY_LABEL[0] = bg.hotkey_label(settings["hotkey"])
        self.hidden = False
        self.overlay_on = False
        self._overlay_ready = False
        self.quitting = False
        self._told_tray = False

    # --- okno główne
    def can_hide(self):
        return bool(self.tray) and self.s.get("close_to_tray", True) and not self.quitting

    def main_hidden(self):
        hwnd = bg.find_window(APP_NAME)
        return not (hwnd and bg.user32.IsWindowVisible(hwnd) and not bg.user32.IsIconic(hwnd))

    def hide_main(self):
        self.hidden = True
        self.main.hide()
        if not self._told_tray and self.tray:
            self._told_tray = True
            self.tray.notify("Monitor Systemu działa w tle",
                             "Monitoruję dalej i powiadomię Cię o problemach. Kliknij ikonę w zasobniku, aby wrócić.")

    def show_main(self):
        self.hidden = False
        self.main.show()
        try:
            self.main.restore()
        except Exception:
            pass
        hwnd = bg.find_window(APP_NAME)
        if hwnd:
            bg.user32.SetForegroundWindow(hwnd)

    def on_closing(self):
        """Alt+F4 / zamknięcie z paska zadań - też chowamy do zasobnika."""
        self.api._remember_geometry()
        if self.can_hide():
            threading.Thread(target=self.hide_main, daemon=True).start()
            return False
        self.quit(destroy_main=False)
        return True

    def quit(self, destroy_main=True):
        if self.quitting and destroy_main:
            return
        self.quitting = True
        if self.tray:
            self.tray.stop()
        try:
            if self.overlay:
                self.overlay.destroy()
        except Exception:
            pass
        if destroy_main:
            try:
                self.main.destroy()
            except Exception:
                pass

    # --- nakładka
    def overlay_size(self):
        style = self.s.get("overlay_style", "panel")
        w, h = OVERLAY_SIZES.get(style, OVERLAY_SIZES["panel"])
        if fps_available():  # dodatkowa kolumna FPS
            w += px(52) if style == "panel" else px(64)
        return w, h

    def overlay_radius(self):
        return 999 if self.s.get("overlay_style") == "bar" else 14

    def overlay_xy(self):
        w, h = self.overlay_size()
        m = px(14)
        pos = self.s.get("overlay_pos", "tr")
        x = ORIGIN[0] + (m if pos[1] == "l" else WORK[0] - w - m)
        y = ORIGIN[1] + (m if pos[0] == "t" else WORK[1] - h - m)
        return x, y

    def place_overlay(self):
        if not self.overlay:
            return
        style = self.s.get("overlay_style", "panel")
        try:  # od razu przełącz układ strony, nie czekaj na kolejny odczyt
            self.overlay.evaluate_js(f"document.body.dataset.style={json.dumps(style)}")
        except Exception:
            pass
        self.overlay.resize(*self.overlay_size())
        self.overlay.move(*self.overlay_xy())
        if self.overlay_on:
            self.apply_overlay_shape()

    def apply_overlay_shape(self):
        """Zmiana rozmiaru okna dzieje się asynchronicznie, więc kształt ustawiamy kilka razy,
        aż okno faktycznie przyjmie nowy rozmiar."""
        def run():
            for delay in (0, 0.15, 0.35, 0.8, 1.5):
                time.sleep(delay)
                bg.make_overlay(OVERLAY_TITLE, True, self.s.get("overlay_opacity", 90) / 100, self.overlay_radius())
        threading.Thread(target=run, daemon=True).start()

    def set_overlay(self, on):
        if not self.overlay:
            return
        on = bool(on)
        self.overlay_on = on
        if self.s.get("overlay") != on:
            self.s["overlay"] = on
            save_settings(self.s)
        if on:
            self.overlay.resize(*self.overlay_size())
            self.overlay.move(*self.overlay_xy())
            # bez aktywacji okna - gra/aplikacja na pierwszym planie ma go nie tracić
            if not (self._overlay_ready and bg.show_no_activate(OVERLAY_TITLE, True)):
                prev = bg.foreground_window()
                self.overlay.show()  # pierwsze pokazanie tworzy okno (WinForms je aktywuje)
                self._overlay_ready = True
                bg.restore_foreground(prev)
            self.apply_overlay_shape()
            threading.Thread(target=self._keep_overlay_on_screen, daemon=True).start()
        else:
            if not (self._overlay_ready and bg.show_no_activate(OVERLAY_TITLE, False)):
                self.overlay.hide()
        if self.tray:
            self.tray.refresh()

    def _keep_overlay_on_screen(self):
        """Zabezpieczenie: nakładka poza ekranem (np. nietypowe skalowanie, odłączony monitor)
        wraca do lewego górnego rogu ekranu głównego."""
        time.sleep(1.0)
        if self.overlay_on and not bg.on_screen(OVERLAY_TITLE):
            self.overlay.move(ORIGIN[0] + px(14), ORIGIN[1] + px(14))
            self.apply_overlay_shape()

    def toggle_overlay(self):
        self.set_overlay(not self.overlay_on)

    # --- start po uruchomieniu GUI
    def started(self):
        try:
            self.tray = bg.Tray(resource("icon.ico"), APP_NAME, self.show_main, self.toggle_overlay,
                                lambda: self.overlay_on, lambda: self.api.quit())
            self.tray.start()
        except Exception as e:
            print("Zasobnik niedostępny:", e)
            self.tray = None
            if self.hidden:
                self.show_main()
        spec = self.s.get("hotkey") if bg.parse_hotkey(self.s.get("hotkey")) else DEFAULTS["hotkey"]
        bg.HOTKEY_LABEL[0] = bg.hotkey_label(spec)
        self.hotkeys = bg.HotKeys(spec, self.toggle_overlay)
        self.hotkeys.start()
        bg.BackgroundAlerts(core.sampler(), self.s, lambda t, m: self.tray and self.tray.notify(t, m),
                            self.main_hidden, lambda: hx.snapshot()["cpu"].get("temp")).start()
        time.sleep(0.8)
        self.set_overlay(bool(self.s.get("overlay")))  # okno nakładki bywa widoczne mimo hidden=True
        threading.Thread(target=self._watch_service, daemon=True).start()

    def _watch_service(self):
        """Moduł pomiarowy może wystartować po aplikacji - wtedy poszerzamy nakładkę o kolumnę FPS."""
        last = fps_available()
        while not self.quitting:
            time.sleep(5)
            now = fps_available()
            if now != last:
                last = now
                self.place_overlay()


def _webview2_ok():
    """Czy jest Microsoft Edge WebView2 Runtime (silnik okna). Bez niego pywebview przełączyłby się
    na stary silnik Internet Explorera, w którym interfejs się nie wyświetla."""
    if os.name != "nt":
        return True
    import winreg
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + key),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key),
                       (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + key)):
        try:
            v = winreg.QueryValueEx(winreg.OpenKey(hive, path), "pv")[0]
            if v and v != "0.0.0.0":
                return True
        except OSError:
            pass
    return False


def _enable_native_titlebar():
    """Pasek tytułu jak w zwykłym oknie: CSS app-region:drag + obsługa w WebView2 (od wersji SDK 1.0.2420).
    Windows sam przesuwa okno (płynnie, z przyciąganiem do krawędzi i dwuklikiem = maksymalizacja)."""
    try:
        from webview.platforms import edgechromium
    except Exception:
        return
    orig = edgechromium.EdgeChrome.on_webview_ready

    def on_ready(self, sender, args):
        try:  # przed wczytaniem strony - ustawienie działa od następnej nawigacji
            if args.IsSuccess:
                sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
        except Exception:
            pass  # starsze WebView2 - zostaje zapasowe przesuwanie z JS
        orig(self, sender, args)
    edgechromium.EdgeChrome.on_webview_ready = on_ready


def main():
    if not bg.ensure_single_instance(APP_NAME):
        return
    if not _webview2_ok():
        import ctypes
        import webbrowser
        ctypes.windll.user32.MessageBoxW(
            None, "Brakuje Microsoft Edge WebView2 Runtime - silnika, w którym działa okno aplikacji.\n"
                  "Otworzę stronę Microsoftu: pobierz \"Evergreen Bootstrapper\", zainstaluj i uruchom aplikację ponownie.\n\n"
                  "Microsoft Edge WebView2 Runtime is missing. Download the \"Evergreen Bootstrapper\" from the page "
                  "that opens, install it and start the app again.", APP_NAME, 0x30)
        webbrowser.open("https://developer.microsoft.com/microsoft-edge/webview2/")
        return
    _enable_native_titlebar()
    settings = load_settings()
    bg.set_lang(settings.get("lang", "auto"))
    core.sampler()       # start próbkowania zanim okno się pojawi
    ins.insights()       # analiza systemu w tle
    api = Api(settings)
    app = App(settings, api)
    api._app = app
    start_hidden = "--background" in sys.argv or settings.get("start_hidden")
    app.hidden = bool(start_hidden)
    kwargs = dict(width=settings["width"], height=settings["height"], min_size=WINDOW_MIN,
                  frameless=True, easy_drag=False, background_color="#07090f",
                  js_api=api, text_select=False, hidden=app.hidden)
    if settings["x"] is not None and settings["y"] is not None:
        kwargs.update(x=settings["x"], y=settings["y"])
    window = webview.create_window(APP_NAME, resource("ui", "index.html"), **kwargs)
    api._window = window
    app.main = window
    window.events.closing += app.on_closing
    ox, oy = app.overlay_xy()
    app.overlay = webview.create_window(OVERLAY_TITLE, resource("ui", "overlay.html"), js_api=OverlayApi(settings),
                                        width=app.overlay_size()[0], height=app.overlay_size()[1], x=ox, y=oy,
                                        frameless=True, easy_drag=False, on_top=True, hidden=True, focus=False, min_size=(8, 8),
                                        transparent=False, background_color="#0c1020", text_select=False,
                                        resizable=False)
    webview.start(app.started, gui="edgechromium", debug="--debug" in sys.argv, private_mode=True)


if __name__ == "__main__":
    main()
