"""HTTP API server for speech-to-text transcription.

This server runs inside a Docker container and exposes a simple REST API
for transcribing audio data using an ONNX speech recognition model
(NVIDIA Parakeet TDT 0.6B v3 by default) via onnx-asr.
"""

import argparse
import io
import logging
import wave
from typing import Any, Optional

import numpy as np
import onnx_asr
from flask import Flask, Response, jsonify, request

import vocabulary_boost

app = Flask(__name__)
logger = logging.getLogger(__name__)

# Global model instance (loaded once at startup)
model: Any = None
model_name: str = ""
vocabulary_size: int = 0
replace_aliases: Optional[vocabulary_boost.AliasReplacer] = None


DEFAULT_MODEL = "nemo-parakeet-tdt-0.6b-v3"
DEFAULT_TOKENIZER = "nvidia/parakeet-tdt-0.6b-v3"
DEFAULT_BOOST_SCORE = 3.0
DEFAULT_BEAM_SIZE = 4
SAMPLE_RATE = 16000


def load_model(name: str = DEFAULT_MODEL, quantization: Optional[str] = None) -> None:
    """Load the speech recognition model (downloaded from Hugging Face if not cached)."""
    global model, model_name, vocabulary_size, replace_aliases
    logger.info(f"Loading model: {name} (quantization: {quantization or 'none'})")
    model = onnx_asr.load_model(name, quantization=quantization)
    model_name = name
    vocabulary_size = 0
    replace_aliases = None
    logger.info("Model loaded successfully")


def enable_vocabulary(terms: list[str], aliases: Optional[dict[str, str]] = None,
                      score: float = DEFAULT_BOOST_SCORE, beam_size: int = DEFAULT_BEAM_SIZE,
                      tokenizer_repo: Optional[str] = DEFAULT_TOKENIZER) -> None:
    """Make the loaded model prefer the given terms (vocabulary boosting with beam search).

    `aliases` maps spellings the model produces for a term (e.g. "zool") to the term ("XUL");
    they are replaced after transcription.
    """
    global vocabulary_size, replace_aliases
    vocab = model.asr._vocab
    tokenizer = vocabulary_boost.load_tokenizer(tokenizer_repo, vocab) if tokenizer_repo else None
    sequences = vocabulary_boost.tokenize_terms(terms, vocab, tokenizer)
    vocabulary_boost.install(model, sequences, score, beam_size)
    vocabulary_size = len(terms)
    replace_aliases = vocabulary_boost.AliasReplacer(aliases) if aliases else None
    if aliases:
        logger.info(f"Vocabulary aliases enabled: {len(aliases)}")


def transcribe_audio(audio_np: np.ndarray) -> str:
    """Transcribe 16kHz mono float32 audio to text."""
    if len(audio_np) == 0:
        return ""
    text = str(model.recognize(audio_np, sample_rate=SAMPLE_RATE)).strip()
    return replace_aliases(text) if replace_aliases else text


def audio_bytes_to_numpy(audio_data: bytes) -> np.ndarray:
    """Convert raw PCM audio bytes (16-bit, 16kHz, mono) to numpy array."""
    audio_np = np.frombuffer(audio_data, dtype=np.int16).astype(np.float32) / 32768.0
    return audio_np


@app.route("/health", methods=["GET"])
def health() -> Response:
    """Health check endpoint."""
    return jsonify({"status": "healthy", "model_loaded": model is not None})


@app.route("/info", methods=["GET"])
def info() -> Response:
    """Server info endpoint."""
    return jsonify({"model": model_name, "model_loaded": model is not None, "vocabulary_terms": vocabulary_size})


@app.route("/transcribe", methods=["POST"])
def transcribe() -> tuple[Response, int]:
    """Transcribe audio data to text.

    Expects raw PCM audio data (16-bit, 16kHz, mono) in request body.

    Optional query parameters:
    - language: Accepted for API compatibility but ignored; Parakeet v3 detects
      the language automatically
    - pad_seconds: Pad audio to this duration in seconds (default: 0)

    Returns JSON with 'text' field containing transcribed text.
    """
    if model is None:
        return jsonify({"error": "Model not loaded"}), 500

    audio_data = request.data
    if not audio_data:
        return jsonify({"error": "No audio data provided"}), 400

    pad_seconds = float(request.args.get("pad_seconds", "0"))

    logger.info(f"Received {len(audio_data)} bytes of audio data")

    try:
        audio_np = audio_bytes_to_numpy(audio_data)

        # Apply padding if requested
        if pad_seconds > 0:
            target_samples = int(pad_seconds * SAMPLE_RATE)
            if len(audio_np) < target_samples:
                padding_samples = target_samples - len(audio_np)
                current_duration = len(audio_np) / SAMPLE_RATE
                logger.info(f"Padding audio from {current_duration:.2f}s to {pad_seconds}s")
                audio_np = np.pad(audio_np, (0, padding_samples), mode='constant', constant_values=0.0)

        text = transcribe_audio(audio_np)

        logger.info(f"Transcription completed: '{text}'")
        return jsonify({"text": text}), 200

    except Exception as e:
        logger.exception(f"Transcription error: {e}")
        return jsonify({"error": str(e)}), 500


def main() -> None:
    """Application entry point."""
    parser = argparse.ArgumentParser(description="Transcription API server")
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Host to bind to (default: 0.0.0.0)"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5000,
        help="Port to bind to (default: 5000)"
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help=f"onnx-asr model name or Hugging Face repo (default: {DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--quantization",
        type=str,
        default=None,
        help="Model quantization, e.g. int8 (default: none, i.e. full precision)"
    )
    parser.add_argument(
        "--vocabulary",
        type=str,
        default=None,
        help="File with terms to prefer, one per line (default: none, i.e. no boosting)"
    )
    parser.add_argument(
        "--boost-score",
        type=float,
        default=DEFAULT_BOOST_SCORE,
        help=f"Bonus per word piece of a vocabulary term (default: {DEFAULT_BOOST_SCORE})"
    )
    parser.add_argument(
        "--beam-size",
        type=int,
        default=DEFAULT_BEAM_SIZE,
        help=f"Beam size used with a vocabulary (default: {DEFAULT_BEAM_SIZE})"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug mode"
    )

    args = parser.parse_args()

    # Configure logging
    log_level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    # Load model before starting server
    load_model(args.model, args.quantization)
    if args.vocabulary:
        terms, aliases = vocabulary_boost.read_vocabulary(args.vocabulary)
        enable_vocabulary(terms, aliases, args.boost_score, args.beam_size)

    # Run Flask server
    logger.info(f"Starting transcription server on {args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
