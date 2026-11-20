"""JSON-RPC 2.0 Content-Length framed stdio transport for texsys lsp."""

from __future__ import annotations

import json
import threading
from typing import Any, BinaryIO


class JsonRpcTransport:
  """Thread-safe LSP stdio message reader/writer."""

  def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
    self._reader = reader
    self._writer = writer
    self._write_lock = threading.Lock()

  def read_message(self) -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    while True:
      raw_line = self._reader.readline()
      if not raw_line:
        return None
      line = raw_line.decode("ascii", errors="replace").strip()
      if not line:
        break
      if ":" in line:
        key, value = line.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    length_raw = headers.get("content-length")
    if length_raw is None:
      return None
    try:
      length = int(length_raw)
    except ValueError:
      return None
    if length < 0:
      return None
    body = self._reader.read(length)
    if len(body) < length:
      return None
    parsed = json.loads(body.decode("utf-8"))
    return parsed if isinstance(parsed, dict) else None

  def write_message(self, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
    with self._write_lock:
      self._writer.write(header)
      self._writer.write(encoded)
      self._writer.flush()

  def send_response(self, request_id: Any, result: Any) -> None:
    self.write_message({"jsonrpc": "2.0", "id": request_id, "result": result})

  def send_error(self, request_id: Any, code: int, message: str) -> None:
    self.write_message({
      "jsonrpc": "2.0",
      "id": request_id,
      "error": {"code": code, "message": message},
    })

  def send_notification(self, method: str, params: dict[str, Any]) -> None:
    self.write_message({"jsonrpc": "2.0", "method": method, "params": params})
