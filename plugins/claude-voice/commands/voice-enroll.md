---
description: Prepara la identificación de hablante, explica cómo inscribir voces y la activa (solo equipos compartidos)
---

Prepara la identificación de hablante de claude-voice y guía al usuario para inscribir voces. Sirve para que el asistente sepa quién le habla en un equipo **compartido por varias personas** (una sala de reuniones, un aula, un espacio de demostraciones con varios usuarios o invitados...). En el equipo personal de un desarrollador no hace falta: díselo al usuario si parece ser su caso y pregúntale antes de seguir.

Argumentos del usuario: $ARGUMENTS (opcional: el nombre de la persona a inscribir, y `invitado` si lo es).

Sigue estos pasos e informa al usuario de cada uno:

1. **Requisitos.** Comprueba que el dictado está instalado: deben existir `~/.local/share/claude-voice/venv/bin/python` y el lanzador `claude-voice`. Si faltan, indica que primero hay que ejecutar `/claude-voice:voice-setup` y no sigas.

2. **Modelo de hablante** (15 MB, local y sin conexión), si no existe ya `~/.local/share/claude-voice/vosk-model-spk-0.4`:
   - Descarga `https://alphacephei.com/vosk/models/vosk-model-spk-0.4.zip` en `~/.local/share/claude-voice/`, descomprímelo y borra el zip.
   - Comprueba que numpy está en el venv: `~/.local/share/claude-voice/venv/bin/python -c "import numpy"`. Si falla, instálalo con `uv pip install --python ~/.local/share/claude-voice/venv/bin/python numpy`.

3. **Inscripción.** Requiere el micrófono y responder en vivo, así que no la lances tú: pide al usuario que la ejecute **en una terminal de este equipo**, con la persona delante del micrófono que se va a usar normalmente:
   - Miembro del equipo: `claude-voice --enroll <nombre>`. Se guarda también el audio, para poder recalcular la huella si se cambia de modelo.
   - Invitado: `claude-voice --enroll <nombre> --guest`. Sin audio; el perfil se borra solo en 1 día (`--expires 12h`, `--expires 3d`... hasta 30 días).

   El comando muestra en qué consiste y pide consentimiento. Después la persona lee 8 frases y 2 más de comprobación, alrededor de un minuto. En la comprobación se ve la distancia a cada huella: con ✓, el sistema la ha reconocido.

4. **Activación.** La identificación durante el dictado solo funciona con `CLAUDE_VOICE_SPEAKER_ID=1`. Propón añadirlo al bloque `env` de `~/.claude/settings.json` **de este equipo** (no al de un proyecto: es una propiedad del equipo compartido, no del repositorio) y pide confirmación antes de editar el fichero. Explica cómo probarlo: `claude-voice --voice-test`, decir la frase de activación, dictar unos segundos y decir «envía». Debe aparecer `🗣 <nombre>` o `🗣 hablante no identificado (motivo)`. Si alguien inscrito no se reconoce o se confunde, el log (`~/.cache/claude-voice/claude-voice.log`) muestra la distancia y el margen de cada decisión; los umbrales se ajustan con `CLAUDE_VOICE_SPEAKER_THRESHOLD` y `CLAUDE_VOICE_SPEAKER_MARGIN`.

5. **Gestión.** Explica los otros comandos:
   - `claude-voice --speakers` lista los perfiles: tipo, fecha, caducidad y si tienen audio.
   - `claude-voice --forget <nombre>` borra la huella y el audio de una persona.

6. **Privacidad.** Recuerda al usuario que las huellas y las grabaciones son datos biométricos. Están solo en `~/.local/share/claude-voice/speakers/` de este equipo, con permisos 700. No deben copiarse a ningún repositorio ni enviarse a ningún sitio, y cada persona se inscribe solo con su consentimiento.
