# Local wake word

In hands-free mode the mic stays open. With **Local wake** on (Settings → Presence), each phrase the
voice gate hears is checked on this PC for "Atelier" first. Only a hit sends audio to your Ears
provider, and only as a command. The mic toggle, push-to-talk and the follow-up window after a reply
skip the check, as before.

## Engines

| Setting | What runs | What gets transcribed |
|---|---|---|
| Local model | openWakeWord on 80 ms frames with your `atelier` model | nothing until the wake word |
| Fallback | energy gate, then a 1.5 s window, fuzzy-matched to the wake word | one 1.5 s clip per phrase (silence and noise are dropped locally) |
| Auto (default) | the local model when it's installed and set up, otherwise the fallback | |

If the detector fails (Ears set to Browser speech or Off, a network error, a broken model), the orb
goes back to the old path for a minute, transcribing each phrase and matching the wake word.
Turning Local wake off does the same permanently.

**Sensitivity** (1–10, default 5) lowers the model's score threshold and the fuzzy-match ratio as it
rises. Raise it if "Atelier" is missed. Lower it if the orb wakes by mistake.

## Setting up the local model (optional)

1. `pip install openwakeword` (listed in `requirements-optional.txt`; it pulls in onnxruntime or tflite-runtime).
2. Download its shared feature models once:
   `python -c "import openwakeword.utils as u; u.download_models()"`
3. openWakeWord has no built-in "Atelier" model. Train one with its synthetic-data training notebook
   (see the openWakeWord project's README), using the phrase "atelier". This produces `atelier.onnx` (or `.tflite`).
4. Settings → Presence → **Wake model**: the full path to that file. Set **Wake engine** to Auto or Local model,
   then press **Test wake word**.

The model defines the word: the **Wake word** text box only affects the fallback and the transcript clean-up.

## API

- `GET /api/jarvis/wake`: engine, readiness and detail.
- `POST /api/jarvis/wake` `{audio_base64}`: a 16 kHz mono 16-bit WAV, ≤ 4 s.
  Returns `{hit: true|false|null, engine, score, rest?}`. `null` means "can't tell, fall back".
