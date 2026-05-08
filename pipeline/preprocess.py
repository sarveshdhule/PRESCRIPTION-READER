"""
Image preprocessing pipeline using OpenCV.
Two modes:
  1. enhance_for_llm()  — light enhancement preserving handwriting details
                          (used before sending to the Vision LLM)
  2. preprocess_for_ocr() — aggressive threshold/binarize for traditional OCR

The default preprocess_image() uses the LLM-friendly mode since the primary
extraction engine is the Vision LLM, not Tesseract.
"""

import cv2
import numpy as np


def preprocess_image(image_bytes: bytes) -> tuple[bytes, list[str]]:
    """
    Apply LLM-friendly preprocessing: enhance contrast and sharpen
    WITHOUT destroying handwriting details.
    """
    return enhance_for_llm(image_bytes)


def enhance_for_llm(image_bytes: bytes) -> tuple[bytes, list[str]]:
    """
    Light preprocessing that improves readability while keeping the image
    natural enough for a Vision LLM to interpret handwriting.

    Steps: resize → denoise → CLAHE contrast → sharpen → deskew
    """
    steps: list[str] = []

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return image_bytes, ["decode_failed"]

    # 1. Resize if too large (keep max 2000px)
    h, w = img.shape[:2]
    if max(h, w) > 2000:
        scale = 2000 / max(h, w)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        steps.append("resize")

    # 2. Upscale small images (the LLM reads better with more pixels)
    h, w = img.shape[:2]
    if max(h, w) < 800:
        scale = 1200 / max(h, w)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        steps.append("upscale")

    # 3. Gentle denoise (preserve edges/text, soften grain)
    img = cv2.fastNlMeansDenoisingColored(img, None, 6, 6, 7, 21)
    steps.append("denoise")

    # 4. CLAHE contrast enhancement on L channel (preserves color + handwriting details)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    l_ch = clahe.apply(l_ch)
    lab = cv2.merge([l_ch, a_ch, b_ch])
    img = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    steps.append("clahe_contrast")

    # 5. Sharpen to make text edges crisper
    kernel = np.array([
        [0, -0.5, 0],
        [-0.5, 3, -0.5],
        [0, -0.5, 0]
    ], dtype=np.float32)
    img = cv2.filter2D(img, -1, kernel)
    steps.append("sharpen")

    # 6. Deskew (rotate to straighten text lines)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(binary > 0))
    if len(coords) > 200:
        angle = cv2.minAreaRect(coords)[-1]
        if angle < -45:
            angle = -(90 + angle)
        else:
            angle = -angle
        if 0.5 < abs(angle) < 15:  # Only correct reasonable skew
            (h2, w2) = img.shape[:2]
            center = (w2 // 2, h2 // 2)
            M = cv2.getRotationMatrix2D(center, angle, 1.0)
            img = cv2.warpAffine(img, M, (w2, h2),
                                 flags=cv2.INTER_CUBIC,
                                 borderMode=cv2.BORDER_REPLICATE)
            steps.append(f"deskew({angle:.1f}°)")

    # Encode as high-quality PNG
    ok, encoded = cv2.imencode(".png", img)
    if ok:
        return encoded.tobytes(), steps
    return image_bytes, steps


def preprocess_for_ocr(image_bytes: bytes) -> tuple[bytes, list[str]]:
    """
    Aggressive preprocessing for traditional OCR (Tesseract/EasyOCR).
    Converts to binary black/white.
    Not used by the main pipeline but available for fallback.
    """
    steps: list[str] = []

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return image_bytes, ["decode_failed"]

    h, w = img.shape[:2]
    if max(h, w) > 2000:
        scale = 2000 / max(h, w)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        steps.append("resize")

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    steps.append("grayscale")

    denoised = cv2.fastNlMeansDenoising(gray, h=12, templateWindowSize=7, searchWindowSize=21)
    steps.append("denoise")

    _, thresh = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    steps.append("otsu_threshold")

    coords = np.column_stack(np.where(thresh < 128))
    if len(coords) > 100:
        angle = cv2.minAreaRect(coords)[-1]
        if angle < -45:
            angle = -(90 + angle)
        else:
            angle = -angle
        if abs(angle) > 0.5:
            (h2, w2) = thresh.shape
            center = (w2 // 2, h2 // 2)
            M = cv2.getRotationMatrix2D(center, angle, 1.0)
            thresh = cv2.warpAffine(thresh, M, (w2, h2),
                                     flags=cv2.INTER_CUBIC,
                                     borderMode=cv2.BORDER_REPLICATE)
            steps.append(f"deskew({angle:.1f}°)")

    ok, encoded = cv2.imencode(".png", thresh)
    if ok:
        return encoded.tobytes(), steps
    return image_bytes, steps
