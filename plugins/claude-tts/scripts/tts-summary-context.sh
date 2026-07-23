#!/bin/bash
# Hook UserPromptSubmit: pide a Claude que termine cada respuesta con una
# línea de resumen locutable ("🔊 ..."), que el hook Stop sintetiza en lugar
# de la respuesta completa.
#
# Solo se inyecta si el TTS está operativo (Piper y voz instalados), para no
# añadir ruido a sesiones sin locución.
#
# Configuración por variables de entorno:
#   CLAUDE_TTS=0            desactiva la locución (y esta instrucción)
#   CLAUDE_TTS_SUMMARY=0    locuta la respuesta completa en vez del resumen

[ "${CLAUDE_TTS:-1}" = "0" ] && exit 0
[ "${CLAUDE_TTS_SUMMARY:-1}" = "0" ] && exit 0

PIPER_BIN="$(command -v piper || true)"
[ -z "$PIPER_BIN" ] && [ -x "$HOME/.local/bin/piper" ] && PIPER_BIN="$HOME/.local/bin/piper"
VOICE_MODEL="${PIPER_VOICE_MODEL:-$HOME/.local/share/piper-voices/es_ES-davefx-medium.onnx}"

[ -x "$PIPER_BIN" ] || exit 0
[ -f "$VOICE_MODEL" ] || exit 0

cat <<'EOF'
Termina cada respuesta con una única línea final que empiece por "🔊 " seguida de un resumen de la respuesta en una o dos frases, pensado para leerse en voz alta: lenguaje natural, sin markdown, sin código ni rutas de archivo.
EOF

exit 0
