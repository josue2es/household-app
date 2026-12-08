"""The Gemini calls, against a fake Gemini (no network, no API key needed)."""
import asyncio
import json

import httpx
import pytest

from app.services import vision_service as vs


def fake_gemini(monkeypatch, status=200, answer=None, raw=None):
    """Make every Gemini request get this response; returns the list of requests made."""
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        if raw is not None:
            return httpx.Response(status, json=raw)
        body = {"candidates": [{"finishReason": "STOP",
                                "content": {"parts": [{"text": json.dumps(answer)}]}}]}
        return httpx.Response(status, json=body)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(vs.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    return requests


def test_guess_categories(monkeypatch):
    requests = fake_gemini(monkeypatch, answer={"articulos": [
        {"nombre": "mantequilla", "categoria": "Carnes y Lácteos"},
        {"nombre": "Velas", "categoria": "Otros"},
    ]})
    guesses = asyncio.run(vs.guess_categories(["Mantequilla", "Velas", "Hilo dental"]))
    assert guesses == {"Mantequilla": "Carnes y Lácteos", "Velas": "Otros", "Hilo dental": "Otros"}
    assert "- Mantequilla" in requests[0]["contents"][0]["parts"][0]["text"]


def test_guess_categories_reports_gemini_errors(monkeypatch):
    fake_gemini(monkeypatch, status=429, raw={"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota"}})
    with pytest.raises(vs.VisionError, match="cuota"):
        asyncio.run(vs.guess_categories(["Mantequilla"]))


def test_no_key_no_guessing(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert vs.category_guessing_available() is False
    with pytest.raises(vs.VisionNotConfigured):
        asyncio.run(vs.guess_categories(["Mantequilla"]))


def test_photo_identification_still_works(monkeypatch):
    fake_gemini(monkeypatch, answer={"reconocido": True, "nombre": "Leche", "categoria": "Carnes y Lácteos"})
    assert asyncio.run(vs.identify_grocery_from_photo(b"jpeg", "image/jpeg", ["Leche"])) == (
        "Leche", "Carnes y Lácteos")
