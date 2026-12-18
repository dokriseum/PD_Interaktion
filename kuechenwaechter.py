#!/usr/bin/env python3
"""Lokaler Kuechenwaechter fuer Shelly Plug S und Raspberry Pi."""

import argparse
import json
import logging
import math
import queue
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, fields, replace
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.error import URLError
from urllib.parse import urlparse

from audio_formate import AUDIO_ENDUNGEN, AudioFormatFehler, als_pcm_wav
from lcd import Lcd2004, LcdFehler, anzeige_zeilen
from telegram_bot import (
    ton_tastatur,
    Betriebsstatus,
    TelegramBot,
    TelegramFehler,
    TelegramKonfiguration,
)


BASISVERZEICHNIS = Path(__file__).resolve().parent
EINSTELLUNGEN_DATEI = BASISVERZEICHNIS / "einstellungen.json"
ALARMTON_MODI = ("zufall", "rotation", "fest")
SCHWELLENWERT_MAX_WATT = 100000.0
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
    alarm_datei: str = "audio/alarm"
    alarm_ende_datei: str = "alarm_ende.wav"
    audio_player: str = "auto"
    audio_geraet: str = ""
    lcd_aktiviert: bool = False
    lcd_i2c_bus: int = 1
    lcd_i2c_adresse: str = "0x27"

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
        if self.audio_player not in ("auto", "mpv", "afplay", "aplay"):
            raise Konfigurationsfehler(
                "audio_player muss auto, mpv, afplay oder aplay sein."
            )
        if not isinstance(self.audio_geraet, str):
            raise Konfigurationsfehler("audio_geraet muss eine Zeichenkette sein.")
        if not isinstance(self.lcd_aktiviert, bool):
            raise Konfigurationsfehler("lcd_aktiviert muss true oder false sein.")
        if (
            isinstance(self.lcd_i2c_bus, bool)
            or not isinstance(self.lcd_i2c_bus, int)
            or self.lcd_i2c_bus < 0
        ):
            raise Konfigurationsfehler("lcd_i2c_bus muss eine nichtnegative Ganzzahl sein.")
        self.lcd_adresse()

    def lcd_adresse(self) -> int:
        try:
            adresse = int(self.lcd_i2c_adresse, 0)
        except (TypeError, ValueError) as fehler:
            raise Konfigurationsfehler(
                "lcd_i2c_adresse muss beispielsweise 0x27 oder 0x3F sein."
            ) from fehler
        if not 0x03 <= adresse <= 0x77:
            raise Konfigurationsfehler("lcd_i2c_adresse muss zwischen 0x03 und 0x77 liegen.")
        return adresse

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
        self.letzter_ausgang: Optional[bool] = None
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
        try:
            ausgang = daten["relays"][0]["ison"]
            if isinstance(ausgang, bool):
                self.letzter_ausgang = ausgang
        except (KeyError, IndexError, TypeError):
            pass
        return self._watt(wert)

    def _lese_gen2_3(self) -> float:
        daten = self._json_lesen("/rpc/Switch.GetStatus?id=0")
        try:
            wert = daten["apower"]
        except KeyError as fehler:
            raise Messfehler("Gen2/Gen3-Antwort enthaelt apower nicht.") from fehler
        if isinstance(daten.get("output"), bool):
            self.letzter_ausgang = daten["output"]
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

    def schalten(self, einschalten: bool) -> None:
        if self.api_generation is None:
            self.lese_leistung()
        if self.api_generation == "gen1":
            zustand = "on" if einschalten else "off"
            self._json_lesen(f"/relay/0?turn={zustand}")
        else:
            zustand = "true" if einschalten else "false"
            self._json_lesen(f"/rpc/Switch.Set?id=0&on={zustand}")
        self.letzter_ausgang = einschalten
        PROTOKOLL.info("Shelly-Ausgang per Befehl: %s", "an" if einschalten else "aus")


class AlarmEreignis(Enum):
    STARTEN = "starten"
    STOPPEN = "stoppen"


class AlarmLogik:
    def __init__(self, konfiguration: Konfiguration):
        self.konfiguration = konfiguration
        # Per Telegram aenderbar; die Konfiguration selbst ist unveraenderlich.
        self.schwellenwert_watt = konfiguration.schwellenwert_watt
        self.ueber_schwelle_seit: Optional[float] = None
        self.alarm_gestartet_um: Optional[float] = None
        self.alarm_aktiv = False

    def bei_messfehler(self) -> None:
        # Vor dem Alarm zaehlt unbeobachtete Zeit nicht als Laufzeit.
        # Ein bereits laufender Alarm bleibt aktiv, bis ein tiefer Messwert kommt.
        self.ueber_schwelle_seit = None

    def zuruecksetzen(self) -> None:
        self.ueber_schwelle_seit = None
        self.alarm_gestartet_um = None
        self.alarm_aktiv = False

    def aktualisieren(
        self, leistung_watt: float, jetzt: float
    ) -> Optional[AlarmEreignis]:
        if not math.isfinite(leistung_watt):
            raise ValueError("leistung_watt muss endlich sein.")

        if leistung_watt < self.schwellenwert_watt:
            self.ueber_schwelle_seit = None
            self.alarm_gestartet_um = None
            if self.alarm_aktiv:
                self.alarm_aktiv = False
                return AlarmEreignis.STOPPEN
            return None

        if self.ueber_schwelle_seit is None:
            self.ueber_schwelle_seit = jetzt

        dauer = jetzt - self.ueber_schwelle_seit
        if not self.alarm_aktiv and dauer >= self.konfiguration.alarm_nach_sekunden:
            self.alarm_aktiv = True
            self.alarm_gestartet_um = jetzt
            return AlarmEreignis.STARTEN
        return None


class AudioAlarm:
    def __init__(
        self,
        datei: Path,
        ende_datei: Path,
        player: str = "auto",
        geraet: str = "",
    ):
        self.datei = datei
        self.ende_datei = ende_datei
        self.player = player
        self.geraet = geraet
        self._sperre = threading.Lock()
        self._daueraktiv = False
        self._dauerbefehl: list = []
        self._dauerdatei: Optional[Path] = None
        self._dauer_alarmmodus = False
        # zufall: je Alarm ein zufaelliger Ton; rotation: nach jedem Dateiende der
        # naechste; fest: immer feste_datei (Dateiname in audio/alarm/).
        self.modus = "zufall"
        self.feste_datei: Optional[str] = None
        self._prozess = None
        self._thread = None
        self._einmal_prozesse = set()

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
            befehl = [programm, "--no-terminal", "--really-quiet"]
            if self.geraet:
                befehl.append(f"--audio-device={self.geraet}")
            return befehl + ["--", str(datei)]
        if player == "aplay":
            try:
                datei = als_pcm_wav(datei)
            except AudioFormatFehler as fehler:
                raise Audiofehler(str(fehler)) from fehler
            befehl = [programm]
            if self.geraet:
                befehl += ["-D", self.geraet]
            return befehl + [str(datei)]
        return [programm, str(datei)]

    def pruefen(self) -> None:
        """Prueft Player und Dateien; bei aplay werden Umwandlungen vorab erstellt."""
        if not self.ende_datei.is_file():
            raise Audiofehler(f"Audiodatei fehlt: {self.ende_datei}")
        self._befehl(self.ende_datei)
        fehlerhaft = []
        alarmdateien = self._alarmdateien()
        for datei in alarmdateien:
            try:
                self._befehl(datei)
            except Audiofehler as fehler:
                fehlerhaft.append(datei)
                PROTOKOLL.warning("Alarmton %s nicht nutzbar: %s", datei.name, fehler)
        if len(fehlerhaft) == len(alarmdateien):
            raise Audiofehler("Keiner der Alarmtoene ist abspielbar.")

    @staticmethod
    def _starte(befehl: list):
        try:
            return subprocess.Popen(
                befehl,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as fehler:
            raise Audiofehler(f"Audiowiedergabe konnte nicht starten: {fehler}") from fehler

    def _alarmdateien(self) -> list:
        if self.datei.is_dir():
            try:
                dateien = sorted(
                    pfad
                    for pfad in self.datei.iterdir()
                    if pfad.is_file() and pfad.suffix.lower() in AUDIO_ENDUNGEN
                )
            except OSError as fehler:
                raise Audiofehler(
                    f"Alarmverzeichnis kann nicht gelesen werden: {fehler}"
                ) from fehler
            if not dateien:
                raise Audiofehler(
                    f"Keine unterstuetzten Audiodateien im Alarmverzeichnis gefunden: {self.datei}"
                )
            return dateien
        if not self.datei.is_file():
            raise Audiofehler(f"Audiodatei fehlt: {self.datei}")
        return [self.datei]

    def _alarm_waehlen(
        self, datei: Optional[Path] = None, nach: Optional[Path] = None
    ) -> tuple:
        """Liefert (Datei, Befehl) fuer die angegebene Datei oder einen Alarmton.

        Ohne ``nach`` wird zufaellig gewaehlt, mit ``nach`` der im Verzeichnis
        folgende Ton (rotierend). Nicht abspielbare Dateien werden
        uebersprungen, damit der Alarm nicht stumm bleibt.
        """
        if datei is not None:
            return datei, self._befehl(datei)
        kandidaten = self._alarmdateien()
        fest = [d for d in kandidaten if self.modus == "fest" and d.name == self.feste_datei]
        if nach in kandidaten:
            index = kandidaten.index(nach) + 1
            reihenfolge = kandidaten[index:] + kandidaten[:index]
        elif fest:
            reihenfolge = fest + [d for d in kandidaten if d not in fest]
        else:
            if self.modus == "fest":
                PROTOKOLL.warning(
                    "Fester Alarmton %s nicht gefunden, waehle zufaellig.", self.feste_datei
                )
            erste = random.choice(kandidaten)
            reihenfolge = [erste] + [d for d in kandidaten if d != erste]
        letzter_fehler = None
        for kandidat in reihenfolge:
            try:
                return kandidat, self._befehl(kandidat)
            except Audiofehler as fehler:
                PROTOKOLL.warning("Alarmton %s uebersprungen: %s", kandidat.name, fehler)
                letzter_fehler = fehler
        raise Audiofehler(f"Kein Alarmton abspielbar: {letzter_fehler}")

    @property
    def aktuelle_datei(self) -> Optional[Path]:
        with self._sperre:
            return self._dauerdatei if self._daueraktiv else None

    def _naechste_nach_ende(self, aktuell: Optional[Path]) -> Optional[tuple]:
        """Liefert (Datei, Befehl), falls nach einem Dateiende gewechselt wird."""
        if self.modus == "rotation":
            return self._alarm_waehlen(nach=aktuell)
        if self.modus == "fest" and (aktuell is None or aktuell.name != self.feste_datei):
            return self._alarm_waehlen()
        return None

    def abspielen(self, datei: Optional[Path] = None):
        _datei, befehl = self._alarm_waehlen(datei)
        prozess = self._starte(befehl)
        with self._sperre:
            self._einmal_prozesse.add(prozess)
        return prozess

    def ende_abspielen(self) -> None:
        self._starte(self._befehl(self.ende_datei))

    def daueralarm_starten(self, datei: Optional[Path] = None) -> None:
        with self._sperre:
            if self._daueraktiv:
                return
        # Ausserhalb der Sperre, da eine ffmpeg-Umwandlung etwas dauern kann.
        gewaehlt, befehl = self._alarm_waehlen(datei)
        with self._sperre:
            if self._daueraktiv:
                return
            self._dauerbefehl = befehl
            self._dauerdatei = gewaehlt
            self._dauer_alarmmodus = datei is None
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
                    self._prozess = self._starte(self._dauerbefehl)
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
                wechseln = self._daueraktiv and self._dauer_alarmmodus
                aktuell = self._dauerdatei

            if wechseln:
                # Ausserhalb der Sperre: eine neue Datei muss evtl. umgewandelt werden.
                try:
                    naechste = self._naechste_nach_ende(aktuell)
                except Audiofehler as fehler:
                    PROTOKOLL.error("Alarmtonwechsel: %s", fehler)
                    naechste = None
                if naechste is not None:
                    with self._sperre:
                        self._dauerdatei, self._dauerbefehl = naechste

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

    def wiedergabe_stoppen(self) -> None:
        self.daueralarm_stoppen()
        with self._sperre:
            prozesse = list(self._einmal_prozesse)
            self._einmal_prozesse.clear()
        for prozess in prozesse:
            if prozess.poll() is None:
                try:
                    prozess.terminate()
                    prozess.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        prozess.kill()
                    except OSError:
                        pass


def einstellungen_laden(pfad: Optional[Path] = None) -> Dict[str, Any]:
    """Liest per Telegram geaenderte Einstellungen; Fehler ergeben Standardwerte."""
    try:
        daten = json.loads((pfad or EINSTELLUNGEN_DATEI).read_text(encoding="utf-8"))
    except (OSError, ValueError) as fehler:
        if not isinstance(fehler, FileNotFoundError):
            PROTOKOLL.warning("Einstellungen nicht lesbar: %s", fehler)
        return {}
    return daten if isinstance(daten, dict) else {}


def einstellung_speichern(schluessel: str, wert: Any, pfad: Optional[Path] = None) -> None:
    pfad = pfad or EINSTELLUNGEN_DATEI
    daten = einstellungen_laden(pfad)
    daten[schluessel] = wert
    temporaer = pfad.with_suffix(".tmp")
    temporaer.write_text(json.dumps(daten, indent=2) + "\n", encoding="utf-8")
    temporaer.replace(pfad)


def alarm_pfad(cfg: Konfiguration) -> Path:
    pfad = Path(cfg.alarm_datei).expanduser()
    return pfad if pfad.is_absolute() else BASISVERZEICHNIS / pfad


def ende_pfad(cfg: Konfiguration) -> Path:
    pfad = Path(cfg.alarm_ende_datei).expanduser()
    return pfad if pfad.is_absolute() else BASISVERZEICHNIS / pfad


def _speichern(werte: Dict[str, Any]) -> str:
    """Speichert Telegram-Einstellungen; liefert einen Hinweis, falls das scheitert."""
    try:
        for schluessel, wert in werte.items():
            einstellung_speichern(schluessel, wert)
    except OSError as fehler:
        PROTOKOLL.error("Einstellung nicht gespeichert: %s", fehler)
        return " Achtung: konnte nicht gespeichert werden und gilt nur bis zum Neustart."
    return ""


def telegram_befehle_verarbeiten(
    telegram: TelegramBot,
    status: Betriebsstatus,
    shelly: Shelly,
    audio: AudioAlarm,
    logik: AlarmLogik,
) -> None:
    while True:
        try:
            befehl = telegram.befehle.get_nowait()
        except queue.Empty:
            return
        PROTOKOLL.info(
            "Telegram-Befehl %s von Benutzer %d",
            befehl.aktion,
            befehl.benutzer_id,
        )
        try:
            if befehl.aktion == "alarm_an":
                audio.wiedergabe_stoppen()
                audio.daueralarm_starten()
                status.aktualisieren(alarmton_aktiv=True)
                antwort = "Alarmton wird wiederholt abgespielt. Stoppen mit /alarm_aus."
            elif befehl.aktion == "alarm_aus":
                logik.zuruecksetzen()
                audio.daueralarm_stoppen()
                status.aktualisieren(alarm_aktiv=False, alarmton_aktiv=False)
                antwort = "Alarmton ausgeschaltet. Bei weiterhin hoher Leistung startet der automatische Vorlauf erneut."
            elif befehl.aktion in ("strom_an", "strom_aus"):
                einschalten = befehl.aktion == "strom_an"
                shelly.schalten(einschalten)
                status.aktualisieren(shelly_ausgang=einschalten)
                antwort = f"Shelly-Ausgang {'eingeschaltet' if einschalten else 'ausgeschaltet'}."
            elif befehl.aktion in ("loop_an", "loop_aus"):
                loop = befehl.aktion == "loop_an"
                status.aktualisieren(loop_aktiv=loop)
                antwort = f"Loop {'eingeschaltet' if loop else 'ausgeschaltet'}; gilt bei der naechsten Wiedergabe."
            elif befehl.aktion in ("alarmton_zufall", "alarmton_rotation", "alarmton_fest"):
                modus = befehl.aktion.split("_", 1)[1]
                werte = {"alarmton_modus": modus}
                if modus == "fest":
                    namen = [d.name for d in audio._alarmdateien()]
                    if befehl.wert not in namen:
                        raise Audiofehler(f"Alarmton nicht gefunden: {befehl.wert}")
                    audio.feste_datei = werte["alarmton_datei"] = befehl.wert
                audio.modus = modus
                status.aktualisieren(**werte)
                antwort = {
                    "zufall": "Alarmton zufaellig: Je Alarm wird einmal zufaellig ein Ton gewaehlt und wiederholt.",
                    "rotation": "Alarmton rotiert: Nach jedem Dateiende folgt der naechste Ton aus audio/alarm/.",
                    "fest": f"Fester Alarmton: {befehl.wert}",
                }[modus]
                antwort += " Gilt sofort, auch fuer einen laufenden Alarm."
                antwort += _speichern(werte)
            elif befehl.aktion == "alarmton_liste":
                namen = [d.name for d in audio._alarmdateien()]
                aktuell = audio.feste_datei if audio.modus == "fest" else None
                telegram.senden(
                    befehl.chat_id,
                    "Welcher Alarmton soll immer gespielt werden?"
                    + (f" Aktuell: {aktuell}" if aktuell else ""),
                    ton_tastatur(namen),
                )
                continue
            elif befehl.aktion == "schwellenwert":
                wert = befehl.wert
                if (
                    not isinstance(wert, (int, float))
                    or not math.isfinite(wert)
                    or not 0 < wert <= SCHWELLENWERT_MAX_WATT
                ):
                    antwort = f"Ungueltiger Schwellenwert. Erlaubt: mehr als 0 bis {SCHWELLENWERT_MAX_WATT:g} W."
                else:
                    alt = logik.schwellenwert_watt
                    logik.schwellenwert_watt = float(wert)
                    status.aktualisieren(schwellenwert=float(wert))
                    PROTOKOLL.warning("Schwellenwert per Telegram: %.1f W -> %.1f W", alt, wert)
                    antwort = (
                        f"Schwellenwert: {alt:g} W -> {wert:g} W. "
                        "Gilt ab der naechsten Messung."
                    ) + _speichern({"schwellenwert_watt": float(wert)})
            elif befehl.aktion == "abspielen":
                if logik.alarm_aktiv or status.snapshot()["alarmton_aktiv"]:
                    antwort = "Waehrend eines Alarms ist keine andere Wiedergabe moeglich."
                elif not telegram.audio_datei.is_file():
                    antwort = "Noch keine Audiodatei hochgeladen."
                else:
                    audio.wiedergabe_stoppen()
                    if status.snapshot()["loop_aktiv"]:
                        audio.daueralarm_starten(telegram.audio_datei)
                        antwort = "Wiedergabe mit Loop gestartet."
                    else:
                        audio.abspielen(telegram.audio_datei)
                        antwort = "Wiedergabe gestartet."
            elif befehl.aktion == "wiedergabe_stop":
                if logik.alarm_aktiv or status.snapshot()["alarmton_aktiv"]:
                    antwort = "Zum Stoppen des Alarmtons /alarm_aus verwenden."
                else:
                    audio.wiedergabe_stoppen()
                    antwort = "Wiedergabe beendet."
            else:
                antwort = "Unbekannter Befehl."
        except (Messfehler, Audiofehler) as fehler:
            antwort = f"Befehl fehlgeschlagen: {fehler}"
        status.aktualisieren(alarm_aktiv=logik.alarm_aktiv)
        telegram.senden(befehl.chat_id, antwort)


def lcd_aktualisieren(
    lcd: Optional[Lcd2004],
    cfg: Konfiguration,
    logik: AlarmLogik,
    leistung: Optional[float],
    jetzt: float,
    messfehler: bool = False,
    ueberwachung_aktiv: bool = True,
) -> None:
    if lcd is None:
        return
    aktiv_sekunden = None
    startpunkt = (
        logik.alarm_gestartet_um
        if logik.alarm_aktiv
        else logik.ueber_schwelle_seit
    )
    if not messfehler and startpunkt is not None:
        aktiv_sekunden = max(0.0, jetzt - startpunkt)
    try:
        lcd.anzeigen(
            leistung,
            logik.schwellenwert_watt,
            aktiv_sekunden,
            cfg.alarm_nach_sekunden,
            logik.alarm_aktiv,
            messfehler,
            ueberwachung_aktiv,
        )
    except LcdFehler as fehler:
        PROTOKOLL.error("LCD: %s", fehler)


def ueberwachung(
    cfg: Konfiguration,
    shelly: Shelly,
    audio: AudioAlarm,
    stopp: threading.Event,
    lcd: Optional[Lcd2004] = None,
    telegram: Optional[TelegramBot] = None,
    status: Optional[Betriebsstatus] = None,
) -> None:
    logik = AlarmLogik(cfg)
    status = status or Betriebsstatus()
    naechste_messung = None
    letzte_leistung = None
    messfehler = False
    status.aktualisieren(schwellenwert=logik.schwellenwert_watt)
    PROTOKOLL.info("Kuechenwaechter gestartet. Schwellenwert: %.1f W", logik.schwellenwert_watt)

    while not stopp.is_set():
        jetzt = time.monotonic()
        if telegram is not None:
            telegram_befehle_verarbeiten(telegram, status, shelly, audio, logik)
        ueberwachung_aktiv = status.snapshot()["ueberwachung_aktiv"]
        if naechste_messung is None or jetzt >= naechste_messung:
            try:
                leistung = shelly.lese_leistung()
                PROTOKOLL.info("Leistung: %.1f W", leistung)
                letzte_leistung = leistung
                messfehler = False
                ereignis = (
                    logik.aktualisieren(leistung, jetzt)
                    if ueberwachung_aktiv
                    else None
                )
                if ereignis == AlarmEreignis.STARTEN:
                    PROTOKOLL.warning(
                        "Daueralarm gestartet: Schwellenwert seit %g Sekunden erreicht.",
                        cfg.alarm_nach_sekunden,
                    )
                    audio.wiedergabe_stoppen()
                    tonfehler = None
                    try:
                        audio.daueralarm_starten()
                    except Audiofehler as fehler:
                        tonfehler = fehler
                        PROTOKOLL.error("Alarmton: %s", fehler)
                    if telegram is not None:
                        ton = audio.aktuelle_datei
                        telegram.benachrichtigen(
                            f"⚠️ Alarm! Leistung {leistung:.1f} W liegt seit "
                            f"{cfg.alarm_nach_sekunden:g} s ueber dem Schwellenwert "
                            f"von {logik.schwellenwert_watt:g} W."
                            + (f"\nAlarmton: {ton.name}" if ton else "")
                            + (f"\nAlarmton konnte nicht abgespielt werden: {tonfehler}" if tonfehler else "")
                            + "\nStoppen mit 🔕 Alarm aus."
                        )
                elif ereignis == AlarmEreignis.STOPPEN:
                    PROTOKOLL.warning(
                        "Leistung unter Schwellenwert: Daueralarm gestoppt, Endton folgt."
                    )
                    audio.daueralarm_stoppen()
                    status.aktualisieren(alarmton_aktiv=False)
                    if telegram is not None:
                        telegram.benachrichtigen(
                            f"✅ Alarm beendet: Leistung wieder unter dem Schwellenwert ({leistung:.1f} W)."
                        )
                    try:
                        audio.ende_abspielen()
                    except Audiofehler as fehler:
                        PROTOKOLL.error("%s", fehler)
                status.aktualisieren(
                    leistung=leistung,
                    shelly_ausgang=shelly.letzter_ausgang,
                    messfehler=None,
                    alarm_aktiv=logik.alarm_aktiv,
                )
            except Messfehler as fehler:
                logik.bei_messfehler()
                messfehler = True
                status.aktualisieren(messfehler=str(fehler))
                PROTOKOLL.error("Messfehler: %s", fehler)
            naechste_messung = jetzt + cfg.abfrageintervall_sekunden

        lcd_aktualisieren(
            lcd,
            cfg,
            logik,
            letzte_leistung,
            jetzt,
            messfehler=messfehler,
            ueberwachung_aktiv=ueberwachung_aktiv,
        )
        wartezeit = cfg.abfrageintervall_sekunden
        if lcd is not None or telegram is not None:
            wartezeit = min(1.0, wartezeit)
        stopp.wait(wartezeit)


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
        help="Konfiguration, Audio, aktiviertes LCD und eine Shelly-Messung pruefen",
    )
    parser.add_argument(
        "--alarm-test",
        action="store_true",
        help="Nur den Alarmton wiedergeben; keine Shelly-Verbindung noetig",
    )
    parser.add_argument(
        "--lcd-test",
        action="store_true",
        help="Nur einen Beispieltext auf dem LCD anzeigen",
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
        einstellungen = einstellungen_laden()
        gespeichert = einstellungen.get("schwellenwert_watt")
        if (
            isinstance(gespeichert, (int, float))
            and not isinstance(gespeichert, bool)
            and math.isfinite(gespeichert)
            and 0 < gespeichert <= SCHWELLENWERT_MAX_WATT
        ):
            cfg = replace(cfg, schwellenwert_watt=float(gespeichert))
        lcd = None
        if cfg.lcd_aktiviert:
            try:
                lcd = Lcd2004(cfg.lcd_i2c_bus, cfg.lcd_adresse())
                lcd.schreibe_zeilen(
                    (
                        "Kuechenwaechter",
                        "LCD bereit",
                        f"I2C-Adresse: 0x{cfg.lcd_adresse():02X}",
                        "Warte auf Messung",
                    )
                )
                PROTOKOLL.info(
                    "LCD bereit: Bus %d, Adresse 0x%02X",
                    cfg.lcd_i2c_bus,
                    cfg.lcd_adresse(),
                )
            except LcdFehler as fehler:
                PROTOKOLL.error("LCD deaktiviert: %s", fehler)
                lcd = None
                if args.pruefen or args.lcd_test:
                    return 1

        if args.lcd_test:
            if lcd is None:
                PROTOKOLL.error("LCD-Test: lcd_aktiviert ist false.")
                return 1
            lcd.schreibe_zeilen(
                anzeige_zeilen(
                    123.4,
                    cfg.schwellenwert_watt,
                    35,
                    cfg.alarm_nach_sekunden,
                    False,
                )
            )
            PROTOKOLL.info("LCD-Test erfolgreich.")
            return 0

        audio = AudioAlarm(
            alarm_pfad(cfg),
            ende_pfad(cfg),
            cfg.audio_player,
            cfg.audio_geraet,
        )
        audio.pruefen()

        if args.alarm_test:
            if lcd is not None:
                lcd.schreibe_zeilen(
                    ("Kuechenwaechter", "Alarm-Test", "Dauer: 5 Sekunden", "")
                )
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
            if lcd is not None:
                lcd.anzeigen(
                    leistung,
                    cfg.schwellenwert_watt,
                    None,
                    cfg.alarm_nach_sekunden,
                    False,
                )
            PROTOKOLL.info("Pruefung erfolgreich. Aktuelle Leistung: %.1f W", leistung)
            return 0

        stopp = threading.Event()

        def stoppen(_signum, _frame) -> None:
            stopp.set()

        signal.signal(signal.SIGTERM, stoppen)
        signal.signal(signal.SIGINT, stoppen)

        modus = einstellungen.get("alarmton_modus", "zufall")
        if modus not in ALARMTON_MODI:
            modus = "zufall"
        audio.modus = modus
        audio.feste_datei = einstellungen.get("alarmton_datei")
        status = Betriebsstatus()
        status.aktualisieren(alarmton_modus=modus, alarmton_datei=audio.feste_datei)
        telegram = None
        try:
            telegram_cfg = TelegramKonfiguration.laden(
                BASISVERZEICHNIS / "telegram.json"
            )
            if telegram_cfg.aktiviert:
                telegram = TelegramBot(
                    telegram_cfg,
                    queue.Queue(),
                    status,
                    BASISVERZEICHNIS / "audio_uploads",
                )
                telegram.starten()
                PROTOKOLL.info(
                    "Telegram-Bot gestartet; %d freigegebene Benutzer.",
                    len(telegram_cfg.erlaubte_benutzer_ids),
                )
        except TelegramFehler as fehler:
            PROTOKOLL.error("Telegram deaktiviert: %s", fehler)
            telegram = None

        try:
            ueberwachung(cfg, shelly, audio, stopp, lcd, telegram, status)
        finally:
            if telegram is not None:
                telegram.stoppen()
            audio.wiedergabe_stoppen()
        PROTOKOLL.info("Kuechenwaechter beendet.")
        return 0
    except (Konfigurationsfehler, Messfehler, Audiofehler, LcdFehler) as fehler:
        PROTOKOLL.error("%s", fehler)
        return 1


if __name__ == "__main__":
    sys.exit(main())
