# Models: choosing, switching and tuning Atelier's brain

Atelier talks to a local model through Ollama (or any OpenAI-compatible server such as LM Studio or llama.cpp's `llama-server`). This page covers which model to run, how per-model settings work, using the desktop's GPU from the laptop, and how to compare models fairly.

## Switching models

```powershell
ollama pull qwen3.5:9b
```

Then in Atelier: Settings > Brain > Local model, type the exact name (`qwen3.5:9b`). Leave it empty and Atelier picks the first pulled model in this order:

`atelier-tuned` (your fine-tune), `qwen3.5`, `qwen2.5`, `qwen3`, `llama3.1`, `gemma4`, `gemma3`, `llama3.2`, `mistral`, `phi4`

So pulling `qwen3.5:9b` while the field is empty switches you to it. To stay on one model, set the field. `scripts\setup_local_ai.ps1 -Model qwen3.5:9b` pulls it and sets the field for you.

## qwen2.5:7b vs qwen3.5:9b on 8 GB

| | qwen2.5:7b | qwen3.5:9b |
|---|---|---|
| Size (Q4) | ~4.7 GB | ~6.6 GB |
| Fits on an 8 GB card with 8k context | yes, with room to spare | yes, but tight; little room for anything else on the GPU |
| Speed | faster | slower (bigger, and newer architecture) |
| Answers, reasoning | good | better |
| Reads images | no | yes (screen context, photos of pages) |
| Tool calls | reliable | good on a recent Ollama; older Ollama builds mis-parsed Qwen 3.5 tool calls (ollama issue 14493, reported fixed later). Atelier now recovers most of those, see below |
| Thinking | n/a | Atelier turns it off (`think: false`) so replies aren't delayed |

Practical advice: keep `qwen2.5:7b` as the daily driver on the laptop if speed matters most. Try `qwen3.5:9b` on the desktop (or over the LAN, below) and compare with `scripts\eval_answers.py` before switching. If you only want images, keep qwen2.5 for chat and set `vision_model` (below), but on 8 GB Ollama then swaps two models in and out of VRAM, which costs a few seconds each time.

## Model profiles

`models.json` (repo root) holds per-model options, matched by the longest name prefix, ignoring any `hf.co/...` namespace:

| key | values | meaning |
|---|---|---|
| `think` | `true` / `false` / `null` | Ollama's native `think` flag. `false` for qwen3 and qwen3.5. Only sent to models whose capabilities list `thinking`, and never to OpenAI-compatible servers |
| `num_ctx` | number | Ollama context window (default 8192). Bigger costs VRAM |
| `temperature` | number / `null` | used when Atelier doesn't ask for a specific one (`null` = Atelier's default, 0.4 chat / 0.3 tools) |
| `tools` | `auto` / `off` / `text` | `auto`: ask Ollama (`/api/show` capabilities). `off`: plain chat only. `text`: describe the tools in the prompt and read calls back from the reply, for models whose template has no tool support |
| `vision` | `auto` / `true` / `false` | `auto`: Ollama capabilities. OpenAI-compatible and cloud models are never treated as vision models unless you set `true` |

Unknown models get the `defaults` row: no think flag, 8192 context, tools and vision from Ollama's capabilities.

**Your own overrides** go in `companion_settings.json` (next to the database) under `model_profiles`, keyed by full name or prefix. They win over `models.json`:

```json
"model_profiles": {
  "qwen3.5:9b": {"num_ctx": 4096},
  "my-odd-model": {"tools": "text"}
}
```

Edit the file while Atelier is closed. A value that isn't valid (say `"tools": "maybe"`) is ignored and the default used; saving through the app's settings API refuses it instead. `atelier_brain.brain_status()` includes the matched profile, Ollama's capability list, the tool mode in use (`native`, `text` or `off`) and whether vision is available.

### When tool calls come back broken

Some models write tool calls as text instead of structured calls: JSON in `<tool_call>` tags, Qwen3-Coder / Qwen3.5 XML (`<function=search_library><parameter=query>...`), Mistral's `[TOOL_CALLS]`, or a call inside a `<think>` block. Atelier parses all of these. If Ollama itself reports `error parsing tool call`, Atelier pulls the call out of the raw text it quotes; if that text is unreadable, that one turn is answered without tools, and tools stay on for the next. If a model keeps misbehaving, set its profile to `"tools": "text"` or `"tools": "off"`.

## Vision (`vision_model`)

Atelier can describe screenshots or images when the chat model can read images (qwen3.5, gemma3, llava, ...). To use a different model for images only, set `vision_model` in settings to a pulled vision model, e.g. `qwen3.5:9b` while chatting with `qwen2.5:7b`. Images are only sent to local models unless you explicitly mark a cloud model `"vision": true` in `model_profiles`.

## Using the desktop's Ollama from the laptop (LAN)

The desktop's RTX 4060 Ti can serve the laptop over your home network.

On the **desktop**:

```powershell
setx OLLAMA_HOST 0.0.0.0:11434          # then quit Ollama from the tray and start it again
New-NetFirewallRule -DisplayName "Ollama (LAN)" -Direction Inbound -Protocol TCP -LocalPort 11434 -Profile Private -Action Allow
ipconfig                                # note the IPv4 address, e.g. 192.168.1.42
```

Make sure Windows treats your home Wi-Fi/Ethernet as a **Private** network (Settings > Network > Properties), otherwise the rule above doesn't apply.

On the **laptop**: Settings > Brain > Local base URL `http://192.168.1.42:11434/v1`, model as usual.

Atelier's "local" provider accepts loopback, private LAN addresses (10.x, 172.16-31.x, 192.168.x, link-local 169.254.x / fe80::), Tailscale-style 100.64-127.x addresses, and `name.local` / `name.home.arpa` hostnames. It refuses public addresses and any URL with a username or password in it.

Ollama has **no password**: anyone on that network can use it. Only do this on a network you trust, and never port-forward 11434 on your router. On a laptop that roams, the address only works at home; Atelier just reports the brain offline elsewhere.

Search embeddings are separate: the laptop keeps using its own `nomic-embed-text` (small, fine on the laptop). To use the desktop's for embeddings too, set `ATELIER_OLLAMA_URL=http://192.168.1.42:11434` on the laptop; the vectors are the same as long as the embedding model name is the same.

## Local transcription through Ollama

Ollama can also do speech-to-text, so your voice never leaves the PC. Pull the audio model once (it's about the size of a small chat model):

```powershell
ollama pull gemma4:e2b
```

Then Settings → Ears → **Ollama (local, private)**. The model field (`ollama_stt_model`) defaults to `gemma4:e2b`. Atelier sends the recording as WAV to `/v1/audio/transcriptions` on the same Ollama URL the brain uses (`local_base_url`), so a desktop Ollama on your LAN works for transcription too. The first clip after a restart is slower while the model loads; requests time out after 120 s.

If Ollama isn't running or the model isn't pulled, the error says which (and the command to fix it). When built-in Whisper (`faster-whisper`) is installed, Atelier falls back to it for that clip and logs the reason. `scripts\setup_local_ai.ps1` asks whether to pull `gemma4:e2b` (default no).

## Comparing models

`scripts/eval_answers.py` runs eval questions through the same RAG chat path the app uses and scores speed and citations, without touching your settings:

```powershell
python scripts\eval_answers.py --n 40 --model qwen2.5:7b --out runs\q25.json
python scripts\eval_answers.py --n 40 --model qwen3.5:9b --out runs\q35.json
python scripts\eval_answers.py --compare runs\q25.json runs\q35.json
```

`--url http://192.168.1.42:11434` evaluates the desktop's models from the laptop. Run each model at least once before trusting timings (the first answer includes load time). To keep the result with a fine-tune, attach it to its recipe: `python training\recipe.py eval training\runs\<run> runs\tuned.json` (see docs/TRAINING.md).

## Fine-tunes survive model upgrades

A fine-tune is tied to its base model, but its recipe isn't. Every training run writes `training/runs/<name>-<time>/recipe.json`; when a better base comes out, `python training/recipe.py replay <run> --base <new preset>` trains the same recipe on it. Details in docs/TRAINING.md and docs/CLOUD_TRAINING.md.

## Wake word

Hands-free listens for "Atelier" on this PC before anything is transcribed: an optional openWakeWord model, or a lightweight fallback. Setup in docs/WAKE_WORD.md.
