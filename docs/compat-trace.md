# NVTRACE: finding the stage that goes quiet

This is a diagnostic aid, not a feature. It exists so that a log from a phone answers one question
without guesswork: **how far did this piece of speech get, and which stage stopped it?**

Every line starts with `NVTRACE`, so `grep NVTRACE nvda.log` is the whole story.

## The pipeline as it is

The reader turns an accessibility event into speech in these stages. The file and line are where
the stage starts today; the line numbers move, the names do not.

| Stage | Where | What reaching it proves |
| --- | --- | --- |
| `EVT` | `NvidiatorService.onAccessibilityEvent` (606) → `handleEvent` (653) | Android delivered an event. `dropNoisyEvent` (619) may still throw it away. |
| `OBJ` | `NvidiatorService.describe` (493), `describeFocus` (513) | A node was turned into the JSON Python is given (`Nodes.toJson`). |
| `BRG` | `NvdaPy.call` (204) | Java called into Python and got an answer back (or `null`: not ready, frozen, or the call threw). |
| `BRG-IN` / `BRG-OUT` | `nvidiator/bridge.py` `describe` (102), `describeFocus` (113), `speakCharacter` (201) | Python understood the node and produced text. **Implemented and runnable on a desktop.** |
| `SPK` | `NvidiatorService.speak` (371) | A text was handed to speech, and which route it took: core mode/eSpeak (376), add-on speech hooks (387), or straight to the engine (403). |
| `SPK-PY` | `nvidiator/androidApi.py` `_speak` (243) → `pySpeak` (3859) | Python asked the service to speak. **Implemented.** |
| `TTS` | `Speech.speak` (160) → `speakRaw` (399) | The text survived the mode, the add-on filter and symbol processing, and reached `TextToSpeech.speak`. |
| `AUD` | `Speech.start` utterance listener (`onStart`/`onDone`/`onError`) | The engine really started, finished, or failed on that utterance. |
| `ESPK` | `NvidiatorService.espeakSpeak` (4891) | The built-in voice was used instead of the phone's engine (core mode, direct boot, recovery). |

Silence has a stage. A phrase that never reaches `TTS` was dropped by the reader; one that reaches
`TTS` and never reaches `AUD` was lost in the engine. Each stage also has its own quiet exit:

- `EVT`: `dropNoisyEvent` treats it as scroll noise.
- `BRG`: `NvdaPy.call` returns `null` when Python is not ready, is frozen, or threw.
- `BRG-OUT`: the node had no name, role or state, so the text is empty.
- `SPK`: `sleeping()`; or the speech mode is `off` (`Speech.speak` 166) or `beeps` (167).
- `TTS`: `!ready` queues into `pending` (401) and a restart clears it (405); a throw calls
  `engineFailed` (424).
- `AUD`: `onError` calls `engineFailed`.

## What is implemented, and what is not

Implemented, in Python, and runnable on a desktop:

- `nvidiator/trace.py` - the marker writer, the stage names and `text()` for quoting a value.
- `BRG-IN` / `BRG-OUT` in `nvidiator/bridge.py`.
- `SPK-PY` in `nvidiator/androidApi.py`.
- The compatibility stages in `nvidiator/compat.py`: `COMPAT-IMP`, `COMPAT-SHIM`, `COMPAT-STUB`,
  `COMPAT-MISS`, `COMPAT-NOTE`, `COMPAT-REPORT`.

Not implemented, because they need Java and a phone, and this branch was prepared without an
Android SDK. Each is a one-line `Log.d` at the place named in the table above; nothing else has to
change, and `NvdaPy.call` and `Speech` are the only two choke points the Java half needs.

## Turning it on

```
NVIDIATOR_TRACE=1 python3 tests/test_compat.py     # desktop, the Python half
```

On a phone the environment variable cannot be set, so the Python console turns them on for the
session (NVDA menu, Tools, Python console):

```
import nvidiator.trace
nvidiator.trace.enable()
```

Then Tools, View log shows the `NVTRACE` lines. Markers go to the log at INFO, not DEBUG: this
port's `logHandler.debug` is a deliberate no-op, so a DEBUG marker would never be seen. The Java
markers, once added, should be written to the same log with `Log.i`.

## The compatibility stages, and why they are separate

The compatibility layer has its own small pipeline, because "the add-on loaded" is not the same as
"the add-on works":

| Stage | Meaning |
| --- | --- |
| `COMPAT-IMP` | The add-on imported a module Android does not have; it got a lenient module. |
| `COMPAT-SHIM` | A Windows call was answered by a real shim in `winApi` or by the clipboard trio. It did **not** do nothing, so it is not a stand-in, and it is not recorded. |
| `COMPAT-MISS` | A Windows call with no shim: it answered 0 and was recorded. |
| `COMPAT-STUB` | A call into a stand-in object: it did nothing and was recorded. |
| `COMPAT-NOTE` | The accountability record itself: kept against the add-on, or dropped and why. |
| `COMPAT-REPORT` | The list `listAddons` hands the Add-on Store for one add-on. |

`COMPAT-SHIM` is the stage that matters most, and it is the one that was missing: it marks a call
that is answered with a value the phone invented (a foreground window of `1`, a key state of `0`)
rather than with nothing. See `docs/analysis.md` 1.6 for why that matters to the store.
