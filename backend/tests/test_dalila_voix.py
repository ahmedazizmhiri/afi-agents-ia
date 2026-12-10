"""Voix hébergée de Dalila : dictée et lecture sur les serveurs de l'AFI, sans conservation de l'audio.

Les moteurs sont simulés (la reconnaissance et la synthèse réelles exigent des modèles de plusieurs centaines de
Mo) ; le décodage audio, lui, est réel quand PyAV est installé. Un test d'aller-retour avec les vrais modèles
s'exécute si AFI_TEST_MODELES_VOIX désigne le dossier produit par `python -m app.dalila.voice telecharger`.
"""
from __future__ import annotations

import io
import math
import os
import struct
import wave
from dataclasses import replace
from pathlib import Path

import pytest

from app.core.config import VAR_DIR, check_settings, get_settings
from app.dalila import voice


def wav_bytes(seconds: float, rate: int = 16000, freq: float = 440.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = int(seconds * rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
                               for i in range(frames)))
    return buf.getvalue()


class FakeRecognizer:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def transcribe(self, samples, language, hints):
        self.calls.append({"seconds": len(samples) / voice.SAMPLE_RATE, "language": language, "hints": hints})
        return "nheb terrain fi Sfax", language or "fr"


class FakeSynthesizer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def languages(self):
        return ["ar", "fr"]

    def synthesize(self, text, lang):
        self.calls.append((text, lang))
        return wav_bytes(0.2)


@pytest.fixture()
def hosted(client, monkeypatch):  # noqa: ARG001
    monkeypatch.setenv("AFI_VOICE_MODE", "heberge")
    get_settings.cache_clear()
    voice.reset()
    rec, syn = FakeRecognizer(), FakeSynthesizer()
    monkeypatch.setattr(voice, "engines", lambda: voice.Engines(rec, syn))
    yield rec, syn
    monkeypatch.undo()
    get_settings.cache_clear()
    voice.reset()


def _files() -> set[Path]:
    return {p for p in VAR_DIR.rglob("*") if p.is_file() and not p.name.startswith("test.db")}


def test_mode_navigateur_par_defaut(client):
    assert client.get("/carte/voix").json() == {"mode": "navigateur", "dictee": False, "lecture": [], "duree_max_s": 30}
    r = client.post("/carte/voix/dictee", content=b"x", headers={"Content-Type": "audio/webm"})
    assert r.status_code == 404
    assert client.post("/carte/voix/lecture", json={"texte": "Bonjour", "langue": "fr-FR"}).status_code == 404


def test_configuration_publiee(client, hosted):
    cfg = client.get("/carte/voix")
    assert cfg.json() == {"mode": "heberge", "dictee": True, "lecture": ["ar", "fr"], "duree_max_s": 30}
    assert cfg.headers["cache-control"] == "no-store"


def test_dictee_hebergee_sans_conservation(client, hosted):
    pytest.importorskip("av")
    rec, _ = hosted
    before = _files()
    r = client.post("/carte/voix/dictee?lang=tn", content=wav_bytes(1.5), headers={"Content-Type": "audio/wav"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["texte"] == "nheb terrain fi Sfax" and data["duree_s"] == 1.5
    # Tunisien dicté → reconnaissance en arabe, guidée par les noms du référentiel en écriture arabe
    assert rec.calls[-1]["language"] == "ar" and "صفاقس" in rec.calls[-1]["hints"]
    client.post("/carte/voix/dictee", content=wav_bytes(1.0), headers={"Content-Type": "audio/wav"})
    assert rec.calls[-1]["language"] is None and "Sfax" in rec.calls[-1]["hints"]  # langue détectée
    assert _files() == before  # aucun fichier audio écrit


def test_dictee_des_assistants_marches_guidee_par_leur_vocabulaire(client, hosted):
    pytest.importorskip("av")
    rec, _ = hosted
    r = client.post("/carte/voix/dictee?lang=fr&domaine=marches", content=wav_bytes(1.0),
                    headers={"Content-Type": "audio/wav"})
    assert r.status_code == 200, r.text
    assert "appel d'offres" in rec.calls[-1]["hints"] and "Sfax" not in rec.calls[-1]["hints"]
    client.post("/carte/voix/dictee?lang=ar&domaine=marches", content=wav_bytes(1.0), headers={"Content-Type": "audio/wav"})
    assert "طلب عروض" in rec.calls[-1]["hints"]
    refus = client.post("/carte/voix/dictee?domaine=autre", content=wav_bytes(1.0), headers={"Content-Type": "audio/wav"})
    assert refus.status_code == 422


def test_limites_de_la_dictee(client, hosted):
    pytest.importorskip("av")
    post = lambda body, ctype="audio/wav": client.post("/carte/voix/dictee", content=body,  # noqa: E731
                                                       headers={"Content-Type": ctype})
    assert post(b"\x00" * 10, "application/json").status_code == 415
    too_big = post(b"\x00" * (get_settings().voice_max_bytes + 1))
    assert too_big.status_code == 413 and "volumineux" in too_big.json()["detail"]
    too_long = post(wav_bytes(31))  # ~1 Mo : sous la limite de taille, mais au-delà de 30 s
    assert too_long.status_code == 413 and "30 secondes" in too_long.json()["detail"]
    assert post(b"ceci n'est pas de l'audio" * 20, "audio/webm").status_code == 400
    assert "trop court" in post(wav_bytes(0.1)).json()["detail"]


def test_decodage_compresse_borne_pendant_le_decodage():
    av = pytest.importorskip("av")
    # 40 s d'Opus très compressé (petit fichier) : refusé dès que 30 s sont décodées
    buf = io.BytesIO()
    with av.open(buf, mode="w", format="webm") as out:
        stream = out.add_stream("libopus", rate=48000)
        stream.bit_rate = 8000
        import numpy as np

        for i in range(40 * 50):
            frame = av.AudioFrame.from_ndarray(np.zeros((1, 960), dtype=np.int16), format="s16", layout="mono")
            frame.rate = 48000
            frame.pts = i * 960
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    data = buf.getvalue()
    assert len(data) < 300_000
    with pytest.raises(voice.VoiceError) as err:
        voice.decode(data, 30, "audio/webm")
    assert err.value.code == "audio_trop_long"
    assert len(voice.decode(data, 60, "audio/webm")) / voice.SAMPLE_RATE == pytest.approx(40, abs=0.1)


def test_format_impose_par_le_type_declare(tmp_path):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")
    wav = wav_bytes(1)
    assert len(voice.decode(wav, 30, "audio/wav")) == voice.SAMPLE_RATE
    # Pas de détection automatique : un WAV déclaré WebM est illisible, un type inconnu est refusé
    with pytest.raises(voice.VoiceError) as err:
        voice.decode(wav, 30, "audio/webm")
    assert err.value.code == "audio_illisible"
    with pytest.raises(voice.VoiceError) as err:
        voice.decode(wav, 30, "application/vnd.apple.mpegurl")
    assert err.value.status == 415
    # Une liste de lecture qui désigne un fichier local n'est jamais suivie
    local = tmp_path / "local.wav"
    local.write_bytes(wav)
    playlist = f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:1.0,\nfile:{local.as_posix()}\n#EXT-X-ENDLIST\n"
    for ctype in voice.AUDIO_TYPES:
        with pytest.raises(voice.VoiceError):
            voice.decode(playlist.encode(), 30, ctype)
    # Codec audio inhabituel dans un conteneur accepté : refusé avant décodage
    buf = io.BytesIO()
    with av.open(buf, mode="w", format="wav") as out:
        stream = out.add_stream("adpcm_ima_wav", rate=16000)
        for i in range(20):
            frame = av.AudioFrame.from_ndarray(np.zeros((1, 1017), dtype=np.int16), format="s16", layout="mono")
            frame.rate = 16000
            frame.pts = i * 1017
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    with pytest.raises(voice.VoiceError, match="Codec"):
        voice.decode(buf.getvalue(), 30, "audio/wav")


def test_silence_sans_calcul_de_reconnaissance():
    pytest.importorskip("faster_whisper")
    np = pytest.importorskip("numpy")
    rec = voice.WhisperRecognizer("modele-absent", "int8", 1)

    def no_model():
        raise AssertionError("le modèle ne doit pas tourner sur du silence")

    rec.model = no_model
    # Silence et bruit faible : aucune parole détectée, réponse vide immédiate (pas de détection de langue)
    assert rec.transcribe(np.zeros(3 * voice.SAMPLE_RATE, dtype=np.float32), None, "") == ("", "")
    noise = (np.random.default_rng(0).standard_normal(3 * voice.SAMPLE_RATE) * 0.001).astype(np.float32)
    assert rec.transcribe(noise, "fr", "") == ("", "fr")


def test_service_occupe(client, hosted, monkeypatch):
    pytest.importorskip("av")
    monkeypatch.setattr(voice, "QUEUE_WAIT_S", 0.05)
    slot = voice._slot()
    taken = [slot.acquire(blocking=False) for _ in range(get_settings().voice_workers)]
    try:
        r = client.post("/carte/voix/dictee", content=wav_bytes(1), headers={"Content-Type": "audio/wav"})
        assert r.status_code == 503 and "écrivez votre question" in r.json()["detail"]
    finally:
        for ok in taken:
            if ok:
                slot.release()


def test_lecture_hebergee(client, hosted):
    _, syn = hosted
    texte = "Voici [[ZONE:3:ZI Démo Sfax A]] et le lot [[LOT:12:SFX-A-07]]. ✅ [[CHOIX:Voir les procédures]]"
    r = client.post("/carte/voix/lecture", json={"texte": texte, "langue": "fr-FR"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"
    assert r.headers["cache-control"] == "no-store"
    assert syn.calls[-1] == ("Voici ZI Démo Sfax A et le lot SFX-A-07.", "fr")
    # Même texte : servi depuis le cache, pas de nouvelle synthèse
    client.post("/carte/voix/lecture", json={"texte": texte, "langue": "fr-FR"})
    assert len(syn.calls) == 1
    assert client.post("/carte/voix/lecture", json={"texte": "مرحبا", "langue": "ar-SA"}).status_code == 200
    absent = client.post("/carte/voix/lecture", json={"texte": "Merhaba", "langue": "tr-TR"})
    assert absent.status_code == 404 and "indisponible" in absent.json()["detail"]


def test_texte_a_lire_borne():
    long_text = ("Phrase complète numéro un. " * 80).strip()
    out = voice.speakable(long_text)
    assert len(out) <= voice.MAX_TTS_CHARS and out.endswith(".")
    # Éléments de liste sans ponctuation finale : lus comme des phrases distinctes (pause entre chacun)
    liste = ("Les plus pertinents :\n• [[LOT:33:SFX-A-L03]] — disponible\n   Pourquoi : port à 6 km\n\n"
             "[[CHOIX:Avantages]]\n\nℹ️ Données fictives")
    assert voice.speakable(liste) == ("Les plus pertinents : SFX-A-L03 — disponible. Pourquoi : port à 6 km. "
                                      "Données fictives.")


def test_configuration_verifiee_au_demarrage(tmp_path):
    base = get_settings()
    assert voice.check_config(base) == []
    assert any("AFI_VOICE_MODE" in p for p in check_settings(replace(base, voice_mode="cloud")))
    rien = voice.check_config(replace(base, voice_mode="heberge"))
    assert any("rien à héberger" in p for p in rien)
    absents = voice.check_config(replace(base, voice_mode="heberge", stt_model=str(tmp_path / "absent"),
                                         tts_voices=f"fr={tmp_path / 'fr.onnx'}"))
    assert any("modèle faster-whisper introuvable" in p for p in absents)
    assert any("voix « fr » introuvable" in p for p in absents)


def test_csp_autorise_la_lecture_audio(client):
    csp = client.get("/carte/").headers["content-security-policy"]
    assert "media-src 'self' blob:" in csp


@pytest.mark.skipif(not os.environ.get("AFI_TEST_MODELES_VOIX"), reason="modèles vocaux non fournis")
def test_aller_retour_avec_les_vrais_modeles(client, monkeypatch):  # pragma: no cover - intégration
    root = Path(os.environ["AFI_TEST_MODELES_VOIX"])
    stt = next(p.parent for p in root.glob("whisper-*/model.bin"))
    voices = ";".join(f"{p.name[:2]}={p.as_posix()}" for p in sorted((root / "piper").glob("*.onnx")))
    monkeypatch.setenv("AFI_VOICE_MODE", "heberge")
    monkeypatch.setenv("AFI_STT_MODEL", str(stt))
    monkeypatch.setenv("AFI_TTS_VOIX", voices)
    get_settings.cache_clear()
    voice.reset()
    try:
        audio = client.post("/carte/voix/lecture", json={"texte": voice.SELF_TEST["fr"], "langue": "fr-FR"}).content
        out = client.post("/carte/voix/dictee?lang=fr", content=audio, headers={"Content-Type": "audio/wav"}).json()
        assert "Sfax" in out["texte"] and "port" in out["texte"]
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        voice.reset()
