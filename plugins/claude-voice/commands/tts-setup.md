---
description: Instala Piper TTS y descarga una voz para locutar las respuestas de Claude Code
---

Instala y configura Piper TTS para que el plugin claude-voice pueda locutar las respuestas.

Voz solicitada por el usuario: $ARGUMENTS (si está vacío, usa la voz por defecto `es_ES-davefx-medium`).

Sigue estos pasos:

1. Comprueba si `piper` ya está disponible (`command -v piper` o `~/.local/bin/piper`). Si ya existe, salta al paso 3.
2. Instala Piper en espacio de usuario, probando en este orden hasta que uno funcione:
   - `uv tool install piper-tts`
   - `pipx install piper-tts`
   - `pip install --user piper-tts`
3. Comprueba si el modelo de voz ya existe en `~/.local/share/piper-voices/<voz>.onnx`. Si no, descárgalo:
   - `mkdir -p ~/.local/share/piper-voices`
   - Desde ese directorio: `python -m piper.download_voices <voz>` (ejecutándolo en el entorno donde se instaló piper; con uv: `uv tool run --from piper-tts python -m piper.download_voices <voz>`)
4. Verifica la instalación sintetizando una frase de prueba y reproduciéndola:
   - `echo "La síntesis de voz funciona correctamente." | piper -m ~/.local/share/piper-voices/<voz>.onnx --output-raw | aplay -r 22050 -f S16_LE -t raw -`
   - En macOS no existe `aplay`: genera un wav con `-f /tmp/test.wav` y reprodúcelo con `afplay`.
5. Si la voz elegida no es la por defecto (`es_ES-davefx-medium`), indica al usuario que exporte `PIPER_VOICE_MODEL=<ruta al .onnx>` en su entorno para que el hook la use.
6. Recuerda al usuario que puede desactivar la locución en cualquier momento con `CLAUDE_TTS=0` (por ejemplo, en el `env` de su settings.json) sin desinstalar el plugin.

Confirma al usuario que ha oído la frase de prueba antes de dar la configuración por buena.
