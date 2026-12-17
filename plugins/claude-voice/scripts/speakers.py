"""Perfiles de hablante de claude-voice: inscripción, listado y borrado.

Solo tiene sentido en un equipo que usan varias personas (una sala de
reuniones, un aula, un espacio de demostraciones...): un desarrollador en su
propio equipo no lo necesita. Todo se queda en esta máquina, en
~/.local/share/claude-voice/speakers/<nombre>/ (permisos 700):

  profile.json   nombre, tipo (equipo o invitado), fechas, consentimiento y la
                 huella de voz (x-vector medio) de cada modelo disponible
  audio/         solo para el equipo: los clips de la inscripción, para poder
                 recalcular la huella con otro modelo sin volver a grabar

A los invitados nunca se les guarda el audio, y su perfil caduca (por defecto
en 1 día). Las voces y huellas son datos biométricos: no se copian a ningún
repositorio ni salen de esta máquina.
"""

import json
import os
import re
import shutil
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

DATA_DIR = Path(os.environ.get("CLAUDE_VOICE_DATA", Path.home() / ".local/share/claude-voice"))
SPEAKERS_DIR = DATA_DIR / "speakers"
VOSK_SPK_MODEL = Path(os.environ.get("CLAUDE_VOICE_SPK_MODEL", DATA_DIR / "vosk-model-spk-0.4"))
VOSK_SPK_ID = "vosk-spk-0.4"
MIN_SPEECH = 1.5          # segundos de voz para que una frase valga como muestra
GUEST_DEFAULT_TTL = "1d"
MAX_TTL_DAYS = 30

PROMPTS = [
    "Revisa el fichero de configuración y dime qué variables no se usan",
    "Añade un test que compruebe que el login falla con una contraseña vacía",
    "Explícame por qué este endpoint tarda tanto en responder cuando hay muchos usuarios",
    "Crea una rama nueva y prepara el cambio para la revisión de mañana",
    "Resume en tres puntos lo que hemos hecho esta semana en el proyecto",
    "Busca dónde se calcula la nota media y comprueba si redondea bien",
    "Cambia el color del botón de enviar y haz que se vea mejor en móvil",
    "Qué diferencia hay entre usar una cola de mensajes y llamar directamente al servicio",
    "Lanza los tests de integración y avísame si alguno falla",
    "Escribe un borrador del correo para el cliente explicando el retraso",
    "Refactoriza esta función para que sea más fácil de leer, sin cambiar su comportamiento",
    "Mira los logs de ayer por la tarde y dime si hubo errores en el servidor de pruebas",
]

CONSENT = """\
Inscripción de voz en este equipo ({host})

  · Vas a leer unas {n} frases (alrededor de un minuto).
  · Con ellas se calcula una huella de tu voz para que el asistente sepa quién
    le habla y pueda dirigirse a ti por tu nombre.
  · La huella es un dato biométrico. Se guarda solo en este equipo, en
    {path}, y no se envía a ningún sitio.
  · {audio}
  · Puedes borrarlo todo cuando quieras: claude-voice --forget {name}
"""


# --------------------------------------------------------------------------
# Almacenamiento
# --------------------------------------------------------------------------

def slug(name):
    s = re.sub(r"[^a-z0-9áéíóúüñ_-]+", "-", name.strip().lower()).strip("-")
    if not s:
        raise SystemExit(f"Nombre no válido: {name!r}")
    return s


def _private_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def save_wav(path, pcm, rate):
    _write_private(path, b"")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def parse_ttl(value):
    m = re.fullmatch(r"(\d+)\s*([hd])", value.strip().lower())
    if not m:
        raise SystemExit(f"Caducidad no válida: {value!r} (usa por ejemplo 12h o 2d)")
    delta = timedelta(hours=int(m[1])) if m[2] == "h" else timedelta(days=int(m[1]))
    if delta > timedelta(days=MAX_TTL_DAYS):
        raise SystemExit(f"La caducidad máxima es de {MAX_TTL_DAYS} días")
    return delta


def human_ttl(value):
    n, unit = int(value[:-1]), value[-1].lower()
    return f"{n} {'hora' if unit == 'h' else 'día'}{'s' if n != 1 else ''}"


def load_profiles():
    """Perfiles vigentes; borra antes los caducados."""
    purge_expired()
    out = {}
    for p in sorted(SPEAKERS_DIR.glob("*/profile.json")):
        try:
            out[p.parent.name] = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
    return out


def purge_expired(verbose=False):
    if not SPEAKERS_DIR.is_dir():
        return
    now = datetime.now().astimezone()
    for p in SPEAKERS_DIR.glob("*/profile.json"):
        try:
            expires = json.loads(p.read_text()).get("expires")
        except (OSError, ValueError):
            continue
        if expires and datetime.fromisoformat(expires) <= now:
            shutil.rmtree(p.parent, ignore_errors=True)
            if verbose:
                print(f"  (perfil caducado borrado: {p.parent.name})")


# --------------------------------------------------------------------------
# Huella de voz
# --------------------------------------------------------------------------

def _np():
    import numpy as np
    return np


def normalize(v):
    np = _np()
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def centroid(vectors):
    np = _np()
    return normalize(np.mean([normalize(v) for v in vectors], axis=0))


def distance(a, b):
    return 1 - float(normalize(a) @ normalize(b))


def spk_model():
    if not VOSK_SPK_MODEL.is_dir():
        raise SystemExit(
            f"Falta el modelo de hablante de Vosk en {VOSK_SPK_MODEL}.\n"
            "Ejecuta /claude-voice:voice-enroll en Claude Code para instalarlo.")
    from vosk import SpkModel
    return SpkModel(str(VOSK_SPK_MODEL))


# --------------------------------------------------------------------------
# Inscripción
# --------------------------------------------------------------------------

def _record_phrases(cfg, n, title, offset=0):
    """Graba n frases libres (cada una hasta una pausa) y devuelve
    [(pcm, x-vector, segundos de voz, texto)]."""
    from vosk import KaldiRecognizer, Model, SetLogLevel
    from claude_voice import FRAME_SECONDS, SAMPLE_RATE, Microphone
    SetLogLevel(-1)
    asr = Model(os.path.expanduser(cfg["CLAUDE_VOICE_VOSK_MODEL"]))
    rec = KaldiRecognizer(asr, SAMPLE_RATE, spk_model())
    mic = Microphone(cfg["CLAUDE_VOICE_MIC"])
    pre, buf, got = [], [], []
    print(f"\n{title}")
    print(f"  {len(got) + 1}/{n} → {PROMPTS[offset % len(PROMPTS)]}")
    try:
        while len(got) < n:
            frame = mic.read()
            if frame is None:
                raise SystemExit("El micrófono se ha cerrado.")
            if buf:
                buf.append(frame)
            else:
                pre = (pre + [frame])[-15:]   # 1,5 s: el primer parcial de Vosk llega tarde
                if json.loads(rec.PartialResult()).get("partial"):
                    buf = list(pre)
            if not rec.AcceptWaveform(frame):
                continue
            res = json.loads(rec.Result())
            text, secs = res.get("text", ""), res.get("spk_frames", 0) / 100
            if text and "spk" in res and secs >= MIN_SPEECH:
                got.append((b"".join(buf), res["spk"], secs, text))
                print(f"     ✓ {secs:.1f} s de voz  «{text}»")
                if len(got) < n:
                    print(f"  {len(got) + 1}/{n} → {PROMPTS[(offset + len(got)) % len(PROMPTS)]}")
            elif text:
                print(f"     · demasiado corta ({secs:.1f} s), repítela de corrido")
            buf, pre = [], []
    except KeyboardInterrupt:
        raise SystemExit("\nInscripción cancelada; no se ha guardado nada.")
    finally:
        mic.close()
    return got, SAMPLE_RATE


def enroll(cfg, name, guest=False, expires=None, n=8, n_verify=2):
    key = slug(name)
    if guest and not expires:
        expires = GUEST_DEFAULT_TTL
    ttl = parse_ttl(expires) if expires else None
    keep_audio = not guest
    path = SPEAKERS_DIR / key
    if (path / "profile.json").exists():
        ans = input(f"Ya existe un perfil para «{key}». ¿Sustituirlo? [s/N] ").strip().lower()
        if ans not in ("s", "si", "sí"):
            return 1

    audio_note = ("También se guarda el audio de la inscripción, para recalcular la huella\n"
                  "    si se cambia de modelo sin tener que volver a grabar."
                  if keep_audio else
                  "Como invitado, no se guarda el audio: solo la huella, que se borrará\n"
                  f"    sola en {human_ttl(expires)}.")
    print(CONSENT.format(host=os.uname().nodename, n=n + n_verify, path=path,
                         audio=audio_note, name=key))
    ans = input("¿Das tu consentimiento? [s/N] ").strip().lower()
    if ans not in ("s", "si", "sí"):
        print("Sin consentimiento no se graba nada.")
        return 1

    clips, rate = _record_phrases(
        cfg, n, "Lee cada frase con tu voz normal, a tu distancia habitual del micro, "
                "y haz una pausa al acabar. Ctrl+C cancela.")
    huella = centroid([v for _, v, _, _ in clips])

    others = {k: p for k, p in load_profiles().items() if k != key}
    verify, _ = _record_phrases(cfg, n_verify, "Ahora 2 frases más para comprobar que te reconoce:",
                                offset=n)
    print("\nComprobación (distancia a cada huella; menor = más parecido):")
    for _, v, secs, _ in verify:
        dists = {key: distance(v, huella)}
        for k, p in others.items():
            ref = p.get("models", {}).get(VOSK_SPK_ID)
            if ref:
                dists[k] = distance(v, ref["vector"])
        ranked = sorted(dists.items(), key=lambda kv: kv[1])
        mark = "✓" if ranked[0][0] == key else "✗ se parece más a otra persona"
        print(f"  {secs:.1f} s  " + "  ".join(f"{k}={d:.2f}" for k, d in ranked) + f"  {mark}")

    if path.exists():
        shutil.rmtree(path)
    _private_dir(SPEAKERS_DIR)
    _private_dir(path)
    now = datetime.now().astimezone()
    profile = {
        "name": name.strip(),
        "kind": "guest" if guest else "team",
        "created": now.isoformat(timespec="seconds"),
        "expires": (now + ttl).isoformat(timespec="seconds") if ttl else None,
        "consent": {"accepted": now.isoformat(timespec="seconds"),
                    "host": os.uname().nodename, "audio_kept": keep_audio},
        "models": {VOSK_SPK_ID: {"vector": [round(float(x), 6) for x in huella],
                                 "clips": len(clips)}},
    }
    if keep_audio:
        for sub, items in (("enroll", clips), ("verify", verify)):
            d = _private_dir(path / "audio" / sub)
            for i, (pcm, _, _, _) in enumerate(items):
                save_wav(d / f"{i:02d}.wav", pcm, rate)
    _write_private(path / "profile.json",
                   json.dumps(profile, ensure_ascii=False, indent=2).encode())
    when = f", caduca el {profile['expires'][:16].replace('T', ' ')}" if ttl else ""
    print(f"\nGuardado el perfil de «{profile['name']}» ({'invitado' if guest else 'equipo'}{when}).")
    return 0


# --------------------------------------------------------------------------
# Listado y borrado
# --------------------------------------------------------------------------

def list_speakers():
    profiles = load_profiles()
    if not profiles:
        print(f"No hay perfiles de voz en {SPEAKERS_DIR}.")
        return 0
    print(f"Perfiles de voz en {SPEAKERS_DIR}:\n")
    for key, p in profiles.items():
        kind = "invitado" if p.get("kind") == "guest" else "equipo"
        audio = len(list((SPEAKERS_DIR / key / "audio").glob("*/*.wav")))
        exp = f"  caduca {p['expires'][:16].replace('T', ' ')}" if p.get("expires") else ""
        models = ", ".join(p.get("models", {}))
        print(f"  {key:16s} {kind:9s} desde {p['created'][:10]}  modelos: {models}  "
              f"audio: {audio or 'no'}{exp}")
    return 0


def forget(name, assume_yes=False):
    path = SPEAKERS_DIR / slug(name)
    if not path.exists():
        print(f"No hay ningún perfil «{slug(name)}».")
        return 1
    if not assume_yes:
        ans = input(f"¿Borrar la huella y el audio de «{path.name}»? [s/N] ").strip().lower()
        if ans not in ("s", "si", "sí"):
            return 1
    shutil.rmtree(path)
    print(f"Borrado {path}.")
    return 0


def cli(cfg, args):
    """claude-voice --enroll NOMBRE [--guest] [--expires 1d] [-n 8]
    claude-voice --speakers
    claude-voice --forget NOMBRE [--yes]"""
    import argparse
    ap = argparse.ArgumentParser(prog="claude-voice", description="Perfiles de voz de claude-voice")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--enroll", metavar="NOMBRE")
    g.add_argument("--speakers", action="store_true")
    g.add_argument("--forget", metavar="NOMBRE")
    ap.add_argument("--guest", action="store_true", help="invitado: sin audio y con caducidad")
    ap.add_argument("--expires", help="caducidad del perfil, p. ej. 12h o 2d (invitados: 1d)")
    ap.add_argument("-n", type=int, default=8, help="frases de la inscripción (por defecto 8)")
    ap.add_argument("--yes", action="store_true", help="no pedir confirmación al borrar")
    a = ap.parse_args(args)
    if a.enroll:
        return enroll(cfg, a.enroll, guest=a.guest, expires=a.expires, n=max(4, a.n))
    if a.speakers:
        return list_speakers()
    return forget(a.forget, a.yes)


SPEAKER_FLAGS = ("--enroll", "--speakers", "--forget")


# --------------------------------------------------------------------------
# Identificación durante el dictado
# --------------------------------------------------------------------------

class Identifier:
    """Calcula la huella de cada fragmento dictado y, al enviar el prompt,
    decide quién ha hablado.

    Solo dice un nombre si la distancia a su huella está por debajo del umbral
    y le saca un margen a la segunda persona más cercana; si no, «no
    identificado». Equivocarse de nombre es peor que no decir ninguno."""

    def __init__(self, cfg, asr_model):
        from vosk import KaldiRecognizer
        self._rec_cls = KaldiRecognizer
        self.asr, self.spk = asr_model, spk_model()
        self.threshold = float(cfg.get("CLAUDE_VOICE_SPEAKER_THRESHOLD") or 0.40)
        self.margin = float(cfg.get("CLAUDE_VOICE_SPEAKER_MARGIN") or 0.05)
        self.min_speech = float(cfg.get("CLAUDE_VOICE_SPEAKER_MIN_SPEECH") or MIN_SPEECH)
        self.reset()

    def reset(self):
        import threading
        self.parts = []                     # (x-vector, fragmentos de 10 ms)
        self.lock = threading.Lock()
        self.pending = []

    def add(self, pcm, rate):
        """Procesa un fragmento dictado en segundo plano."""
        import threading
        t = threading.Thread(target=self._embed, args=(pcm, rate), daemon=True)
        t.start()
        self.pending.append(t)

    def _embed(self, pcm, rate):
        rec = self._rec_cls(self.asr, rate, self.spk)
        results = []
        for i in range(0, len(pcm), 6400):
            if rec.AcceptWaveform(pcm[i:i + 6400]):
                results.append(json.loads(rec.Result()))
        results.append(json.loads(rec.FinalResult()))
        with self.lock:
            self.parts += [(r["spk"], r["spk_frames"]) for r in results if "spk" in r]

    def decide(self):
        """{name, key, kind, distance, gap, seconds} o {name: None, reason, ...}."""
        for t in self.pending:
            t.join(timeout=3)
        with self.lock:
            parts = list(self.parts)
        self.reset()
        frames = sum(f for _, f in parts)
        seconds = round(frames / 100, 1)
        if not parts or seconds < self.min_speech:
            return {"name": None, "reason": "poca voz", "seconds": seconds}
        v = normalize(sum(normalize(vec) * f for vec, f in parts))
        refs = {k: p for k, p in load_profiles().items()
                if VOSK_SPK_ID in p.get("models", {})}
        if not refs:
            return {"name": None, "reason": "sin perfiles", "seconds": seconds}
        ranked = sorted((distance(v, p["models"][VOSK_SPK_ID]["vector"]), k)
                        for k, p in refs.items())
        best_d, best = ranked[0]
        gap = ranked[1][0] - best_d if len(ranked) > 1 else 1.0
        info = {"distance": round(best_d, 3), "gap": round(min(gap, 1.0), 3),
                "seconds": seconds, "closest": best}
        if best_d >= self.threshold:
            return {"name": None, "reason": "no se parece a nadie inscrito", **info}
        if gap < self.margin:
            return {"name": None, "reason": "duda entre dos personas", **info}
        p = refs[best]
        return {"name": p.get("name", best), "key": best, "kind": p.get("kind", "team"), **info}


def state_file(runtime_dir, pid=None):
    """Fichero con el hablante del último prompt dictado en esta sesión."""
    return Path(runtime_dir) / f"speaker.{pid or os.getpid()}.json"


def write_state(runtime_dir, decision):
    data = dict(decision, time=time.time())
    _write_private(state_file(runtime_dir), json.dumps(data, ensure_ascii=False).encode())
