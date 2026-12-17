# claude-voice

Conversa con Claude Code por voz, de forma local y offline:

- **Dictado del prompt** con una frase de activación configurable («Hola Claudia» por defecto), con [Vosk](https://alphacephei.com/vosk/) y [faster-whisper](https://github.com/SYSTRAN/faster-whisper).
- **Locución de las respuestas** con [Piper TTS](https://github.com/OHF-Voice/piper1-gpl).

Cada parte es independiente y se desactiva sola si sus dependencias no están instaladas: tener el plugin activado nunca rompe nada.

> Este plugin se llamaba antes `claude-tts`. Si lo tenías instalado, desinstálalo e instala `claude-voice`. Las variables `CLAUDE_TTS*` y `PIPER_VOICE_MODEL` no cambian.

## ¿`/voice` o `claude-voice`?

Claude Code trae su propio [dictado por voz](https://code.claude.com/docs/en/voice-dictation) (`/voice`): mantienes pulsada una tecla (Espacio por defecto), hablas y el texto aparece en el prompt. No hay que instalar nada y está integrado en la interfaz, así que **si solo quieres dictar de vez en cuando, empieza por ahí**.

Usa el dictado de `claude-voice` cuando necesites algo que `/voice` no ofrece:

| Necesitas... | `/voice` | `claude-voice` |
|---|---|---|
| Dictar sin tocar el teclado (frase de activación) | — | ✅ |
| Que el audio no salga de tu máquina (funcionamiento sin conexión) | — (se transcribe en los servidores de Anthropic) | ✅ |
| Usar Claude Code con API key, Bedrock o Vertex | — (requiere sesión de claude.ai) | ✅ |
| Enviar, borrar o cancelar con la voz | — (se cancela con `Esc`) | ✅ |
| Cero instalación e integración en la interfaz y en VS Code | ✅ | — |
| Más idiomas y mejor reconocimiento de nombres propios | ✅ | — |

**La locución de respuestas funciona con cualquiera de los dos.** Claude Code no lee las respuestas en voz alta. El hook de Piper de este plugin sí lo hace, se haya escrito el prompt con el teclado, con `/voice` o con `claude-voice`. Puedes instalar solo la locución (`/claude-voice:tts-setup`) y dictar con `/voice`.

## Instalación

```
/plugin marketplace add blueplanelabs/claude-plugins
/plugin install claude-voice@blueplanelabs
/claude-voice:tts-setup      # locución de respuestas (Piper)
/claude-voice:voice-setup    # dictado por voz (Vosk + faster-whisper)
/claude-voice:voice-enroll   # perfiles de voz (solo equipos compartidos)
```

Requisitos: Linux con ALSA (`aplay`, `arecord`), `python3` y, para el dictado, [`uv`](https://docs.astral.sh/uv/).

## Dictado por voz

### Uso

Lanza Claude Code con `claude-voice` en lugar de `claude` (acepta los mismos argumentos):

1. Di **«Hola Claudia»**. Suena un pitido y empieza el dictado.
2. Habla con normalidad. Cada vez que haces una pausa, lo dictado se escribe en el prompt, así que puedes ver y corregir el texto antes de enviarlo.
3. Termina el dictado:

| Di... | Efecto |
|-------|--------|
| «**envía**» | Envía el prompt |
| «**borra**» | Quita el último fragmento dictado |
| «**cancela**» | Borra todo lo dictado y sale del dictado |
| *(silencio)* | Tras unos segundos, envía el prompt (configurable) |

Los comandos solo cuentan si se dicen **solos, tras una pausa**. Una frase como «...y que el botón cancela la operación» se escribe tal cual.

Mientras dictas, las respuestas no se locutan, para que el micrófono no transcriba la voz de Piper. Si Claude está hablando, decir la frase de activación corta la locución.

### Cómo funciona

```
 Terminal ⇄ claude-voice (wrapper PTY) ⇄ claude
                  ▲
   micrófono ─ arecord ─ Vosk (frase de activación, comandos)
                       └ faster-whisper (transcripción del dictado)
```

Claude Code no permite a un plugin escribir en el prompt, así que `claude-voice` ejecuta `claude` dentro de un pseudoterminal propio. Reenvía el teclado y la pantalla de forma transparente e inyecta el texto dictado como si lo teclearas. No depende de X11 ni de Wayland, ni de tmux ni del foco de la ventana.

- **Frase de activación:** Vosk transcribe en continuo con muy poca CPU y se compara aproximadamente con la frase configurada, palabra a palabra.
- **Dictado:** un detector de voz por energía corta el audio en cada pausa, y faster-whisper transcribe cada fragmento con puntuación.
- **Comandos:** Vosk los reconoce en modo gramática, con exigencia de confianza alta. Whisper falla mucho con palabras sueltas sin contexto: oye «Envía» como «Bembía».

Si el entorno de voz no está instalado, `claude-voice` lanza `claude` sin dictado.

`/claude-voice:voice-setup` copia el lanzador a `~/.local/bin` y anota la ruta del plugin en `~/.local/share/claude-voice/plugin-root`. Así el lanzador encuentra el script también cuando el plugin se carga con `claude --plugin-dir`, por ejemplo al desarrollarlo desde este repositorio. Si esa ruta deja de existir, usa la versión más reciente instalada desde el marketplace. Tras cambiar de una forma de carga a otra, vuelve a ejecutar `/claude-voice:voice-setup`.

### Frase de activación por proyecto

`claude-voice` lee el bloque `env` de `~/.claude/settings.json`, `.claude/settings.json` y `.claude/settings.local.json` del directorio actual, con la misma precedencia que Claude Code. Por ejemplo, en DynaClassroom:

```json
{
  "env": {
    "CLAUDE_VOICE_WAKE_WORD": "hola dyna|hola dina"
  }
}
```

Con frases distintas, varias sesiones pueden escuchar a la vez, cada una la suya. Con la misma frase, solo escucha una sesión, y la siguiente toma el relevo cuando la primera termina.

### Calibrar la frase de activación

Vosk solo reconoce palabras de su vocabulario. Un nombre inventado como «Dyna» lo oirá como la palabra existente más parecida («dina», «harina»...). Para ajustarlo:

```
claude-voice --voice-test
```

Este modo escucha sin lanzar Claude y muestra lo que oye el reconocedor (`oído: ...`). Di tu frase varias veces y añade como alias, separados por `|`, las transcripciones que se repitan.

El mismo modo muestra la confianza con la que se reconoce cada comando (`gramática de comandos: 'borra' [0.97]`). Si un comando se te escapa con frecuencia, ajusta `CLAUDE_VOICE_COMMAND_THRESHOLD`.

Elige frases **acústicamente distintivas**. «Dyna» se confunde fácilmente con «Diana», «Dina» o «Tina». Cuanto más se parezca un alias a palabras habituales, más activaciones falsas habrá.

### Configuración

| Variable | Por defecto | Efecto |
|----------|-------------|--------|
| `CLAUDE_VOICE` | `1` | `0` desactiva la escucha (`claude-voice` se comporta como `claude`) |
| `CLAUDE_VOICE_WAKE_WORD` | `hola claudia` | Frase de activación; alias separados por `\|` |
| `CLAUDE_VOICE_SUBMIT_WORDS` | `envía\|envíalo\|enviar` | Comandos para enviar el prompt |
| `CLAUDE_VOICE_CANCEL_WORDS` | `cancela\|cancelar` | Comandos para cancelar el dictado |
| `CLAUDE_VOICE_UNDO_WORDS` | `borra\|borra eso` | Comandos para quitar el último fragmento |
| `CLAUDE_VOICE_AUTOSUBMIT` | `1` | `0`: el silencio termina el dictado sin enviar el prompt |
| `CLAUDE_VOICE_TIMEOUT` | `6` | Segundos de silencio que terminan el dictado |
| `CLAUDE_VOICE_PAUSE` | `1.2` | Segundos de pausa que cierran un fragmento |
| `CLAUDE_VOICE_WAKE_THRESHOLD` | `0.8` | Similitud mínima (0–1) de cada palabra con la frase de activación |
| `CLAUDE_VOICE_COMMAND_THRESHOLD` | `0.9` | Confianza mínima (0–1) para aceptar un comando; bajarla reconoce mejor los comandos, pero con más falsos positivos |
| `CLAUDE_VOICE_STT` | `auto` | Motor de dictado: `whisper`, `vosk` o `auto` (Whisper si está instalado) |
| `CLAUDE_VOICE_WHISPER_MODEL` | `small` | Modelo de Whisper (`base` es más rápido, `medium` más preciso) |
| `CLAUDE_VOICE_WHISPER_DEVICE` | `cpu` | `cuda` para usar la GPU |
| `CLAUDE_VOICE_WHISPER_PROMPT` | | Texto de contexto para Whisper (vocabulario técnico, nombres propios) |
| `CLAUDE_VOICE_LANGUAGE` | `es` | Idioma del dictado |
| `CLAUDE_VOICE_VOSK_MODEL` | `~/.local/share/claude-voice/vosk-model-small-es-0.42` | Modelo de Vosk |
| `CLAUDE_VOICE_MIC` | | Dispositivo de captura de `arecord` (`arecord -L`) |
| `CLAUDE_VOICE_VAD_LEVEL` | | Umbral fijo de energía de voz (por defecto, adaptativo) |
| `CLAUDE_VOICE_SOUNDS` | `1` | `0` desactiva los pitidos de aviso |

El log está en `~/.cache/claude-voice/claude-voice.log`. No guarda el texto dictado.

### Perfiles de voz (equipos compartidos)

En un equipo que usan varias personas (una sala de reuniones, un aula, un espacio de demostraciones con miembros del equipo e invitados...), cada persona puede inscribir su voz para que el asistente sepa quién le habla. En el equipo personal de un desarrollador no hace falta.

```
claude-voice --enroll Ruth               # miembro del equipo: ~1 minuto leyendo frases
claude-voice --enroll Ana --guest        # invitado: sin audio, caduca en 1 día (--expires 12h, 3d...)
claude-voice --speakers                  # lista los perfiles
claude-voice --forget Ruth               # borra la huella y el audio
```

`/claude-voice:voice-enroll` instala el modelo de hablante de Vosk (15 MB) y explica el proceso. La inscripción pide consentimiento y termina con una comprobación de que reconoce a la persona.

Las huellas de voz son datos biométricos. Se guardan solo en este equipo, en `~/.local/share/claude-voice/speakers/` (permisos 700), y nunca salen de él. Del equipo se guarda también el audio de la inscripción, para recalcular la huella si cambia el modelo. De los invitados, solo la huella.

Para que el asistente sepa quién le habla, activa la identificación **solo en ese equipo**, en el `env` de `~/.claude/settings.json`:

```json
{ "env": { "CLAUDE_VOICE_SPEAKER_ID": "1" } }
```

Mientras se dicta, claude-voice calcula la huella de cada fragmento. Al enviar el prompt, la compara con los perfiles inscritos, y un hook `UserPromptSubmit` le pasa el resultado a Claude: «lo ha dictado Ruth (del equipo)» o «una persona no identificada». Solo se da un nombre si la voz está cerca de una huella (`CLAUDE_VOICE_SPEAKER_THRESHOLD`) y claramente más lejos de la siguiente (`CLAUDE_VOICE_SPEAKER_MARGIN`); si no, no se da ninguno. Los prompts tecleados nunca se atribuyen a nadie. Se le indica a Claude que la identificación es aproximada y que no la use para conceder permisos.

`claude-voice --voice-test` muestra el resultado de cada dictado (`🗣 Ruth`), y el log registra la distancia y el margen de cada decisión, para ajustar los umbrales. Los umbrales por defecto salen de las primeras pruebas (`experiments/speaker-id/`) y están pendientes de confirmar con más voces.

| Variable | Por defecto | Descripción |
|---|---|---|
| `CLAUDE_VOICE_SPEAKER_ID` | `0` | `1` activa la identificación de hablante |
| `CLAUDE_VOICE_SPEAKER_THRESHOLD` | `0.40` | Distancia máxima a una huella para dar su nombre (menor = más estricto) |
| `CLAUDE_VOICE_SPEAKER_MARGIN` | `0.05` | Ventaja mínima sobre la segunda persona más parecida |
| `CLAUDE_VOICE_SPEAKER_MIN_SPEECH` | `1.5` | Segundos de voz mínimos en el prompt para intentar identificar |

## Locución de respuestas

Cuando Claude termina de responder, un hook `Stop` extrae el texto de la respuesta, limpia el markdown (bloques de código, cabeceras, enlaces...) y lo reproduce con la voz configurada. La locución corre en segundo plano y no bloquea el prompt.

### Resumen locutable

Para no locutar respuestas largas enteras, un hook `UserPromptSubmit` pide a Claude que termine cada respuesta con una línea `🔊 ...` que resume la respuesta en una o dos frases pensadas para voz. Si esa línea está presente, el hook `Stop` sintetiza solo el resumen. Si no lo está (por ejemplo, en sesiones anteriores a la activación del plugin), locuta la respuesta completa.

La instrucción solo se inyecta cuando el TTS está operativo (Piper y voz instalados), así que en máquinas sin TTS el plugin no altera las respuestas.

### Configuración

| Variable | Efecto |
|----------|--------|
| `CLAUDE_TTS=0` | Desactiva la locución sin desinstalar el plugin |
| `CLAUDE_TTS_SUMMARY=0` | Locuta la respuesta completa en vez del resumen `🔊` |
| `PIPER_VOICE_MODEL` | Ruta al modelo `.onnx` de la voz (por defecto `~/.local/share/piper-voices/es_ES-davefx-medium.onnx`) |

Puedes fijarlas por proyecto en el bloque `env` de `.claude/settings.json`, o globalmente en tu `~/.claude/settings.json`.

Otras voces disponibles en el [catálogo de voces de Piper](https://rhasspy.github.io/piper-samples/). Por ejemplo: `/claude-voice:tts-setup es_ES-sharvard-medium`.
