#!/bin/bash
# Hook Stop: locuta la respuesta final de Claude con Piper TTS.
#
# Se coordina con el dictado de claude-voice: calla mientras se dicta y
# se puede interrumpir diciendo la frase de activación.
#
# Se omite silenciosamente si Piper o la voz no están instalados, de modo
# que tener el plugin activado nunca rompe una sesión sin TTS configurado.
#
# Configuración por variables de entorno:
#   CLAUDE_TTS=0          desactiva la locución sin desinstalar el plugin
#   PIPER_VOICE_MODEL     ruta al modelo .onnx de la voz (por defecto,
#                         es_ES-davefx-medium en ~/.local/share/piper-voices)

[ "${CLAUDE_TTS:-1}" = "0" ] && exit 0

PIPER_BIN="$(command -v piper || true)"
[ -z "$PIPER_BIN" ] && [ -x "$HOME/.local/bin/piper" ] && PIPER_BIN="$HOME/.local/bin/piper"
VOICE_MODEL="${PIPER_VOICE_MODEL:-$HOME/.local/share/piper-voices/es_ES-davefx-medium.onnx}"

[ -x "$PIPER_BIN" ] || exit 0
[ -f "$VOICE_MODEL" ] || exit 0

INPUT=$(cat)

TEXT=$(printf '%s' "$INPUT" | python3 -c '
import json, os, re, sys

try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)

# Evitar bucles si el propio hook provoca otro Stop
if data.get("stop_hook_active"):
    sys.exit(0)

text = data.get("last_assistant_message") or ""

# Si la respuesta trae la línea de resumen locutable ("🔊 ..."), locutar
# solo eso; si no, caer a la respuesta completa limpiada.
if os.environ.get("CLAUDE_TTS_SUMMARY", "1") != "0":
    summaries = re.findall(r"^🔊\s*(.+)$", text, flags=re.M)
    if summaries:
        text = summaries[-1]
else:
    text = re.sub(r"^🔊.*$", " ", text, flags=re.M)

# Limpiar markdown poco locutable
text = re.sub(r"```.*?```", " ", text, flags=re.S)          # bloques de código
text = re.sub(r"`([^`]*)`", r"\1", text)                     # inline code
text = re.sub(r"^#+\s*", "", text, flags=re.M)               # cabeceras
text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)         # enlaces
text = re.sub(r"[*_>|]", " ", text)                          # énfasis, citas, tablas
text = re.sub(r"\s+", " ", text).strip()

print(text)
')

[ -n "$TEXT" ] || exit 0

# Coordinación con claude-voice (dictado por voz):
#  - si alguna sesión está dictando, no locutar: el micrófono transcribiría
#    la propia voz de Piper dentro del prompt;
#  - se guarda el PID de aplay para que decir la frase de activación pueda
#    cortar la locución.
STATE_DIR="${XDG_RUNTIME_DIR:-/tmp/claude-voice-$(id -u)}/claude-voice"
for f in "$STATE_DIR"/dictating.*; do
  [ -e "$f" ] || continue
  pid="${f##*.}"
  if kill -0 "$pid" 2>/dev/null; then
    exit 0
  fi
  rm -f "$f"   # resto de una sesión que terminó de forma abrupta
done

printf '%s' "$TEXT" | "$PIPER_BIN" -m "$VOICE_MODEL" --output-raw 2>/dev/null \
  | aplay -q -r 22050 -f S16_LE -t raw - 2>/dev/null &
PLAYER_PID=$!

if mkdir -p "$STATE_DIR" 2>/dev/null; then
  echo "$PLAYER_PID" > "$STATE_DIR/tts.pid"
fi
wait "$PLAYER_PID"
# Borrar el PID solo si sigue siendo el nuestro (otra locución pudo empezar)
[ "$(cat "$STATE_DIR/tts.pid" 2>/dev/null)" = "$PLAYER_PID" ] && rm -f "$STATE_DIR/tts.pid"

exit 0
