"""Fetch the two MiniLM files and verify the exact build-time hashes."""

import hashlib
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

for line in Path("models.sha256").read_text().splitlines():
    digest, name = line.split()
    path = Path(name)
    path.parent.mkdir(exist_ok=True)
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
        continue
    url = (
        "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/main/"
        + ("onnx/" if name.endswith("onnx") else "")
        + path.name
    )
    tmp = path.with_suffix(".part")
    with urlopen(url, timeout=180) as r, tmp.open("wb") as f:
        copyfileobj(r, f)
    if hashlib.sha256(tmp.read_bytes()).hexdigest() != digest:
        raise ValueError(
            "Model hash mismatch. Review upstream changes before updating hashes."
        )
    tmp.replace(path)
