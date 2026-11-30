"""OCRService: Windows' built-in OCR (Windows.Media.Ocr through the ``winrt-*`` packages). Free, local,
offline. Returns lines with word boxes in both image and screen coordinates.

Install: pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging
         winrt-Windows.Storage.Streams winrt-Windows.Globalization winrt-Windows.Foundation
         winrt-Windows.Foundation.Collections
Without them ``available()`` is False and callers fall back to UI Automation text only.
"""
from __future__ import annotations

import asyncio
import re
import threading
from pathlib import Path

INSTALL_HINT = ("Windows OCR needs the free winrt packages: pip install winrt-runtime winrt-Windows.Media.Ocr "
                "winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Globalization "
                "winrt-Windows.Foundation winrt-Windows.Foundation.Collections")
_OTP_NEAR = re.compile(r"(?i)\b(otp|one[- ]time|verification|security|passcode|auth(entication)? code|2fa|pin)\b")
_CODE = re.compile(r"\b\d{4,8}\b")


def mask_secrets(text: str) -> str:
    """Mask likely OTP / verification codes (4-8 digits on a line that mentions a code)."""
    out = []
    for line in (text or "").splitlines():
        out.append(_CODE.sub("••••", line) if _OTP_NEAR.search(line) else line)
    return "\n".join(out)


def _run_async(coro):
    """asyncio.run, or on a helper thread when this thread already runs an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict = {}

    def worker():
        try:
            box["v"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001
            box["e"] = exc
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(60)
    if "e" in box:
        raise box["e"]
    return box["v"]


class OCRService:
    def __init__(self, language: str = ""):
        self.language = language
        self._lock = threading.Lock()
        self._error = ""

    def available(self) -> bool:
        try:
            from winrt.windows.media.ocr import OcrEngine  # noqa: F401
            return True
        except Exception as exc:  # noqa: BLE001
            self._error = f"{type(exc).__name__}: {exc}"
            return False

    def status(self) -> dict:
        ok = self.available()
        langs: list[str] = []
        if ok:
            try:
                from winrt.windows.media.ocr import OcrEngine
                langs = [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
            except Exception:  # noqa: BLE001
                pass
        return {"available": ok, "engine": "Windows.Media.Ocr" if ok else "", "languages": langs,
                "hint": "" if ok else INSTALL_HINT, "error": "" if ok else self._error}

    def _engine(self):
        from winrt.windows.media.ocr import OcrEngine
        if self.language:
            from winrt.windows.globalization import Language
            eng = OcrEngine.try_create_from_language(Language(self.language))
            if eng is not None:
                return eng
        eng = OcrEngine.try_create_from_user_profile_languages()
        if eng is None:
            raise RuntimeError("no OCR language pack is installed (Settings > Time & language > Language)")
        return eng

    async def _recognize(self, img):
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
        im = img.convert("RGBA")
        scale = 1.0
        limit = int(OcrEngine.max_image_dimension)
        if max(im.size) > limit:
            scale = limit / max(im.size)
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
        elif max(im.size) < 400:  # tiny regions recognise better upscaled
            scale = 2.0
            im = im.resize((im.width * 2, im.height * 2))
        r, g, b, a = im.split()
        from PIL import Image
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()
        dw = DataWriter()
        dw.write_bytes(data)
        bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, im.width, im.height,
                                                     BitmapAlphaMode.PREMULTIPLIED)
        res = await self._engine().recognize_async(bmp)
        return res, scale

    def recognize(self, image_path: str | Path, origin: dict | None = None, mask: bool = True) -> dict:
        """-> {text, lines:[{text, box, screen_box, words:[{text, box, screen_box}]}], engine}.
        ``origin`` = the capture's screen rect, so boxes map to screen pixels."""
        if not self.available():
            raise RuntimeError(INSTALL_HINT)
        from PIL import Image
        with Image.open(image_path) as im:
            im.load()
            with self._lock:  # one OCR at a time; WinRT calls run on a fresh event loop in this thread
                res, scale = _run_async(self._recognize(im))
        ox, oy = (origin or {}).get("left", 0), (origin or {}).get("top", 0)

        def box(rect):
            x, y = rect.x / scale, rect.y / scale
            w, h = rect.width / scale, rect.height / scale
            return [round(x), round(y), round(w), round(h)]

        lines = []
        for line in res.lines:
            words = []
            for w in line.words:
                b = box(w.bounding_rect)
                words.append({"text": w.text, "box": b, "screen_box": [b[0] + ox, b[1] + oy, b[2], b[3]]})
            if not words:
                continue
            xs = [w["box"][0] for w in words]
            ys = [w["box"][1] for w in words]
            x2 = [w["box"][0] + w["box"][2] for w in words]
            y2 = [w["box"][1] + w["box"][3] for w in words]
            lb = [min(xs), min(ys), max(x2) - min(xs), max(y2) - min(ys)]
            lines.append({"text": line.text, "box": lb, "screen_box": [lb[0] + ox, lb[1] + oy, lb[2], lb[3]],
                          "words": words})
        text = "\n".join(ln["text"] for ln in lines)
        if mask:
            masked = mask_secrets(text)
            if masked != text:
                for ln in lines:
                    m = mask_secrets(ln["text"])
                    if m != ln["text"]:
                        ln["text"] = m
                        for w in ln["words"]:
                            w["text"] = _CODE.sub("••••", w["text"])
                text = masked
        return {"engine": "Windows.Media.Ocr", "text": text, "lines": lines}

    @staticmethod
    def find(ocr: dict, needle: str) -> list[dict]:
        """Lines/word runs whose text contains ``needle`` (case-insensitive) -> [{text, screen_box, center}]."""
        n = (needle or "").strip().lower()
        if not n:
            return []
        hits = []
        for ln in ocr.get("lines", []):
            if n not in ln["text"].lower():
                continue
            words = ln["words"]
            # narrow to the smallest run of consecutive words that contains the needle
            best = None
            for i in range(len(words)):
                acc = ""
                for j in range(i, len(words)):
                    acc = (acc + " " + words[j]["text"]).strip()
                    if n in acc.lower():
                        if best is None or (j - i) < (best[1] - best[0]):
                            best = (i, j)
                        break
            sel = words[best[0]:best[1] + 1] if best else words
            x = min(w["screen_box"][0] for w in sel)
            y = min(w["screen_box"][1] for w in sel)
            x2 = max(w["screen_box"][0] + w["screen_box"][2] for w in sel)
            y2 = max(w["screen_box"][1] + w["screen_box"][3] for w in sel)
            hits.append({"text": " ".join(w["text"] for w in sel), "line": ln["text"],
                         "screen_box": [x, y, x2 - x, y2 - y], "center": [(x + x2) // 2, (y + y2) // 2]})
        return hits
