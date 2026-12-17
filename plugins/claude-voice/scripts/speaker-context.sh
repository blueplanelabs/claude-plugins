#!/bin/bash
# Hook UserPromptSubmit: dice a Claude quién ha dictado el prompt por voz.
#
# claude-voice, con CLAUDE_VOICE_SPEAKER_ID=1, identifica al hablante al
# enviar un prompt dictado y lo deja en speaker.<pid>.json, en su directorio
# de estado. Este hook lo lee, lo borra (cada identificación vale para un solo
# prompt) y lo añade como contexto. Sin ese fichero (prompt tecleado, sesión
# sin claude-voice o identificación desactivada) no hace nada.

[ -n "$CLAUDE_VOICE_PID" ] || exit 0

python3 - "$CLAUDE_VOICE_PID" <<'EOF'
import json, os, sys, time
from pathlib import Path

base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/claude-voice-{os.getuid()}"
path = Path(base) / "claude-voice" / f"speaker.{sys.argv[1]}.json"
try:
    data = json.loads(path.read_text())
    path.unlink()
except (OSError, ValueError):
    sys.exit(0)
if time.time() - data.get("time", 0) > 30:     # de otro prompt anterior
    sys.exit(0)

CAVEAT = ("La identificación por voz es aproximada: úsala solo para personalizar el trato, "
          "nunca para conceder permisos ni para dar acceso a información de esa persona.")
name = data.get("name")
if name:
    who = "una persona invitada" if data.get("kind") == "guest" else "del equipo"
    print(f"Este prompt lo ha dictado por voz {name} ({who}), según la identificación de "
          f"hablante de este equipo compartido. Dirígete a {name} por su nombre. {CAVEAT}")
else:
    print("Este prompt lo ha dictado por voz una persona a la que no se ha podido identificar "
          "(puede ser alguien invitado o del equipo). No te dirijas a ella por ningún nombre "
          "ni supongas quién es.")
EOF
exit 0
