---
description: Instala el dictado por voz (Vosk + faster-whisper) y el lanzador claude-voice
---

Instala el entorno de dictado por voz del plugin claude-voice: reconocimiento local y offline con Vosk (frase de activación y comandos) y faster-whisper (transcripción del dictado), más el lanzador `claude-voice`.

Argumentos del usuario: $ARGUMENTS (opcional: modelo de Whisper, por ejemplo `base` o `medium`; por defecto `small`).

Sigue estos pasos e informa al usuario de cada uno:

1. **Requisitos.** Comprueba que existen `arecord` (paquete `alsa-utils`) y `uv`. Si falta `uv`, propón instalarlo (`curl -LsSf https://astral.sh/uv/install.sh | sh` o el gestor de paquetes del sistema) y no sigas hasta tenerlo. Comprueba con `arecord -l` que hay algún dispositivo de captura.

2. **Entorno Python.** Vosk no publica wheels para las versiones más recientes de Python, así que crea un venv dedicado con Python 3.12:
   - `uv venv --python 3.12 ~/.local/share/claude-voice/venv` (si ya existe, reutilízalo).
   - `uv pip install --python ~/.local/share/claude-voice/venv/bin/python vosk faster-whisper`

3. **Modelo de Vosk** (español, ~40 MB), si no existe ya `~/.local/share/claude-voice/vosk-model-small-es-0.42`:
   - Descarga `https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip` en `~/.local/share/claude-voice/`, descomprímelo y borra el zip.

4. **Modelo de Whisper.** Descárgalo ahora para que el primer dictado no espere (~460 MB para `small`):
   - `~/.local/share/claude-voice/venv/bin/python -c "from faster_whisper import WhisperModel; WhisperModel('<modelo>', device='cpu', compute_type='int8')"`
   - Si el usuario eligió un modelo distinto de `small`, indícale que exporte `CLAUDE_VOICE_WHISPER_MODEL=<modelo>`.

5. **Lanzador.**
   - Copia `${CLAUDE_PLUGIN_ROOT}/bin/claude-voice` a `~/.local/bin/claude-voice` (crea el directorio si hace falta) y dale permisos de ejecución. Cópialo, no lo enlaces: la ruta del plugin cambia con cada actualización.
   - Anota la ruta del plugin para que el lanzador encuentre su script: `printf '%s\n' "${CLAUDE_PLUGIN_ROOT}" > ~/.local/share/claude-voice/plugin-root`. Es imprescindible cuando el plugin se carga con `claude --plugin-dir`, que no usa la caché de plugins. Si esa ruta desaparece (por ejemplo, tras una actualización), el lanzador usa la versión más reciente de la caché.
   - Comprueba que `~/.local/bin` está en el `PATH`; si no, indícale al usuario cómo añadirlo.

6. **Prueba.** Pide al usuario que ejecute en otra terminal `claude-voice --voice-test`, que diga la frase de activación («Hola Claudia» por defecto), dicte una frase y diga «envía». El modo prueba muestra lo que oye el reconocedor (`oído: ...`) y lo que se escribiría en el prompt. Si la frase de activación no se detecta, debe añadir como alias lo que aparezca en `oído:` (ver README).

7. **Uso.** Explica al usuario que a partir de ahora lanza Claude Code con `claude-voice` en lugar de `claude` (acepta los mismos argumentos), y resume:
   - «Hola Claudia» empieza el dictado; cada pausa escribe lo dictado en el prompt.
   - Dichos solos tras una pausa: «envía» envía el prompt, «borra» quita el último fragmento, «cancela» borra todo lo dictado.
   - Tras unos segundos de silencio el prompt se envía solo (`CLAUDE_VOICE_AUTOSUBMIT=0` para que solo se envíe con «envía»).
   - La frase de activación se cambia por proyecto con `CLAUDE_VOICE_WAKE_WORD` en el `env` de `.claude/settings.json`.
