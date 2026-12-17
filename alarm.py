#!/usr/bin/env python3

import subprocess
import time
from pathlib import Path

import requests


SHELLY_URL = "http://192.168.33.1"
SCHWELLENWERT_W = 10.0
ALARM_NACH_SEKUNDEN = 60
AUS_RESET_SEKUNDEN = 30
ABFRAGEINTERVALL_SEKUNDEN = 2

ALARM_DATEI = Path.home() / "alarm.wav"

session = requests.Session()


def lese_leistung():
    """Liefert die aktuelle Leistungsaufnahme in Watt."""

    # Klassischer Shelly Plug S
    try:
        antwort = session.get(
            f"{SHELLY_URL}/status",
            timeout=3,
        )

        if antwort.ok:
            daten = antwort.json()

            if daten.get("meters"):
                return float(daten["meters"][0]["power"])

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ):
        pass

    # Shelly Plug S Gen2/Gen3
    antwort = session.get(
        f"{SHELLY_URL}/rpc/Switch.GetStatus",
        params={"id": 0},
        timeout=3,
    )
    antwort.raise_for_status()

    return float(antwort.json()["apower"])


def alarm_abspielen():
    subprocess.Popen(
        [
            "mpv",
            "--no-terminal",
            "--really-quiet",
            str(ALARM_DATEI),
        ]
    )


ueber_schwelle_seit = None
unter_schwelle_seit = None
alarm_ausgeloest = False

print("Überwachung gestartet.")

while True:
    jetzt = time.monotonic()

    try:
        leistung = lese_leistung()

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        TypeError,
    ) as fehler:
        # Fehlende Messwerte nicht als Gerätelaufzeit werten.
        ueber_schwelle_seit = None
        unter_schwelle_seit = None

        print(f"Messfehler: {fehler}")
        time.sleep(ABFRAGEINTERVALL_SEKUNDEN)
        continue

    print(f"Aktuelle Leistung: {leistung:.1f} W")

    if leistung >= SCHWELLENWERT_W:
        unter_schwelle_seit = None

        if ueber_schwelle_seit is None:
            ueber_schwelle_seit = jetzt
            print("Leistung über Schwellenwert – Timer gestartet.")

        laufzeit = jetzt - ueber_schwelle_seit

        if (
            not alarm_ausgeloest
            and laufzeit >= ALARM_NACH_SEKUNDEN
        ):
            print("Gerät läuft seit 60 Sekunden – Alarm!")
            alarm_abspielen()
            alarm_ausgeloest = True

    else:
        ueber_schwelle_seit = None

        if unter_schwelle_seit is None:
            unter_schwelle_seit = jetzt

        aus_dauer = jetzt - unter_schwelle_seit

        if (
            alarm_ausgeloest
            and aus_dauer >= AUS_RESET_SEKUNDEN
        ):
            print("Gerät aus – Alarmbereitschaft wiederhergestellt.")
            alarm_ausgeloest = False

    time.sleep(ABFRAGEINTERVALL_SEKUNDEN)