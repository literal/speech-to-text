# Speech-to-Text for Linux

> [!IMPORTANT]
> This project is for **Linux only** (X11 and Wayland).

> Based on [stt-mcp-server-linux](https://github.com/marcindulak/stt-mcp-server-linux) by [marcindulak](https://github.com/marcindulak), licensed under Apache 2.0.

## Functionality overview

Local speech-to-text for Linux using [NVIDIA Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) (English + 24 other European languages, auto-detected), running on the CPU via [onnx-asr](https://github.com/istupakov/onnx-asr).

The system uses a split architecture:
- **Container**: Runs the speech recognition model, exposes HTTP API
- **Host**: Lightweight Python client handles keyboard, audio, and text injection via ydotool

Text injection works in any application (terminals, GUI apps, browsers) on both X11 and Wayland.

> [!WARNING]
> This project will create `~/.speech-to-text` directory.

# Architecture

```
Host
  +-------------+    audio    +-------------+    text    +-------+
  | evdev +     | ----------> | Container   | ---------> | ydo   |
  | sounddevice |   HTTP POST | /transcribe |            | tool  |
  +-------------+             +-------------+            +-------+
```

**Benefits:**
- Container needs zero device access (secure, simple Docker setup)
- Host component is lightweight (~300 lines Python)
- Transcription API reusable for other purposes
- Can swap transcription backend without touching host code
- Container can run on different machine (remote transcription)
- ydotool works in all applications
- Works on both X11 and Wayland

# Usage

## Prerequisites

1. Install [Docker Engine](https://docs.docker.com/engine/install/) or [Docker Desktop](https://docs.docker.com/desktop/)

2. Install ydotool:

   ```bash
   # Arch/Manjaro
   sudo pacman -S ydotool

   # Debian/Ubuntu
   sudo apt install ydotool
   ```

3. Configure uinput access for ydotool:

   ```bash
   # Create udev rule
   echo 'KERNEL=="uinput", GROUP="input", MODE="0660"' | sudo tee /etc/udev/rules.d/99-uinput.rules

   # Add user to input group
   sudo usermod -aG input $USER

   # Reload rules
   sudo udevadm control --reload-rules
   sudo udevadm trigger
   ```

   Log out and back in for group changes to take effect.

4. Install Python 3 and PortAudio (used by the host client for audio capture):

   ```bash
   # Arch/Manjaro
   sudo pacman -S python portaudio

   # Debian/Ubuntu
   sudo apt install python3 python3-venv libportaudio2
   ```

   The client's Python dependencies (`evdev`, `sounddevice`, `requests`) are installed into a
   project-local virtual environment (`.venv`) by the setup script, so no system Python packages are needed.

## Setup

1. Clone this repository:

   ```bash
   git clone https://github.com/literal/speech-to-text
   cd speech-to-text
   ```

2. Build the Docker image:

   ```bash
   bash scripts/build_docker_image.sh
   ```

3. Download the speech model (about 2.5 GB, stored in `~/.speech-to-text/models`):

   ```bash
   bash scripts/download_model.sh
   ```

## Running

Install and start the systemd services:

```bash
sudo bash scripts/setup_services.sh
```

This creates the client virtual environment (via `scripts/setup_client_venv.sh`) and creates and enables three services:
- `ydotoold` - keyboard/mouse input daemon (system service)
- `stt-server` - transcription server in Docker (system service)
- `stt-client` - keyboard monitor and audio client (user service)

> [!NOTE]
> The `stt-client` runs as a user service to access PipeWire audio.

Manage system services:

```bash
sudo systemctl status stt-server ydotoold
sudo systemctl restart stt-server
sudo journalctl -u stt-server -f
```

To create or update the client virtual environment without reinstalling the services (e.g. after
a Python upgrade), run as your normal user:

```bash
bash scripts/setup_client_venv.sh
systemctl --user restart stt-client
```

Manage stt-client (user service):

```bash
systemctl --user status stt-client
systemctl --user restart stt-client
journalctl --user -u stt-client -f
```

### Usage

Press and hold **Right Super** (Right Windows key) to record. Release to transcribe and inject text at the cursor. The activation key can be changed in the [configuration](#client-options).

## Configuration

Configuration options are set in `scripts/setup_services.sh`. Edit this file before running the setup, or modify the service files afterwards.

### Server options

| Variable | Default | Description |
|----------|---------|-------------|
| `MODEL` | `nemo-parakeet-tdt-0.6b-v3` | [onnx-asr](https://github.com/istupakov/onnx-asr) model name or Hugging Face repo |
| `QUANTIZATION` | _(none)_ | Set to `int8` for a smaller, slightly faster but less accurate model |
| `PORT` | `5000` | HTTP port for the transcription API |
| `VOCABULARY` | `~/.speech-to-text/vocabulary.txt` | Custom vocabulary file (used if it exists, see below) |
| `BOOST_SCORE` | `3.0` | How strongly vocabulary terms are preferred |
| `BEAM_SIZE` | `4` | Beam search width used with a vocabulary (larger: slightly more accurate, slower) |

Service file: `/etc/systemd/system/stt-server.service`

### Custom vocabulary

Technical terms, product and company names that the model doesn't know (e.g. `XUL`, `XBL`,
`MariaDB`) are often transcribed as similar-sounding words. List them in
`~/.speech-to-text/vocabulary.txt`, one term per line, spelled exactly as they should appear:

```text
# Lines starting with # are comments
MariaDB
XBL
XUL
Jira
```

The server then prefers these spellings while decoding (*vocabulary boosting*: a beam search that gives
word pieces of listed terms a bonus, which is taken back if a term is not completed). No list of
misspellings is needed. Restart the server after editing the file (`sudo systemctl restart stt-server`).

Tips:
- Add terms when you notice them being misrecognized; the list can grow to thousands of terms.
- If ordinary words start turning into listed terms, lower `BOOST_SCORE` (e.g. `2.0`); if listed
  terms are still missed, raise it (e.g. `4.0`).
- Boosting only chooses between spellings of what was *said*. Terms pronounced unlike their spelling
  (e.g. `XUL`, pronounced "zool") need aliases: what the model writes instead. After transcription,
  aliases are replaced by the term (whole words, case-insensitive; in multi-word aliases, spaces and
  hyphens are interchangeable). Avoid aliases that are ordinary words.

  ```text
  XUL = zool, zul
  PhpStorm = php storm
  ```

  The server log shows each replacement (`Alias replaced: 'zool' -> 'XUL'`).

### Client options

| Variable | Default | Description |
|----------|---------|-------------|
| `KEYBOARD_LAYOUT` | `de` | Keyboard layout (`us`, `de`) |
| `LANGUAGE` | `auto` | Ignored by Parakeet, which detects the language automatically |
| `KEY` | `KEY_RIGHTMETA` | Activation key |
| `PAD_SECONDS` | `0` | Pad audio with silence to this duration in seconds. Keep at `0` for Parakeet: padding a short clip to e.g. 30 s makes it return empty text |

Service file: `~/.config/systemd/user/stt-client.service`

After modifying service files, reload and restart:

```bash
# For stt-server
sudo systemctl daemon-reload
sudo systemctl restart stt-server

# For stt-client
systemctl --user daemon-reload
systemctl --user restart stt-client
```

# Running tests

## Unit tests

```bash
bash scripts/test_unit.sh
```

## Type checking

```bash
bash scripts/test_mypy.sh
```

# Implementation overview

## Container: transcription_server.py

Flask HTTP API that:
- Loads the speech model at startup
- Exposes `/transcribe` endpoint (POST raw PCM audio)
- Exposes `/health` endpoint for container health checks
- Exposes `/info` endpoint (returns model name, load status and number of vocabulary terms)
- Optionally boosts a custom vocabulary (`vocabulary_boost.py`)
- Returns JSON with transcribed text

## Host: stt_client.py

Lightweight Python client that:
- Monitors keyboard for activation key (evdev)
- Records audio while key is held (sounddevice)
- Sends audio to container API (requests)
- Injects text via ydotool (subprocess)
