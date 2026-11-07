"""One bounded CPU-only job; stdin/stdout carry data, never files or logs."""

import io
import json
import argparse
import math
import sys
import wave

from app.assistant.voice import MAX_AUDIO_BYTES, MAX_SPEECH_CHARS, validate_audio


def transcribe(model_path: str, data: bytes) -> bytes:
    import onnxruntime
    from faster_whisper import WhisperModel

    onnxruntime.disable_telemetry_events()
    validate_audio(data)
    model = WhisperModel(
        model_path,
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        num_workers=1,
        local_files_only=True,
    )
    segments, _ = model.transcribe(
        io.BytesIO(data),
        language="en",
        beam_size=1,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    text = " ".join(segment.text.strip() for segment in segments).strip()
    if len(text) > 500:
        raise ValueError("Transcription too long")
    return json.dumps({"text": text}).encode("utf-8")


def write_speech(voice, text: str, pitch_semitones: float, speed: float = 1.2) -> bytes:
    """Transpose pitch/timbre with approximately compensated speaking speed."""
    from piper.config import SynthesisConfig

    if not math.isfinite(pitch_semitones) or not -6 <= pitch_semitones <= 6:
        raise ValueError("Pitch must be between -6 and 6 semitones")
    if not math.isfinite(speed) or not 0.75 <= speed <= 2:
        raise ValueError("Speed must be between 0.75 and 2")
    ratio = 2 ** (pitch_semitones / 12)
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(round(voice.config.sample_rate * ratio))
        voice.synthesize_wav(
            text,
            audio,
            syn_config=SynthesisConfig(
                length_scale=voice.config.length_scale * ratio / speed
            ),
            set_wav_format=False,
        )
    return output.getvalue()


def synthesize(
    model_path: str, data: bytes, pitch_semitones: float = -3, speed: float = 1.2
) -> bytes:
    import onnxruntime
    from piper import PiperVoice
    from piper.config import PiperConfig

    onnxruntime.disable_telemetry_events()
    text = data.decode("utf-8").strip()
    if not text or len(text) > MAX_SPEECH_CHARS:
        raise ValueError("Invalid speech text")
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    with open(model_path + ".json", encoding="utf-8") as model_config:
        config = json.load(model_config)
    # This milestone supports English eSpeak voices only; other phonemizers
    # may download auxiliary models at runtime.
    if config.get("phoneme_type") != "espeak" or not config.get("espeak", {}).get(
        "voice", ""
    ).startswith("en"):
        raise ValueError("Use an English eSpeak Piper voice")
    voice = PiperVoice(
        config=PiperConfig.from_dict(config),
        session=onnxruntime.InferenceSession(
            model_path,
            sess_options=options,
            providers=["CPUExecutionProvider"],
        ),
    )
    return write_speech(voice, text, pitch_semitones, speed)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("stt", "tts"))
    parser.add_argument("model_path")
    parser.add_argument("--pitch", type=float, default=-3)
    parser.add_argument("--speed", type=float, default=1.2)
    args = parser.parse_args()
    operation, model_path = args.operation, args.model_path
    limit = MAX_AUDIO_BYTES if operation == "stt" else MAX_SPEECH_CHARS * 4
    data = sys.stdin.buffer.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input too large")
    output = (
        transcribe(model_path, data)
        if operation == "stt"
        else synthesize(model_path, data, args.pitch, args.speed)
    )
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
