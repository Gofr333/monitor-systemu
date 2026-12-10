# Monitor Systemu

Desktopowa aplikacja dla Windows do monitorowania komputera: procesor, karta graficzna, pamięć,
sieć, dyski, procesy, FPS w grach, temperatury i stan zdrowia dysków (SMART) — plus zalecenia
i kontrola zabezpieczeń. Interfejs po polsku, angielsku, niemiecku i hiszpańsku.

## Pobieranie i instalacja

**[⬇ Pobierz najnowszą wersję](../../releases/latest)** — w sekcji *Assets* kliknij `MonitorSystemu-<wersja>.zip`.

| Krok | Co zrobić |
|---|---|
| 1 | **Rozpakuj cały ZIP**: prawy przycisk myszy → *Wyodrębnij wszystkie…* → *Wyodrębnij*. Instalator nie zadziała z wnętrza archiwum. |
| 2 | Wejdź do folderu **`MonitorSystemu-<wersja>`** i kliknij dwukrotnie **`Install.cmd`**. |
| 3 | Jeśli pojawi się okno *„System Windows ochronił ten komputer”* → **Więcej informacji** → **Uruchom mimo to** (program nie ma płatnego podpisu cyfrowego). |
| 4 | W oknie *Kontrola konta użytkownika* kliknij **Tak**. |
| 5 | Gotowe: aplikacja uruchomi się sama, skróty są w menu Start i na pulpicie. Folder i ZIP możesz usunąć. |

W paczce jest też `CZYTAJ-MNIE.txt` z tą samą instrukcją (po polsku i angielsku).

- **Aktualizacja** — pobierz nową wersję i zrób to samo; stara wersja zostanie zastąpiona, ustawienia zostają.
- **Odinstalowanie** — *Ustawienia Windows → Aplikacje → Zainstalowane aplikacje → Monitor Systemu → Odinstaluj*.
- **Nakładka w grze** — `Ctrl+Shift+F10` (skrót zmienisz w *Ustawienia → Nakładka na ekranie*).

**Po co uprawnienia administratora?** Tylko przy instalacji: program trafia do `Program Files`, a moduł
pomiarowy (temperatury, FPS, SMART) zostaje zarejestrowany jako zadanie systemowe. Samo okno aplikacji
działa potem ze zwykłymi uprawnieniami.

### Co jest w paczce

```
MonitorSystemu-<wersja>.zip
└─ MonitorSystemu-<wersja>\     ← wszystko w jednym folderze
   ├─ Install.cmd            ← uruchom to
   ├─ CZYTAJ-MNIE.txt        instrukcja instalacji
   ├─ install.ps1            instalator (wywoływany przez Install.cmd)
   ├─ MonitorSystemu\        pliki programu
   ├─ LICENSE
   └─ THIRD_PARTY_NOTICES.md
```

Instalator sam sprawdza, czy komputer spełnia wymagania (64-bitowy Windows 10 1809+ / 11, .NET Framework 4.7.2+),
a gdy brakuje **WebView2** (silnika okna — dotyczy głównie starszych Windows 10), pobiera go od Microsoftu
(po sprawdzeniu podpisu cyfrowego) i instaluje.

## Wymagania

- Windows 10 lub 11, 64-bit
- Windows 10 w wersji 1809 lub nowszej
- WebView2 Runtime (wbudowany w Windows 11; jeśli go brakuje, instalator doinstaluje go sam)

## Co działa na jakim sprzęcie

| Funkcja | Wymagania |
|---|---|
| CPU, RAM, sieć, dyski, procesy, zalecenia, nakładka | zawsze |
| Karta graficzna — obciążenie i VRAM | każda karta (NVIDIA, AMD, Intel) |
| Karta graficzna — temperatura, moc, wentylatory | NVIDIA, AMD i Intel przez moduł pomiarowy |
| FPS w grach | moduł pomiarowy (Intel PresentMon, każda karta) |
| Temperatura procesora | moduł pomiarowy + sterownik PawnIO (instaluje się automatycznie) |
| Pełny SMART dysków | moduł pomiarowy |

**Moduł pomiarowy** to mały proces w tle uruchamiany jako zadanie systemowe (konto SYSTEM) z folderu
Program Files. Tylko odczytuje czujniki i udostępnia wyniki przez potok tylko do odczytu — nie
przyjmuje żadnych poleceń. Okno aplikacji działa ze zwykłymi uprawnieniami.

## Prywatność

Wszystkie dane zostają na komputerze. Aplikacja nie łączy się z internetem, nie zamyka procesów,
nie usuwa plików i nie zmienia ustawień systemu — przyciski w zaleceniach otwierają tylko
wbudowane narzędzia Windows.

## Budowanie ze źródeł

```powershell
python -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Wynik: `release\MonitorSystemu-<wersja>.zip`. Do uruchomienia bez budowania: `python app.py`
(bez modułu pomiarowego — ten działa tylko w wersji zainstalowanej w Program Files).

## Licencja

Kod: [MIT](LICENSE). Komponenty zewnętrzne w `vendor/` mają własne licencje —
zobacz [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
