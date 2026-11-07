"""One local, constrained-grammar wake session. Never emits transcripts."""

import json
import sys


def main():
    from vosk import KaldiRecognizer, Model, SetLogLevel

    SetLogLevel(-1)
    model = Model(sys.argv[1])  # Explicit local path: never download at runtime.
    recognizer = KaldiRecognizer(model, 16000, json.dumps(["hey bean", "[unk]"]))
    print('{"event":"ready"}', flush=True)
    while data := sys.stdin.buffer.read(3200):
        final = recognizer.AcceptWaveform(data)
        result = json.loads(
            recognizer.Result() if final else recognizer.PartialResult()
        )
        if result.get("text", result.get("partial", "")).strip() == "hey bean":
            print('{"event":"wake"}', flush=True)
            return


if __name__ == "__main__":
    main()
