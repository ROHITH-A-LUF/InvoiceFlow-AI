"""OCR and document text extraction service using PyMuPDF, Pillow, Tesseract, and RapidOCR."""

import io
import os
import shutil
from pathlib import Path
from typing import Optional, Tuple

import pymupdf
from PIL import Image, UnidentifiedImageError

from config import ALLOWED_EXTENSIONS, MAX_EXTRACTED_TEXT_CHARS, MAX_FILE_SIZE_BYTES, TESSERACT_CMD


class FileValidationError(Exception):
    """Raised when an uploaded file fails type or size validation."""


class OCRExtractionError(Exception):
    """Raised when document text extraction fails."""


class OCRService:
    """Handles safe file validation and OCR/text extraction for PDFs and images."""

    def __init__(self) -> None:
        self._rapid_ocr = None
        self._tesseract_available = self._check_tesseract()

    @staticmethod
    def _check_tesseract() -> bool:
        try:
            import pytesseract

            if TESSERACT_CMD and Path(TESSERACT_CMD).exists():
                pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
                return True
            if shutil.which("tesseract"):
                return True
            default_win_path = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
            if default_win_path.exists():
                pytesseract.pytesseract.tesseract_cmd = str(default_win_path)
                return True
        except Exception:
            return False
        return False

    def _get_rapid_ocr(self):
        if self._rapid_ocr is None:
            from rapidocr import RapidOCR

            self._rapid_ocr = RapidOCR()
        return self._rapid_ocr

    @staticmethod
    def validate_file(filename: str, file_bytes: bytes) -> str:
        """Validate extension, filename, and size constraints."""
        if not filename:
            raise FileValidationError("Missing filename.")
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
            raise FileValidationError(
                f"Unsupported file type '{ext}'. Allowed types: {allowed}."
            )
        if not file_bytes:
            raise FileValidationError("Uploaded file is empty.")
        if len(file_bytes) > MAX_FILE_SIZE_BYTES:
            max_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
            raise FileValidationError(
                f"File exceeds maximum allowed size of {max_mb} MB."
            )
        return ext

    def extract_text(self, filename: str, file_bytes: bytes) -> Tuple[str, str]:
        """
        Extract text from PDF or image bytes.
        Returns (extracted_text, extraction_engine).
        """
        ext = self.validate_file(filename, file_bytes)

        if ext == ".pdf":
            text, engine = self._extract_from_pdf(file_bytes)
        else:
            text, engine = self._extract_from_image_bytes(file_bytes)

        cleaned = text.strip()
        if not cleaned:
            raise OCRExtractionError(
                "No readable text could be extracted from the document. "
                "Please ensure the PDF or image is clear and not password-protected."
            )

        if len(cleaned) > MAX_EXTRACTED_TEXT_CHARS:
            cleaned = cleaned[:MAX_EXTRACTED_TEXT_CHARS]

        return cleaned, engine

    def _extract_from_pdf(self, pdf_bytes: bytes) -> Tuple[str, str]:
        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:
            raise OCRExtractionError(f"Unreadable or corrupted PDF file: {exc}") from exc

        if doc.needs_pass:
            doc.close()
            raise OCRExtractionError("Encrypted/password-protected PDFs are not supported.")

        pages_text = []
        try:
            for page in doc:
                txt = page.get_text("text") or ""
                if txt.strip():
                    pages_text.append(txt.strip())

            combined = "\n\n".join(pages_text).strip()
            if len(combined) >= 30:
                return combined, "PyMuPDF"

            # Scanned PDF fallback: render pages to images and OCR them
            ocr_pages = []
            engine_used = "PyMuPDF+OCR"
            for page in doc:
                pix = page.get_pixmap(dpi=200)
                img_bytes = pix.tobytes("png")
                page_txt, img_engine = self._extract_from_image_bytes(img_bytes)
                if page_txt.strip():
                    ocr_pages.append(page_txt.strip())
                engine_used = f"PyMuPDF+{img_engine}"

            return "\n\n".join(ocr_pages).strip(), engine_used
        except OCRExtractionError:
            raise
        except Exception as exc:
            raise OCRExtractionError(f"Failed while reading PDF pages: {exc}") from exc
        finally:
            doc.close()

    def _extract_from_image_bytes(self, image_bytes: bytes) -> Tuple[str, str]:
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                rgb_img = img.convert("RGB")
                buf = io.BytesIO()
                rgb_img.save(buf, format="PNG")
                png_bytes = buf.getvalue()
        except (UnidentifiedImageError, Exception) as exc:
            raise OCRExtractionError(f"Unreadable or corrupted image file: {exc}") from exc

        # 1. Try Tesseract if installed
        if self._tesseract_available:
            try:
                import pytesseract

                with Image.open(io.BytesIO(png_bytes)) as img:
                    text = pytesseract.image_to_string(img) or ""
                if text.strip():
                    return text.strip(), "Tesseract"
            except Exception:
                pass

        # 2. Local ONNX OCR fallback (RapidOCR) - works without external binaries
        try:
            import numpy as np

            with Image.open(io.BytesIO(png_bytes)) as img:
                img_np = np.array(img)
            ocr = self._get_rapid_ocr()
            output = ocr(img_np)
            txts = getattr(output, "txts", None)
            if txts:
                text = "\n".join(str(t) for t in txts if t).strip()
                if text:
                    return text, "RapidOCR"
            if isinstance(output, tuple) and output[0]:
                lines = [entry[1] for entry in output[0] if len(entry) >= 2 and entry[1]]
                text = "\n".join(lines).strip()
                if text:
                    return text, "RapidOCR"
        except Exception as exc:
            raise OCRExtractionError(
                f"Image OCR failed (Tesseract unavailable and RapidOCR failed): {exc}"
            ) from exc

        return "", "OCR"
