#!/usr/bin/env bash

set -Eeuo pipefail

MODEL=${MODEL:-nemo-parakeet-tdt-0.6b-v3}
QUANTIZATION=${QUANTIZATION:-}

mkdir -p ~/.speech-to-text/models && chmod 0700 ~/.speech-to-text/models
docker run --rm --tty --name speech-to-text-download \
       --env MODEL="$MODEL" \
       --env QUANTIZATION="$QUANTIZATION" \
       --volume ~/.speech-to-text/models:/models \
       --volume $(pwd)/scripts:/app/scripts \
       stt-transcription-server bash -ci "python scripts/download_model.py"
