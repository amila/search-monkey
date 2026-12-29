"""Fetches the models that find tables, headings and columns, while the image is built. Those that read scans come with rapidocr."""

import shutil
import sys
from pathlib import Path

from huggingface_hub import snapshot_download

MODELS = {  # and the exact version of each; Apache 2.0 and CDLA-Permissive 2.0
    "docling-project/docling-layout-heron": ("8f39ad3c0b4c58e9c2d2c84a38465abf757272d8", None),
    "docling-project/docling-models": ("fc0f2d45e2218ea24bce5045f58a389aed16dc23", ["config.json", "model_artifacts/tableformer/accurate/*"]),
}

for name, (version, files) in MODELS.items():
    folder = Path(sys.argv[1]) / name.replace("/", "--")  # where docling looks
    snapshot_download(name, revision=version, local_dir=folder, allow_patterns=files)
    shutil.rmtree(folder / ".cache", ignore_errors=True)
