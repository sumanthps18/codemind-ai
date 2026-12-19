"""Fetch the two public MiniLM artifacts used by the CPU deployment at build time."""

import hashlib
import time
from pathlib import Path
from urllib.request import urlopen

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
DIRECTORY = Path(__file__).resolve().parent / ".local" / "onnx"
FILES = {
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    "onnx/model_quint8_avx2.onnx": "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
}


def verified(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def download() -> None:
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    for remote, expected in FILES.items():
        target = DIRECTORY / Path(remote).name
        if verified(target, expected):
            continue
        temp = target.with_suffix(".part")
        url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{remote}"
        for attempt in range(3):
            try:
                with urlopen(url, timeout=90) as response, temp.open("wb") as handle:
                    while data := response.read(128 * 1024):
                        handle.write(data)
                if not verified(temp, expected):
                    raise OSError("File verification failed")
                temp.replace(target)
                break
            except OSError:
                if attempt == 2:
                    raise RuntimeError(f"Could not fetch and verify {remote}") from None
                time.sleep(2**attempt)
    print("MiniLM CPU model and tokenizer verified.")


if __name__ == "__main__":
    download()
