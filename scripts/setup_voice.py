"""Explicit one-time model download. Never called by Bean during normal use."""

from pathlib import Path
import os
import shutil


def main() -> None:
    root = Path(__file__).resolve().parent.parent / "models"
    root.mkdir(exist_ok=True)
    # Keep downloads and download caches inside this ignored project folder.
    os.environ["HF_HOME"] = str(root / ".hf-cache")
    from huggingface_hub import hf_hub_download, snapshot_download

    print("Downloading local English speech models (no API key required)…")
    snapshot_download(
        "Systran/faster-whisper-tiny.en",
        local_dir=root / "whisper-tiny.en",
        allow_patterns=[
            "model.bin",
            "config.json",
            "tokenizer.json",
            "vocabulary.*",
            "preprocessor_config.json",
            "README.md",
        ],
    )
    folder = "en/en_US/ljspeech/medium"
    for filename in (
        "en_US-ljspeech-medium.onnx",
        "en_US-ljspeech-medium.onnx.json",
        "MODEL_CARD",
    ):
        downloaded = hf_hub_download(
            "rhasspy/piper-voices",
            f"{folder}/{filename}",
            local_dir=root / "piper-download",
        )
        target = filename if filename != "MODEL_CARD" else "ljspeech-MODEL_CARD"
        shutil.copyfile(downloaded, root / target)
    print(
        "Models ready. Set BEAN_VOICE_ENABLED=true and restart with uv run --extra voice."
    )


if __name__ == "__main__":
    main()
