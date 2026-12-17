# Experimento: identificación de hablante

¿Puede claude-voice saber **quién** le habla, para que Claude responda por el nombre
(«Ruth, he revisado…»)? Este experimento lo mide con grabaciones reales antes de tocar
el plugin. No forma parte del plugin distribuido.

## Qué se compara

- **Tipo de audio**
  - *Frase de activación* («Hola Claudia», ≈0,65 s de voz útil): para saludar al activarse.
  - *Habla libre* (un prompt dictado, 2–8 s): para identificar a quien dicta el prompt.
- **Modelo**, los dos locales y sin conexión una vez descargados:
  - `vosk`: x-vectors de [vosk-model-spk-0.4](https://alphacephei.com/vosk/models) (15 MB).
  - `ecapa`: ECAPA-TDNN de SpeechBrain (`speechbrain/spkrec-ecapa-voxceleb`, ≈80 MB),
    necesita PyTorch en CPU. Tarda ≈250 ms en procesar 5 s de audio.

Cada persona se *inscribe* con sus primeros clips (su huella es la media de sus vectores).
El resto de clips se compara con cada huella usando la distancia coseno. Se dice un nombre
solo si la distancia está por debajo de un umbral **y** el mejor candidato le saca un margen
al segundo. Si no se cumple, el sistema no dice nombre: equivocarse de nombre es peor
que no decir ninguno.

## Instalación

```bash
cd ~/.local/share/claude-voice
# Modelo de hablante de Vosk
curl -LO https://alphacephei.com/vosk/models/vosk-model-spk-0.4.zip && unzip vosk-model-spk-0.4.zip
# Entorno con Vosk + ECAPA (≈1,1 GB, separado del venv de claude-voice)
uv venv --python 3.12 ecapa-venv
uv pip install --python ecapa-venv/bin/python --index-url https://download.pytorch.org/whl/cpu torch torchaudio
uv pip install --python ecapa-venv/bin/python speechbrain vosk numpy
```

Sin `ecapa-venv`, el venv de claude-voice (con `numpy`) basta para usar solo Vosk.

## Uso

La forma normal de recoger voces es la inscripción del plugin, `claude-voice --enroll <nombre>`
(ver el README del plugin). `speaker_lab.py` lee también ese audio: las frases de la
inscripción cuentan como condición `libre` y las de comprobación, como `libre-verificacion`.
Así, `eval --enroll-cond libre --only libre` evalúa a todo el equipo inscrito.

Para grabar condiciones extra (frase de activación, lejos, ruido...):

```bash
cd plugins/claude-voice/experiments/speaker-id
PY=~/.local/share/claude-voice/ecapa-venv/bin/python

$PY speaker_lab.py record <nombre> --free -n 20       # habla libre (lo principal)
$PY speaker_lab.py record <nombre> -n 25              # frase de activación (opcional)
$PY speaker_lab.py synth --direct                     # impostores sintéticos con Piper

$PY speaker_lab.py eval --enroll-cond libre --enroll 5 --only libre
$PY speaker_lab.py durations                          # ¿cuántos segundos de voz hacen falta?
```

Otras condiciones de grabación se crean con `--cond` (`lejos`, `ruido`, `libre-dia2`...).
Los clips se guardan **fuera del repositorio**, en `~/.local/share/claude-voice/speaker-lab/<nombre>/<condición>/*.wav`. Las carpetas que empiezan por
`_` son impostores: se usan en las pruebas, pero nunca se inscriben.

`synth` sin `--direct` reproduce las voces por el altavoz y las graba con el micro. Los micros
de conferencias que filtran por hardware lo que suena en los altavoces no captan nada: en
ese caso, usa `--direct`.

## Resultados (15-12-2026, una persona e impostores sintéticos)

**Frase de activación** (huella con 10 «Hola Claudia» y prueba con 41–45 más, en
condiciones normales, lejos, con ruido y otro rato después):

| | Vosk | ECAPA |
|---|---|---|
| Clips propios más lejos que el impostor más cercano | 6/41 | 1/45 |
| Reconocido sin ningún nombre equivocado (mejor umbral) | 31/41 (umbral 0,50) | 43/45 (umbral 0,60) |

**Habla libre** (huella con 5 frases; 15 frases propias y 16 de impostores, recortadas a N
segundos de voz). El margen es el impostor más cercano menos el clip propio más lejano;
positivo quiere decir que se separan sin solape:

| Voz útil | Margen Vosk | Margen ECAPA |
|---|---|---|
| 1 s | +0,07 | +0,08 |
| 1,5 s | +0,17 | +0,20 |
| 2 s | +0,17 | +0,22 |
| 3 s | +0,22 | +0,31 |

Conclusiones provisionales:

1. Con **2–3 s de habla libre**, los dos modelos separan sin solape; ECAPA, con más margen.
   Identificar a quien dicta el prompt es viable.
2. La frase de activación sola (≈1 s) se queda en el límite: con Vosk, poco fiable.
3. La huella debe hacerse con el mismo tipo de audio que se va a reconocer: una huella de
   habla libre comparada con la frase de activación da distancias ≥ 0,6.
4. Pendiente: impostores reales (resto del equipo), grabaciones de otro día y la regla del
   margen con varias personas inscritas.

## Próximos pasos

- Repetir las pruebas con el micrófono de la sala donde se vaya a usar y con varias personas
  reales inscritas. Para una sala, conviene un array de micrófonos USB con reducción de ruido
  y cancelación de eco, colocado cerca de quienes hablan y lejos de ventiladores (proyectores,
  ordenadores).
- Con esos datos, decidir el modelo (Vosk, el actual, o ECAPA u otro) y ajustar el umbral
  (`CLAUDE_VOICE_SPEAKER_THRESHOLD`, ahora 0,40 provisional) y el margen.
- Al cambiar de micrófono hay que repetir la inscripción de todos.

## Implementación en el plugin

Ya implementado (ver el README del plugin): `claude-voice --enroll` para inscribir y
`CLAUDE_VOICE_SPEAKER_ID=1` para identificar durante el dictado. Por ahora solo usa Vosk;
ECAPA se añadiría si los resultados con el equipo lo justifican, recalculando las huellas
con el audio de inscripción guardado.

claude-voice calcula la huella de toda la dictación. Si la persona más cercana pasa el umbral
y le saca margen a la segunda, guarda su nombre en el directorio de estado que comparte con
los hooks. El hook `UserPromptSubmit` le pasa el nombre a Claude como contexto, y Claude
responde por el nombre (y el TTS lo dice en voz alta). Si no está seguro, no se dice nombre.

## Privacidad

Las grabaciones de voz y las huellas que se sacan de ellas son **datos biométricos**
(RGPD, art. 9). Este repositorio es público: aquí solo se versionan el código y resultados
agregados, nunca audio ni vectores. Los datos se quedan en la máquina donde se graban
(`~/.local/share/claude-voice/`), y cada persona graba solo con su consentimiento expreso.
