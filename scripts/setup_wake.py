"""Download the Apache-2.0 English wake recognizer model into ignored models/."""

from pathlib import Path
import shutil
import stat
import tempfile
import zipfile

import httpx

NAME = "vosk-model-small-en-us-0.15"
URL = f"https://alphacephei.com/vosk/models/{NAME}.zip"


def main():
    root = Path(__file__).resolve().parent.parent / "models"
    root.mkdir(exist_ok=True)
    target = root / NAME
    if target.exists():
        if not (target / "am" / "final.mdl").is_file():
            raise SystemExit(
                "An incomplete model folder exists; inspect it before retrying."
            )
        print("Wake model already installed.")
        return
    print("Downloading the 40 MB local wake model…")
    with tempfile.TemporaryDirectory(dir=root) as staging:
        stage = Path(staging)
        archive = stage / "model.zip"
        size = 0
        with httpx.stream("GET", URL, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with archive.open("wb") as output:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > 60_000_000:
                        raise ValueError("Unexpected model download size")
                    output.write(chunk)
        with zipfile.ZipFile(archive) as model:
            if sum(item.file_size for item in model.infolist()) > 120_000_000:
                raise ValueError("Unexpected extracted size")
            for item in model.infolist():
                destination = (stage / item.filename).resolve()
                if not destination.is_relative_to(stage / NAME) or stat.S_ISLNK(
                    item.external_attr >> 16
                ):
                    raise ValueError("Unsafe archive member")
            model.extractall(stage)
        shutil.move(stage / NAME, target)
    print(
        "Wake model ready. Restart Bean with --extra voice, then enable Listen for Hey Bean in its panel."
    )


if __name__ == "__main__":
    main()
