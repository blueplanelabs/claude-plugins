#!/usr/bin/env python3
"""claude-voice: lanza Claude Code con dictado del prompt por voz.

Ejecuta `claude` dentro de un pseudoterminal (PTY) propio. El teclado, la
pantalla y los cambios de tamaño se reenvían de forma transparente, y en
paralelo se escucha el micrófono:

  REPOSO    Vosk transcribe en streaming y se busca la frase de activación
            ("hola claudia" por defecto).
  DICTANDO  cada pausa cierra un segmento de voz, que se transcribe (con
            faster-whisper o Vosk) y se escribe en el prompt. Los comandos
            de voz, dichos solos tras una pausa, controlan el dictado:
              envía    envía el prompt
              cancela  borra todo lo dictado
              borra    borra el último segmento
            Tras un silencio largo se envía el prompt (o se deja sin enviar
            si CLAUDE_VOICE_AUTOSUBMIT=0).

La configuración se lee de variables de entorno y del bloque "env" de los
settings de Claude Code (usuario y proyecto), porque este wrapper arranca
antes que Claude y no recibe ese entorno. Ver README.md.

Uso:
  claude-voice [argumentos de claude...]
  claude-voice --voice-test     escucha sin lanzar Claude y muestra lo que
                                entiende (para ajustar micrófono y frases)
  claude-voice --enroll NOMBRE [--guest] [--expires 1d]
                                inscribe la voz de una persona en este equipo
  claude-voice --speakers       lista los perfiles de voz inscritos
  claude-voice --forget NOMBRE  borra el perfil de voz de una persona
  (ver speakers.py: solo para equipos compartidos por varias personas)
"""

import array
import difflib
import fcntl
import json
import logging
import math
import os
import queue
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import tty
import unicodedata
from collections import deque
from pathlib import Path

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.1
FRAME_BYTES = int(SAMPLE_RATE * FRAME_SECONDS) * 2  # S16_LE mono

DEFAULTS = {
    "CLAUDE_VOICE": "1",
    "CLAUDE_VOICE_WAKE_WORD": "hola claudia",
    "CLAUDE_VOICE_SUBMIT_WORDS": "envía|envíalo|enviar",
    "CLAUDE_VOICE_CANCEL_WORDS": "cancela|cancelar",
    "CLAUDE_VOICE_UNDO_WORDS": "borra|borra eso",
    "CLAUDE_VOICE_AUTOSUBMIT": "1",
    "CLAUDE_VOICE_TIMEOUT": "6",
    "CLAUDE_VOICE_PAUSE": "1.2",
    "CLAUDE_VOICE_WAKE_THRESHOLD": "0.8",
    "CLAUDE_VOICE_COMMAND_THRESHOLD": "0.9",
    "CLAUDE_VOICE_VAD_LEVEL": "",
    "CLAUDE_VOICE_STT": "auto",
    "CLAUDE_VOICE_LANGUAGE": "es",
    "CLAUDE_VOICE_WHISPER_MODEL": "small",
    "CLAUDE_VOICE_WHISPER_DEVICE": "cpu",
    "CLAUDE_VOICE_WHISPER_PROMPT": "",
    "CLAUDE_VOICE_VOSK_MODEL": "~/.local/share/claude-voice/vosk-model-small-es-0.42",
    "CLAUDE_VOICE_MIC": "",
    "CLAUDE_VOICE_SOUNDS": "1",
    "CLAUDE_VOICE_CLAUDE_BIN": "claude",
    # Identificación de hablante (solo equipos compartidos; ver speakers.py)
    "CLAUDE_VOICE_SPEAKER_ID": "0",
    "CLAUDE_VOICE_SPEAKER_THRESHOLD": "0.40",
    "CLAUDE_VOICE_SPEAKER_MARGIN": "0.05",
    "CLAUDE_VOICE_SPEAKER_MIN_SPEECH": "1.5",
}

# Frases que Whisper "alucina" sobre ruido o silencio.
WHISPER_HALLUCINATIONS = (
    "subtitulos", "amara.org", "gracias por ver", "suscribete",
    "thanks for watching", "transcripcion", "subtitulado",
)

log = logging.getLogger("claude-voice")


# --------------------------------------------------------------------------
# Configuración
# --------------------------------------------------------------------------

def load_config(cwd=None):
    """Variables por defecto < settings de usuario < settings del proyecto
    < settings.local del proyecto < entorno del proceso."""
    cfg = dict(DEFAULTS)
    cwd = Path(cwd or os.getcwd())
    for path in (
        Path.home() / ".claude" / "settings.json",
        cwd / ".claude" / "settings.json",
        cwd / ".claude" / "settings.local.json",
    ):
        try:
            env = json.loads(path.read_text()).get("env") or {}
        except (OSError, ValueError):
            continue
        cfg.update({k: str(v) for k, v in env.items() if isinstance(k, str)})
    cfg.update({k: v for k, v in os.environ.items() if k in DEFAULTS})
    return cfg


def normalize(text):
    """Minúsculas, sin tildes ni puntuación, espacios simples."""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^a-z0-9ñ ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def phrases(value):
    return [p for p in (normalize(x) for x in value.split("|")) if p]


def runtime_dir():
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/claude-voice-{os.getuid()}"
    path = Path(base) / "claude-voice"
    path.mkdir(parents=True, exist_ok=True)
    return path


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------

def rms(frame):
    samples = array.array("h", frame)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class Microphone:
    """Captura con arecord en un hilo propio, para no perder audio mientras
    se transcribe."""

    def __init__(self, device=""):
        cmd = ["arecord", "-q", "-f", "S16_LE", "-r", str(SAMPLE_RATE), "-c", "1", "-t", "raw"]
        if device:
            cmd += ["-D", device]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.frames = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        while True:
            frame = self.proc.stdout.read(FRAME_BYTES)
            if not frame or len(frame) < FRAME_BYTES:
                self.frames.put(None)
                return
            self.frames.put(frame)

    def read(self, timeout=None):
        return self.frames.get(timeout=timeout)

    def drain(self):
        while not self.frames.empty():
            self.frames.get_nowait()

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()


class Sounds:
    """Pitidos cortos de aviso, generados al vuelo y reproducidos con aplay."""

    TONES = {
        "wake": [(660, 0.07), (880, 0.09)],
        "submit": [(660, 0.06), (880, 0.06), (1100, 0.08)],
        "cancel": [(660, 0.08), (440, 0.12)],
        "undo": [(520, 0.07)],
        "end": [(440, 0.12)],
    }

    def __init__(self, enabled):
        self.enabled = enabled and shutil.which("aplay") is not None

    def play(self, name):
        if not self.enabled:
            return
        rate, pcm = 22050, bytearray()
        for freq, dur in self.TONES[name]:
            n = int(rate * dur)
            for i in range(n):
                env = min(1.0, i / 200, (n - i) / 200)  # sin chasquidos
                pcm += struct.pack("<h", int(9000 * env * math.sin(2 * math.pi * freq * i / rate)))
        try:
            p = subprocess.Popen(["aplay", "-q", "-r", str(rate), "-f", "S16_LE", "-t", "raw", "-"],
                                 stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            threading.Thread(target=p.communicate, args=(bytes(pcm),), daemon=True).start()
        except OSError:
            pass


class Segmenter:
    """Corta el audio en segmentos de voz separados por pausas, con un
    detector de actividad por energía y suelo de ruido adaptativo."""

    MIN_VOICED_FRAMES = 3      # 0,3 s de voz como mínimo
    MAX_SECONDS = 30
    PREROLL_FRAMES = 3

    def __init__(self, pause, fixed_level=None):
        self.pause_frames = max(1, round(pause / FRAME_SECONDS))
        self.fixed_level = fixed_level
        self.floor = 150.0
        self.last_voiced_seconds = 0.0
        self.preroll = deque(maxlen=self.PREROLL_FRAMES)
        self.reset()

    def reset(self):
        self.buf, self.voiced, self.silent, self.in_speech = bytearray(), 0, 0, False
        self.preroll.clear()

    @property
    def threshold(self):
        return self.fixed_level or max(self.floor * 3.0, 300.0)

    def track_noise(self, level):
        rate = 0.1 if level < self.floor else 0.005
        self.floor += (level - self.floor) * rate

    def feed(self, frame):
        """Devuelve un segmento (bytes) cuando termina uno, o None."""
        level = rms(frame)
        voiced = level > self.threshold
        if not voiced:
            self.track_noise(level)
        if not self.in_speech:
            if voiced:
                self.in_speech = True
                self.buf = bytearray(b"".join(self.preroll)) + frame
                self.voiced, self.silent = 1, 0
            else:
                self.preroll.append(frame)
            return None
        self.buf += frame
        if voiced:
            self.voiced += 1
            self.silent = 0
        else:
            self.silent += 1
        too_long = len(self.buf) >= SAMPLE_RATE * 2 * self.MAX_SECONDS
        if self.silent >= self.pause_frames or too_long:
            segment = bytes(self.buf) if self.voiced >= self.MIN_VOICED_FRAMES else None
            self.last_voiced_seconds = self.voiced * FRAME_SECONDS
            self.reset()
            return segment
        return None

    @property
    def busy(self):
        return self.in_speech


# --------------------------------------------------------------------------
# Reconocimiento
# --------------------------------------------------------------------------

class VoskSTT:
    def __init__(self, model):
        from vosk import KaldiRecognizer
        self.model, self.Recognizer = model, KaldiRecognizer

    def transcribe(self, pcm):
        rec = self.Recognizer(self.model, SAMPLE_RATE)
        rec.AcceptWaveform(pcm)
        text = json.loads(rec.FinalResult()).get("text", "").strip()
        return text[:1].upper() + text[1:]


class WhisperSTT:
    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        args = dict(device=cfg["CLAUDE_VOICE_WHISPER_DEVICE"], compute_type="int8")
        try:  # sin red si el modelo ya está en caché
            self.model = WhisperModel(cfg["CLAUDE_VOICE_WHISPER_MODEL"], local_files_only=True, **args)
        except Exception:
            self.model = WhisperModel(cfg["CLAUDE_VOICE_WHISPER_MODEL"], **args)
        self.language = cfg["CLAUDE_VOICE_LANGUAGE"] or None
        self.prompt = cfg["CLAUDE_VOICE_WHISPER_PROMPT"] or None

    def transcribe(self, pcm):
        import numpy as np
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
        segments, _ = self.model.transcribe(
            audio, language=self.language, beam_size=5, vad_filter=True,
            condition_on_previous_text=False, initial_prompt=self.prompt)
        parts = [s.text.strip() for s in segments
                 if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
        text = " ".join(p for p in parts if p).strip()
        if any(h in normalize(text) for h in WHISPER_HALLUCINATIONS):
            log.debug("descartada posible alucinación: %r", text)
            return ""
        return text


class CommandRecognizer:
    """Reconoce comandos de voz dichos solos (envía, cancela, borra).

    Whisper falla mucho con palabras sueltas sin contexto ("Envía" -> "Bembía"),
    así que los comandos se reconocen con Vosk restringido a una gramática con
    solo las frases de comando. Para evitar falsos positivos (la gramática
    tiende a encajar cualquier cosa en un comando) se exige confianza alta en
    todas las palabras y un segmento corto.
    """

    MAX_VOICED_SECONDS = 1.5

    def __init__(self, model, commands, min_confidence=0.9):
        from vosk import KaldiRecognizer
        self.model, self.Recognizer = model, KaldiRecognizer
        self.min_confidence = min_confidence
        self.commands = {}                  # frase normalizada -> nombre
        grammar = []
        for name, value in commands.items():
            for raw in value.split("|"):
                raw = raw.strip().lower()
                if raw:
                    grammar.append(raw)
                    self.commands[normalize(raw)] = name
        self.grammar = json.dumps(grammar + ["[unk]"], ensure_ascii=False)

    def exact(self, text):
        return self.commands.get(normalize(text))

    def recognize(self, pcm, voiced_seconds):
        if voiced_seconds > self.MAX_VOICED_SECONDS:
            return None
        rec = self.Recognizer(self.model, SAMPLE_RATE, self.grammar)
        rec.SetWords(True)
        rec.AcceptWaveform(pcm)
        result = json.loads(rec.FinalResult())
        words = result.get("result") or []
        log.debug("gramática de comandos: %r %s", result.get("text"),
                  [round(w.get("conf", 0), 2) for w in words])
        if not words or any(w.get("conf", 0) < self.min_confidence for w in words):
            return None
        return self.commands.get(normalize(result.get("text", "")))


def make_stt(cfg, vosk_model):
    choice = cfg["CLAUDE_VOICE_STT"].lower()
    if choice in ("auto", "whisper"):
        try:
            return WhisperSTT(cfg)
        except Exception as exc:  # no instalado o modelo no disponible
            if choice == "whisper":
                log.error("no se pudo cargar faster-whisper: %s", exc)
            log.info("usando Vosk para el dictado (%s)", exc)
    return VoskSTT(vosk_model)


def wake_match(text, wake_phrases, threshold):
    """¿Contiene `text` alguna frase de activación?

    Comparación aproximada palabra a palabra sobre ventanas del mismo tamaño
    que la frase: cada palabra debe superar el umbral. Comparar la frase
    entera no sirve, porque la parte común ("hola ") infla la similitud y
    "hola ariana" acabaría activando "hola daina"."""
    words = normalize(text).split()
    for phrase in wake_phrases:
        target = phrase.split()
        n = len(target)
        for i in range(len(words) - n + 1):
            if all(difflib.SequenceMatcher(None, w, t).ratio() >= threshold
                   for w, t in zip(words[i:i + n], target)):
                return True
    return False


# --------------------------------------------------------------------------
# Coordinación con el TTS (hook Stop) y con otras sesiones
# --------------------------------------------------------------------------

class SharedState:
    def __init__(self):
        self.dir = runtime_dir()
        self.dictating_file = self.dir / f"dictating.{os.getpid()}"
        self.tts_pid_file = self.dir / "tts.pid"

    def set_dictating(self, on):
        if on:
            self.dictating_file.touch()
        else:
            self.dictating_file.unlink(missing_ok=True)

    def stop_tts(self):
        """Corta la locución en curso (barge-in)."""
        try:
            pid = int(self.tts_pid_file.read_text().strip())
            os.kill(pid, signal.SIGTERM)
            log.info("locución interrumpida (pid %d)", pid)
        except (OSError, ValueError):
            pass

    def wake_lock(self, wake_word):
        """Bloqueo por frase de activación: con la misma frase solo escucha
        una sesión. Devuelve el fichero abierto o None si está ocupado."""
        slug = re.sub(r"[^a-z0-9]+", "-", normalize(wake_word))[:60] or "default"
        fh = open(self.dir / f"wake-{slug}.lock", "w")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except OSError:
            fh.close()
            return None


# --------------------------------------------------------------------------
# Escucha
# --------------------------------------------------------------------------

class Listener:
    IDLE, DICTATING = "reposo", "dictando"

    def __init__(self, cfg, inject, announce=None, heard=None):
        self.cfg = cfg
        self.inject = inject                  # escribe bytes en la entrada de Claude
        self.announce = announce or (lambda msg: None)
        self.heard = heard or (lambda text: None)   # lo que Vosk oye en reposo
        self.wake = phrases(cfg["CLAUDE_VOICE_WAKE_WORD"])
        self.autosubmit = cfg["CLAUDE_VOICE_AUTOSUBMIT"] != "0"
        self.timeout = float(cfg["CLAUDE_VOICE_TIMEOUT"])
        self.threshold = float(cfg["CLAUDE_VOICE_WAKE_THRESHOLD"])
        vad = cfg["CLAUDE_VOICE_VAD_LEVEL"]
        self.segmenter = Segmenter(float(cfg["CLAUDE_VOICE_PAUSE"]), float(vad) if vad else None)
        self.sounds = Sounds(cfg["CLAUDE_VOICE_SOUNDS"] != "0")
        self.shared = SharedState()
        self.mic = None
        self.stopped = threading.Event()

    # -- ciclo de vida -----------------------------------------------------

    def start(self):
        threading.Thread(target=self._run_safe, daemon=True).start()

    def stop(self):
        self.stopped.set()
        if self.mic:
            self.mic.close()
        self.shared.set_dictating(False)

    def _run_safe(self):
        try:
            self._run()
        except Exception:
            log.exception("la escucha se ha detenido por un error")
        finally:
            self.stop()

    def _run(self):
        lock = None
        while lock is None:
            lock = self.shared.wake_lock(self.cfg["CLAUDE_VOICE_WAKE_WORD"])
            if lock is None:
                log.info("otra sesión ya escucha %r; reintento en 5 s", self.wake)
                if self.stopped.wait(5):
                    return

        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        model_path = os.path.expanduser(self.cfg["CLAUDE_VOICE_VOSK_MODEL"])
        vosk_model = Model(model_path)
        self.stt = make_stt(self.cfg, vosk_model)
        self.commands = CommandRecognizer(vosk_model, {
            "submit": self.cfg["CLAUDE_VOICE_SUBMIT_WORDS"],
            "cancel": self.cfg["CLAUDE_VOICE_CANCEL_WORDS"],
            "undo": self.cfg["CLAUDE_VOICE_UNDO_WORDS"],
        }, float(self.cfg["CLAUDE_VOICE_COMMAND_THRESHOLD"]))
        self.wake_rec = KaldiRecognizer(vosk_model, SAMPLE_RATE)
        self.speaker = None
        if self.cfg["CLAUDE_VOICE_SPEAKER_ID"] == "1":
            import speakers
            try:
                self.speaker = speakers.Identifier(self.cfg, vosk_model)
                log.info("identificación de hablante activada")
            except (Exception, SystemExit) as exc:
                log.warning("identificación de hablante no disponible: %s", exc)
        self.mic = Microphone(self.cfg["CLAUDE_VOICE_MIC"])
        log.info("escuchando %r (dictado con %s)", self.wake, type(self.stt).__name__)
        self.announce(f"Escuchando. Frase de activación: {' | '.join(self.wake)}")

        self.state = self.IDLE
        while not self.stopped.is_set():
            frame = self.mic.read()
            if frame is None:
                log.error("arecord ha terminado; se detiene la escucha")
                return
            if self.state == self.IDLE:
                self._idle(frame)
            else:
                self._dictating(frame)

    # -- estados -----------------------------------------------------------

    def _idle(self, frame):
        self.segmenter.track_noise(rms(frame))
        if self.wake_rec.AcceptWaveform(frame):
            text = json.loads(self.wake_rec.Result()).get("text", "")
            if text:
                self.heard(text)
        else:
            text = json.loads(self.wake_rec.PartialResult()).get("partial", "")
        if text and wake_match(text, self.wake, self.threshold):
            log.info("frase de activación detectada")
            self.wake_rec.Reset()
            self._start_dictation()

    def _start_dictation(self):
        self.shared.stop_tts()
        self.shared.set_dictating(True)
        self.sounds.play("wake")
        self.announce("🎙  Dictando...")
        self.state = self.DICTATING
        self.typed = []               # segmentos escritos en el prompt
        if self.speaker:
            self.speaker.reset()
        self.last_activity = time.monotonic()
        self.segmenter.reset()

    def _end_dictation(self, sound):
        self.sounds.play(sound)
        self.shared.set_dictating(False)
        self.state = self.IDLE
        self.wake_rec.Reset()
        self.mic.drain()              # descartar lo oído mientras transcribía

    def _dictating(self, frame):
        segment = self.segmenter.feed(frame)
        now = time.monotonic()
        if self.segmenter.busy:
            self.last_activity = now
        if segment is not None:
            self.last_activity = now
            self._segment(segment, self.segmenter.last_voiced_seconds)
            self.last_activity = time.monotonic()
        elif not self.segmenter.busy and now - self.last_activity > self.timeout:
            self._timeout()

    def _segment(self, pcm, voiced_seconds):
        command = self.commands.recognize(pcm, voiced_seconds)
        text = ""
        if command is None:
            text = self.stt.transcribe(pcm)
            command = self.commands.exact(text) if text else None
        # El texto dictado no se registra en el log (privacidad)
        log.info("segmento (%.1f s de voz): %s", voiced_seconds,
                 f"comando {command}" if command else f"{len(text)} caracteres")
        if command == "cancel":
            self._erase(sum(len(s) for s in self.typed))
            self.announce("Dictado cancelado")
            self._end_dictation("cancel")
        elif command == "submit":
            self._submit()
        elif command == "undo":
            if self.typed:
                self._erase(len(self.typed.pop()))
            self.sounds.play("undo")
        elif text:
            chunk = (" " if self.typed else "") + text.replace("\n", " ")
            self.typed.append(chunk)
            self.inject(chunk.encode())
            if self.speaker:
                self.speaker.add(pcm, SAMPLE_RATE)

    def _submit(self):
        # Un "envía" explícito envía siempre, también un prompt tecleado a mano
        time.sleep(0.15)              # que Claude no tome el Enter como parte de un pegado
        self._identify_speaker()      # antes del Enter: el hook lo lee al enviarse
        self.inject(b"\r")
        self.announce("Prompt enviado")
        self._end_dictation("submit")

    def _identify_speaker(self):
        if not self.speaker:
            return
        import speakers
        decision = self.speaker.decide()
        if not decision.get("seconds"):
            return                    # prompt tecleado: no se atribuye a nadie
        speakers.write_state(self.shared.dir, decision)
        log.info("hablante: %s (distancia %s, margen %s, %s s de voz%s)",
                 decision.get("key") or "no identificado", decision.get("distance"),
                 decision.get("gap"), decision["seconds"],
                 f"; {decision['reason']}" if decision.get("reason") else "")
        self.announce(f"🗣  {decision['name']}" if decision.get("name")
                      else f"🗣  hablante no identificado ({decision.get('reason')})")

    def _timeout(self):
        if self.typed and self.autosubmit:
            log.info("silencio prolongado: envío automático")
            self._submit()
        else:
            log.info("silencio prolongado: fin del dictado")
            self._end_dictation("end")

    def _erase(self, n):
        if n:
            self.inject(b"\x7f" * n)


# --------------------------------------------------------------------------
# Wrapper PTY
# --------------------------------------------------------------------------

def copy_winsize(src_fd, dst_fd):
    try:
        size = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, size)
    except OSError:
        pass


def write_all(fd, data):
    while data:
        try:
            n = os.write(fd, data)
        except InterruptedError:
            continue
        data = data[n:]


def run_claude(cfg, args):
    import pty

    argv = [cfg["CLAUDE_VOICE_CLAUDE_BIN"], *args]
    if not sys.stdin.isatty() or cfg["CLAUDE_VOICE"] == "0":
        os.execvp(argv[0], argv)

    pid, master = pty.fork()
    if pid == 0:
        # Para que los hooks de esta sesión encuentren su estado (hablante...)
        os.environ["CLAUDE_VOICE_PID"] = str(os.getppid())
        try:
            os.execvp(argv[0], argv)
        except OSError as exc:
            print(f"claude-voice: no se puede ejecutar {argv[0]}: {exc}", file=sys.stderr)
        os._exit(127)

    copy_winsize(sys.stdin.fileno(), master)
    signal.signal(signal.SIGWINCH, lambda *_: copy_winsize(sys.stdin.fileno(), master))

    write_lock = threading.Lock()

    def inject(data):
        with write_lock:
            write_all(master, data)

    listener = Listener(cfg, inject)
    listener.start()

    stdin_fd = sys.stdin.fileno()
    saved = termios.tcgetattr(stdin_fd)
    tty.setraw(stdin_fd)
    try:
        watch = [stdin_fd, master]
        while True:
            try:
                ready, _, _ = select.select(watch, [], [])
            except InterruptedError:
                continue
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    break
                if not data:
                    break
                write_all(sys.stdout.fileno(), data)
            if stdin_fd in ready:
                data = os.read(stdin_fd, 65536)
                if data:
                    inject(data)
                else:
                    watch.remove(stdin_fd)
    finally:
        termios.tcsetattr(stdin_fd, termios.TCSAFLUSH, saved)
        listener.stop()

    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


def voice_test(cfg):
    """Escucha sin lanzar Claude y muestra lo que se habría escrito."""
    # En consola se muestran también los detalles de depuración (confianza de
    # los comandos); el fichero de log sigue en INFO.
    for handler in logging.getLogger().handlers:
        handler.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("  · %(message)s"))
    console.setLevel(logging.DEBUG)
    log.addHandler(console)
    log.setLevel(logging.DEBUG)

    def inject(data):
        shown = data.decode(errors="replace").replace("\x7f", "⌫").replace("\r", "⏎\n")
        print(shown, end="", flush=True)

    def heard(text):
        mark = "  ← ACTIVA" if wake_match(text, phrases(cfg["CLAUDE_VOICE_WAKE_WORD"]),
                                          float(cfg["CLAUDE_VOICE_WAKE_THRESHOLD"])) else ""
        print(f"  oído: {text!r}{mark}", flush=True)

    listener = Listener(cfg, inject, heard=heard,
                        announce=lambda msg: print(f"\n[{msg}]", flush=True))
    listener.start()
    print("Modo prueba: di la frase de activación y dicta. Ctrl+C para salir.")
    print("Si tu frase no se activa, añade como alias lo que aparezca en «oído:»,")
    print("por ejemplo CLAUDE_VOICE_WAKE_WORD=\"hola dyna|hola dina|hola harina\".")
    try:
        while not listener.stopped.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    listener.stop()
    return 0


def main():
    cfg = load_config()
    log_dir = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "claude-voice"
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=log_dir / "claude-voice.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "huggingface_hub", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    args = sys.argv[1:]
    if args[:1] == ["--voice-test"]:
        return voice_test(cfg)
    import speakers
    if args[:1] and args[0].split("=")[0] in speakers.SPEAKER_FLAGS:
        return speakers.cli(cfg, args)
    speakers.purge_expired()
    return run_claude(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
