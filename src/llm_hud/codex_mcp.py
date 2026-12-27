"""Opt-in Codex status line. The host supplies all data on each resource read."""

from __future__ import annotations

import json
import os
from typing import Any, BinaryIO

from llm_hud import __version__
from llm_hud.hud import render_header, visible_windows, window_text
from llm_hud.preferences import Style, active_style
from llm_hud.providers.codex_payload import STATUSLINE_TOOL, statusline_snapshot

URI = "ui://llm-hud/codex"
STATE_KEY = "com.openai/codex-statusline-state"
MAX_LINE = 1024 * 1024
_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_RESOURCE = {"uri": URI, "name": "LLM HUD", "mimeType": "application/json"}
_TOOL = {
    "name": STATUSLINE_TOOL,
    "title": "LLM HUD",
    "description": "Display model, workspace, context and available quotas in the Codex footer.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True},
    "_meta": {
        "openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}
    },
}


def footer_rows(
    state: object, style: Style, columns: int = 64
) -> list[list[tuple[str, str]]]:
    """Build the same text and semantic colors for Codex and offline previews."""
    snapshot = statusline_snapshot(state)
    windows = visible_windows(snapshot.windows, style)
    header = render_header(snapshot, columns, False, style)
    # Inline Codex may grant only one row. Keep percentages ahead of the
    # header and reset times so they survive the host's vertical clipping.
    items = []
    details = []
    if header or not windows:
        details.append((header or "--", style.colors.accent or "status-model"))
    for window in windows:
        label, tone, reset = window_text(window, style)
        items.append((label, tone))
        if reset:
            details.append((f"{window.label} ↻ {reset}", "status-metadata"))
    return [row for row in (items, details) if row]


def render_tree(state: object, *, style: Style | None = None) -> dict[str, Any]:
    """Return a bounded UI tree. Codex supplies the actual width and wraps the row."""
    style = style or active_style("codex")

    def text(content: str, color: str) -> dict[str, Any]:
        props: dict[str, Any] = {"preserveWhitespace": True}
        if style.color and not os.environ.get("NO_COLOR"):
            props["color"] = color
        return {"type": "text", "props": props, "children": [content]}

    rows = footer_rows(state, style)
    if len(rows) == len(rows[0]) == 1:
        return text(*rows[0][0])
    return {
        "type": "col",
        "props": {"gap": 0},
        "children": [
            {
                "type": "row",
                "props": {"gap": 2, "rowGap": 0, "wrap": "wrap"},
                "children": [text(*item) for item in row],
            }
            for row in rows
        ],
    }


def _result(method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        requested = params.get("protocolVersion")
        return {
            "protocolVersion": requested if requested in _PROTOCOLS else _PROTOCOLS[0],
            "serverInfo": {"name": "llm-hud", "version": __version__},
            "capabilities": {"tools": {}, "resources": {}},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [_TOOL]}
    if method == "tools/call":
        if params.get("name") != STATUSLINE_TOOL or params.get("arguments", {}) != {}:
            raise ValueError
        return {"content": [{"type": "text", "text": "Select LLM HUD in /statusline."}]}
    if method == "resources/list":
        return {"resources": [_RESOURCE]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        meta = params.get("_meta", {})
        if params.get("uri") != URI or not isinstance(meta, dict):
            raise ValueError
        tree = render_tree(meta.get(STATE_KEY))
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": "application/json",
                    "text": json.dumps(tree, ensure_ascii=False, separators=(",", ":")),
                }
            ]
        }
    raise KeyError(method)


def _reply(line: bytes) -> dict[str, Any] | None:
    response: dict[str, Any] = {"jsonrpc": "2.0", "id": None}
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        response["error"] = {"code": -32700, "message": "Parse error"}
        return response
    if (
        not isinstance(message, dict)
        or message.get("jsonrpc") != "2.0"
        or not isinstance(message.get("method"), str)
        or ("id" in message and type(message["id"]) not in (str, int))
    ):
        response["error"] = {"code": -32600, "message": "Invalid request"}
        return response
    if "id" not in message:
        return None
    response["id"] = message["id"]
    try:
        params = message.get("params", {})
        if not isinstance(params, dict):
            raise ValueError
        response["result"] = _result(message["method"], params)
    except KeyError:
        response["error"] = {"code": -32601, "message": "Method not found"}
    except (ValueError, TypeError, OverflowError, RecursionError):
        response["error"] = {"code": -32602, "message": "Invalid parameters"}
    return response


def serve(reader: BinaryIO, writer: BinaryIO) -> int:
    """One request per line. No polling, files, network or subprocesses."""
    while line := reader.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):
                line = reader.readline(MAX_LINE + 1)
            line = b""
        reply = _reply(line)
        if reply is not None:
            try:
                writer.write(
                    json.dumps(reply, separators=(",", ":")).encode("ascii") + b"\n"
                )
                writer.flush()
            except BrokenPipeError:
                break
    return 0
