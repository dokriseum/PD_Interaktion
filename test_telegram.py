import io
import queue
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from kuechenwaechter import (
    AlarmLogik,
    Konfiguration,
    telegram_befehle_verarbeiten,
)
from telegram_bot import (
    Betriebsstatus,
    BotBefehl,
    TelegramBot,
    TelegramFehler,
    TelegramKonfiguration,
)


class TelegramKonfigurationTest(unittest.TestCase):
    def test_fehlende_datei_deaktiviert_bot(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            cfg = TelegramKonfiguration.laden(Path(verzeichnis) / "fehlt.json")
        self.assertFalse(cfg.aktiviert)

    def test_aktivierter_bot_benoetigt_token(self):
        with self.assertRaises(TelegramFehler):
            TelegramKonfiguration(aktiviert=True)

    def test_ungueltige_benutzerliste_wird_abgelehnt(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            pfad = Path(verzeichnis) / "telegram.json"
            pfad.write_text('{"erlaubte_benutzer_ids": 42}', encoding="utf-8")
            with self.assertRaises(TelegramFehler):
                TelegramKonfiguration.laden(pfad)


class TelegramBotTest(unittest.TestCase):
    def setUp(self):
        self.verzeichnis = tempfile.TemporaryDirectory()
        self.befehle = queue.Queue()
        self.status = Betriebsstatus()
        self.bot = TelegramBot(
            TelegramKonfiguration(
                aktiviert=True,
                bot_token="123:abc",
                erlaubte_benutzer_ids=(42,),
            ),
            self.befehle,
            self.status,
            Path(self.verzeichnis.name),
            oeffner=Mock(),
        )
        self.bot.senden = Mock()

    def tearDown(self):
        self.verzeichnis.cleanup()

    @staticmethod
    def update(text=None, benutzer_id=42, dokument=None):
        nachricht = {
            "from": {"id": benutzer_id},
            "chat": {"id": 99},
        }
        if text is not None:
            nachricht["text"] = text
        if dokument is not None:
            nachricht["document"] = dokument
        return {"update_id": 1, "message": nachricht}

    def test_unbekannter_benutzer_darf_nichts_ausfuehren(self):
        self.bot._verarbeite_update(self.update("/strom_an", benutzer_id=7))
        self.assertTrue(self.befehle.empty())
        self.assertIn("Benutzer-ID: 7", self.bot.senden.call_args.args[1])

    def test_alarm_befehl_wird_in_warteschlange_gelegt(self):
        self.bot._verarbeite_update(self.update("/alarm_an@mein_bot"))
        befehl = self.befehle.get_nowait()
        self.assertEqual(befehl, BotBefehl("alarm_an", 99, 42))

    def test_alarmton_befehle_werden_in_warteschlange_gelegt(self):
        self.bot._verarbeite_update(self.update("/alarmton_rotation"))
        self.assertEqual(self.befehle.get_nowait().aktion, "alarmton_rotation")
        self.bot._verarbeite_update(self.update("/alarmton_zufall"))
        self.assertEqual(self.befehle.get_nowait().aktion, "alarmton_zufall")

    def test_knopf_beschriftung_loest_befehl_aus(self):
        self.bot._verarbeite_update(self.update("🔔 Alarm an"))
        self.assertEqual(self.befehle.get_nowait().aktion, "alarm_an")
        self.bot._verarbeite_update(self.update("🔁 Ton: Rotation"))
        self.assertEqual(self.befehle.get_nowait().aktion, "alarmton_rotation")

    def test_alle_knoepfe_sind_bekannte_befehle(self):
        from telegram_bot import KNOPF_BEFEHLE, MENUE_BEFEHLE

        bekannt = set(TelegramBot.AKTIONEN) | {
            "/start", "/hilfe", "/status", "/strom_aus", "/abbrechen", "/knoepfe", "/knoepfe_aus",
            "/schwellenwert", "/alarmton_waehlen",
        }
        self.assertLessEqual(set(KNOPF_BEFEHLE.values()), bekannt)
        self.assertLessEqual({f"/{b}" for b, _ in MENUE_BEFEHLE}, bekannt)

    def test_knoepfe_ein_und_ausblenden(self):
        from telegram_bot import HAUPTTASTATUR, KEINE_TASTATUR

        self.bot._verarbeite_update(self.update("/knoepfe"))
        self.assertIs(self.bot.senden.call_args.args[2], HAUPTTASTATUR)
        self.bot._verarbeite_update(self.update("/knoepfe_aus"))
        self.assertIs(self.bot.senden.call_args.args[2], KEINE_TASTATUR)

    def test_strom_aus_knopf_zeigt_bestaetigung_und_stellt_tastatur_wieder_her(self):
        from telegram_bot import BESTAETIGUNGSTASTATUR, HAUPTTASTATUR

        bot = TelegramBot(
            self.bot.konfiguration, self.befehle, self.status,
            Path(self.verzeichnis.name), oeffner=Mock(),
        )
        bot._api = Mock()
        bot._verarbeite_update(self.update("⏻ Strom aus"))
        self.assertTrue(self.befehle.empty())
        bot._verarbeite_update(self.update("✅ Ja, Strom ausschalten"))
        self.assertEqual(self.befehle.get_nowait().aktion, "strom_aus")
        bot.senden(99, "Shelly-Ausgang ausgeschaltet.")
        bot.senden(99, "Folgenachricht")
        bot._ausgaenge.put(None)
        bot._sendeschleife()
        markups = [c.args[1].get("reply_markup") for c in bot._api.call_args_list]
        self.assertEqual(markups, [BESTAETIGUNGSTASTATUR, HAUPTTASTATUR, None])

    def test_schwellenwert_knopf_fragt_und_nimmt_zahl_an(self):
        self.status.aktualisieren(schwellenwert=10.0)
        self.bot._verarbeite_update(self.update("⚡ Schwellenwert"))
        self.assertIn("10 W", self.bot.senden.call_args.args[1])
        self.assertTrue(self.befehle.empty())
        self.bot._verarbeite_update(self.update("abc"))
        self.assertTrue(self.befehle.empty())
        self.bot._verarbeite_update(self.update("12,5 W"))
        befehl = self.befehle.get_nowait()
        self.assertEqual((befehl.aktion, befehl.wert), ("schwellenwert", 12.5))
        # Danach gelten Zahlen wieder nicht mehr als Schwellenwert.
        self.bot._verarbeite_update(self.update("30"))
        self.assertTrue(self.befehle.empty())

    def test_schwellenwert_direkt_als_befehl(self):
        self.bot._verarbeite_update(self.update("/schwellenwert 40"))
        self.assertEqual(self.befehle.get_nowait().wert, 40.0)

    def test_abbrechen_beendet_schwellenwert_eingabe(self):
        self.bot._verarbeite_update(self.update("⚡ Schwellenwert"))
        self.bot._verarbeite_update(self.update("✖️ Abbrechen"))
        self.bot._verarbeite_update(self.update("30"))
        self.assertTrue(self.befehle.empty())

    def test_tonauswahl_knopf_setzt_festen_ton(self):
        self.bot._verarbeite_update(self.update("🎵 Ton waehlen"))
        self.assertEqual(self.befehle.get_nowait().aktion, "alarmton_liste")
        self.bot._verarbeite_update(self.update("🎵 alarm.wav"))
        befehl = self.befehle.get_nowait()
        self.assertEqual((befehl.aktion, befehl.wert), ("alarmton_fest", "alarm.wav"))

    def test_benachrichtigung_geht_an_alle_freigegebenen(self):
        self.bot.benachrichtigen("Alarm!")
        self.bot.senden.assert_called_once_with(42, "Alarm!")

    def test_strom_aus_benoetigt_bestaetigung(self):
        self.bot._verarbeite_update(self.update("/strom_aus"))
        self.assertTrue(self.befehle.empty())
        self.assertIn("bestaetigen", self.bot.senden.call_args.args[1])
        self.bot._verarbeite_update(self.update("/strom_aus_bestaetigen"))
        self.assertEqual(self.befehle.get_nowait().aktion, "strom_aus")

    def test_status_enthaelt_leistung_und_ausgang(self):
        self.status.aktualisieren(leistung=12.5, shelly_ausgang=True)
        self.bot._verarbeite_update(self.update("/status"))
        text = self.bot.senden.call_args.args[1]
        self.assertIn("12.5 W", text)
        self.assertIn("Shelly-Ausgang: an", text)

    def test_nicht_unterstuetztes_format_wird_abgelehnt(self):
        self.bot._verarbeite_update(
            self.update(dokument={"file_id": "x", "file_name": "ton.txt"})
        )
        self.assertIn("MP3", self.bot.senden.call_args.args[1])
        self.bot._oeffner.assert_not_called()

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg nicht installiert")
    def test_gueltige_mp3_wird_mit_endung_gespeichert(self):
        mp3_pfad = Path(self.verzeichnis.name) / "quelle.mp3"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             "sine=frequency=880:duration=1", str(mp3_pfad)],
            check=True,
        )
        mp3 = mp3_pfad.read_bytes()
        alte_wav = self.bot.audio_datei
        alte_wav.write_bytes(Path("audio/alarm/alarm.wav").read_bytes())
        self.bot._api = Mock(return_value={"file_path": "dateien/ton.mp3"})
        self.bot._oeffner = Mock(return_value=io.BytesIO(mp3))
        self.bot._verarbeite_update(
            self.update(dokument={"file_id": "x", "file_name": "Ton.MP3"})
        )
        self.assertEqual(self.bot.audio_datei.name, "letzte.mp3")
        self.assertEqual(self.bot.audio_datei.read_bytes(), mp3)
        self.assertFalse(alte_wav.exists())
        self.assertIn("MP3", self.bot.senden.call_args.args[1])

    @unittest.skipUnless(shutil.which("ffprobe"), "ffmpeg nicht installiert")
    def test_kaputte_mp3_wird_abgelehnt(self):
        self.bot._api = Mock(return_value={"file_path": "dateien/kaputt.mp3"})
        self.bot._oeffner = Mock(return_value=io.BytesIO(b"keine mp3" * 100))
        self.bot._verarbeite_update(
            self.update(dokument={"file_id": "x", "file_name": "kaputt.mp3"})
        )
        self.assertIn("abgelehnt", self.bot.senden.call_args.args[1])
        self.assertFalse(list(Path(self.verzeichnis.name).rglob("letzte.mp3")))

    def test_gueltige_wav_wird_gespeichert(self):
        wav = Path("audio/alarm/alarm.wav").read_bytes()
        self.bot._api = Mock(return_value={"file_path": "dateien/ton.wav"})
        self.bot._oeffner = Mock(return_value=io.BytesIO(wav))
        self.bot._verarbeite_update(
            self.update(
                dokument={"file_id": "x", "file_name": "ton.wav", "file_size": len(wav)}
            )
        )
        self.assertEqual(self.bot.audio_datei.read_bytes(), wav)
        self.assertTrue(self.status.snapshot()["audio_vorhanden"])

    def test_ungueltiger_upload_erhaelt_vorherige_datei(self):
        self.bot.audio_datei.write_bytes(Path("audio/alarm/alarm.wav").read_bytes())
        self.bot._api = Mock(return_value={"file_path": "dateien/kaputt.wav"})
        self.bot._oeffner = Mock(return_value=io.BytesIO(b"keine wav"))
        self.bot._verarbeite_update(
            self.update(dokument={"file_id": "x", "file_name": "kaputt.wav"})
        )
        self.assertEqual(
            self.bot.audio_datei.read_bytes(), Path("audio/alarm/alarm.wav").read_bytes()
        )
        self.assertFalse(self.bot._temporaer().exists())


class TelegramSteuerungTest(unittest.TestCase):
    def setUp(self):
        self.telegram = Mock()
        self.telegram.befehle = queue.Queue()
        self.status = Betriebsstatus()
        self.shelly = Mock()
        self.audio = Mock()
        self.logik = AlarmLogik(Konfiguration())

    def verarbeiten(self, aktion):
        self.telegram.befehle.put(BotBefehl(aktion, 99, 42))
        telegram_befehle_verarbeiten(
            self.telegram,
            self.status,
            self.shelly,
            self.audio,
            self.logik,
        )

    def test_alarm_an_startet_alarmton(self):
        self.verarbeiten("alarm_an")
        self.audio.daueralarm_starten.assert_called_once_with()
        self.assertTrue(self.status.snapshot()["alarmton_aktiv"])
        self.assertTrue(self.status.snapshot()["ueberwachung_aktiv"])
        self.assertIn("Alarmton", self.telegram.senden.call_args.args[1])

    def test_strom_schalten_und_alarmton_stoppen(self):
        self.verarbeiten("strom_an")
        self.shelly.schalten.assert_called_with(True)
        self.assertTrue(self.status.snapshot()["shelly_ausgang"])
        self.status.aktualisieren(alarmton_aktiv=True)
        self.logik.alarm_aktiv = True
        self.verarbeiten("alarm_aus")
        self.audio.daueralarm_stoppen.assert_called()
        self.assertFalse(self.status.snapshot()["alarmton_aktiv"])
        self.assertFalse(self.status.snapshot()["alarm_aktiv"])
        self.assertTrue(self.status.snapshot()["ueberwachung_aktiv"])

    def test_alarmton_modus_wird_umgeschaltet_und_gespeichert(self):
        from unittest.mock import patch
        import json

        with tempfile.TemporaryDirectory() as verzeichnis:
            pfad = Path(verzeichnis) / "einstellungen.json"
            with patch("kuechenwaechter.EINSTELLUNGEN_DATEI", pfad):
                self.verarbeiten("alarmton_rotation")
                self.assertEqual(self.audio.modus, "rotation")
                self.assertEqual(self.status.snapshot()["alarmton_modus"], "rotation")
                self.assertIn("rotierend", self.status.als_text())
                self.assertEqual(json.loads(pfad.read_text())["alarmton_modus"], "rotation")
                self.verarbeiten("alarmton_zufall")
                self.assertEqual(self.audio.modus, "zufall")
                self.assertEqual(json.loads(pfad.read_text())["alarmton_modus"], "zufall")
                self.assertIn("1x zufaellig", self.status.als_text())

    def test_fester_alarmton_wird_gesetzt_und_gespeichert(self):
        from unittest.mock import patch
        import json

        self.audio._alarmdateien.return_value = [Path("a.wav"), Path("b.mp3")]
        with tempfile.TemporaryDirectory() as verzeichnis:
            pfad = Path(verzeichnis) / "einstellungen.json"
            with patch("kuechenwaechter.EINSTELLUNGEN_DATEI", pfad):
                self.telegram.befehle.put(BotBefehl("alarmton_fest", 99, 42, "b.mp3"))
                telegram_befehle_verarbeiten(
                    self.telegram, self.status, self.shelly, self.audio, self.logik
                )
                daten = json.loads(pfad.read_text())
        self.assertEqual(self.audio.modus, "fest")
        self.assertEqual(self.audio.feste_datei, "b.mp3")
        self.assertEqual(daten, {"alarmton_modus": "fest", "alarmton_datei": "b.mp3"})
        self.assertIn("fest: b.mp3", self.status.als_text())

    def test_unbekannter_fester_alarmton_wird_abgelehnt(self):
        self.audio._alarmdateien.return_value = [Path("a.wav")]
        self.audio.modus = "zufall"
        self.telegram.befehle.put(BotBefehl("alarmton_fest", 99, 42, "gibtsnicht.mp3"))
        telegram_befehle_verarbeiten(
            self.telegram, self.status, self.shelly, self.audio, self.logik
        )
        self.assertEqual(self.audio.modus, "zufall")
        self.assertIn("nicht gefunden", self.telegram.senden.call_args.args[1])

    def test_tonliste_wird_als_knoepfe_gesendet(self):
        self.audio._alarmdateien.return_value = [Path("a.wav"), Path("b.mp3")]
        self.verarbeiten("alarmton_liste")
        knoepfe = [
            k["text"] for zeile in self.telegram.senden.call_args.args[2]["keyboard"] for k in zeile
        ]
        self.assertEqual(knoepfe, ["🎵 a.wav", "🎵 b.mp3", "✖️ Abbrechen"])

    def test_schwellenwert_wird_geaendert_und_gespeichert(self):
        from unittest.mock import patch
        import json

        with tempfile.TemporaryDirectory() as verzeichnis:
            pfad = Path(verzeichnis) / "einstellungen.json"
            with patch("kuechenwaechter.EINSTELLUNGEN_DATEI", pfad):
                self.telegram.befehle.put(BotBefehl("schwellenwert", 99, 42, 25.5))
                telegram_befehle_verarbeiten(
                    self.telegram, self.status, self.shelly, self.audio, self.logik
                )
                self.assertEqual(json.loads(pfad.read_text())["schwellenwert_watt"], 25.5)
        self.assertEqual(self.logik.schwellenwert_watt, 25.5)
        self.assertIn("25.5 W", self.status.als_text())
        self.assertFalse(self.logik.aktualisieren(20.0, 0.0))
        self.assertIsNone(self.logik.ueber_schwelle_seit)

    def test_ungueltiger_schwellenwert_wird_abgelehnt(self):
        for wert in (0, -5, float("nan"), 1e9):
            self.telegram.befehle.put(BotBefehl("schwellenwert", 99, 42, wert))
            telegram_befehle_verarbeiten(
                self.telegram, self.status, self.shelly, self.audio, self.logik
            )
            self.assertIn("Ungueltig", self.telegram.senden.call_args.args[1])
        self.assertEqual(self.logik.schwellenwert_watt, 10.0)

    def test_loop_spielt_hochgeladene_datei(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            self.telegram.audio_datei = Path(verzeichnis) / "letzte.wav"
            self.telegram.audio_datei.write_bytes(b"wav")
            self.status.aktualisieren(loop_aktiv=True)
            self.verarbeiten("abspielen")
            self.audio.daueralarm_starten.assert_called_with(
                self.telegram.audio_datei
            )

    def test_einzelwiedergabe_ohne_loop(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            self.telegram.audio_datei = Path(verzeichnis) / "letzte.wav"
            self.telegram.audio_datei.write_bytes(b"wav")
            self.verarbeiten("abspielen")
            self.audio.abspielen.assert_called_with(self.telegram.audio_datei)


if __name__ == "__main__":
    unittest.main()
