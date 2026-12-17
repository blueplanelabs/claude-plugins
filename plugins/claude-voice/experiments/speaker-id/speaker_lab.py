#!/usr/bin/env python3
"""speaker_lab: experimento de identificación de hablante para claude-voice.

Mide si se puede saber quién habla, con dos tipos de audio:
  - la frase de activación (≈1 s): para saludar al activarse;
  - frases libres, como un prompt dictado (varios segundos): para que Claude
    sepa quién le ha hablado y responda por el nombre.

Y con dos modelos, ambos locales y sin conexión una vez descargados:
  - vosk:  x-vectors de vosk-model-spk-0.4 (Kaldi);
  - ecapa: ECAPA-TDNN de SpeechBrain (speechbrain/spkrec-ecapa-voxceleb),
           solo si torch y speechbrain están instalados (ecapa-venv).

Los clips se guardan como WAV para reanalizarlos con otros parámetros.

Uso:
  speaker_lab.py record <nombre> [--cond base] [-n 15]
      Frase de activación: dila una y otra vez; cada detección se guarda.
  speaker_lab.py record <nombre> --free [--cond libre] [-n 20]
      Habla libre: lee las frases de ejemplo o dicta prompts inventados.
      Cada frase (hasta una pausa) se guarda.
  speaker_lab.py synth [--direct]
      Impostores sintéticos con las voces de Piper. Por defecto suenan por el
      altavoz y se graban con el micro; con --direct se guarda el audio tal cual.
  speaker_lab.py eval [--enroll-cond base] [--enroll 10] [--only c1,c2] [-v]
      Inscribe a cada persona con sus primeros clips de --enroll-cond y evalúa
      el resto, más los impostores (carpetas que empiezan por «_»).
      --only libre evalúa solo condiciones cuyo nombre contiene «libre»
      (libre, libre-dia2, synth-libre...).
  speaker_lab.py durations [--enroll-cond libre] [--enroll 5]
      ¿Cuánta voz hace falta? Recorta los clips de prueba a 1, 1,5, 2 y 3 s
      y compara las distancias propias con las del impostor más cercano.

Datos: ~/.local/share/claude-voice/speaker-lab/<nombre>/<cond>/*.wav (o $SPEAKER_LAB_DATA),
más el audio de los perfiles de `claude-voice --enroll` (speakers/<nombre>/audio/):
la inscripción cuenta como condición «libre» y la comprobación, como «libre-verificacion».
Nunca dentro del repositorio: son datos biométricos.
"""

import argparse
import collections
import glob
import json
import os
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))   # claude_voice.py
from claude_voice import (FRAME_SECONDS, SAMPLE_RATE, Microphone, Sounds,  # noqa: E402
                          load_config, phrases, rms, wake_match)

HOME = os.path.expanduser("~/.local/share/claude-voice")
DATA = os.environ.get("SPEAKER_LAB_DATA", os.path.join(HOME, "speaker-lab"))
SPK_MODEL = os.environ.get("VOSK_SPK_MODEL", os.path.join(HOME, "vosk-model-spk-0.4"))
ECAPA_DIR = os.path.join(HOME, "ecapa-model")
PIPER = os.path.expanduser("~/.local/bin/piper")
PIPER_VOICES = os.path.expanduser("~/.local/share/piper-voices")
WINDOW = 3.0      # segundos previos a la detección de la frase que se guardan
TAIL = 0.4        # la detección llega con el parcial, a veces antes del final
FREE_PROMPTS = [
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


def vosk_asr(cfg):
    from vosk import Model, SetLogLevel
    SetLogLevel(-1)
    return Model(os.path.expanduser(cfg["CLAUDE_VOICE_VOSK_MODEL"]))


def save_wav(path, pcm):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)


def load_wav(path):
    with wave.open(path) as w:
        return w.readframes(w.getnframes())


def clip_path(name, cond):
    return os.path.join(DATA, name, cond, time.strftime("%Y%m%d-%H%M%S") + ".wav")


def level(pcm):
    return rms(pcm[: len(pcm) // 2 * 2])


# --------------------------------------------------------------------------
# Captura
# --------------------------------------------------------------------------

def record_wake(cfg, name, cond, n):
    from vosk import KaldiRecognizer
    wake = phrases(cfg["CLAUDE_VOICE_WAKE_WORD"])
    threshold = float(cfg["CLAUDE_VOICE_WAKE_THRESHOLD"])
    rec = KaldiRecognizer(vosk_asr(cfg), SAMPLE_RATE)
    mic = Microphone(cfg["CLAUDE_VOICE_MIC"])
    sounds = Sounds(True)
    ring = collections.deque(maxlen=int(WINDOW / FRAME_SECONDS))
    print(f"Grabando a «{name}» ({cond}). Di «{cfg['CLAUDE_VOICE_WAKE_WORD']}», espera el pitido "
          "y repite. Varía un poco el tono y el ritmo. Ctrl+C para parar.")
    saved = 0
    try:
        while saved < n:
            frame = mic.read()
            if frame is None:
                sys.exit("El micrófono se ha cerrado.")
            ring.append(frame)
            if rec.AcceptWaveform(frame):
                text = json.loads(rec.Result()).get("text", "")
            else:
                text = json.loads(rec.PartialResult()).get("partial", "")
            if not (text and wake_match(text, wake, threshold)):
                continue
            for _ in range(int(TAIL / FRAME_SECONDS)):
                ring.append(mic.read())
            save_wav(clip_path(name, cond), b"".join(ring))
            saved += 1
            print(f"  ✓ {saved}/{n}  «{text}»")
            sounds.play("wake")
            time.sleep(0.3)           # que el pitido no entre en el siguiente clip
            rec.Reset()
            mic.drain()
            ring.clear()
    except KeyboardInterrupt:
        pass
    finally:
        mic.close()


def record_free(cfg, name, cond, n):
    """Guarda cada frase que Vosk cierra por pausa, como un segmento de dictado."""
    from vosk import KaldiRecognizer
    rec = KaldiRecognizer(vosk_asr(cfg), SAMPLE_RATE)
    mic = Microphone(cfg["CLAUDE_VOICE_MIC"])
    pre = collections.deque(maxlen=15)   # 1,5 s: el primer parcial de Vosk llega tarde
    buf = []
    saved = 0
    print(f"Grabando habla libre de «{name}» ({cond}). Lee la frase propuesta o dicta un prompt "
          "inventado, con naturalidad; haz una pausa al acabar cada una. Ctrl+C para parar.\n")
    print(f"  → {FREE_PROMPTS[0]}")
    try:
        while saved < n:
            frame = mic.read()
            if frame is None:
                sys.exit("El micrófono se ha cerrado.")
            if not buf:
                pre.append(frame)
                if json.loads(rec.PartialResult()).get("partial"):
                    buf = list(pre)
            else:
                buf.append(frame)
            if not rec.AcceptWaveform(frame):
                continue
            text = json.loads(rec.Result()).get("text", "")
            if len(text.split()) >= 3 and buf:
                save_wav(clip_path(name, cond), b"".join(buf))
                saved += 1
                print(f"  ✓ {saved}/{n}  {len(buf) * FRAME_SECONDS:.1f} s  «{text}»")
                print(f"\n  → {FREE_PROMPTS[saved % len(FREE_PROMPTS)]}")
            buf = []
            pre.clear()
    except KeyboardInterrupt:
        pass
    finally:
        mic.close()


def piper_voices():
    """(etiqueta, modelo, id de hablante, frecuencia) de cada voz de Piper instalada."""
    out = []
    for onnx in sorted(glob.glob(os.path.join(PIPER_VOICES, "*.onnx"))):
        try:
            meta = json.load(open(onnx + ".json"))
        except (OSError, ValueError):
            continue
        base = os.path.basename(onnx)[:-5]
        for spk in range(meta.get("num_speakers") or 1):
            out.append((f"_piper-{base}-s{spk}", onnx, spk, meta["audio"]["sample_rate"]))
    return out


def resample(pcm, rate):
    x = np.frombuffer(pcm, np.int16).astype(float)
    t = np.arange(0, len(x) / rate, 1 / SAMPLE_RATE)
    return np.interp(t, np.arange(len(x)) / rate, x).astype(np.int16).tobytes()


def cmd_synth(cfg, args):
    voices = piper_voices()
    if not voices:
        sys.exit(f"No hay voces de Piper en {PIPER_VOICES}")
    wake_text = cfg["CLAUDE_VOICE_WAKE_WORD"].split("|")[0].capitalize()
    texts = [("synth", wake_text)] + [("synth-libre", t) for t in FREE_PROMPTS[:4]]
    variants = [(1.0, 0.667), (0.85, 0.8), (1.2, 0.5)]
    asr = vosk_asr(cfg)
    mic = None if args.direct else Microphone(cfg["CLAUDE_VOICE_MIC"])
    if mic:
        print("Reproduciendo por el altavoz y grabando con el micro. No hables mientras suena.")
    tmp = tempfile.mkdtemp(prefix="speaker-lab-")
    try:
        for label, onnx, spk, rate in voices:
            for cond, text in texts:
                for ls, ns in (variants if cond == "synth" else variants[:1]):
                    raw = subprocess.run(
                        [PIPER, "-m", onnx, "-s", str(spk), "--length-scale", str(ls),
                         "--noise-scale", str(ns), "--output-raw"],
                        input=text.encode(), capture_output=True, check=True).stdout
                    if mic:
                        wav = os.path.join(tmp, "x.wav")
                        with wave.open(wav, "wb") as w:
                            w.setnchannels(1)
                            w.setsampwidth(2)
                            w.setframerate(rate)
                            w.writeframes(raw)
                        mic.drain()
                        subprocess.run(["aplay", "-q", wav], stderr=subprocess.DEVNULL)
                        time.sleep(TAIL)
                        frames = []
                        while not mic.frames.empty():
                            frames.append(mic.read())
                        pcm = b"".join(f for f in frames if f)
                    else:
                        pad = b"\0" * SAMPLE_RATE      # 0,5 s de silencio a cada lado
                        pcm = pad + resample(raw, rate) + pad
                    from vosk import KaldiRecognizer
                    r = KaldiRecognizer(asr, SAMPLE_RATE)
                    r.AcceptWaveform(pcm)
                    heard = json.loads(r.FinalResult()).get("text", "")
                    save_wav(clip_path(label, cond), pcm)
                    print(f"  {label:34s} {cond:12s} nivel {level(pcm):6.0f}  «{heard}»")
                    time.sleep(1.05)                     # nombres de fichero distintos
    finally:
        if mic:
            mic.close()
    print("\nSi el nivel es muy bajo (< 100) y Vosk no oye nada, el micro está filtrando el "
          "altavoz: borra las carpetas _piper-* y repite con --direct.")


# --------------------------------------------------------------------------
# Modelos de hablante
# --------------------------------------------------------------------------

def speech_span(asr, pcm):
    """Recorta el clip al tramo con palabras, según Vosk (para ECAPA, que no
    descarta el silencio por sí mismo)."""
    from vosk import KaldiRecognizer
    rec = KaldiRecognizer(asr, SAMPLE_RATE)
    rec.SetWords(True)
    words = []
    for i in range(0, len(pcm), 3200):
        if rec.AcceptWaveform(pcm[i:i + 3200]):
            words += json.loads(rec.Result()).get("result", [])
    words += json.loads(rec.FinalResult()).get("result", [])
    if not words:
        return pcm
    a = max(0, int((words[0]["start"] - 0.15) * SAMPLE_RATE)) * 2
    b = int((words[-1]["end"] + 0.15) * SAMPLE_RATE) * 2
    return pcm[a:b]


class VoskBackend:
    name = "vosk (x-vector)"

    def __init__(self, asr):
        from vosk import SpkModel
        if not os.path.isdir(SPK_MODEL):
            sys.exit(f"Falta el modelo de hablante en {SPK_MODEL}")
        self.asr, self.spk = asr, SpkModel(SPK_MODEL)

    def embed(self, pcm):
        """(vector normalizado, segundos de voz) o (None, 0)."""
        from vosk import KaldiRecognizer
        rec = KaldiRecognizer(self.asr, SAMPLE_RATE, self.spk)
        results = []
        for i in range(0, len(pcm), 3200):
            if rec.AcceptWaveform(pcm[i:i + 3200]):
                results.append(json.loads(rec.Result()))
        results.append(json.loads(rec.FinalResult()))
        results = [r for r in results if "spk" in r]
        if not results:
            return None, 0
        # Varias frases en el clip: media ponderada por duración
        w = np.array([r["spk_frames"] for r in results], float)
        v = sum(np.asarray(r["spk"]) * wi for r, wi in zip(results, w))
        return v / np.linalg.norm(v), w.sum() / 100


class EcapaBackend:
    name = "ecapa (SpeechBrain)"

    def __init__(self, asr):
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        self.torch, self.asr = torch, asr
        self.model = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb", savedir=ECAPA_DIR,
            run_opts={"device": "cpu"})

    def embed(self, pcm):
        pcm = speech_span(self.asr, pcm)
        x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        if len(x) < SAMPLE_RATE // 4:
            return None, 0
        with self.torch.no_grad():
            v = self.model.encode_batch(self.torch.from_numpy(x).unsqueeze(0)).squeeze().numpy()
        return v / np.linalg.norm(v), len(x) / SAMPLE_RATE


def backends(asr, which):
    out = []
    if which in ("all", "vosk"):
        out.append(VoskBackend(asr))
    if which in ("all", "ecapa"):
        try:
            out.append(EcapaBackend(asr))
        except ImportError:
            msg = "ECAPA no disponible: ejecuta con ~/.local/share/claude-voice/ecapa-venv/bin/python"
            if which == "ecapa":
                sys.exit(msg)
            print(f"({msg})")
    return out


# --------------------------------------------------------------------------
# Evaluación
# --------------------------------------------------------------------------

SPEAKERS = os.environ.get("CLAUDE_VOICE_SPEAKERS", os.path.join(HOME, "speakers"))
PROFILE_CONDS = {"enroll": "libre", "verify": "libre-verificacion"}


def load_clips():
    """(hablante, condición, ruta) de las grabaciones del experimento y del
    audio de los perfiles inscritos con `claude-voice --enroll` (equipo)."""
    clips = []
    for path in sorted(glob.glob(os.path.join(DATA, "*", "*", "*.wav"))):
        cond_dir = os.path.dirname(path)
        clips.append((os.path.basename(os.path.dirname(cond_dir)), os.path.basename(cond_dir), path))
    for path in sorted(glob.glob(os.path.join(SPEAKERS, "*", "audio", "*", "*.wav"))):
        sub = os.path.dirname(path)
        name = os.path.basename(os.path.dirname(os.path.dirname(sub)))
        clips.append((name, PROFILE_CONDS.get(os.path.basename(sub), os.path.basename(sub)), path))
    return clips


def stats(xs):
    if not xs:
        return "—"
    xs = np.asarray(xs)
    return f"n={len(xs):3d}  mín {xs.min():.2f}  mediana {np.median(xs):.2f}  máx {xs.max():.2f}"


def duration_bucket(sec):
    for limit in (1, 2, 4, 8):
        if sec < limit:
            return f"< {limit} s"
    return "≥ 8 s"


def evaluate(clips, vectors, args):
    people = sorted({s for s, _, _ in clips if not s.startswith("_")})
    enroll, tests = {}, set()
    for s in people:
        base = [i for i, (sp, c, _) in enumerate(clips)
                if sp == s and c == args.enroll_cond and i in vectors]
        if len(base) <= args.enroll:
            print(f"  ! {s}: solo {len(base)} clips en «{args.enroll_cond}»; "
                  f"hacen falta más de {args.enroll}")
            continue
        enroll[s] = base[:args.enroll]
        tests.update(base[args.enroll:])
    enrolled = {i for idx in enroll.values() for i in idx}
    tests.update(i for i in vectors if i not in enrolled)
    if args.only:
        keep = args.only.split(",")
        tests = {i for i in tests if any(k in clips[i][1] for k in keep)}
    if not enroll:
        return
    centroids = {}
    for s, idx in enroll.items():
        c = np.mean([vectors[i][0] for i in idx], axis=0)
        centroids[s] = c / np.linalg.norm(c)

    genuine, by_len, impostor = (collections.defaultdict(list) for _ in range(3))
    rows = []
    for i in sorted(tests):
        s, cond, path = clips[i]
        v, secs = vectors[i]
        d = {p: 1 - float(v @ c) for p, c in centroids.items()}
        if s in centroids:
            genuine[cond].append(d[s])
            by_len[duration_bucket(secs)].append(d[s])
        for p, dist in d.items():
            if p != s:
                impostor[f"{s} ({cond})"].append(dist)
        rows.append((s, cond, path, secs, d))

    print(f"  Inscripción: {args.enroll} clips de «{args.enroll_cond}» por persona.")
    print("  Distancia a la huella propia, por condición:")
    for cond, xs in sorted(genuine.items()):
        print(f"    {cond:14s} {stats(xs)}")
    print("  … y por segundos de voz del clip:")
    for b in ("< 1 s", "< 2 s", "< 4 s", "< 8 s", "≥ 8 s"):
        if by_len[b]:
            print(f"    {b:14s} {stats(by_len[b])}")
    print("  Distancia a huellas ajenas, por quién habla:")
    for who, xs in sorted(impostor.items()):
        print(f"    {who:40s} {stats(xs)}")
    gen_all = [x for xs in genuine.values() for x in xs]
    imp_all = [x for xs in impostor.values() for x in xs]
    if gen_all and imp_all:
        overlap = sum(g >= min(imp_all) for g in gen_all)
        print(f"  Solape: {overlap}/{len(gen_all)} clips propios están más lejos que el "
              f"impostor más cercano ({min(imp_all):.2f}).")

    print(f"\n  Decisión: decir el nombre si la distancia < umbral y le saca {args.margin} a la segunda.")
    print("  umbral   acierta nombre   genérico (siendo alguien inscrito)   NOMBRE EQUIVOCADO")
    n_gen = sum(1 for r in rows if r[0] in centroids)
    lo, hi = (0.20, 0.85) if "vosk" in args.backend_name else (0.30, 0.95)
    for t in np.arange(lo, hi, 0.05):
        ok = generic = wrong = 0
        for s, _, _, _, d in rows:
            ranked = sorted(d.items(), key=lambda kv: kv[1])
            best, bd = ranked[0]
            gap = ranked[1][1] - bd if len(ranked) > 1 else 1.0
            said = best if bd < t and gap >= args.margin else None
            if said is None:
                generic += s in centroids
            elif said == s:
                ok += 1
            else:
                wrong += 1
        print(f"  {t:5.2f}   {ok:4d}/{n_gen:<4d}        {generic:4d}                                {wrong:4d}")

    if args.verbose:
        print("\n  Detalle:")
        for s, cond, path, secs, d in rows:
            ds = "  ".join(f"{p}={x:.2f}" for p, x in sorted(d.items(), key=lambda kv: kv[1]))
            print(f"    {s:34s} {cond:12s} {secs:4.1f} s  {ds}  {os.path.basename(path)}")


def cmd_eval(cfg, args):
    clips = load_clips()
    if not clips:
        sys.exit(f"No hay clips en {DATA}")
    asr = vosk_asr(cfg)
    for backend in backends(asr, args.backend):
        print(f"\n=== {backend.name} ===")
        vectors = {}
        for i, (_, _, path) in enumerate(clips):
            v, secs = backend.embed(load_wav(path))
            if v is not None:
                vectors[i] = (v, secs)
        print(f"  {len(vectors)}/{len(clips)} clips con vector.")
        args.backend_name = backend.name
        evaluate(clips, vectors, args)


def cmd_durations(cfg, args):
    clips = [c for c in load_clips() if args.enroll_cond in c[1]]
    people = sorted({s for s, _, _ in clips if not s.startswith("_")})
    asr = vosk_asr(cfg)
    for backend in backends(asr, args.backend):
        print(f"\n=== {backend.name} ===")
        print(f"  Huella: {args.enroll} clips de «{args.enroll_cond}». Margen = impostor más "
              "cercano − clip propio más lejano (positivo: se separan sin solape).")
        for person in people:
            mine = [p for s, c, p in clips if s == person and c == args.enroll_cond]
            if len(mine) <= args.enroll:
                print(f"  ! {person}: hacen falta más de {args.enroll} clips")
                continue
            vecs = [backend.embed(load_wav(p))[0] for p in mine[:args.enroll]]
            c = np.mean([v for v in vecs if v is not None], axis=0)
            c /= np.linalg.norm(c)
            tests = [p for s, _, p in clips if s == person][args.enroll:]
            others = [p for s, _, p in clips if s != person]
            print(f"\n  {person}: {len(tests)} clips propios, {len(others)} ajenos")
            print("    voz     propios mín-mediana-máx    ajeno más cercano   margen")
            for secs in (1.0, 1.5, 2.0, 3.0, None):
                def dist(path):
                    pcm = speech_span(asr, load_wav(path))
                    if secs:
                        pcm = pcm[: int(secs * SAMPLE_RATE) * 2]
                    v, _ = backend.embed(pcm)
                    return None if v is None else 1 - float(v @ c)
                g = [x for x in map(dist, tests) if x is not None]
                o = [x for x in map(dist, others) if x is not None]
                if not g or not o:
                    continue
                label = f"{secs:.1f} s" if secs else "todo"
                print(f"    {label:6s}  {min(g):.2f} - {np.median(g):.2f} - {max(g):.2f}"
                      f"          {min(o):.2f}            {min(o) - max(g):+.2f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("name")
    r.add_argument("--free", action="store_true", help="habla libre en lugar de la frase de activación")
    r.add_argument("--cond")
    r.add_argument("-n", type=int)
    s = sub.add_parser("synth")
    s.add_argument("--direct", action="store_true", help="sin pasar por altavoz y micro")
    e = sub.add_parser("eval")
    e.add_argument("--backend", choices=("all", "vosk", "ecapa"), default="all")
    e.add_argument("--enroll-cond", default="base")
    e.add_argument("--enroll", type=int, default=10)
    e.add_argument("--only", help="evaluar solo condiciones que contengan alguno de estos textos (p. ej. libre)")
    e.add_argument("--margin", type=float, default=0.05)
    e.add_argument("-v", "--verbose", action="store_true")
    d = sub.add_parser("durations")
    d.add_argument("--backend", choices=("all", "vosk", "ecapa"), default="all")
    d.add_argument("--enroll-cond", default="libre")
    d.add_argument("--enroll", type=int, default=5)
    args = ap.parse_args()
    cfg = load_config()
    if args.cmd == "record":
        if args.free:
            record_free(cfg, args.name, args.cond or "libre", args.n or 20)
        else:
            record_wake(cfg, args.name, args.cond or "base", args.n or 15)
    elif args.cmd == "synth":
        cmd_synth(cfg, args)
    elif args.cmd == "durations":
        cmd_durations(cfg, args)
    else:
        cmd_eval(cfg, args)


if __name__ == "__main__":
    main()
