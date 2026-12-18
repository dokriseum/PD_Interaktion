"""Optionaler Telegram-Bot fuer den lokalen Kuechenwaechter."""

import json
import logging
import math
import queue
import threading
import urllib.request
import wave
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.error import URLError


PROTOKOLL = logging.getLogger("kuechenwaechter.telegram")
HILFE = """Verfuegbare Befehle:
/status - aktuelle Werte
/alarm_an - Ueberwachung einschalten
/alarm_aus - Ueberwachung ausschalten
/alarm_stop - aktuellen Alarm beenden
/strom_an - Shelly einschalten
/strom_aus - Ausschaltung vorbereiten
/strom_aus_bestaetigen - Shelly wirklich ausschalten
/abspielen - hochgeladene WAV-Datei abspielen
/loop_an - Wiedergabe wiederholen
/loop_aus - Wiederholung ausschalten
/wiedergabe_stop - Wiedergabe beenden

Eine WAV-Datei als Dokument senden, um sie zu speichern."""


class TelegramFehler(RuntimeError):
    """Telegram-Konfiguration oder API-Aufruf ist fehlgeschlagen."""


@dataclass(frozen=True)
class TelegramKonfiguration:
    aktiviert: bool = False
    bot_token: str = ""
    erlaubte_benutzer_ids: tuple = ()
    max_audio_bytes: int = 10 * 1024 * 1024
    max_audio_sekunden: float = 300.0

    def __post_init__(self) -> None:
        if not isinstance(self.aktiviert, bool):
            raise TelegramFehler("aktiviert muss true oder false sein.")
        if not isinstance(self.bot_token, str):
            raise TelegramFehler("bot_token muss eine Zeichenkette sein.")
        if self.aktiviert and (
            not self.bot_token.strip()
            or ":" not in self.bot_token
            or "HIER" in self.bot_token
        ):
            raise TelegramFehler("Ein gueltiger bot_token wird fuer den aktivierten Bot benoetigt.")
        if not isinstance(self.erlaubte_benutzer_ids, (list, tuple)):
            raise TelegramFehler("erlaubte_benutzer_ids muss eine Liste sein.")
        for benutzer_id in self.erlaubte_benutzer_ids:
            if isinstance(benutzer_id, bool) or not isinstance(benutzer_id, int) or benutzer_id <= 0:
                raise TelegramFehler("Telegram-Benutzer-IDs muessen positive Ganzzahlen sein.")
        if (
            isinstance(self.max_audio_bytes, bool)
            or not isinstance(self.max_audio_bytes, int)
            or self.max_audio_bytes <= 0
        ):
            raise TelegramFehler("max_audio_bytes muss eine positive Ganzzahl sein.")
        if (
            isinstance(self.max_audio_sekunden, bool)
            or not isinstance(self.max_audio_sekunden, (int, float))
            or not math.isfinite(self.max_audio_sekunden)
            or self.max_audio_sekunden <= 0
        ):
            raise TelegramFehler("max_audio_sekunden muss groesser als 0 sein.")

    @classmethod
    def laden(cls, pfad: Path) -> "TelegramKonfiguration":
        if not pfad.exists():
            return cls()
        try:
            with pfad.open(encoding="utf-8") as datei:
                rohdaten = json.load(datei)
        except (OSError, json.JSONDecodeError) as fehler:
            raise TelegramFehler(f"telegram.json kann nicht gelesen werden: {fehler}") from fehler
        if not isinstance(rohdaten, dict):
            raise TelegramFehler("telegram.json muss ein JSON-Objekt enthalten.")
        unbekannt = sorted(set(rohdaten) - {feld.name for feld in fields(cls)})
        if unbekannt:
            raise TelegramFehler("Unbekannte Telegram-Einstellungen: " + ", ".join(unbekannt))
        try:
            if "erlaubte_benutzer_ids" in rohdaten:
                rohdaten["erlaubte_benutzer_ids"] = tuple(rohdaten["erlaubte_benutzer_ids"])
            return cls(**rohdaten)
        except TypeError as fehler:
            raise TelegramFehler(str(fehler)) from fehler


@dataclass(frozen=True)
class BotBefehl:
    aktion: str
    chat_id: int
    benutzer_id: int


class Betriebsstatus:
    def __init__(self) -> None:
        self._sperre = threading.Lock()
        self._werte: Dict[str, Any] = {
            "ueberwachung_aktiv": True,
            "leistung": None,
            "shelly_ausgang": None,
            "alarm_aktiv": False,
            "messfehler": None,
            "loop_aktiv": False,
            "audio_vorhanden": False,
        }

    def aktualisieren(self, **werte) -> None:
        with self._sperre:
            self._werte.update(werte)

    def snapshot(self) -> Dict[str, Any]:
        with self._sperre:
            return dict(self._werte)

    def als_text(self) -> str:
        werte = self.snapshot()

        def an_aus(wert, unbekannt="unbekannt"):
            if wert is None:
                return unbekannt
            return "an" if wert else "aus"

        leistung = werte["leistung"]
        leistung_text = "-- W" if leistung is None else f"{leistung:.1f} W"
        zeilen = [
            f"Ueberwachung: {an_aus(werte['ueberwachung_aktiv'])}",
            f"Leistung: {leistung_text}",
            f"Shelly-Ausgang: {an_aus(werte['shelly_ausgang'])}",
            f"Alarm: {'aktiv' if werte['alarm_aktiv'] else 'bereit'}",
            f"Loop: {an_aus(werte['loop_aktiv'], 'aus')}",
            f"Audiodatei: {'vorhanden' if werte['audio_vorhanden'] else 'keine'}",
        ]
        if werte["messfehler"]:
            zeilen.append(f"Messfehler: {werte['messfehler']}")
        return "\n".join(zeilen)


class TelegramBot:
    AKTIONEN = {
        "/alarm_an": "alarm_an",
        "/alarm_aus": "alarm_aus",
        "/alarm_stop": "alarm_stop",
        "/strom_an": "strom_an",
        "/strom_aus_bestaetigen": "strom_aus",
        "/abspielen": "abspielen",
        "/loop_an": "loop_an",
        "/loop_aus": "loop_aus",
        "/wiedergabe_stop": "wiedergabe_stop",
    }

    def __init__(
        self,
        konfiguration: TelegramKonfiguration,
        befehle: queue.Queue,
        status: Betriebsstatus,
        upload_verzeichnis: Path,
        oeffner=None,
    ) -> None:
        self.konfiguration = konfiguration
        self.befehle = befehle
        self.status = status
        self.upload_verzeichnis = upload_verzeichnis
        self.audio_datei = upload_verzeichnis / "letzte.wav"
        self._oeffner = oeffner or urllib.request.urlopen
        self._stopp = threading.Event()
        self._ausgaenge: queue.Queue = queue.Queue()
        self._threads = []
        self._offset: Optional[int] = None

    def starten(self) -> None:
        self.upload_verzeichnis.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.status.aktualisieren(audio_vorhanden=self.audio_datei.is_file())
        self._threads = [
            threading.Thread(target=self._empfangsschleife, name="telegram-empfang", daemon=True),
            threading.Thread(target=self._sendeschleife, name="telegram-versand", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def stoppen(self) -> None:
        self._stopp.set()
        self._ausgaenge.put(None)
        for thread in self._threads:
            thread.join(timeout=2)

    def senden(self, chat_id: int, text: str) -> None:
        self._ausgaenge.put((chat_id, text))

    def _api(self, methode: str, daten: Optional[dict] = None, timeout: float = 10):
        anfrage = urllib.request.Request(
            f"https://api.telegram.org/bot{self.konfiguration.bot_token}/{methode}",
            data=json.dumps(daten or {}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with self._oeffner(anfrage, timeout=timeout) as antwort:
                ergebnis = json.load(antwort)
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as fehler:
            raise TelegramFehler(f"Telegram-Anfrage fehlgeschlagen: {fehler}") from fehler
        if not isinstance(ergebnis, dict) or not ergebnis.get("ok"):
            beschreibung = ergebnis.get("description", "unbekannter API-Fehler") if isinstance(ergebnis, dict) else "ungueltige Antwort"
            raise TelegramFehler(f"Telegram-API: {beschreibung}")
        return ergebnis.get("result")

    def _sendeschleife(self) -> None:
        while not self._stopp.is_set():
            try:
                ausgang = self._ausgaenge.get(timeout=0.5)
            except queue.Empty:
                continue
            if ausgang is None:
                break
            chat_id, text = ausgang
            try:
                self._api("sendMessage", {"chat_id": chat_id, "text": text})
            except TelegramFehler as fehler:
                PROTOKOLL.error("Telegram-Versand: %s", fehler)

    def _empfangsschleife(self) -> None:
        while not self._stopp.is_set():
            daten = {"timeout": 20, "allowed_updates": ["message"]}
            if self._offset is not None:
                daten["offset"] = self._offset
            try:
                updates = self._api("getUpdates", daten, timeout=30)
                for update in updates or []:
                    if isinstance(update, dict) and isinstance(update.get("update_id"), int):
                        self._offset = update["update_id"] + 1
                        self._verarbeite_update(update)
            except TelegramFehler as fehler:
                PROTOKOLL.error("Telegram-Empfang: %s", fehler)
                self._stopp.wait(5)

    def _verarbeite_update(self, update: dict) -> None:
        nachricht = update.get("message")
        if not isinstance(nachricht, dict):
            return
        absender = nachricht.get("from") or {}
        chat = nachricht.get("chat") or {}
        benutzer_id = absender.get("id")
        chat_id = chat.get("id")
        if not isinstance(benutzer_id, int) or not isinstance(chat_id, int):
            return
        if benutzer_id not in self.konfiguration.erlaubte_benutzer_ids:
            self.senden(chat_id, f"Zugriff nicht freigegeben. Deine Benutzer-ID: {benutzer_id}")
            return
        if nachricht.get("document") or nachricht.get("audio"):
            self._audio_empfangen(nachricht, chat_id)
            return
        text = (nachricht.get("text") or "").strip()
        befehl = text.split(maxsplit=1)[0].split("@", maxsplit=1)[0].lower() if text else ""
        if befehl in ("/start", "/hilfe"):
            self.senden(chat_id, HILFE)
        elif befehl == "/status":
            self.senden(chat_id, self.status.als_text())
        elif befehl == "/strom_aus":
            self.senden(chat_id, "Zum wirklichen Ausschalten: /strom_aus_bestaetigen")
        elif befehl in self.AKTIONEN:
            self.befehle.put(BotBefehl(self.AKTIONEN[befehl], chat_id, benutzer_id))
        else:
            self.senden(chat_id, "Unbekannter Befehl. /hilfe zeigt alle Befehle.")

    def _audio_empfangen(self, nachricht: dict, chat_id: int) -> None:
        information = nachricht.get("document") or nachricht.get("audio") or {}
        name = str(information.get("file_name", ""))
        if not name.lower().endswith(".wav"):
            self.senden(chat_id, "Bitte eine WAV-Datei als Dokument senden.")
            return
        groesse = information.get("file_size")
        if isinstance(groesse, int) and groesse > self.konfiguration.max_audio_bytes:
            self.senden(chat_id, "Die Audiodatei ist zu gross.")
            return
        datei_id = information.get("file_id")
        if not datei_id:
            self.senden(chat_id, "Die Audiodatei enthaelt keine Datei-ID.")
            return
        try:
            informationen = self._api("getFile", {"file_id": datei_id})
            dateipfad = informationen["file_path"]
            self._datei_herunterladen(dateipfad)
            self.status.aktualisieren(audio_vorhanden=True)
            self.senden(chat_id, "WAV-Datei gespeichert. Wiedergabe mit /abspielen.")
        except (TelegramFehler, OSError, KeyError, wave.Error) as fehler:
            self.audio_datei.with_suffix(".tmp").unlink(missing_ok=True)
            PROTOKOLL.error("Telegram-Audio: %s", fehler)
            self.senden(chat_id, f"Audiodatei abgelehnt: {fehler}")

    def _datei_herunterladen(self, dateipfad: str) -> None:
        self.upload_verzeichnis.mkdir(mode=0o700, parents=True, exist_ok=True)
        anfrage = urllib.request.Request(
            f"https://api.telegram.org/file/bot{self.konfiguration.bot_token}/{dateipfad}"
        )
        temporaer = self.audio_datei.with_suffix(".tmp")
        try:
            with self._oeffner(anfrage, timeout=20) as antwort, temporaer.open("wb") as ziel:
                gesamt = 0
                while True:
                    block = antwort.read(64 * 1024)
                    if not block:
                        break
                    gesamt += len(block)
                    if gesamt > self.konfiguration.max_audio_bytes:
                        raise TelegramFehler("Die Audiodatei ist zu gross.")
                    ziel.write(block)
        except (URLError, TimeoutError, OSError) as fehler:
            raise TelegramFehler(f"Audio-Download fehlgeschlagen: {fehler}") from fehler
        self._wav_pruefen(temporaer)
        temporaer.replace(self.audio_datei)

    def _wav_pruefen(self, pfad: Path) -> None:
        try:
            with wave.open(str(pfad), "rb") as audio:
                if audio.getcomptype() != "NONE":
                    raise wave.Error("Nur unkomprimierte PCM-WAV-Dateien werden unterstuetzt.")
                if audio.getnchannels() not in (1, 2) or audio.getframerate() <= 0:
                    raise wave.Error("Ungueltige WAV-Parameter.")
                dauer = audio.getnframes() / audio.getframerate()
                if dauer <= 0 or dauer > self.konfiguration.max_audio_sekunden:
                    raise wave.Error("Die WAV-Datei ist leer oder zu lang.")
        except (wave.Error, EOFError) as fehler:
            raise wave.Error(f"Ungueltige WAV-Datei: {fehler}") from fehler
