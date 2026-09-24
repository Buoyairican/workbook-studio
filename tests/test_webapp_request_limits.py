"""JSON request limits are enforced while streaming, without trusting headers."""
from __future__ import annotations

import http.client
from urllib.parse import urlsplit

from test_workbook_webapp import request, running_app


def _chunked_status(base: str, path: str, token: str, size: int) -> int:
    """Send a chunked body with no Content-Length header."""
    target = urlsplit(base)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=20)

    def chunks():
        remaining = size
        while remaining:
            length = min(64 * 1024, remaining)
            yield b"x" * length
            remaining -= length

    try:
        connection.request(
            "POST", path, body=chunks(), encode_chunked=True,
            headers={
                "Content-Type": "application/json",
                "X-Studio-Token": token,
            },
        )
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def test_json_routes_reject_oversized_chunked_bodies_without_content_length(
        tmp_path):
    routes = (
        ("/api/library/icons", 1_000_000),
        ("/api/library/icons/bulk", 4_000_000),
        ("/api/library/blocks/import-package", 600_000),
        ("/api/library/blocks/prompt", 16_000),
        ("/api/library/v2/formats", 1_000_000),
        ("/api/library/v2/formats/missing/1/enabled", 256),
        ("/api/library/blocks/missing/1/enabled", 256),
        ("/api/settings/anthropic-key", 8192),
        ("/api/projects", 65_536),
        ("/api/projects/missing/fork", 4096),
        ("/api/projects/missing/answers/plan", 16_000_000),
        ("/api/projects/missing/repair/batches/1", 16_000_000),
        ("/api/projects/missing/generate", 256),
    )
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        for path, maximum in routes:
            assert _chunked_status(base, path, token, maximum + 1) == 413, path
