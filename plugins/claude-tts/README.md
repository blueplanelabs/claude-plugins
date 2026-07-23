# claude-tts

Locuta las respuestas de Claude Code con [Piper TTS](https://github.com/OHF-Voice/piper1-gpl): síntesis de voz local, offline y de baja latencia.

Cuando Claude termina de responder, un hook `Stop` extrae el texto de la respuesta, limpia el markdown (bloques de código, cabeceras, enlaces...) y lo reproduce con la voz configurada. La locución corre en segundo plano y no bloquea el prompt.

## Resumen locutable

Para no locutar respuestas largas enteras, un hook `UserPromptSubmit` pide a Claude que termine cada respuesta con una línea `🔊 ...` que resume la respuesta en una o dos frases pensadas para voz. Si esa línea está presente, el hook `Stop` sintetiza solo el resumen; si no (por ejemplo, en sesiones anteriores a la activación del plugin), locuta la respuesta completa como antes.

La instrucción solo se inyecta cuando el TTS está operativo (Piper y voz instalados), así que en máquinas sin TTS el plugin no altera las respuestas. Con `CLAUDE_TTS_SUMMARY=0` se vuelve a locutar la respuesta completa.

## Requisitos

- Linux con `aplay` (ALSA) y `python3`.
- Piper TTS y una voz descargada. El comando `/claude-tts:tts-setup` lo instala todo.

Si Piper o la voz no están instalados, el hook se omite silenciosamente: tener el plugin activado nunca rompe nada.

## Instalación

```
/plugin marketplace add blueplanelabs/claude-plugins
/plugin install claude-tts@blueplanelabs
/claude-tts:tts-setup
```

## Configuración

| Variable | Efecto |
|----------|--------|
| `CLAUDE_TTS=0` | Desactiva la locución sin desinstalar el plugin |
| `CLAUDE_TTS_SUMMARY=0` | Locuta la respuesta completa en vez del resumen `🔊` |
| `PIPER_VOICE_MODEL` | Ruta al modelo `.onnx` de la voz (por defecto `~/.local/share/piper-voices/es_ES-davefx-medium.onnx`) |

Puedes fijarlas por proyecto en el bloque `env` de `.claude/settings.json`, o globalmente en tu `~/.claude/settings.json`.

Otras voces disponibles en el [catálogo de voces de Piper](https://rhasspy.github.io/piper-samples/). Por ejemplo: `/claude-tts:tts-setup es_ES-sharvard-medium`.
