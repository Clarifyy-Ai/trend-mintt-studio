"""VisionAnalysisService: visual understanding of a capture, only when a vision model really exists.

Local first: an Ollama model whose /api/tags or /api/show capabilities include "vision" ($0).
Cloud (OpenAI/Gemini) only with an owner-approved spend (approval_id) - never implicitly.
Without either, ``analyze`` returns ``{"available": false, "message": NEEDS_VISION}`` and callers work
with UI Automation + OCR text instead.
"""
from __future__ import annotations

NEEDS_VISION = ("Visual understanding needs a vision model. Free option: install Ollama and run "
                "`ollama pull llava` (or qwen2.5vl). Until then TMI reads the screen with UI Automation and OCR.")


class VisionAnalysisService:
    def __init__(self, studio=None, settings=None, gate=None, transport=None):
        self.studio = studio
        self._settings = settings
        self._gate = gate
        self.transport = transport
        self._cache: tuple[float, dict] | None = None

    @property
    def settings(self):
        return self._settings or getattr(self.studio, "settings", None)

    @property
    def gate(self):
        return self._gate or getattr(self.studio, "gate", None)

    def status(self, refresh: bool = False) -> dict:
        import time
        if self._cache and not refresh and time.time() - self._cache[0] < 60:
            return dict(self._cache[1])
        out = {"local_model": "", "available": False, "message": NEEDS_VISION, "cloud_requires_approval": True}
        if self.settings is not None:
            try:
                from tmi.tools import vision
                out["local_model"] = vision.ollama_vision_model(self.settings, self.transport)
                out["available"] = bool(out["local_model"])
                out["message"] = f"Local vision model ready: {out['local_model']}" if out["available"] else NEEDS_VISION
            except Exception as exc:  # noqa: BLE001 - no Ollama / no vision model
                out["detail"] = str(exc)[:300]
        self._cache = (time.time(), out)
        return dict(out)

    def analyze(self, image_path: str, question: str, *, approval_id: str = "", provider: str = "ollama") -> dict:
        if self.settings is None or self.gate is None:
            return {"available": False, "message": NEEDS_VISION}
        from tmi.tools import vision
        if provider != "ollama" and not approval_id:
            return {"available": False, "message": "Cloud vision is paid and needs your approval first.",
                    "needs_approval": True}
        if provider == "ollama" and not self.status()["available"]:
            return {"available": False, "message": NEEDS_VISION}
        try:
            res = vision.analyze_image(self.settings, self.gate, self.transport, image_paths=[image_path],
                                       question=question, provider=provider, approval_id=approval_id)
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "message": f"Vision failed: {str(exc)[:300]}"}
        return {"available": True, **({k: v for k, v in res.items() if k in ("text", "provider", "model", "fallback_notice")}
                                      if isinstance(res, dict) else {"text": str(res)})}
