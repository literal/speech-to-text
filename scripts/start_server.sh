#!/usr/bin/env bash

set -Eeuo pipefail

CONTAINER_NAME=${CONTAINER_NAME:-stt-transcription-server}
PORT=${PORT:-5000}
MODEL=${MODEL:-nemo-parakeet-tdt-0.6b-v3}
QUANTIZATION=${QUANTIZATION:-}
VOCABULARY=${VOCABULARY:-$HOME/.speech-to-text/vocabulary.txt}
BOOST_SCORE=${BOOST_SCORE:-}
BEAM_SIZE=${BEAM_SIZE:-}

# Clean up any existing container
docker stop "$CONTAINER_NAME" 2>/dev/null || true
docker rm "$CONTAINER_NAME" 2>/dev/null || true

DOCKER_ARGS=(--rm --name "$CONTAINER_NAME" --publish "$PORT:5000" --volume ~/.speech-to-text/models:/models)
SERVER_ARGS=(--model "$MODEL")
[ -n "$QUANTIZATION" ] && SERVER_ARGS+=(--quantization "$QUANTIZATION")
if [ -f "$VOCABULARY" ]; then
    DOCKER_ARGS+=(--volume "$VOCABULARY:/vocabulary.txt:ro")
    SERVER_ARGS+=(--vocabulary /vocabulary.txt)
    [ -n "$BOOST_SCORE" ] && SERVER_ARGS+=(--boost-score "$BOOST_SCORE")
    [ -n "$BEAM_SIZE" ] && SERVER_ARGS+=(--beam-size "$BEAM_SIZE")
fi

echo "Starting transcription server on port $PORT with model $MODEL..."
[ -f "$VOCABULARY" ] && echo "  Vocabulary: $VOCABULARY"

# Use exec so docker run becomes PID 1 and receives signals directly
exec docker run "${DOCKER_ARGS[@]}" \
    stt-transcription-server \
    /home/nonroot/venv/bin/python /app/transcription_server.py "${SERVER_ARGS[@]}"
