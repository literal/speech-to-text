#!/usr/bin/env python3
import os
import sys


def main() -> int:
    """Download the specified speech recognition model into the Hugging Face cache."""

    model_name = os.environ.get("MODEL", "nemo-parakeet-tdt-0.6b-v3")
    quantization = os.environ.get("QUANTIZATION") or None
    print(f"Downloading {model_name} model (quantization: {quantization or 'none'}).")

    try:
        import numpy as np
        import onnx_asr

        model = onnx_asr.load_model(model_name, quantization=quantization)
        print(f"{model_name} model downloaded successfully!")

        tokenizer_repo = os.environ.get("TOKENIZER", "nvidia/parakeet-tdt-0.6b-v3")
        if tokenizer_repo:
            from huggingface_hub import hf_hub_download
            hf_hub_download(tokenizer_repo, "tokenizer.json")
            print(f"Tokenizer from {tokenizer_repo} downloaded (used for vocabulary boosting).")

        print("Testing model with silent audio...")
        silent_audio = np.zeros(16000, dtype=np.float32)  # 1 second of silence
        result = model.recognize(silent_audio, sample_rate=16000)
        print(f"Model test completed: '{str(result).strip()}'")

        return 0

    except ImportError as e:
        print(f"Error: Could not import onnx_asr: {e}")
        print("Make sure onnx-asr is installed")
        return 1

    except Exception as e:
        print(f"Error downloading model: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
