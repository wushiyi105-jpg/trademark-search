"""Shared fixtures: isolated SQLite file and a local synthetic model server."""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import fixture_model
import pytest


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TRADEMARK_SEARCH_DB", str(tmp_path / "reviews.db"))
    yield


class SyntheticServer:
    """One-shot local model endpoint that answers with a gate-clean payload."""

    def __init__(self) -> None:
        self.requests = 0
        self.last_payload: dict[str, Any] | None = None
        self.transform = None
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                model_payload = json.loads(body["messages"][1]["content"])
                outer.requests += 1
                outer.last_payload = model_payload
                reply = fixture_model.build_payload(model_payload)
                if outer.transform is not None:
                    reply = outer.transform(reply)
                content = json.dumps(reply, ensure_ascii=False)
                data = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": content}}]},
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                return

        return Handler

    def start(self) -> str:
        self._thread.start()
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def synthetic_model(monkeypatch: pytest.MonkeyPatch) -> Iterator[SyntheticServer]:
    server = SyntheticServer()
    base_url = server.start()
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-gate-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def sample_case() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[1] / "examples" / "trademark-search-case.json"
    return json.loads(path.read_text(encoding="utf-8"))
