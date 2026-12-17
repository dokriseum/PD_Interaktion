#!/usr/bin/env python3
"""Lokaler Kuechenwaechter fuer Shelly Plug S und Raspberry Pi."""

import argparse
import json
import logging
import math
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, fields
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.error import URLError
from urllib.parse import urlparse


BASISVERZEICHNIS = Path(__file__).resolve().parent
PROTOKOLL = logging.getLogger("kuechenwaechter")


class Konfigurationsfehler(ValueError):
    """Die Konfiguration fehlt oder enthaelt ungueltige Werte."""


class Messfehler(RuntimeError):
    """Der aktuelle Leistungswert konnte nicht gelesen werden."""


class Audiofehler(RuntimeError):
    """Der Alarm konnte nicht abgespielt werden."""


@dataclass(frozen=True)
class Konfiguration:
    shelly_url: str = "http://192.168.33.1"
    schwellenwert_watt: float = 10.0
    alarm_nach_sekunden: float = 60.0
    abfrageintervall_sekunden: float = 2.0
    http_timeout_sekunden: float = 3.0
    alarm_datei: str = "alarm.wav"
    alarm_ende_datei: str = "alarm_ende.wav"
    audio_player: str = "auto"

    def __post_init__(self) -> None:
        adresse = urlparse(self.shelly_url)
        if adresse.scheme not in ("http", "https") or not adresse.netloc:
            raise Konfigurationsfehler("shelly_url muss eine HTTP(S)-Adresse sein.")

        for name in (
            "schwellenwert_watt",
            "alarm_nach_sekunden",
            "abfrageintervall_sekunden",
            "http_timeout_sekunden",
        ):
            wert = getattr(self, name)
            if isinstance(wert, bool) or not isinstance(wert, (int, float)):
                raise Konfigurationsfehler(f"{name} muss eine Zahl sein.")
            if not math.isfinite(float(wert)):
                raise Konfigurationsfehler(f"{name} muss endlich sein.")

        if self.schwellenwert_watt < 0:
            raise Konfigurationsfehler("schwellenwert_watt darf nicht negativ sein.")
        for name in (
            "alarm_nach_sekunden",
            "abfrageintervall_sekunden",
            "http_timeout_sekunden",
        ):
            if getattr(self, name) <= 0:
                raise Konfigurationsfehler(f"{name} muss groesser als 0 sein.")
        for name in ("alarm_datei", "alarm_ende_datei"):
            wert = getattr(self, name)
            if not isinstance(wert, str) or not wert.strip():
                raise Konfigurationsfehler(f"{name} darf nicht leer sein.")
        if self.audio_player not in ("auto", "mpv", "afplay"):
            raise Konfigurationsfehler(
                "audio_player muss auto, mpv oder afplay sein."
            )

    @classmethod
    def laden(cls, pfad: Path) -> "Konfiguration":
        try:
            with pfad.open(encoding="utf-8") as datei:
                rohdaten = json.load(datei)
        except FileNotFoundError as fehler:
            raise Konfigurationsfehler(f"Konfiguration fehlt: {pfad}") from fehler
        except (OSError, json.JSONDecodeError) as fehler:
            raise Konfigurationsfehler(
                f"Konfiguration kann nicht gelesen werden: {fehler}"
            ) from fehler

        if not isinstance(rohdaten, dict):
            raise Konfigurationsfehler("Die JSON-Konfiguration muss ein Objekt sein.")

        erlaubt = {feld.name for feld in fields(cls)}
        unbekannt = sorted(set(rohdaten) - erlaubt)
        if unbekannt:
            raise Konfigurationsfehler(
                "Unbekannte Konfigurationsschluessel: " + ", ".join(unbekannt)
            )
        try:
            return cls(**rohdaten)
        except TypeError as fehler:
            raise Konfigurationsfehler(str(fehler)) from fehler


class Shelly:
    """Liest klassische Shelly Plug S sowie Plug S Gen2/Gen3."""

    def __init__(self, basis_url: str, timeout: float = 3.0, oeffner=None):
        self.basis_url = basis_url.rstrip("/")
        self.timeout = timeout
        self.api_generation: Optional[str] = None
        self._oeffner = oeffner or urllib.request.urlopen

    def _json_lesen(self, pfad: str) -> Dict[str, Any]:
        anfrage = urllib.request.Request(
            self.basis_url + pfad,
            headers={"Accept": "application/json", "User-Agent": "Kuechenwaechter/1.0"},
        )
        try:
            with self._oeffner(anfrage, timeout=self.timeout) as antwort:
                daten = json.load(antwort)
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as fehler:
            raise Messfehler(f"Shelly-Anfrage fehlgeschlagen: {fehler}") from fehler
        if not isinstance(daten, dict):
            raise Messfehler("Shelly-Antwort ist kein JSON-Objekt.")
        return daten

    @staticmethod
    def _watt(wert: Any) -> float:
        try:
            if isinstance(wert, bool):
                raise ValueError("Boolescher Wert")
            leistung = float(wert)
            if not math.isfinite(leistung):
                raise ValueError("Nicht endlicher Wert")
            return leistung
        except (TypeError, ValueError) as fehler:
            raise Messfehler("Ungueltiger Leistungswert in der Shelly-Antwort.") from fehler

    def _lese_gen1(self) -> float:
        daten = self._json_lesen("/status")
        try:
            wert = daten["meters"][0]["power"]
        except (KeyError, IndexError, TypeError) as fehler:
            raise Messfehler("Gen1-Antwort enthaelt meters[0].power nicht.") from fehler
        return self._watt(wert)

    def _lese_gen2_3(self) -> float:
        daten = self._json_lesen("/rpc/Switch.GetStatus?id=0")
        try:
            wert = daten["apower"]
        except KeyError as fehler:
            raise Messfehler("Gen2/Gen3-Antwort enthaelt apower nicht.") from fehler
        return self._watt(wert)

    def lese_leistung(self) -> float:
        """Liest Watt und erkennt die API-Generation beim ersten Erfolg."""
        if self.api_generation == "gen1":
            return self._lese_gen1()
        if self.api_generation == "gen2_3":
            return self._lese_gen2_3()

        try:
            leistung = self._lese_gen1()
            self.api_generation = "gen1"
            PROTOKOLL.info("Shelly-API erkannt: Gen1")
            return leistung
        except Messfehler as gen1_fehler:
            try:
                leistung = self._lese_gen2_3()
                self.api_generation = "gen2_3"
                PROTOKOLL.info("Shelly-API erkannt: Gen2/Gen3")
                return leistung
            except Messfehler as gen2_fehler:
                raise Messfehler(
                    f"Weder Gen1 noch Gen2/Gen3 lesbar ({gen1_fehler}; {gen2_fehler})"
                ) from gen2_fehler


class AlarmEreignis(Enum):
    STARTEN = "starten"
    STOPPEN = "stoppen"


class AlarmLogik:
    def __init__(self, konfiguration: Konfiguration):
        self.konfiguration = konfiguration
        self.ueber_schwelle_seit: Optional[float] = None
        self.alarm_aktiv = False

    def bei_messfehler(self) -> None:
        # Vor dem Alarm zaehlt unbeobachtete Zeit nicht als Laufzeit.
        # Ein bereits laufender Alarm bleibt aktiv, bis ein tiefer Messwert kommt.
        self.ueber_schwelle_seit = None

    def aktualisieren(
        self, leistung_watt: float, jetzt: float
    ) -> Optional[AlarmEreignis]:
        if not math.isfinite(leistung_watt):
            raise ValueError("leistung_watt muss endlich sein.")

        if leistung_watt < self.konfiguration.schwellenwert_watt:
            self.ueber_schwelle_seit = None
            if self.alarm_aktiv:
                self.alarm_aktiv = False
                return AlarmEreignis.STOPPEN
            return None

        if self.ueber_schwelle_seit is None:
            self.ueber_schwelle_seit = jetzt

        dauer = jetzt - self.ueber_schwelle_seit
        if not self.alarm_aktiv and dauer >= self.konfiguration.alarm_nach_sekunden:
            self.alarm_aktiv = True
            return AlarmEreignis.STARTEN
        return None


class AudioAlarm:
    def __init__(self, datei: Path, ende_datei: Path, player: str = "auto"):
        self.datei = datei
        self.ende_datei = ende_datei
        self.player = player
        self._sperre = threading.Lock()
        self._daueraktiv = False
        self._prozess = None
        self._thread = None

    def _befehl(self, datei: Path) -> list:
        player = self.player
        if player == "auto":
            player = "afplay" if sys.platform == "darwin" else "mpv"

        programm = shutil.which(player)
        if programm is None:
            if player == "mpv":
                raise Audiofehler("mpv fehlt. Installation: sudo apt install mpv")
            raise Audiofehler(f"Audioplayer fehlt: {player}")

        if player == "mpv":
            return [programm, "--no-terminal", "--really-quiet", "--", str(datei)]
        return [programm, str(datei)]

    def pruefen(self) -> None:
        for datei in (self.datei, self.ende_datei):
            if not datei.is_file():
                raise Audiofehler(f"Audiodatei fehlt: {datei}")
        self._befehl(self.datei)

    @staticmethod
    def _starte(datei: Path, befehl: list):
        try:
            return subprocess.Popen(
                befehl,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as fehler:
            raise Audiofehler(f"Audiowiedergabe konnte nicht starten: {fehler}") from fehler

    def abspielen(self) -> None:
        self._starte(self.datei, self._befehl(self.datei))

    def ende_abspielen(self) -> None:
        self._starte(self.ende_datei, self._befehl(self.ende_datei))

    def daueralarm_starten(self) -> None:
        with self._sperre:
            if self._daueraktiv:
                return
            self._daueraktiv = True
            self._thread = threading.Thread(
                target=self._dauerschleife,
                name="daueralarm",
                daemon=True,
            )
            self._thread.start()

    def _dauerschleife(self) -> None:
        while True:
            with self._sperre:
                if not self._daueraktiv:
                    break
                try:
                    self._prozess = self._starte(self.datei, self._befehl(self.datei))
                except Audiofehler as fehler:
                    PROTOKOLL.error("%s", fehler)
                    self._prozess = None
                    prozess = None
                else:
                    prozess = self._prozess

            if prozess is None:
                time.sleep(1.0)
                continue

            while prozess.poll() is None:
                with self._sperre:
                    if not self._daueraktiv:
                        break
                time.sleep(0.1)

            with self._sperre:
                if self._daueraktiv and prozess.poll() is None:
                    prozess.terminate()

        with self._sperre:
            self._prozess = None

    def daueralarm_stoppen(self) -> None:
        with self._sperre:
            self._daueraktiv = False
            prozess = self._prozess
            thread = self._thread

        if prozess is not None and prozess.poll() is None:
            try:
                prozess.terminate()
                prozess.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    prozess.kill()
                except OSError:
                    pass

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)


def alarm_pfad(cfg: Konfiguration) -> Path:
    pfad = Path(cfg.alarm_datei).expanduser()
    return pfad if pfad.is_absolute() else BASISVERZEICHNIS / pfad


def ende_pfad(cfg: Konfiguration) -> Path:
    pfad = Path(cfg.alarm_ende_datei).expanduser()
    return pfad if pfad.is_absolute() else BASISVERZEICHNIS / pfad


def ueberwachung(
    cfg: Konfiguration,
    shelly: Shelly,
    audio: AudioAlarm,
    stopp: threading.Event,
) -> None:
    logik = AlarmLogik(cfg)
    PROTOKOLL.info("Kuechenwaechter gestartet. Schwellenwert: %.1f W", cfg.schwellenwert_watt)

    while not stopp.is_set():
        try:
            leistung = shelly.lese_leistung()
            PROTOKOLL.info("Leistung: %.1f W", leistung)
            ereignis = logik.aktualisieren(leistung, time.monotonic())
            if ereignis == AlarmEreignis.STARTEN:
                PROTOKOLL.warning(
                    "Daueralarm gestartet: Schwellenwert seit %g Sekunden erreicht.",
                    cfg.alarm_nach_sekunden,
                )
                audio.daueralarm_starten()
            elif ereignis == AlarmEreignis.STOPPEN:
                PROTOKOLL.warning(
                    "Leistung unter Schwellenwert: Daueralarm gestoppt, Endton folgt."
                )
                audio.daueralarm_stoppen()
                try:
                    audio.ende_abspielen()
                except Audiofehler as fehler:
                    PROTOKOLL.error("%s", fehler)
        except Messfehler as fehler:
            logik.bei_messfehler()
            PROTOKOLL.error("Messfehler: %s", fehler)

        stopp.wait(cfg.abfrageintervall_sekunden)


def argumente() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=BASISVERZEICHNIS / "config.json",
        help="Pfad zur JSON-Konfiguration",
    )
    parser.add_argument(
        "--pruefen",
        action="store_true",
        help="Konfiguration, Audio und eine Shelly-Messung pruefen",
    )
    parser.add_argument(
        "--alarm-test",
        action="store_true",
        help="Nur den Alarmton wiedergeben; keine Shelly-Verbindung noetig",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="INFO",
    )
    return parser.parse_args()


def main() -> int:
    args = argumente()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        cfg = Konfiguration.laden(args.config)
        audio = AudioAlarm(
            alarm_pfad(cfg),
            ende_pfad(cfg),
            cfg.audio_player,
        )
        audio.pruefen()

        if args.alarm_test:
            audio.daueralarm_starten()
            PROTOKOLL.info("Daueralarm-Test laeuft fuer 5 Sekunden.")
            time.sleep(5)
            audio.daueralarm_stoppen()
            audio.ende_abspielen()
            PROTOKOLL.info("Daueralarm gestoppt, Endton gestartet.")
            return 0

        shelly = Shelly(cfg.shelly_url, cfg.http_timeout_sekunden)
        if args.pruefen:
            leistung = shelly.lese_leistung()
            PROTOKOLL.info("Pruefung erfolgreich. Aktuelle Leistung: %.1f W", leistung)
            return 0

        stopp = threading.Event()

        def stoppen(_signum, _frame) -> None:
            stopp.set()

        signal.signal(signal.SIGTERM, stoppen)
        signal.signal(signal.SIGINT, stoppen)
        ueberwachung(cfg, shelly, audio, stopp)
        audio.daueralarm_stoppen()
        PROTOKOLL.info("Kuechenwaechter beendet.")
        return 0
    except (Konfigurationsfehler, Messfehler, Audiofehler) as fehler:
        PROTOKOLL.error("%s", fehler)
        return 1


if __name__ == "__main__":
    sys.exit(main())
