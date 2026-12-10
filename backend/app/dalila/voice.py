"""Voix hébergée de Dalila : dictée (faster-whisper) et lecture (Piper) sur les serveurs de l'AFI.

- AFI_VOICE_MODE=navigateur (défaut) : API Web Speech du navigateur ; selon le navigateur, l'audio peut être
  transcrit par un service en ligne de l'éditeur.
- AFI_VOICE_MODE=heberge : l'enregistrement du visiteur est transcrit ici, en mémoire, puis oublié ; les réponses
  sont lues par une voix installée sur le serveur. Rien ne quitte l'infrastructure de l'AFI.

Garanties :
- aucun audio n'est écrit sur disque ni journalisé (le journal technique ne garde que durée, langue, temps) ;
- taille plafonnée à la réception, durée plafonnée PENDANT le décodage (un petit fichier très compressé ne peut
  pas se déployer en heures d'audio) ;
- format imposé par le type déclaré (pas de détection automatique par FFmpeg) et codecs audio courants seulement ;
- nombre de traitements simultanés limité (AFI_VOICE_WORKERS) : au-delà, 503 et le visiteur peut écrire ;
- modèles lus depuis des fichiers locaux, jamais téléchargés pendant le service.

Les noms des gouvernorats et des zones servent d'indices à la reconnaissance (« Sfax » plutôt que « se fax »).

Ligne de commande (depuis backend/) :
    python -m app.dalila.voice telecharger --dossier /opt/afi-modeles-voix   # machine reliée à Internet
    python -m app.dalila.voice verifier                                      # auto-test lecture → dictée
"""
from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import json
import logging
import re
import sys
import threading
import time
import wave
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import Settings, get_settings

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MIN_SECONDS = 0.3
QUEUE_WAIT_S = 8.0  # attente maximale d'un créneau de traitement avant de répondre « occupé »
MAX_TTS_CHARS = 1200
# Type déclaré → démultiplexeur FFmpeg imposé. Aucune détection automatique : l'audio vient d'Internet, et les
# centaines de formats que FFmpeg sait sonder (listes de lecture, formats exotiques) restent hors d'atteinte.
AUDIO_FORMATS = {
    "audio/webm": "matroska", "video/webm": "matroska",  # certains navigateurs étiquettent l'audio WebM « video/webm »
    "audio/ogg": "ogg", "audio/mp4": "mov", "audio/x-m4a": "mov", "audio/aac": "aac", "audio/mpeg": "mp3",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav",
}
AUDIO_TYPES = set(AUDIO_FORMATS)
AUDIO_CODECS = {"opus", "vorbis", "aac", "mp3", "flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8",
                "pcm_alaw", "pcm_mulaw"}
# Langue choisie par le visiteur → langue de reconnaissance (les dialectes sont reconnus en arabe)
STT_LANG = {"fr": "fr", "en": "en", "ar": "ar", "tn": "ar", "dz": "ar", "ly": "ar", "de": "de", "tr": "tr"}
# Voix dont la licence des données d'entraînement est ouverte (fiches MODEL_CARD du catalogue Piper) :
# siwis et clartts CC BY 4.0, ljspeech domaine public, thorsten CC0. Pas de voix turque par défaut (la seule,
# dfki, est sous licence non commerciale) ; ar_JO-kareem n'indique pas de licence.
DEFAULT_VOICES = ["fr_FR-siwis-medium", "ar_JO-clartts-medium", "en_US-ljspeech-medium", "de_DE-thorsten-medium"]
SELF_TEST = {
    "fr": "Je cherche un terrain de cinq mille mètres carrés à Sfax, près du port.",
    "ar": "أبحث عن قطعة أرض في صفاقس قرب الميناء",
    "en": "I am looking for an industrial plot near the port of Sfax.",
    "de": "Ich suche ein Industriegrundstück in der Nähe des Hafens von Sfax.",
    "tr": "Sfax limanına yakın bir sanayi arsası arıyorum.",
}


class VoiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class Recognizer(Protocol):
    def transcribe(self, samples: Any, language: str | None, hints: str) -> tuple[str, str]: ...


class Synthesizer(Protocol):
    def languages(self) -> list[str]: ...
    def synthesize(self, text: str, lang: str) -> bytes: ...


# ------------------------------------------------------------------------------------------------ décodage
def decode(audio: bytes, max_seconds: float, content_type: str = "audio/wav") -> Any:
    """Audio compressé (WebM/Opus, Ogg, MP4/AAC, WAV…) → échantillons 16 kHz mono float32, en mémoire.

    Le démultiplexeur est imposé par le type déclaré et le codec doit être un codec audio courant. La durée est
    contrôlée au fil du décodage : on s'arrête dès que la limite est dépassée.
    """
    import av
    import numpy as np

    fmt = AUDIO_FORMATS.get(content_type)
    if fmt is None:
        raise VoiceError("format_audio", "Format audio non pris en charge.", 415)
    limit = int(max_seconds * SAMPLE_RATE)
    chunks: list[Any] = []
    total = 0
    try:
        with av.open(io.BytesIO(audio), mode="r", format=fmt) as container:
            if not container.streams.audio:
                raise VoiceError("audio_illisible", "Aucune piste audio dans l'enregistrement.")
            if container.streams.audio[0].codec_context.name not in AUDIO_CODECS:
                raise VoiceError("audio_illisible", "Codec audio non pris en charge. Écrivez votre question.")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            # Itération paresseuse : chaque trame est décodée puis comptée avant la suivante ; None vide le tampon
            for frame in itertools.chain(container.decode(audio=0), [None]):
                for out in resampler.resample(frame):
                    data = out.to_ndarray().reshape(-1)
                    total += data.size
                    if total > limit:
                        raise VoiceError("audio_trop_long",
                                         f"Enregistrement limité à {max_seconds:.0f} secondes.", 413)
                    chunks.append(data)
    except VoiceError:
        raise
    except Exception as exc:  # noqa: BLE001 - données non fiables : toute erreur du décodeur = audio illisible
        raise VoiceError("audio_illisible", "Enregistrement illisible. Réessayez ou écrivez votre question.") from exc
    if total < MIN_SECONDS * SAMPLE_RATE:
        raise VoiceError("audio_vide", "Enregistrement trop court. Réessayez ou écrivez votre question.")
    return np.concatenate(chunks).astype(np.float32) / 32768.0


# ------------------------------------------------------------------------------------------------ moteurs
class WhisperRecognizer:
    """faster-whisper (CTranslate2), une passe à température nulle : rapide et déterministe."""

    def __init__(self, model_path: str, compute: str, workers: int):
        self.model_path = model_path
        self.compute = compute
        self.workers = workers
        self._model = None
        self._lock = threading.Lock()

    def model(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                started = time.perf_counter()
                self._model = WhisperModel(self.model_path, device="cpu", compute_type=self.compute,
                                           num_workers=self.workers, local_files_only=True)
                log.info("Modèle de dictée chargé en %.1f s", time.perf_counter() - started)
            return self._model

    def transcribe(self, samples: Any, language: str | None, hints: str) -> tuple[str, str]:
        # Aucune parole détectée : réponse immédiate. Sans ce contrôle, faster-whisper détecte quand même la
        # langue sur le silence, ce qui coûte plusieurs secondes de calcul pour rien.
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        if not get_speech_timestamps(samples, VadOptions()):
            return "", language or ""
        segments, info = self.model().transcribe(
            samples, language=language, beam_size=1, temperature=0.0, condition_on_previous_text=False,
            vad_filter=True, hotwords=hints or None,
        )
        # Segments sans parole probable : écartés (évite les « hallucinations » sur le silence)
        parts = [s.text.strip() for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
        return " ".join(p for p in parts if p).strip(), info.language


class PiperSynthesizer:
    def __init__(self, voices: dict[str, Path]):
        self.voices = voices
        self._loaded: dict[str, Any] = {}
        self._locks = {lang: threading.Lock() for lang in voices}

    def languages(self) -> list[str]:
        return sorted(self.voices)

    def _voice(self, lang: str):
        if lang not in self._loaded:
            try:
                from piper_tts import PiperVoice
            except ImportError:  # pragma: no cover - versions antérieures de piper-tts
                from piper import PiperVoice
            self._loaded[lang] = PiperVoice.load(self.voices[lang])
        return self._loaded[lang]

    def load(self, lang: str) -> None:
        with self._locks[lang]:
            self._voice(lang)

    def synthesize(self, text: str, lang: str) -> bytes:
        with self._locks[lang]:
            voice = self._voice(lang)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav:
                voice.synthesize_wav(text, wav)
            return buf.getvalue()


def parse_voices(raw: str) -> dict[str, Path]:
    voices = {}
    for chunk in raw.replace("\n", ";").split(";"):
        if chunk.strip():
            lang, _, path = chunk.partition("=")
            voices[lang.strip().lower()[:2]] = Path(path.strip())
    return voices


@dataclass(frozen=True)
class Engines:
    recognizer: Recognizer | None
    synthesizer: Synthesizer | None


@lru_cache(maxsize=4)
def _build(mode: str, model: str, compute: str, voices: str, workers: int) -> Engines:
    if mode != "heberge":
        return Engines(None, None)
    recognizer = WhisperRecognizer(model, compute, workers) if model else None
    synthesizer = PiperSynthesizer(parse_voices(voices)) if voices else None
    return Engines(recognizer, synthesizer)


def engines() -> Engines:
    s = get_settings()
    return _build(s.voice_mode, s.stt_model, s.stt_compute, s.tts_voices, s.voice_workers)


def check_config(settings: Settings) -> list[str]:
    """Réglages de la voix hébergée refusés au démarrage (fichiers absents, bibliothèques manquantes)."""
    if settings.voice_mode != "heberge":
        return []
    problems = []
    if not settings.stt_model and not settings.tts_voices:
        problems.append("AFI_VOICE_MODE=heberge sans AFI_STT_MODEL ni AFI_TTS_VOIX : rien à héberger.")
    if settings.stt_model:
        if not (Path(settings.stt_model) / "model.bin").is_file():
            problems.append(f"AFI_STT_MODEL : modèle faster-whisper introuvable dans {settings.stt_model} "
                            "(python -m app.dalila.voice telecharger).")
        for module in ("faster_whisper", "av", "numpy"):
            if not _importable(module):
                problems.append(f"Dictée hébergée : module {module} absent (pip install -r requirements-voix.txt).")
    if settings.tts_voices:
        for lang, path in parse_voices(settings.tts_voices).items():
            if not path.is_file() or not Path(f"{path}.json").is_file():
                problems.append(f"AFI_TTS_VOIX : voix « {lang} » introuvable ({path} et {path}.json).")
        if not (_importable("piper_tts") or _importable("piper")):
            problems.append("Lecture hébergée : module piper-tts absent (pip install -r requirements-voix.txt).")
    return problems


def _importable(module: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(module) is not None


# ------------------------------------------------------------------------------------------------ service
_slots: dict[int, threading.BoundedSemaphore] = {}
_slots_lock = threading.Lock()


def _slot() -> threading.BoundedSemaphore:
    size = get_settings().voice_workers
    with _slots_lock:
        if size not in _slots:
            _slots[size] = threading.BoundedSemaphore(size)
        return _slots[size]


def _limited(fn, *args):
    slot = _slot()
    if not slot.acquire(timeout=QUEUE_WAIT_S):
        raise VoiceError("occupe", "Le service vocal est occupé. Réessayez dans un instant ou écrivez votre question.",
                         503)
    try:
        return fn(*args)
    finally:
        slot.release()


def require_hosted(kind: str) -> Any:
    eng = engines()
    engine = eng.recognizer if kind == "dictee" else eng.synthesizer
    if engine is None:
        raise VoiceError("desactive", "Voix hébergée non activée sur ce serveur.", 404)
    return engine


_hints: dict[str, tuple[float, str]] = {}

# Vocabulaire des marchés publics (assistants internes) : termes que la reconnaissance confond le plus souvent.
DOMAINES = ("dalila", "marches")
_MARCHES_HINTS = {
    "latin": "AFI, marché, appel d'offres, procédure simplifiée, consultation, cahier des charges, soumissionnaire, "
             "offre, ouverture des plis, commission de contrôle, CCM, HT, TTC, TVA, ordre de service, décompte, "
             "pénalités de retard, réception provisoire, réception définitive, plan prévisionnel, AO-2026",
    "ar": "الوكالة العقارية الصناعية، صفقة عمومية، طلب عروض، الإجراءات المبسطة، كراس الشروط، عارض، فتح العروض، "
          "لجنة مراقبة الصفقات، إذن بالخدمة، كشف حساب، خطايا التأخير، القبول الوقتي، القبول النهائي، المخطط التقديري",
}


def hints(db: Session, lang: str | None, domaine: str = "dalila") -> str:
    """Termes pour guider la reconnaissance : noms propres du référentiel (gouvernorats, zones) pour Dalila,
    vocabulaire des marchés publics pour les assistants internes. Mis en cache 1 h."""
    from .models import Gouvernorat, Zone

    key = "ar" if lang == "ar" else "latin"
    if domaine == "marches":
        return _MARCHES_HINTS[key]
    hit = _hints.get(key)
    if hit and time.monotonic() - hit[0] < 3600:
        return hit[1]
    if key == "ar":
        names = [n for n in db.execute(select(Gouvernorat.nom_ar)).scalars() if n]
        words = ["الوكالة العقارية الصناعية", "منطقة صناعية", "مقسم", *names]
    else:
        names = [n for n in db.execute(select(Gouvernorat.nom_fr)).scalars() if n]
        zones = [n for n in db.execute(select(Zone.nom)).scalars() if n]
        words = ["AFI", "zone industrielle", "lot", "m²", *names, *zones]
    text = ", ".join(dict.fromkeys(words))[:400]
    _hints[key] = (time.monotonic(), text)
    return text


def transcribe(audio: bytes, lang: str | None, db: Session, content_type: str = "audio/wav",
               domaine: str = "dalila") -> dict[str, Any]:
    recognizer = require_hosted("dictee")
    settings = get_settings()
    if len(audio) > settings.voice_max_bytes:
        raise VoiceError("audio_trop_lourd", "Enregistrement trop volumineux.", 413)
    language = STT_LANG.get((lang or "").lower())
    started = time.perf_counter()

    def work():
        samples = decode(audio, settings.voice_max_seconds, content_type)
        text, detected = recognizer.transcribe(samples, language, hints(db, language, domaine))
        return text, detected, len(samples) / SAMPLE_RATE

    text, detected, seconds = _limited(work)
    elapsed = int((time.perf_counter() - started) * 1000)
    log.info("Dictée : %.1f s d'audio, langue %s, %d ms", seconds, detected, elapsed)  # jamais le texte ni l'audio
    return {"texte": text[:get_settings().max_question_chars], "langue": detected,
            "duree_s": round(seconds, 1), "traitement_ms": elapsed}


_TAG_NAMED = re.compile(r"\[\[(?:ZONE|LOT):\d+:([^\]]+)\]\]")
_TAG_OTHER = re.compile(r"\[\[(?:CHOIX|PDF):[^\]]*\]\]")
_SYMBOLS = re.compile("[•✅⛔⚠📄🔊ℹ️]")
_PAUSES = ".!?؟…:;,،"
_cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_cache_lock = threading.Lock()
CACHE_SIZE = 24


def speakable(text: str) -> str:
    """Texte lisible à voix haute : balises remplacées par leur libellé ou retirées, symboles ôtés."""
    text = _SYMBOLS.sub("", _TAG_OTHER.sub("", _TAG_NAMED.sub(r"\1", text)))
    # Une ligne (élément de liste, souvent sans point final) est lue comme une phrase : pause entre les éléments
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    text = " ".join(line if line[-1] in _PAUSES else f"{line}." for line in lines if line)
    if len(text) > MAX_TTS_CHARS:  # coupe à la dernière fin de phrase avant la limite
        cut = text[:MAX_TTS_CHARS]
        end = max(cut.rfind(c) for c in ".!?؟。")
        text = cut[:end + 1] if end > MAX_TTS_CHARS // 2 else cut
    return text


def synthesize(text: str, lang: str) -> bytes:
    synthesizer = require_hosted("lecture")
    key = (lang or "").lower()[:2]
    if key not in synthesizer.languages():
        raise VoiceError("voix_absente", "Lecture vocale indisponible dans cette langue.", 404)
    clean = speakable(text)
    if not clean:
        raise VoiceError("texte_vide", "Rien à lire.")
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()
    with _cache_lock:
        if (key, digest) in _cache:
            _cache.move_to_end((key, digest))
            return _cache[(key, digest)]
    started = time.perf_counter()
    wav = _limited(synthesizer.synthesize, clean, key)
    log.info("Lecture : %d caractères, langue %s, %d ms", len(clean), key, (time.perf_counter() - started) * 1000)
    with _cache_lock:
        _cache[(key, digest)] = wav
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return wav


def status() -> dict[str, Any]:
    settings = get_settings()
    eng = engines()
    return {"mode": settings.voice_mode, "dictee": eng.recognizer is not None,
            "lecture": eng.synthesizer.languages() if eng.synthesizer else [],
            "duree_max_s": int(settings.voice_max_seconds)}


def warm_up() -> None:
    """Charge les modèles en arrière-plan au démarrage (la première dictée n'attend pas le chargement)."""
    eng = engines()

    def load():
        try:
            if isinstance(eng.recognizer, WhisperRecognizer):
                eng.recognizer.model()
            if isinstance(eng.synthesizer, PiperSynthesizer):
                for lang in eng.synthesizer.languages():
                    eng.synthesizer.load(lang)
        except Exception:  # noqa: BLE001 - le service reste disponible à l'écrit
            log.exception("Chargement des modèles vocaux impossible")

    if eng.recognizer or eng.synthesizer:
        threading.Thread(target=load, name="voix-prechargement", daemon=True).start()


def reset() -> None:
    """Oublie moteurs, indices et cache (tests, changement de configuration)."""
    _build.cache_clear()
    _hints.clear()
    with _cache_lock:
        _cache.clear()


# --------------------------------------------------------------------------------------- ligne de commande
def download(dest: Path, model: str, voices: list[str]) -> dict[str, str]:  # pragma: no cover - réseau
    import faster_whisper
    from piper_tts.download_voices import download_voice

    dest.mkdir(parents=True, exist_ok=True)
    stt_dir = dest / f"whisper-{model}"
    faster_whisper.download_model(model, output_dir=str(stt_dir))
    (dest / "piper").mkdir(exist_ok=True)
    pairs = []
    for name in voices:
        download_voice(name, dest / "piper")
        pairs.append(f"{name[:2]}={(dest / 'piper' / f'{name}.onnx').as_posix()}")
    return {"AFI_VOICE_MODE": "heberge", "AFI_STT_MODEL": stt_dir.as_posix(), "AFI_TTS_VOIX": ";".join(pairs)}


def self_test() -> dict[str, Any]:  # pragma: no cover - nécessite les modèles
    """Aller-retour : chaque voix lit une phrase, la dictée la retranscrit. Mesure aussi les temps."""
    eng = engines()
    if not eng.synthesizer or not eng.recognizer:
        raise VoiceError("desactive", "L'auto-test exige AFI_VOICE_MODE=heberge, AFI_STT_MODEL et AFI_TTS_VOIX.")
    from ..core import db as core_db

    results = {}
    with core_db.session() as db:
        for lang in eng.synthesizer.languages():
            sentence = SELF_TEST.get(lang, SELF_TEST["fr"])
            t0 = time.perf_counter()
            wav = eng.synthesizer.synthesize(sentence, lang)
            t1 = time.perf_counter()
            out = transcribe(wav, lang, db)
            results[lang] = {"phrase": sentence, "transcription": out["texte"], "langue": out["langue"],
                             "lecture_ms": int((t1 - t0) * 1000), "dictee_ms": out["traitement_ms"],
                             "audio_s": out["duree_s"]}
    return results


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - outil d'exploitation
    parser = argparse.ArgumentParser(prog="python -m app.dalila.voice", description="Voix hébergée de Dalila.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_dl = sub.add_parser("telecharger", help="télécharger le modèle de dictée et les voix (machine reliée à Internet)")
    p_dl.add_argument("--dossier", required=True)
    p_dl.add_argument("--modele", default="small", help="tiny, base, small (défaut), medium…")
    p_dl.add_argument("--voix", default=",".join(DEFAULT_VOICES))
    sub.add_parser("verifier", help="auto-test aller-retour lecture → dictée avec la configuration courante")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "telecharger":
            env = download(Path(args.dossier), args.modele, [v.strip() for v in args.voix.split(",") if v.strip()])
            print("Modèles téléchargés. Lignes à placer dans backend/.env :")
            for key, value in env.items():
                print(f"{key}={value}")
            print("Licence de chaque voix : fichiers MODEL_CARD sur https://huggingface.co/rhasspy/piper-voices",
                  file=sys.stderr)
            return 0
        problems = check_config(get_settings())
        if problems:
            print("ERREUR : " + " ".join(problems), file=sys.stderr)
            return 2
        print(json.dumps(self_test(), ensure_ascii=False, indent=2))
        return 0
    except VoiceError as exc:
        print(f"ERREUR : {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
