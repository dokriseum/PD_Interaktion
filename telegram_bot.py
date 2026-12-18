"""Optionaler Telegram-Bot mit Fernsteuerung und Audio-Upload."""

import json
import logging
import math
import queue
import threading
import urllib.request
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Dict, Optional, Sequence
from urllib.error import URLError

from audio_formate import AUDIO_ENDUNGEN, AUDIO_FORMATE, AudioFormatFehler, audiodauer


PROTOKOLL = logging.getLogger("kuechenwaechter.telegram")
HILFE = f"""Verfuegbare Befehle:
/status - aktuelle Werte
/alarm_an - Alarmton wiederholt abspielen
/alarm_aus - Alarmton stoppen
/alarmton_zufall - je Alarm einmal zufaellig waehlen
/alarmton_rotation - nach jedem Dateiende naechster Ton
/alarmton_waehlen - einen festen Alarmton auswaehlen
/schwellenwert 15 - Schwellenwert in Watt setzen
/strom_an - Shelly einschalten
/strom_aus - Ausschaltung vorbereiten
/strom_aus_bestaetigen - Shelly wirklich ausschalten
/abspielen - hochgeladene Audiodatei abspielen
/loop_an - Wiedergabe wiederholen
/loop_aus - Wiederholung ausschalten
/wiedergabe_stop - Wiedergabe beenden
/knoepfe - Knoepfe unter dem Eingabefeld einblenden
/knoepfe_aus - Knoepfe ausblenden

Eine Audiodatei als Dokument senden, um sie zu speichern.
Formate: {AUDIO_FORMATE}."""


# Beschriftung der Knoepfe -> Befehl. Die Reihenfolge der Zeilen bestimmt das Layout.
KNOPF_ZEILEN = (
    (("📊 Status", "/status"),),
    (("🔔 Alarm an", "/alarm_an"), ("🔕 Alarm aus", "/alarm_aus")),
    (("🎲 Ton: Zufall", "/alarmton_zufall"), ("🔁 Ton: Rotation", "/alarmton_rotation")),
    (("🎵 Ton waehlen", "/alarmton_waehlen"), ("⚡ Schwellenwert", "/schwellenwert")),
    (("🔌 Strom an", "/strom_an"), ("⏻ Strom aus", "/strom_aus")),
    (("▶️ Abspielen", "/abspielen"), ("⏹ Wiedergabe stopp", "/wiedergabe_stop")),
    (("🔂 Loop an", "/loop_an"), ("➡️ Loop aus", "/loop_aus")),
    (("❓ Hilfe", "/hilfe"),),
)
ABBRECHEN = (("✖️ Abbrechen", "/abbrechen"),)
BESTAETIGUNG_ZEILEN = (
    (("✅ Ja, Strom ausschalten", "/strom_aus_bestaetigen"),),
    ABBRECHEN,
)
SCHWELLENWERT_VORSCHLAEGE = (5, 10, 20, 50, 100, 200, 500, 1000, 2000)
TON_PRAEFIX = "🎵 "
KNOPF_BEFEHLE = {
    beschriftung: befehl
    for zeilen in (KNOPF_ZEILEN, BESTAETIGUNG_ZEILEN)
    for zeile in zeilen
    for beschriftung, befehl in zeile
}
MENUE_BEFEHLE = (
    ("status", "Aktuelle Werte"),
    ("alarm_an", "Alarmton starten"),
    ("alarm_aus", "Alarmton stoppen"),
    ("alarmton_zufall", "Je Alarm 1x zufaelliger Ton"),
    ("alarmton_rotation", "Nach jedem Dateiende naechster Ton"),
    ("alarmton_waehlen", "Festen Alarmton auswaehlen"),
    ("schwellenwert", "Schwellenwert in Watt aendern"),
    ("strom_an", "Shelly einschalten"),
    ("strom_aus", "Shelly ausschalten (mit Bestaetigung)"),
    ("abspielen", "Hochgeladene Audiodatei abspielen"),
    ("wiedergabe_stop", "Wiedergabe beenden"),
    ("loop_an", "Wiedergabe wiederholen"),
    ("loop_aus", "Wiederholung ausschalten"),
    ("knoepfe", "Knoepfe einblenden"),
    ("knoepfe_aus", "Knoepfe ausblenden"),
    ("hilfe", "Befehlsuebersicht"),
)


def tastatur(zeilen) -> dict:
    return {
        "keyboard": [[{"text": beschriftung} for beschriftung, _ in zeile] for zeile in zeilen],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def rueckfrage_tastatur(zeilen) -> dict:
    """Voruebergehende Tastatur; danach kommt automatisch die Haupttastatur zurueck."""
    return {**tastatur(zeilen), "is_persistent": False}


def ton_tastatur(namen: Sequence[str]) -> dict:
    zeilen = tuple(((f"{TON_PRAEFIX}{name}", ""),) for name in namen)
    return rueckfrage_tastatur(zeilen + (ABBRECHEN,))


def schwellenwert_tastatur() -> dict:
    vorschlaege = [(f"{w} W", "") for w in SCHWELLENWERT_VORSCHLAEGE]
    zeilen = tuple(tuple(vorschlaege[i:i + 3]) for i in range(0, len(vorschlaege), 3))
    return rueckfrage_tastatur(zeilen + (ABBRECHEN,))


def watt_lesen(text: str) -> Optional[float]:
    """Liest Eingaben wie '15', '15,5' oder '15 W'; None bei ungueltigem Text."""
    text = text.strip().lower().removesuffix("watt").removesuffix("w").strip()
    try:
        wert = float(text.replace(",", "."))
    except ValueError:
        return None
    return wert if math.isfinite(wert) else None


HAUPTTASTATUR = tastatur(KNOPF_ZEILEN)
BESTAETIGUNGSTASTATUR = rueckfrage_tastatur(BESTAETIGUNG_ZEILEN)
KEINE_TASTATUR = {"remove_keyboard": True}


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
    wert: Any = None


class Betriebsstatus:
    def __init__(self) -> None:
        self._sperre = threading.Lock()
        self._werte: Dict[str, Any] = {
            "ueberwachung_aktiv": True,
            "leistung": None,
            "shelly_ausgang": None,
            "alarm_aktiv": False,
            "alarmton_aktiv": False,
            "messfehler": None,
            "loop_aktiv": False,
            "alarmton_modus": "zufall",
            "alarmton_datei": None,
            "schwellenwert": None,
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
        schwelle = werte["schwellenwert"]
        auswahl = {
            "rotation": "rotierend",
            "fest": f"fest: {werte['alarmton_datei']}",
        }.get(werte["alarmton_modus"], "1x zufaellig je Alarm")
        zeilen = [
            f"Ueberwachung: {an_aus(werte['ueberwachung_aktiv'])}",
            f"Leistung: {leistung_text}",
            "Schwellenwert: " + ("--" if schwelle is None else f"{schwelle:g} W"),
            f"Shelly-Ausgang: {an_aus(werte['shelly_ausgang'])}",
            f"Alarmton: {'aktiv' if werte['alarm_aktiv'] or werte['alarmton_aktiv'] else 'aus'}",
            f"Alarmton-Auswahl: {auswahl}",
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
        "/alarmton_zufall": "alarmton_zufall",
        "/alarmton_rotation": "alarmton_rotation",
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
        vorhandene_dateien = sorted(upload_verzeichnis.glob("letzte.*"))
        self.audio_datei = next(
            (
                pfad
                for pfad in vorhandene_dateien
                if pfad.suffix.lower() in AUDIO_ENDUNGEN
            ),
            upload_verzeichnis / "letzte.wav",
        )
        self._oeffner = oeffner or urllib.request.urlopen
        self._stopp = threading.Event()
        self._ausgaenge: queue.Queue = queue.Queue()
        self._threads = []
        self._offset: Optional[int] = None
        # Chats, in denen nach einer Rueckfrage die Haupttastatur zurueckkommen soll.
        self._tastatur_zurueck: set = set()
        # Chats, deren naechste Zahl als neuer Schwellenwert gilt.
        self._erwartet_schwellenwert: set = set()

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

    def senden(self, chat_id: int, text: str, tastatur: Optional[dict] = None) -> None:
        self._ausgaenge.put((chat_id, text, tastatur))

    def benachrichtigen(self, text: str) -> None:
        """Sendet eine Meldung an alle freigegebenen Benutzer (privater Chat)."""
        for benutzer_id in self.konfiguration.erlaubte_benutzer_ids:
            self.senden(benutzer_id, text)

    def _menue_eintragen(self) -> None:
        try:
            self._api(
                "setMyCommands",
                {"commands": [{"command": b, "description": t} for b, t in MENUE_BEFEHLE]},
            )
        except TelegramFehler as fehler:
            PROTOKOLL.warning("Telegram-Befehlsmenue nicht gesetzt: %s", fehler)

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
            chat_id, text, markup = ausgang
            if markup is None and chat_id in self._tastatur_zurueck:
                markup = HAUPTTASTATUR
            if markup is not None and markup.get("is_persistent") is False:
                self._tastatur_zurueck.add(chat_id)
            else:
                self._tastatur_zurueck.discard(chat_id)
            daten = {"chat_id": chat_id, "text": text}
            if markup is not None:
                daten["reply_markup"] = markup
            try:
                self._api("sendMessage", daten)
            except TelegramFehler as fehler:
                PROTOKOLL.error("Telegram-Versand: %s", fehler)

    def _empfangsschleife(self) -> None:
        self._menue_eintragen()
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
        if text.startswith(TON_PRAEFIX) and text not in KNOPF_BEFEHLE:
            self._erwartet_schwellenwert.discard(chat_id)
            name = text[len(TON_PRAEFIX):].strip()
            self.befehle.put(BotBefehl("alarmton_fest", chat_id, benutzer_id, name))
            return
        text = KNOPF_BEFEHLE.get(text, text)
        if chat_id in self._erwartet_schwellenwert and not text.startswith("/"):
            wert = watt_lesen(text)
            if wert is None:
                self.senden(chat_id, "Bitte eine Zahl in Watt senden, z. B. 15, oder ✖️ Abbrechen.")
                return
            self._erwartet_schwellenwert.discard(chat_id)
            self.befehle.put(BotBefehl("schwellenwert", chat_id, benutzer_id, wert))
            return
        self._erwartet_schwellenwert.discard(chat_id)
        teile = text.split(maxsplit=1)
        befehl = teile[0].split("@", maxsplit=1)[0].lower() if text else ""
        argument = teile[1] if len(teile) > 1 else ""
        if befehl == "/schwellenwert":
            if argument:
                wert = watt_lesen(argument)
                if wert is None:
                    self.senden(chat_id, "Ungueltige Zahl. Beispiel: /schwellenwert 15")
                else:
                    self.befehle.put(BotBefehl("schwellenwert", chat_id, benutzer_id, wert))
                return
            self._erwartet_schwellenwert.add(chat_id)
            aktuell = self.status.snapshot()["schwellenwert"]
            self.senden(
                chat_id,
                ("" if aktuell is None else f"Aktueller Schwellenwert: {aktuell:g} W.\n")
                + "Neuen Wert antippen oder als Zahl in Watt senden.",
                schwellenwert_tastatur(),
            )
        elif befehl == "/alarmton_waehlen":
            self.befehle.put(BotBefehl("alarmton_liste", chat_id, benutzer_id))
        elif befehl == "/start":
            self.senden(chat_id, HILFE, HAUPTTASTATUR)
        elif befehl == "/hilfe":
            self.senden(chat_id, HILFE)
        elif befehl == "/knoepfe":
            self.senden(chat_id, "Knoepfe eingeblendet. Ausblenden mit /knoepfe_aus.", HAUPTTASTATUR)
        elif befehl == "/knoepfe_aus":
            self.senden(chat_id, "Knoepfe ausgeblendet. Wieder einblenden mit /knoepfe.", KEINE_TASTATUR)
        elif befehl == "/status":
            self.senden(chat_id, self.status.als_text())
        elif befehl == "/strom_aus":
            self.senden(
                chat_id,
                "Shelly wirklich ausschalten? Knopf druecken oder /strom_aus_bestaetigen senden.",
                BESTAETIGUNGSTASTATUR,
            )
        elif befehl == "/abbrechen":
            self.senden(chat_id, "Abgebrochen.")
        elif befehl in self.AKTIONEN:
            self.befehle.put(BotBefehl(self.AKTIONEN[befehl], chat_id, benutzer_id))
        else:
            self.senden(chat_id, "Unbekannter Befehl. /hilfe zeigt alle Befehle.")

    def _audio_empfangen(self, nachricht: dict, chat_id: int) -> None:
        information = nachricht.get("document") or nachricht.get("audio") or {}
        name = str(information.get("file_name", ""))
        endung = Path(name).suffix.lower()
        if endung not in AUDIO_ENDUNGEN:
            self.senden(
                chat_id,
                f"Nicht unterstuetztes Dateiformat. Erlaubt: {AUDIO_FORMATE}.",
            )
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
            self._datei_herunterladen(dateipfad, endung)
            self.status.aktualisieren(audio_vorhanden=True)
            self.senden(
                chat_id,
                f"Audiodatei ({endung[1:].upper()}) gespeichert. Wiedergabe mit /abspielen.",
            )
        except (TelegramFehler, OSError, KeyError, AudioFormatFehler) as fehler:
            self._temporaer().unlink(missing_ok=True)
            PROTOKOLL.error("Telegram-Audio: %s", fehler)
            self.senden(chat_id, f"Audiodatei abgelehnt: {fehler}")

    def _temporaer(self) -> Path:
        return self.upload_verzeichnis / "upload.tmp"

    def _datei_herunterladen(self, dateipfad: str, endung: str = ".wav") -> None:
        self.upload_verzeichnis.mkdir(mode=0o700, parents=True, exist_ok=True)
        anfrage = urllib.request.Request(
            f"https://api.telegram.org/file/bot{self.konfiguration.bot_token}/{dateipfad}"
        )
        temporaer = self._temporaer()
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
        self._audio_pruefen(temporaer)
        ziel = self.upload_verzeichnis / f"letzte{endung}"
        temporaer.replace(ziel)
        for alt in self.upload_verzeichnis.glob("letzte.*"):
            if alt != ziel:
                alt.unlink(missing_ok=True)
        self.audio_datei = ziel

    def _audio_pruefen(self, pfad: Path) -> None:
        dauer = audiodauer(pfad)
        if dauer <= 0 or dauer > self.konfiguration.max_audio_sekunden:
            raise AudioFormatFehler(
                f"Die Audiodatei ist leer oder laenger als {self.konfiguration.max_audio_sekunden:g} Sekunden."
            )
