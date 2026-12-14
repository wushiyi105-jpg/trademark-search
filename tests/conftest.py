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

from trademark_search.domain.facts import build_draft, model_input
from trademark_search.domain.model import validate_model_output


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TRADEMARK_SEARCH_DB", str(tmp_path / "reviews.db"))
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)
    yield


class SyntheticServer:
    """Local synthetic model endpoint: replays queued JSON or builds a gate-clean payload."""

    def __init__(
        self,
        content: str | None = None,
        *,
        status: int = 200,
        queue: list[dict[str, Any]] | None = None,
    ) -> None:
        self.content = content
        self.status = status
        self.queue: list[dict[str, Any]] = list(queue or [])
        self.requests = 0
        self.bodies: list[dict[str, Any]] = []
        self.authorization: list[str] = []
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
                outer.requests += 1
                outer.bodies.append(body)
                outer.authorization.append(self.headers.get("Authorization", ""))
                if outer.status != 200:
                    payload = b"{}"
                    self.send_response(outer.status)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if outer.queue:
                    content = json.dumps(outer.queue.pop(0), ensure_ascii=False)
                elif outer.content is not None:
                    content = outer.content
                else:
                    model_payload = json.loads(body["messages"][1]["content"])
                    outer.last_payload = model_payload
                    content = json.dumps(
                        fixture_model.build_payload(model_payload), ensure_ascii=False
                    )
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

    @property
    def base_url(self) -> str:
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def start(self) -> str:
        self._thread.start()
        return self.base_url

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
def synthetic_servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    servers: list[SyntheticServer] = []

    def _start(
        content: str | None = None,
        *,
        status: int = 200,
        queue: list[dict[str, Any]] | None = None,
    ) -> SyntheticServer:
        server = SyntheticServer(content, status=status, queue=queue)
        server.start()
        servers.append(server)
        monkeypatch.setenv("LLM_BASE_URL", server.base_url)
        monkeypatch.setenv("LLM_MODEL", "synthetic-gate-model")
        monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
        monkeypatch.setenv("LLM_TIMEOUT", "5")
        return server

    yield _start
    for server in servers:
        server.stop()


def build_review(case: dict[str, Any]) -> dict[str, Any]:
    draft = build_draft(case)
    return validate_model_output(
        draft["hard_facts"], fixture_model.build_payload(model_input(draft))
    )


@pytest.fixture
def sample_case() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[1] / "examples" / "trademark-search-case.json"
    return json.loads(path.read_text(encoding="utf-8"))