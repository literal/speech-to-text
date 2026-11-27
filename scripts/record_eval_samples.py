#!/usr/bin/env python3
"""Record your own voice reading prompt sentences, to benchmark speech models on it.

Uses the same audio settings as stt_client.py (16kHz, mono, int16). Recordings and
their reference texts are stored in ~/.speech-to-text/eval/ (refs.tsv + NNN.wav).

Besides the built-in prompts, sentences from ~/.speech-to-text/eval/prompts.txt (one per line)
are offered, e.g. with your own product names and abbreviations.

Run with the client venv:  .venv/bin/python scripts/record_eval_samples.py
"""
import os
import queue
import sys
import wave

import sounddevice

OUT_DIR = os.path.expanduser("~/.speech-to-text/eval")
OWN_PROMPTS = os.path.join(OUT_DIR, "prompts.txt")
SAMPLE_RATE = 16000

PROMPTS = [
    # Typical coding-assistant dictation
    "Does speech-to-text still work now?",
    "Which version of Whisper are we using, and are there newer, better models available?",
    "Can you refactor the transcription server so the model is loaded lazily on the first request?",
    "Run the unit tests in Docker and show me the output of the failing test.",
    "Please add a CLI flag for the quantization and document it in the README.",
    "The API returns a 400 error when the content type is not set to application/octet-stream.",
    "Check the JSON response from the health endpoint and the YAML config of the GitHub workflow.",
    "Restart the systemd service with sudo systemctl restart stt-server and check the journal.",
    "Create a new branch, commit the changes, and open a pull request on GitHub.",
    "Why does mypy complain that InputEvent has no attribute keystate?",
    "Install the dependencies into a Python venv instead of using pip with the system Python.",
    "SSH into the server, check the nginx logs, and grep for timeouts.",
    "Move the database credentials from the PHP config into environment variables.",
    "Use a regex to strip trailing whitespace, but keep the line breaks in the Markdown file.",
    "The Kubernetes pod keeps crashing with an OOM error after about ten minutes.",
    "Compare the WER and the latency of Parakeet, Canary, and Whisper large v3 turbo.",
    "Write a TypeScript interface for the user object with an optional email field.",
    "Bump the version in package.json and update the changelog.",
    "Let's not over-engineer this; a simple shell script is good enough for now.",
    "I'd either have to sacrifice too much accuracy or accept unacceptable waiting times.",
    "Okay, this works and it's blazing fast. Accuracy, however, seems to be worse.",
    "Look at the stack trace, find the root cause, and don't just patch the symptom.",
    # Technical vocabulary
    "How about technical terms, for example abbreviations like XUL or Lit?",
    "Port the XUL dialog and its XBL bindings to a Lit web component.",
    "Migrate the table from MySQL to MariaDB and check the TS types on the JS side.",
    "Build the Debian package with Git hooks and run it in Docker on the dev box.",
    # German
    "Kannst du mir kurz erklären, wie die Konfiguration funktioniert?",
    "Das Modell soll auch deutsche Sätze zuverlässig erkennen.",
    "Bitte schreib die Commit-Nachricht auf Englisch, aber die Doku auf Deutsch.",
]


def record() -> bytes:
    """Record from the default microphone until Enter is pressed."""
    q: queue.Queue[bytes] = queue.Queue()
    with sounddevice.RawInputStream(samplerate=SAMPLE_RATE, blocksize=2048, dtype="int16",
                                    channels=1, callback=lambda data, *_: q.put(bytes(data))):
        input("  ● recording... press Enter to stop ")
    chunks = []
    while not q.empty():
        chunks.append(q.get())
    return b"".join(chunks)


def save(index: int, audio: bytes, text: str) -> None:
    path = os.path.join(OUT_DIR, f"{index:03d}.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(audio)
    with open(os.path.join(OUT_DIR, "refs.tsv"), "a") as f:
        f.write(f"{index:03d}.wav\t{text}\n")
    print(f"  saved {path} ({len(audio) / 2 / SAMPLE_RATE:.1f}s)\n")


def recorded_texts() -> list[str]:
    refs = os.path.join(OUT_DIR, "refs.tsv")
    if not os.path.exists(refs):
        return []
    with open(refs) as f:
        return [line.rstrip("\n").split("\t", 1)[1] for line in f if line.strip()]


def own_prompts() -> list[str]:
    if not os.path.exists(OWN_PROMPTS):
        return []
    with open(OWN_PROMPTS, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip() and not line.startswith("#")]


def main() -> int:
    os.makedirs(OUT_DIR, mode=0o700, exist_ok=True)
    prompts = PROMPTS + [p for p in own_prompts() if p not in PROMPTS]
    done = recorded_texts()
    index = len(done)
    print(f"Recording into {OUT_DIR}. Speak naturally, as you would when dictating.")
    print("For each sentence: Enter = start, Enter = stop. Type s = skip, q = quit.\n")

    for n, text in enumerate(prompts, 1):
        if text in done:
            continue
        print(f"[{n}/{len(prompts)}] {text}")
        cmd = input("  Enter to start (s/q): ").strip().lower()
        if cmd == "q":
            return 0
        if cmd == "s":
            continue
        save(index, record(), text)
        index += 1

    print("All prompts done. Optionally record your own sentences (type what you'll say, empty line to finish).")
    while True:
        text = input("Your sentence: ").strip()
        if not text:
            break
        input("  Enter to start ")
        save(index, record(), text)
        index += 1
    print(f"Done: {index} recordings in {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
