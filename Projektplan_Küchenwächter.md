# Projektplan „Küchenwächter“

**Version:** 1.0  
**Stand:** 17. Dezember 2026  
**Zielgruppe:** Projektbeteiligte ohne vorherige Projektkenntnis  
**Umfang der ersten Ausbaustufe:** Ein Haushaltsgerät, ein Shelly Plug S, ein Raspberry Pi und eine Bluetooth-Musikbox

## 1. Worum geht es?

In einer Küche soll erkannt werden, ob ein angeschlossenes Gerät wie eine Kaffeemaschine oder ein Geschirrspüler eingeschaltet ist. Dazu misst ein **Shelly Plug S** die aktuelle elektrische Leistungsaufnahme in Watt.

Ein **Raspberry Pi** fragt diesen Messwert regelmäßig lokal ab. Liegt die Leistung kontinuierlich mindestens **60 Sekunden** über einem einstellbaren Schwellenwert, spielt der Pi eine Audiodatei auf einer per **Bluetooth verbundenen Musikbox** ab.

Die Lösung funktioniert in der ersten Ausbaustufe **ohne Internet, ohne Cloud und ohne vorhandenen WLAN-Router**. Der Shelly stellt dafür sein eigenes lokales WLAN bereit.

### Beispiel

- Die Kaffeemaschine benötigt im Standby 0,5 W.
- Während des Brühens benötigt sie deutlich mehr als 10 W.
- Der Schwellenwert wird auf 10 W eingestellt.
- Liegt der Messwert durchgehend 60 Sekunden bei mindestens 10 W, ertönt einmal ein Alarm.
- War die Maschine anschließend mindestens 30 Sekunden unter dem Schwellenwert, wird die Alarmbereitschaft zurückgesetzt.

Die konkreten Werte sind nur Beispiele und müssen mit dem tatsächlichen Gerät kalibriert werden.

## 2. Ziele und Nichtziele

### Ziele der ersten Ausbaustufe

- Lokale Leistungsmessung über einen Shelly Plug S
- Abruf des Messwerts etwa alle zwei Sekunden
- Erkennung einer durchgehenden Überschreitung des Schwellenwerts
- Alarm nach 60 Sekunden über eine Bluetooth-Musikbox
- Nur ein Alarm pro Betriebsphase
- Keine Fehlalarme allein aufgrund kurzer Netzwerkstörungen
- Automatischer Start nach einem Neustart des Raspberry Pi
- Betrieb ohne Shelly-Cloud und ohne Internetverbindung

### Bewusst nicht enthalten

- Keine Fernsteuerung oder Benachrichtigung über das Internet im ursprünglichen Basisbetrieb; inzwischen ist ein optionaler, benutzerbeschränkter Telegram-Bot als Erweiterung vorhanden
- Keine automatische Abschaltung des Haushaltsgeräts
- Keine Erkennung der konkreten Geräteart aus einem Stromprofil
- Keine gleichzeitige Überwachung mehrerer Shellys in der ersten Ausbaustufe
- Keine Garantie, dass Stromverbrauch und tatsächliche Gerätefunktion immer übereinstimmen

## 3. Wichtige technische Annahmen

1. Der verwendete Shelly Plug S unterstützt Leistungsmessung.
2. Der Raspberry Pi kann sich mit dem Access Point des Shelly verbinden.
3. Die Bluetooth-Musikbox kann mit Raspberry Pi OS als Audioausgabe verwendet werden.
4. Die zulässige Last des Shelly wird vor dem Anschluss anhand von Geräteaufdruck und Dokumentation geprüft.
5. Das Haushaltsgerät bleibt elektrisch eingeschaltet; der Shelly dient ausschließlich der Messung.
6. Die erste Ausbaustufe überwacht genau eine Steckdose beziehungsweise einen Shelly.

### Warum kein Pico 2 W als Standardlösung?

Ein Pico 2 W könnte die Messwerte abrufen und auswerten. Für die unkomplizierte Wiedergabe auf einer üblichen Bluetooth-Musikbox ist ein Raspberry Pi mit Raspberry Pi OS jedoch besser geeignet, weil Betriebssystem, Bluetooth-Audio, Audioplayer und Autostart bereits darauf aufbauen können.

## 4. Architektur

```text
┌──────────────────────┐
│ Kaffeemaschine oder  │
│ Geschirrspüler       │
└──────────┬───────────┘
           │ Netzspannung
           ▼
┌──────────────────────┐
│ Shelly Plug S        │
│ - Leistungsmessung   │
│ - lokaler WLAN-AP    │
└──────────┬───────────┘
           │ WLAN, HTTP, keine Cloud
           ▼
┌──────────────────────┐
│ Raspberry Pi         │
│ - Messwerte abrufen  │
│ - Zeitlogik          │
│ - Fehlerbehandlung   │
│ - Audiodatei starten │
└──────────┬───────────┘
           │ Bluetooth-Audio
           ▼
┌──────────────────────┐
│ Bluetooth-Musikbox   │
│ - Alarmton           │
└──────────────────────┘
```

Der Standard-Access-Point eines Shelly ist im Auslieferungszustand üblicherweise unter `192.168.33.1` erreichbar. Der genaue WLAN-Name wird auf dem Raspberry Pi vor der Verbindung ausgelesen.

## 5. Benötigte Materialien und Software

### Hardware

| Komponente | Anzahl | Bemerkung |
|---|---:|---|
| Shelly Plug S mit Leistungsmessung | 1 | Pro getrennt überwachter Steckdose einer |
| Raspberry Pi Zero 2 W, Pi 4 oder Pi 5 | 1 | Ein vorhandener vergleichbarer Pi kann ebenfalls geeignet sein |
| Passendes Netzteil | 1 | Ausreichend dimensioniert |
| microSD-Karte | 1 | Empfohlen: mindestens 16 GB |
| Bluetooth-Musikbox | 1 | Mit Kopplungsmodus und eigener Stromversorgung |
| Zu überwachendes Haushaltsgerät | 1 | Anschlusswerte vorher prüfen |
| Temporärer Internetzugang oder Ethernet | nach Bedarf | Für Betriebssystem- und Paketinstallation |
| Audiodateien | beliebig | WAV, MP3, AAC, OGG, FLAC u. a. im Verzeichnis `audio/alarm/` |

### Software

- Raspberry Pi OS, vorzugsweise zunächst die Desktop-Variante
- Raspberry Pi Imager zur Installation
- NetworkManager beziehungsweise `nmcli` für WLAN
- `bluetoothctl` für die Bluetooth-Kopplung
- PipeWire/PulseAudio-Werkzeuge für die Audioausgabe
- Python 3
- `mpv` oder `aplay` aus `alsa-utils` für die Audiowiedergabe
- Optional: `curl` für manuelle API-Tests
- Optional für ein LCD 20x4 mit I²C-Adapter: `i2c-tools` und `python3-smbus`

Der Basisbetrieb des Python-Programms verwendet ausschließlich die Python-Standardbibliothek. Für die optionale LCD-Ansteuerung wird das Raspberry-Pi-Systempaket `python3-smbus` verwendet. Ein virtuelles Python-Environment oder zusätzliche pip-Pakete sind nicht erforderlich.

## 6. Rollen und parallele Arbeiten

Die Rollen können bei einem kleinen Team auch von derselben Person übernommen werden.

| Rolle | Verantwortung | Ergebnis |
|---|---|---|
| Hardware und Sicherheit | Steckdosen, Anschlusswerte und Aufbau prüfen | Freigegebener, beschrifteter Aufbau |
| Netzwerk und Linux | Raspberry Pi OS, WLAN und Shelly-API einrichten | Messwert per Befehl abrufbar |
| Audio | Musikbox koppeln und Standardausgang festlegen | Testton hörbar |
| Software | Konfiguration, Programm und Tests einrichten | Alarm nach definierter Laufzeit |
| Test und Dokumentation | Kalibrierung und Abnahme durchführen | Ausgefülltes Testprotokoll |

## 7. Arbeitspakete und Reihenfolge

Die Zeitangaben sind Richtwerte für einen ersten Aufbau und keine Zusagen.

| Nr. | Arbeitspaket | Abhängigkeit | Richtwert | Fertigstellungskriterium |
|---|---|---|---:|---|
| 1 | Gerät, Shelly und Steckdose prüfen | Keine | 30 min | Last und Aufbau sind geeignet |
| 2 | Standby- und Betriebsverbrauch messen | 1 | 30–60 min | Schwellenwert dokumentiert |
| 3 | Raspberry Pi OS und `mpv` installieren | Keine | 45–90 min | Pi startet und Audioplayer ist vorhanden |
| 4 | Pi mit Shelly-WLAN verbinden | 1, 3 | 20–40 min | API liefert Wattwerte |
| 5 | Bluetooth-Musikbox einrichten | 3 | 20–45 min | Testdatei ist hörbar |
| 6 | Python-Programm und Konfiguration anlegen | 4, 5 | 30 min | Programm startet ohne Fehlermeldung |
| 7 | Automatisierte Logiktests ausführen | 6 | 15 min | Alle Tests bestehen |
| 8 | Praxistest und Kalibrierung | 2, 6, 7 | 45–90 min | Alarmverhalten entspricht der Testmatrix |
| 9 | Autostart und Neustarttest | 8 | 30–45 min | Betrieb funktioniert nach Neustart |
| 10 | Übergabe und Dokumentation | 9 | 20 min | Zugangsdaten und Parameter sind abgelegt |

**Realistische Gesamtgrößenordnung:** Etwa ein Arbeitstag für einen ersten Prototyp, zusätzliche Zeit für die Beobachtung eines vollständigen Geschirrspülerprogramms.

## 8. Schritt-für-Schritt-Umsetzung

### 8.1 Sicherheits- und Lastprüfung

- Den Typ und die zulässige Last des konkreten Shelly-Modells anhand des Geräteaufdrucks und der Herstellerdokumentation prüfen.
- Die Anschlussleistung des Haushaltsgeräts prüfen.
- Keine beschädigten Stecker, Kabel oder Steckdosen verwenden.
- Keine Mehrfachsteckdosen-Ketten aufbauen.
- Den Shelly nicht öffnen oder die Hausinstallation verändern.
- Keine automatische Abschaltung des Geschirrspülers oder anderer Geräte durch dieses Projekt einrichten.

### 8.2 Shelly und Haushaltsgerät anschließen

1. Shelly in eine geeignete Steckdose stecken.
2. Das Haushaltsgerät in den Shelly stecken.
3. Den Shelly-Ausgang für die Messung eingeschaltet lassen.
4. Den vom Shelly bereitgestellten WLAN-Namen notieren.

### 8.3 Raspberry Pi vorbereiten

1. Mit dem Raspberry Pi Imager Raspberry Pi OS installieren.
2. Benutzerkonto, Zeitzone und Tastatur einrichten.
3. System aktualisieren und Audioplayer installieren, solange Internet verfügbar ist:

```bash
sudo apt update
sudo apt full-upgrade
sudo apt install mpv alsa-utils curl
sudo reboot
```

4. Einen eigenen Alarmton als WAV- oder MP3-Datei bereitlegen. Für den ersten Test reicht eine kurze, gut hörbare Datei.

### 8.4 Verbindung zum Shelly herstellen

Verfügbare WLAN-Netze anzeigen:

```bash
sudo nmcli device wifi list
```

Mit einem offenen Shelly-Netzwerk verbinden:

```bash
sudo nmcli device wifi connect "SHELLY-WLAN-NAME"
```

Falls zuvor ein Passwort für den Shelly-Access-Point gesetzt wurde:

```bash
sudo nmcli device wifi connect "SHELLY-WLAN-NAME" password "PASSWORT"
```

Verbindung prüfen:

```bash
ping -c 3 192.168.33.1
```

Die Meldung, dass dieses WLAN keinen Internetzugang besitzt, ist im Zielbetrieb normal. Die automatische Verbindung mit diesem Netzwerk sollte aktiviert bleiben.

### 8.5 Shelly-API manuell testen

Klassischer Shelly Plug S:

```bash
curl -s http://192.168.33.1/status | python3 -m json.tool
```

Der relevante Wert befindet sich typischerweise unter:

```text
meters[0].power
```

Shelly Plug S Gen2 oder Gen3:

```bash
curl -s "http://192.168.33.1/rpc/Switch.GetStatus?id=0" | python3 -m json.tool
```

Hier ist der relevante Wert:

```text
apower
```

Das mitgelieferte Python-Programm erkennt beim Start automatisch, welche der beiden API-Formen antwortet.

### 8.6 Bluetooth-Musikbox koppeln

Die Musikbox einschalten und in ihren Kopplungsmodus versetzen. Danach am Raspberry Pi:

```bash
bluetoothctl
```

In der Bluetooth-Konsole:

```text
power on
agent on
default-agent
scan on
pair AA:BB:CC:DD:EE:FF
trust AA:BB:CC:DD:EE:FF
connect AA:BB:CC:DD:EE:FF
scan off
quit
```

`AA:BB:CC:DD:EE:FF` durch die tatsächlich angezeigte Adresse ersetzen. Das `trust` erleichtert die spätere automatische Wiederverbindung.

Audioausgänge anzeigen:

```bash
pactl list sinks short
```

Bluetooth-Ausgang als Standard festlegen:

```bash
pactl set-default-sink "NAME_DES_BLUETOOTH_AUSGANGS"
```

Testwiedergabe:

```bash
mpv /PFAD/ZUR/audio/alarm/alarm.wav
```

Erst fortfahren, wenn der Ton tatsächlich über die Musikbox hörbar ist.

## 9. Konfiguration und Programm

### 9.1 Projektverzeichnis anlegen

```bash
mkdir -p "$HOME/kuechenwaechter"
cd "$HOME/kuechenwaechter"
```

Dort die folgenden Dateien anlegen:

```text
kuechenwaechter.py
config.json
audio/alarm/alarm.wav
test_kuechenwaechter.py
```

### 9.2 Datei `config.json`

```json
{
  "shelly_url": "http://192.168.33.1",
  "schwellenwert_watt": 10.0,
  "alarm_nach_sekunden": 60,
  "aus_reset_sekunden": 30,
  "abfrageintervall_sekunden": 2,
  "alarm_datei": "audio/alarm"
}
```

| Parameter | Bedeutung |
|---|---|
| `shelly_url` | Lokale Adresse des Shelly |
| `schwellenwert_watt` | Ab dieser Leistung gilt das Gerät als aktiv |
| `alarm_nach_sekunden` | Erforderliche durchgehende Aktivzeit bis zum Alarm |
| `aus_reset_sekunden` | Erforderliche Zeit unter dem Schwellenwert für einen neuen Alarmzyklus |
| `abfrageintervall_sekunden` | Wartezeit zwischen zwei Messungen |
| `alarm_datei` | Relativer oder absoluter Pfad zum Alarmverzeichnis oder zu einer einzelnen Audiodatei |

### 9.3 Datei `kuechenwaechter.py`

Das folgende Programm ist vollständig und kann direkt übernommen werden.

```python
#!/usr/bin/env python3
"""Kuechenwaechter: Shelly-Leistung lokal ueberwachen und Alarm abspielen."""

import json
import random
import shutil
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.error import URLError


BASISVERZEICHNIS = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Konfiguration:
    shelly_url: str = "http://192.168.33.1"
    schwellenwert_watt: float = 10.0
    alarm_nach_sekunden: float = 60.0
    aus_reset_sekunden: float = 30.0
    abfrageintervall_sekunden: float = 2.0
    alarm_datei: str = "audio/alarm"

    @classmethod
    def laden(cls, pfad: Path):
        with pfad.open(encoding="utf-8") as datei:
            return cls(**json.load(datei))


class Messfehler(RuntimeError):
    """Der aktuelle Leistungswert konnte nicht gelesen werden."""


class Shelly:
    def __init__(self, basis_url: str):
        self.basis_url = basis_url.rstrip("/")
        self.api_generation = None

    def _json_lesen(self, pfad: str):
        try:
            with urllib.request.urlopen(
                self.basis_url + pfad,
                timeout=3,
            ) as antwort:
                return json.load(antwort)
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as fehler:
            raise Messfehler(str(fehler)) from fehler

    def _lese_gen1(self):
        daten = self._json_lesen("/status")
        try:
            return float(daten["meters"][0]["power"])
        except (KeyError, IndexError, TypeError, ValueError) as fehler:
            raise Messfehler("Ungueltige Gen1-Antwort") from fehler

    def _lese_gen2_3(self):
        daten = self._json_lesen("/rpc/Switch.GetStatus?id=0")
        try:
            return float(daten["apower"])
        except (KeyError, TypeError, ValueError) as fehler:
            raise Messfehler("Ungueltige Gen2/Gen3-Antwort") from fehler

    def lese_leistung(self):
        """Liest Watt und erkennt die API-Generation beim ersten Aufruf."""
        if self.api_generation == 1:
            return self._lese_gen1()
        if self.api_generation in (2, 3):
            return self._lese_gen2_3()

        try:
            leistung = self._lese_gen1()
            self.api_generation = 1
            return leistung
        except Messfehler:
            leistung = self._lese_gen2_3()
            self.api_generation = 2
            return leistung


class AlarmLogik:
    def __init__(self, konfiguration: Konfiguration):
        self.konfiguration = konfiguration
        self.ueber_schwelle_seit = None
        self.unter_schwelle_seit = None
        self.alarm_bereits_ausgeloest = False

    def bei_messfehler(self):
        # Nicht beobachtete Zeit darf nicht als Geraetelaufzeit zaehlen.
        self.ueber_schwelle_seit = None
        self.unter_schwelle_seit = None

    def aktualisieren(self, leistung_watt: float, jetzt: float):
        """Gibt genau dann True zurueck, wenn jetzt ein Alarm starten soll."""
        cfg = self.konfiguration

        if leistung_watt >= cfg.schwellenwert_watt:
            self.unter_schwelle_seit = None

            if self.ueber_schwelle_seit is None:
                self.ueber_schwelle_seit = jetzt

            dauer = jetzt - self.ueber_schwelle_seit
            if (
                not self.alarm_bereits_ausgeloest
                and dauer >= cfg.alarm_nach_sekunden
            ):
                self.alarm_bereits_ausgeloest = True
                return True

            return False

        self.ueber_schwelle_seit = None
        if self.unter_schwelle_seit is None:
            self.unter_schwelle_seit = jetzt

        aus_dauer = jetzt - self.unter_schwelle_seit
        if (
            self.alarm_bereits_ausgeloest
            and aus_dauer >= cfg.aus_reset_sekunden
        ):
            self.alarm_bereits_ausgeloest = False

        return False


def alarm_abspielen(datei: Path):
    subprocess.Popen(
        ["mpv", "--no-terminal", "--really-quiet", str(datei)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main():
    cfg = Konfiguration.laden(BASISVERZEICHNIS / "config.json")
    alarm_datei = Path(cfg.alarm_datei).expanduser()
    if not alarm_datei.is_absolute():
        alarm_datei = BASISVERZEICHNIS / alarm_datei

    if shutil.which("mpv") is None:
        raise SystemExit("mpv fehlt. Installation: sudo apt install mpv")
    alarm_dateien = (
        sorted(alarm_datei.glob("*.wav"))
        if alarm_datei.is_dir()
        else [alarm_datei]
    )
    if not alarm_dateien or not all(datei.is_file() for datei in alarm_dateien):
        raise SystemExit(f"Alarmdateien fehlen: {alarm_datei}")

    shelly = Shelly(cfg.shelly_url)
    logik = AlarmLogik(cfg)
    print("Kuechenwaechter gestartet. Beenden mit Strg+C.", flush=True)

    while True:
        try:
            leistung = shelly.lese_leistung()
            print(f"Leistung: {leistung:.1f} W", flush=True)

            if logik.aktualisieren(leistung, time.monotonic()):
                print(
                    f"Alarm: Schwellenwert seit {cfg.alarm_nach_sekunden:g} "
                    "Sekunden erreicht.",
                    flush=True,
                )
                alarm_abspielen(random.choice(alarm_dateien))

        except Messfehler as fehler:
            logik.bei_messfehler()
            print(f"Messfehler: {fehler}", flush=True)

        time.sleep(cfg.abfrageintervall_sekunden)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nKuechenwaechter beendet.")
```

### 9.4 Funktionsweise des Codes

- `Shelly` liest die lokale API und speichert nach dem ersten erfolgreichen Aufruf die erkannte API-Generation.
- `AlarmLogik` enthält keine Netzwerk- oder Audioabhängigkeiten und kann deshalb separat getestet werden.
- Ein Unterschreiten des Schwellenwerts startet die 60-Sekunden-Frist neu.
- Ein Messfehler startet die Zeitmessung ebenfalls neu. Nicht beobachtete Zeit wird nicht als Gerätelaufzeit gewertet.
- Nach einem Alarm wird kein weiterer Alarm ausgelöst, solange dieselbe Betriebsphase andauert.
- Erst eine ausreichend lange Unterschreitung des Schwellenwerts setzt die Alarmbereitschaft zurück.
- `time.monotonic()` wird für Zeitdauern verwendet, damit eine veränderte Systemzeit die Fristen nicht verfälscht.

## 10. Automatisierte Tests

### 10.1 Datei `test_kuechenwaechter.py`

```python
import unittest

from kuechenwaechter import AlarmLogik, Konfiguration


class AlarmLogikTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Konfiguration(
            schwellenwert_watt=10,
            alarm_nach_sekunden=60,
            aus_reset_sekunden=30,
        )
        self.logik = AlarmLogik(self.cfg)

    def test_kein_alarm_vor_60_sekunden(self):
        self.assertFalse(self.logik.aktualisieren(50, 0))
        self.assertFalse(self.logik.aktualisieren(50, 59.9))

    def test_alarm_bei_60_sekunden(self):
        self.logik.aktualisieren(50, 0)
        self.assertTrue(self.logik.aktualisieren(50, 60))

    def test_nur_ein_alarm_pro_betriebsphase(self):
        self.logik.aktualisieren(50, 0)
        self.assertTrue(self.logik.aktualisieren(50, 60))
        self.assertFalse(self.logik.aktualisieren(50, 120))

    def test_unterschreiten_startet_timer_neu(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 30)
        self.logik.aktualisieren(0, 31)
        self.logik.aktualisieren(50, 32)
        self.assertFalse(self.logik.aktualisieren(50, 91))
        self.assertTrue(self.logik.aktualisieren(50, 92))

    def test_reset_nach_aus_phase_ermoeglicht_neuen_alarm(self):
        self.logik.aktualisieren(50, 0)
        self.assertTrue(self.logik.aktualisieren(50, 60))
        self.logik.aktualisieren(0, 61)
        self.logik.aktualisieren(0, 91)
        self.logik.aktualisieren(50, 100)
        self.assertTrue(self.logik.aktualisieren(50, 160))

    def test_messfehler_setzt_laufzeit_zurueck(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 30)
        self.logik.bei_messfehler()
        self.logik.aktualisieren(50, 40)
        self.assertFalse(self.logik.aktualisieren(50, 99))
        self.assertTrue(self.logik.aktualisieren(50, 100))


if __name__ == "__main__":
    unittest.main()
```

### 10.2 Tests ausführen

```bash
cd "$HOME/kuechenwaechter"
python3 -m unittest -v test_kuechenwaechter.py
```

Erwartetes Ergebnis:

```text
Ran 6 tests
OK
```

Diese sechs Tests prüfen insbesondere die Zeitgrenze, den Neustart nach Lastabfall, die einmalige Alarmauslösung, den Reset und das Verhalten bei Messfehlern.

## 11. Manueller Start

```bash
cd "$HOME/kuechenwaechter"
python3 kuechenwaechter.py
```

Beispielausgabe:

```text
Kuechenwaechter gestartet. Beenden mit Strg+C.
Leistung: 0.4 W
Leistung: 0.4 W
Leistung: 920.0 W
Leistung: 880.0 W
Alarm: Schwellenwert seit 60 Sekunden erreicht.
```

Für den ersten Test müssen nicht 60 Sekunden gewartet werden. Vorübergehend kann `alarm_nach_sekunden` auf `10` gesetzt werden. Anschließend den Wert wieder auf `60` setzen.

## 12. Kalibrierung am realen Gerät

Der Schwellenwert darf nicht allein auf Vermutungen beruhen.

### Vorgehen

1. Gerät ausschalten beziehungsweise in seinen üblichen Standby-Zustand versetzen.
2. Messwerte mindestens zwei Minuten beobachten und den höchsten Standby-Wert notieren.
3. Gerät in den gewünschten Betriebszustand versetzen.
4. Messwerte über einen repräsentativen Zeitraum beobachten.
5. Den niedrigsten Leistungswert notieren, der noch als „aktiv“ gelten soll.
6. Einen Schwellenwert zwischen Standby und aktivem Betrieb wählen.
7. Das Verhalten mit der Testmatrix aus Abschnitt 14 prüfen.

### Beispielwerte als Ausgangspunkt

| Gerät | Schwellenwert | Aus-Reset | Besonderheit |
|---|---:|---:|---|
| Kaffeemaschine | Nach Messung, beispielsweise 10 W | 30 s | Häufig deutlicher Unterschied zwischen Standby und Brühen |
| Geschirrspüler | Nach Messung, gegebenenfalls niedriger | 180–300 s | Verbrauch kann während des Programms stark schwanken |
| Sonstiges Küchengerät | Nach Messung | Nach Messung | Mehrere Betriebsarten können unterschiedliche Schwellen erfordern |

Beim Geschirrspüler kann ein Programm zwischen Heizung, Pumpe und Pause wechseln. Wenn der Schwellenwert zu hoch ist, erkennt das Programm trotz laufendem Spülgang immer wieder „aus“. Dann muss der Schwellenwert gesenkt, der Aus-Reset verlängert oder die Anforderung fachlich präzisiert werden.

## 13. Automatischer Start nach Neustart

Die folgende Variante verwendet einen **systemd-Benutzerdienst**. Das ist für den Zugriff auf die Audioumgebung des angemeldeten Benutzers meist geeigneter als ein globaler Systemdienst.

### 13.1 Dienstdatei anlegen

```bash
mkdir -p "$HOME/.config/systemd/user"
nano "$HOME/.config/systemd/user/kuechenwaechter.service"
```

Inhalt:

```ini
[Unit]
Description=Kuechenwaechter
After=bluetooth.target

[Service]
Type=simple
WorkingDirectory=%h/kuechenwaechter
ExecStart=/usr/bin/python3 %h/kuechenwaechter/kuechenwaechter.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

### 13.2 Dienst aktivieren

```bash
systemctl --user daemon-reload
systemctl --user enable --now kuechenwaechter.service
sudo loginctl enable-linger "$USER"
```

`enable-linger` sorgt dafür, dass die Benutzerdienste auch ohne interaktive Anmeldung laufen können.

### 13.3 Status und Protokoll prüfen

```bash
systemctl --user status kuechenwaechter.service
journalctl --user -u kuechenwaechter.service -f
```

### 13.4 Neustarttest

1. Musikbox einschalten.
2. Raspberry Pi neu starten:

   ```bash
   sudo reboot
   ```

3. Prüfen, ob der Pi automatisch wieder mit dem Shelly verbunden ist.
4. Prüfen, ob die Musikbox automatisch verbunden und als Audioausgang ausgewählt ist.
5. Prüfen, ob der Dienst Messwerte protokolliert.
6. Einen kontrollierten Alarmtest durchführen.

## 14. Abnahme und Testmatrix

Jeder Test sollte mit Datum, verwendeter Konfiguration und Ergebnis dokumentiert werden.

| Nr. | Ausgangslage und Aktion | Erwartetes Ergebnis |
|---|---|---|
| 1 | Leistung bleibt zwei Minuten unter dem Schwellenwert | Kein Alarm |
| 2 | Leistung liegt 59 Sekunden über dem Schwellenwert | Noch kein Alarm |
| 3 | Leistung erreicht 60 Sekunden über dem Schwellenwert | Genau ein Alarm |
| 4 | Leistung bleibt nach dem Alarm weiterhin hoch | Kein wiederholter Alarm |
| 5 | Last fällt nach 30 Sekunden kurz unter den Schwellenwert und steigt wieder | 60-Sekunden-Frist beginnt neu |
| 6 | Nach einem Alarm bleibt die Leistung mindestens `aus_reset_sekunden` niedrig | Alarmbereitschaft wird zurückgesetzt |
| 7 | Nach dem Reset läuft das Gerät erneut 60 Sekunden | Erneut genau ein Alarm |
| 8 | Shelly ist vorübergehend nicht erreichbar | Messfehler wird protokolliert; keine unbeobachtete Zeit zählt |
| 9 | Musikbox ist vor dem Test verbunden | Alarm ist hörbar |
| 10 | Raspberry Pi wird neu gestartet | WLAN, Dienst und Audio funktionieren erneut |
| 11 | Internetzugang wird getrennt | Lokale Messung und Alarm funktionieren weiterhin |
| 12 | Shelly-Ausgang bleibt eingeschaltet | Keine unbeabsichtigte Abschaltung des Geräts |

### Definition of Done

Die erste Ausbaustufe gilt als fertig, wenn:

- alle sechs automatisierten Tests bestehen,
- alle zwölf Praxistests dokumentiert und bestanden sind,
- die Anlage ohne Internet funktioniert,
- nach einem Neustart keine manuelle Einrichtung nötig ist,
- Schwellenwert und Reset-Zeit am realen Gerät kalibriert wurden,
- die Lastprüfung dokumentiert ist,
- verantwortliche Personen wissen, wie Protokolle angezeigt und Parameter geändert werden.

## 15. Fehlerbehebung

| Symptom | Wahrscheinliche Ursache | Vorgehen |
|---|---|---|
| Shelly-WLAN wird nicht angezeigt | Access Point deaktiviert oder Shelly nicht versorgt | Stromversorgung und Shelly-Einstellungen prüfen; gegebenenfalls Herstelleranleitung für den jeweiligen Modelltyp nutzen |
| `ping` schlägt fehl | Pi ist mit einem anderen WLAN verbunden | `nmcli device status` prüfen und Verbindung zum Shelly herstellen |
| Keine Wattwerte in der API | Falsche API-Generation oder anderer Modelltyp | Beide dokumentierten API-Aufrufe testen und Gerätetyp prüfen |
| Programm meldet dauerhaft Messfehler | WLAN-Verbindung oder Shelly-Adresse falsch | `ping` und manuelle `curl`-Tests wiederholen |
| Bluetooth-Kopplung schlägt fehl | Musikbox nicht im Kopplungsmodus oder bereits anderweitig verbunden | Andere Verbindungen trennen, Kopplungsmodus aktivieren, Vorgang wiederholen |
| Musikbox verbunden, aber kein Ton | Falscher Standard-Audioausgang | `pactl list sinks short` und `pactl set-default-sink ...` prüfen |
| `mpv` nicht gefunden | Paket fehlt | `sudo apt install mpv` bei verfügbarer Paketquelle installieren |
| Audiodatei fehlt | Dateiname oder Ablageort falsch | Audiodateien nach `audio/alarm/` legen oder `alarm_datei` anpassen |
| Alarm kommt zu früh oder zu spät | Schwellenwert beziehungsweise Zeitkonfiguration ungeeignet | Messwerte beobachten und Konfiguration kalibrieren |
| Geschirrspüler löst mehrfach Alarm aus | Programmpausen werden als Ausschalten gewertet | `aus_reset_sekunden` erhöhen und Schwellenwert prüfen |
| Kein Alarm trotz laufendem Gerät | Verbrauch liegt unter dem Schwellenwert oder Frist wird durch Lastabfall neu gestartet | Laufende Protokollwerte prüfen und Schwelle anpassen |
| Nach Neustart kein automatischer Betrieb | WLAN, Bluetooth oder Benutzerdienst startet nicht automatisch | Die drei Punkte einzeln prüfen; Dienststatus und Journal auslesen |
| Ton bleibt nach Neustart stumm | Musikbox nicht verbunden oder nicht als Standardausgang aktiv | Verbindung und Audioausgang erneut prüfen und als separaten Fehler behandeln |

## 16. Betrieb und Wartung

- Konfigurationsänderungen vorher sichern.
- Nach jeder Änderung automatisierte Tests und einen kurzen Praxistest durchführen.
- Musikbox und Raspberry Pi dauerhaft ausreichend mit Strom versorgen.
- Gelegentlich prüfen, ob die Musikbox noch automatisch verbunden wird.
- Keine Shelly-Cloud oder Portweiterleitung für diese lokale Lösung aktivieren.
- Standardpasswörter des Raspberry Pi ändern und den lokalen Zugriff auf vertrauenswürdige Personen beschränken.
- Für den Shelly-Access-Point nach Möglichkeit ein eigenes, sicheres Passwort setzen und dieses in der WLAN-Verbindung hinterlegen.
- Geräte-, Software- und Konfigurationsstände bei der Übergabe notieren.

## 17. Erweiterung auf mehrere Geräte

Mit einem einzigen WLAN-Adapter kann sich der Raspberry Pi normalerweise nur mit einem Access Point gleichzeitig verbinden. Mehrere Shellys, die jeweils ihr eigenes isoliertes WLAN aufspannen, sind deshalb **keine sinnvolle Standardarchitektur**.

Für mehrere Geräte wird empfohlen:

```text
Shelly 1 ─┐
Shelly 2 ─┼─ lokaler WLAN-Router ohne Internet ─ Raspberry Pi ─ Bluetooth-Musikbox
Shelly 3 ─┘
```

Ein preiswerter lokaler Router oder Access Point ist dafür ausreichend. Ein Internetanschluss ist weiterhin nicht erforderlich. Alle Shellys und der Raspberry Pi verbinden sich mit demselben lokalen Netzwerk. Anschließend wird das Programm um eine Geräteliste und eine eigene AlarmLogik-Instanz je Gerät erweitert.

Diese Erweiterung ist ein eigenes Arbeitspaket und nicht Bestandteil der ersten Ausbaustufe.

## 18. Sinnvolle spätere Erweiterungen

- Wiederholter Alarm alle 60 Sekunden, solange das Gerät aktiv bleibt
- Unterschiedliche Alarmtöne je Gerät
- Stummschaltung oder Quittierung über einen Taster
- Protokollierung der Messwerte als CSV-Datei
- Tägliche oder wöchentliche Zusammenfassung
- Optische Statusanzeige über eine LED
- Watchdog und Benachrichtigung bei dauerhaft fehlenden Messwerten
- Zentrales lokales Webinterface bei mehreren Geräten

Jede Erweiterung sollte separat getestet werden, insbesondere wenn sie das bestehende Alarm- oder Resetverhalten verändert.

## 19. Kurzanleitung für die Übergabe

Nach erfolgreicher Einrichtung genügt für den Normalbetrieb:

1. Shelly, Raspberry Pi und Musikbox mit Strom versorgen.
2. Musikbox einschalten.
3. Warten, bis der Pi mit Shelly und Musikbox verbunden ist.
4. Das Programm arbeitet automatisch im Hintergrund.
5. Nach 60 Sekunden durchgehender Leistung über dem kalibrierten Schwellenwert ertönt einmal der Alarm.
6. Nach der konfigurierten Aus-Zeit ist ein neuer Alarmzyklus möglich.

Parameter ändern:

```bash
nano "$HOME/kuechenwaechter/config.json"
systemctl --user restart kuechenwaechter.service
```

Protokoll ansehen:

```bash
journalctl --user -u kuechenwaechter.service -f
```

## 20. Technische Referenzen

- Shelly Gen1 API-Dokumentation: <https://shelly-api-docs.shelly.cloud/gen1/>
- Shelly Gen2/Gen3 API-Dokumentation: <https://shelly-api-docs.shelly.cloud/gen2/>
- Raspberry Pi Dokumentation: <https://www.raspberrypi.com/documentation/computers/>
- Raspberry Pi Konfiguration einschließlich Bluetooth-Audio: <https://www.raspberrypi.com/documentation/computers/configuration.html>

Die genauen Eigenschaften und Grenzwerte des eingesetzten Shelly-Modells sind zusätzlich in der jeweils passenden Herstellerdokumentation zu prüfen.

---

**Projektergebnis:** Ein lokaler, reproduzierbarer Prototyp, der ohne bestehendes WLAN oder Internet einen Shelly ausliest, eine kalibrierbare 60-Sekunden-Logik anwendet und einen Alarm über eine Bluetooth-Musikbox ausgibt.
