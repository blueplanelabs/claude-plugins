# claude-plugins

Marketplace interno de plugins de [Claude Code](https://code.claude.com) de Blue Plane Labs.

## Uso

Añade el marketplace una sola vez:

```
/plugin marketplace add blueplanelabs/claude-plugins
```

E instala los plugins que quieras:

```
/plugin install <plugin>@blueplanelabs
```

## Plugins disponibles

| Plugin | Descripción |
|--------|-------------|
| [claude-tts](plugins/claude-tts/) | Locuta las respuestas de Claude Code con Piper TTS (voz local, offline) |

## Añadir un plugin nuevo

1. Crea el directorio `plugins/<nombre>/` con su `.claude-plugin/plugin.json`.
2. Añade la entrada correspondiente en `.claude-plugin/marketplace.json`.
3. Abre un pull request.

Los usuarios reciben las actualizaciones automáticamente al actualizar el marketplace.
