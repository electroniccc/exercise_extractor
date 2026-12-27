import hashlib

import cv2
import numpy as np
import pymupdf
from PIL import Image

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def image_from_page(page: pymupdf.Page) -> np.ndarray:
    mat = pymupdf.Matrix(2, 2)
    pm = page.get_pixmap(matrix=mat, alpha=False)
    if pm.width > 2000 or pm.height > 2000:
        pm = page.get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False)
    img = Image.frombytes("RGB", [pm.width, pm.height], pm.samples)
    img = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    return img


def compute_file_hash(filepath: str) -> str:
    """SHA256 hex digest of a file, truncated to 32 hex characters."""
    sha = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha.update(chunk)
    return sha.hexdigest()[:32]
