# Monitor Systemu

Desktopowa aplikacja dla Windows do monitorowania komputera: procesor, karta graficzna, pamięć,
sieć, dyski, procesy, FPS w grach, temperatury i stan zdrowia dysków (SMART) — plus zalecenia
i kontrola zabezpieczeń. Interfejs po polsku, angielsku, niemiecku i hiszpańsku.

## Pobieranie i instalacja

1. Wejdź w **[Releases](../../releases/latest)** i pobierz `MonitorSystemu-<wersja>.zip`.
2. Rozpakuj ZIP (instalator nie zadziała z wnętrza archiwum).
3. Kliknij dwukrotnie **`Zainstaluj.cmd`** i zatwierdź okno Windows (UAC).

Program nie ma podpisu cyfrowego, więc Windows może pokazać okno „System Windows ochronił ten
komputer” → **Więcej informacji** → **Uruchom mimo to**.

Odinstalowanie: *Ustawienia → Aplikacje → Zainstalowane aplikacje → Monitor Systemu*.

## Wymagania

- Windows 10 lub 11, 64-bit
- WebView2 Runtime (wbudowany w Windows 11, prawie zawsze obecny w Windows 10)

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
