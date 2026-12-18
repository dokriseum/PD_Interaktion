"""LCD 20x4 mit PCF8574-I2C-Adapter fuer den Kuechenwaechter."""

import math
import time
from typing import Optional


class LcdFehler(RuntimeError):
    """Das LCD kann nicht angesprochen werden."""


def _ascii(text: str) -> str:
    ersetzungen = str.maketrans(
        {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}
    )
    return text.translate(ersetzungen).encode("ascii", "replace").decode("ascii")


def anzeige_zeilen(
    leistung_watt: Optional[float],
    schwellenwert_watt: float,
    aktiv_sekunden: Optional[float],
    alarm_nach_sekunden: float,
    alarm_aktiv: bool,
    messfehler: bool = False,
    ueberwachung_aktiv: bool = True,
) -> tuple:
    if messfehler:
        return (
            "ALARM + MESSFEHLER" if alarm_aktiv else "MESSFEHLER",
            "Shelly nicht lesbar",
            "WLAN und IP pruefen",
            "Alarm laeuft" if alarm_aktiv else "Vorlauf zurueckgesetzt",
        )

    if not ueberwachung_aktiv:
        return (
            "Kuechenwaechter",
            f"Leistung: {leistung_watt:.1f} W" if leistung_watt is not None else "Leistung: -- W",
            f"Schwelle: {schwellenwert_watt:.1f} W",
            "Ueberwachung AUS",
        )

    if alarm_aktiv:
        vierte_zeile = f"Alarm aktiv seit {aktiv_sekunden or 0:.0f} s"
    elif aktiv_sekunden is None:
        vierte_zeile = "Status: Bereit"
    else:
        rest = max(0, math.ceil(alarm_nach_sekunden - aktiv_sekunden))
        vierte_zeile = f"Alarm in {rest} s"

    return (
        "!!! ALARM !!!" if alarm_aktiv else "Kuechenwaechter",
        f"Leistung: {leistung_watt:.1f} W" if leistung_watt is not None else "Leistung: -- W",
        f"Schwelle: {schwellenwert_watt:.1f} W",
        vierte_zeile,
    )


class Lcd2004:
    RS = 0x01
    ENABLE = 0x04
    HINTERGRUND = 0x08
    ZEILENADRESSEN = (0x00, 0x40, 0x14, 0x54)

    def __init__(self, bus_nummer: int, adresse: int, bus=None):
        if bus is None:
            try:
                import smbus
            except ImportError as fehler:
                raise LcdFehler(
                    "python3-smbus fehlt. Installation: sudo apt install python3-smbus"
                ) from fehler
            try:
                bus = smbus.SMBus(bus_nummer)
            except OSError as fehler:
                raise LcdFehler(f"I2C-Bus {bus_nummer} kann nicht geoeffnet werden: {fehler}") from fehler
        self._bus = bus
        self.adresse = adresse
        self._initialisieren()

    def _schreiben(self, wert: int) -> None:
        try:
            self._bus.write_byte(self.adresse, wert)
        except OSError as fehler:
            raise LcdFehler(f"LCD an I2C-Adresse 0x{self.adresse:02X} antwortet nicht: {fehler}") from fehler

    def _nibble(self, wert: int, daten: bool = False) -> None:
        ausgabe = wert | self.HINTERGRUND | (self.RS if daten else 0)
        self._schreiben(ausgabe | self.ENABLE)
        time.sleep(0.0005)
        self._schreiben(ausgabe)
        time.sleep(0.0001)

    def _senden(self, wert: int, daten: bool = False) -> None:
        self._nibble(wert & 0xF0, daten)
        self._nibble((wert << 4) & 0xF0, daten)

    def _initialisieren(self) -> None:
        time.sleep(0.05)
        for _ in range(3):
            self._nibble(0x30)
            time.sleep(0.005)
        self._nibble(0x20)
        self._senden(0x28)
        self._senden(0x08)
        self._senden(0x01)
        time.sleep(0.002)
        self._senden(0x06)
        self._senden(0x0C)

    def schreibe_zeilen(self, zeilen) -> None:
        if len(zeilen) != 4:
            raise ValueError("Das LCD 20x4 benoetigt genau vier Zeilen.")
        for adresse, zeile in zip(self.ZEILENADRESSEN, zeilen):
            self._senden(0x80 | adresse)
            for zeichen in _ascii(str(zeile))[:20].ljust(20):
                self._senden(ord(zeichen), daten=True)

    def anzeigen(
        self,
        leistung_watt: Optional[float],
        schwellenwert_watt: float,
        aktiv_sekunden: Optional[float],
        alarm_nach_sekunden: float,
        alarm_aktiv: bool,
        messfehler: bool = False,
        ueberwachung_aktiv: bool = True,
    ) -> None:
        self.schreibe_zeilen(
            anzeige_zeilen(
                leistung_watt,
                schwellenwert_watt,
                aktiv_sekunden,
                alarm_nach_sekunden,
                alarm_aktiv,
                messfehler,
                ueberwachung_aktiv,
            )
        )
