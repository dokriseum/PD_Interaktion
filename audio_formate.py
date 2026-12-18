"""Gemeinsame Hilfen fuer unterstuetzte Audioformate."""

import hashlib
import json
import math
import os
import shutil
import subprocess
import wave
from pathlib import Path


AUDIO_ENDUNGEN = frozenset(
    {
        ".aac",
        ".aif",
        ".aiff",
        ".flac",
        ".m4a",
        ".mp3",
        ".mp4",
        ".oga",
        ".ogg",
        ".opus",
        ".wav",
        ".wma",
    }
)

AUDIO_FORMATE = "WAV, MP3, AAC, M4A/MP4, OGG, OPUS, FLAC, WMA und AIFF"

WAV_CACHE = Path(
    os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")
) / "kuechenwaechter" / "wav"


class AudioFormatFehler(RuntimeError):
    pass


def _pcm_wav_dauer(pfad: Path) -> float:
    """Liefert die Dauer einer unkomprimierten PCM-WAV oder wirft wave.Error."""
    with wave.open(str(pfad), "rb") as audio:
        if audio.getcomptype() != "NONE":
            raise wave.Error("keine PCM-WAV")
        if audio.getnchannels() not in (1, 2) or audio.getframerate() <= 0:
            raise wave.Error("ungueltige WAV-Parameter")
        return audio.getnframes() / audio.getframerate()


def audiodauer(pfad: Path) -> float:
    """Ermittelt die Dauer in Sekunden; prueft dabei, ob ein Audiostream existiert."""
    try:
        return _pcm_wav_dauer(pfad)
    except (wave.Error, EOFError):
        pass

    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise AudioFormatFehler(
            "ffprobe fehlt (Paket ffmpeg); ohne ffmpeg sind nur PCM-WAV-Dateien moeglich."
        )
    try:
        ergebnis = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_type:format=duration",
                "-of", "json",
                "--", str(pfad),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as fehler:
        raise AudioFormatFehler(f"ffprobe fehlgeschlagen: {fehler}") from fehler
    if ergebnis.returncode != 0:
        raise AudioFormatFehler("Datei ist keine lesbare Audiodatei.")
    try:
        daten = json.loads(ergebnis.stdout or "{}")
        if not any(s.get("codec_type") == "audio" for s in daten.get("streams", [])):
            raise AudioFormatFehler("Datei enthaelt keine Tonspur.")
        dauer = float(daten.get("format", {}).get("duration", "nan"))
    except (ValueError, TypeError, AttributeError) as fehler:
        raise AudioFormatFehler("Dauer der Audiodatei nicht ermittelbar.") from fehler
    if not math.isfinite(dauer):
        raise AudioFormatFehler("Dauer der Audiodatei nicht ermittelbar.")
    return dauer


def als_pcm_wav(quelle: Path, cache: Path = WAV_CACHE) -> Path:
    """Gibt eine fuer aplay abspielbare WAV zurueck; wandelt bei Bedarf per ffmpeg um.

    Umgewandelte Dateien werden anhand von Pfad, Groesse und Aenderungszeit
    zwischengespeichert, damit der Alarm ohne Verzoegerung starten kann.
    """
    try:
        _pcm_wav_dauer(quelle)
        return quelle
    except (wave.Error, EOFError, OSError):
        pass

    try:
        info = quelle.stat()
    except OSError as fehler:
        raise AudioFormatFehler(f"Audiodatei fehlt: {quelle}") from fehler
    schluessel = hashlib.sha256(
        f"{quelle.resolve()}:{info.st_size}:{info.st_mtime_ns}".encode()
    ).hexdigest()[:20]
    ziel = cache / f"{quelle.stem}-{schluessel}.wav"
    if ziel.is_file():
        return ziel

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise AudioFormatFehler(
            f"Fuer {quelle.suffix}-Dateien wird ffmpeg benoetigt: sudo apt install ffmpeg"
        )
    try:
        cache.mkdir(parents=True, exist_ok=True)
        # Veraltete Umwandlungen derselben Quelldatei entfernen.
        for alt in cache.glob(f"{quelle.stem}-*.wav"):
            alt.unlink(missing_ok=True)
    except OSError as fehler:
        raise AudioFormatFehler(f"WAV-Zwischenspeicher nicht nutzbar: {fehler}") from fehler

    temporaer = ziel.with_suffix(".tmp.wav")
    try:
        ergebnis = subprocess.run(
            [
                ffmpeg, "-nostdin", "-v", "error", "-y",
                "-i", str(quelle),
                "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le",
                "-f", "wav", str(temporaer),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
            check=False,
        )
        if ergebnis.returncode != 0:
            meldung = (ergebnis.stderr or "").strip().splitlines()
            raise AudioFormatFehler(
                f"Umwandlung von {quelle.name} fehlgeschlagen"
                + (f": {meldung[-1]}" if meldung else ".")
            )
        temporaer.replace(ziel)
    except (OSError, subprocess.TimeoutExpired) as fehler:
        raise AudioFormatFehler(f"Umwandlung von {quelle.name} fehlgeschlagen: {fehler}") from fehler
    finally:
        temporaer.unlink(missing_ok=True)
    return ziel
