"""First-class declarative `.sdl` text syntax lexer, parser, formatter, and JSON round-trip converter.

Implements the SDL text syntax specification (`spec/sdl/06-text-syntax.md`) with:
- Deterministic lexer and recursive-descent parser with exact 1-based line/column diagnostics
- Canonical idempotent formatter (`format_sdl_text`)
- Strict engineering unit registry validation (`ALLOWED_UNITS`)
- Lossless bidirectional conversion between `.sdl` text and `.sdl.json` (`sdl_text_to_json`, `json_to_sdl_text`)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import math
import re
from typing import Any

from texsys.formal import VALUE_STATES

_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_ENDPOINT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*\.[A-Za-z][A-Za-z0-9_-]*$")
_DIRECTIONS = frozenset({"in", "out", "inout"})
_VALUE_OPTIONAL_STATES = frozenset({"unknown", "missing", "not-applicable", "failed"})
_VALUE_REQUIRED_STATES = frozenset({"known", "assumed"})

# Exhaustive deterministic engineering unit registry covering all repository PDKs,
# examples, SI base/derived units, HVAC/thermal/electrical/hydraulic/data units.
ALLOWED_UNITS: frozenset[str] = frozenset({
  # Dimensionless & counts
  "1",
  "%",
  "count",
  "U",
  "OU",
  "台",
  "级",
  # Length, area & volume
  "m",
  "mm",
  "cm",
  "km",
  "m2",
  "mm2",
  "m3",
  "L",
  # Mass
  "kg",
  "g",
  "t",
  # Time, frequency & angular
  "s",
  "ms",
  "min",
  "h",
  "Hz",
  "kHz",
  "MHz",
  "GHz",
  "rpm",
  "rad",
  "deg",
  # Temperature & thermal
  "K",
  "degC",
  "degF",
  "W/K",
  "W/m",
  "W/m2",
  "W/(m.K)",
  "J",
  "kJ",
  "MJ",
  "J/K",
  "J/(kg.K)",
  "kJ/(kg.K)",
  "kJ/kWh",
  "kW/RT",
  "RT",
  "MMBtu/h",
  # Electrical & magnetic
  "A",
  "mA",
  "kA",
  "V",
  "mV",
  "kV",
  "V/m",
  "W",
  "kW",
  "MW",
  "GW",
  "VA",
  "kVA",
  "MVA",
  "Wh",
  "kWh",
  "MWh",
  "Ohm",
  "mOhm",
  "mOhm/m",
  "log10(Ω)",
  # Pressure, mechanics & fluid flow
  "Pa",
  "kPa",
  "MPa",
  "bar",
  "Pa.s",
  "N",
  "kN",
  "m/s",
  "m/s2",
  "m3/s",
  "m3/h",
  "L/s",
  "L/min",
  "L/h",
  "L/kWh",
  "CFM",
  "kg/s",
  "kg/h",
  "kg/m",
  "kg/m3",
  # Data & signal
  "Gbps",
  "Tbps",
  "dB",
  # Reciprocal & hydraulic coefficients
  "1/s",
  "1/h",
  "1/K",
  "1/(K.s)",
  "s/K",
  "s2/m5",
})

_TOP_RESERVED = frozenset({"schema_version", "root", "schema", "imports", "component", "attributes", "attr"})
_COMP_RESERVED = frozenset({
  "port",
  "ports",
  "instance",
  "instances",
  "connection",
  "connections",
  "net",
  "nets",
  "behavior",
  "geometry_budget",
  "attributes",
  "attr",
})
_PORT_RESERVED = frozenset({"direction", "kind", "max_connections", "attributes", "attr"})
_INST_RESERVED = frozenset({"component", "param", "geometry_budget", "attributes", "attr"})
_NET_RESERVED = frozenset({"kind", "members", "connections", "attributes", "attr"})
_BEH_RESERVED = frozenset({"reference", "state", "source", "param", "attributes", "attr"})
_PARAM_RESERVED = frozenset({"value", "unit", "state", "source", "attributes", "attr"})

_ESCAPES = {
  '"': '"',
  "\\": "\\",
  "/": "/",
  "b": "\b",
  "f": "\f",
  "n": "\n",
  "r": "\r",
  "t": "\t",
}


class SdlSyntaxError(ValueError):
  """Structured SDL syntax, unit, or semantic error with exact 1-based location."""

  def __init__(
    self,
    code: str,
    message: str,
    line: int,
    column: int,
    context: str = "",
  ) -> None:
    self.code = code
    self.message = message
    self.line = line
    self.column = column
    self.context = context
    loc = f"[{code}] line {line}, column {column}: {message}"
    if context:
      loc = f"{loc} (near: {context})"
    super().__init__(loc)


def is_valid_unit(unit: object) -> bool:
  """Return True if unit is a recognized non-empty engineering unit string."""
  return isinstance(unit, str) and unit in ALLOWED_UNITS


def _is_valid_identifier(value: object) -> bool:
  return isinstance(value, str) and _IDENT_RE.fullmatch(value) is not None


def _is_number(value: object) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


@dataclass(frozen=True)
class _Token:
  kind: str
  value: Any
  line: int
  column: int


def _line_context(lines: list[str], line: int) -> str:
  if 1 <= line <= len(lines):
    return lines[line - 1].strip()
  return ""


def _scan_string(text: str, start_idx: int, start_line: int, start_col: int, lines: list[str]) -> tuple[str, int, int]:
  n = len(text)
  i = start_idx + 1
  col = start_col + 1
  chars: list[str] = []
  while i < n:
    ch = text[i]
    if ch == '"':
      return "".join(chars), i + 1, col + 1
    if ch == "\n" or ch == "\r":
      raise SdlSyntaxError(
        "SDL-LEX-002",
        "Unterminated string literal before newline.",
        start_line,
        start_col,
        _line_context(lines, start_line),
      )
    if ord(ch) < 0x20:
      raise SdlSyntaxError(
        "SDL-LEX-003",
        f"Unescaped control character 0x{ord(ch):02x} in string literal.",
        start_line,
        col,
        _line_context(lines, start_line),
      )
    if ch == "\\":
      i += 1
      col += 1
      if i >= n:
        raise SdlSyntaxError(
          "SDL-LEX-002",
          "Unterminated escape sequence in string literal.",
          start_line,
          col - 1,
          _line_context(lines, start_line),
        )
      esc = text[i]
      if esc in _ESCAPES:
        chars.append(_ESCAPES[esc])
        i += 1
        col += 1
      elif esc == "u":
        hex_digits = text[i + 1 : i + 5]
        if len(hex_digits) < 4 or not all(c in "0123456789abcdefABCDEF" for c in hex_digits):
          raise SdlSyntaxError(
            "SDL-LEX-003",
            f"Invalid unicode escape '\\u{hex_digits}' in string literal.",
            start_line,
            col - 1,
            _line_context(lines, start_line),
          )
        chars.append(chr(int(hex_digits, 16)))
        i += 5
        col += 5
      else:
        raise SdlSyntaxError(
          "SDL-LEX-003",
          f"Invalid escape sequence '\\{esc}' in string literal.",
          start_line,
          col - 1,
          _line_context(lines, start_line),
        )
      continue
    chars.append(ch)
    i += 1
    col += 1
  raise SdlSyntaxError(
    "SDL-LEX-002",
    "Unterminated string literal at end of input.",
    start_line,
    start_col,
    _line_context(lines, start_line),
  )


def _scan_number(text: str, start_idx: int, line: int, start_col: int, lines: list[str]) -> tuple[int | float, int, int]:
  n = len(text)
  i = start_idx
  if text[i] == "-":
    i += 1
  if i >= n or not text[i].isdigit():
    raise SdlSyntaxError("SDL-LEX-004", "Invalid numeric literal.", line, start_col, _line_context(lines, line))

  if text[i] == "0":
    i += 1
    if i < n and text[i].isdigit():
      raise SdlSyntaxError(
        "SDL-LEX-004",
        "Leading zeros are not permitted in numeric literals.",
        line,
        start_col,
        _line_context(lines, line),
      )
  else:
    while i < n and text[i].isdigit():
      i += 1

  is_float = False
  if i < n and text[i] == ".":
    is_float = True
    i += 1
    if i >= n or not text[i].isdigit():
      raise SdlSyntaxError(
        "SDL-LEX-004",
        "Decimal point must be followed by at least one digit.",
        line,
        start_col,
        _line_context(lines, line),
      )
    while i < n and text[i].isdigit():
      i += 1

  if i < n and text[i] in ("e", "E"):
    is_float = True
    i += 1
    if i < n and text[i] in ("+", "-"):
      i += 1
    if i >= n or not text[i].isdigit():
      raise SdlSyntaxError(
        "SDL-LEX-004",
        "Exponent must contain at least one digit.",
        line,
        start_col,
        _line_context(lines, line),
      )
    while i < n and text[i].isdigit():
      i += 1

  if i < n and (text[i].isalpha() or text[i] == "_"):
    raise SdlSyntaxError(
      "SDL-LEX-004",
      f"Unexpected trailing character {text[i]!r} in numeric literal.",
      line,
      start_col + (i - start_idx),
      _line_context(lines, line),
    )

  raw = text[start_idx:i]
  try:
    value: int | float = float(raw) if is_float else int(raw)
  except ValueError as exc:
    raise SdlSyntaxError("SDL-LEX-004", f"Invalid number {raw!r}.", line, start_col, _line_context(lines, line)) from exc
  if isinstance(value, float) and not math.isfinite(value):
    raise SdlSyntaxError("SDL-LEX-004", f"Numeric overflow {raw!r}.", line, start_col, _line_context(lines, line))
  return value, i, start_col + (i - start_idx)


def _tokenize(text: str) -> tuple[list[_Token], list[str]]:
  lines = text.splitlines()
  tokens: list[_Token] = []
  n = len(text)
  i = 0
  line = 1
  col = 1

  single_punct = {
    "{": "LBRACE",
    "}": "RBRACE",
    "[": "LBRACKET",
    "]": "RBRACKET",
    ":": "COLON",
    "=": "EQUALS",
    ",": "COMMA",
    ".": "DOT",
  }

  while i < n:
    ch = text[i]
    if ch in (" ", "\t"):
      i += 1
      col += 1
      continue
    if ch == "\r":
      i += 1
      if i < n and text[i] == "\n":
        i += 1
      line += 1
      col = 1
      continue
    if ch == "\n":
      i += 1
      line += 1
      col = 1
      continue

    # Single-line comments: // ... or # ...
    if ch == "#" or (ch == "/" and i + 1 < n and text[i + 1] == "/"):
      while i < n and text[i] not in ("\n", "\r"):
        i += 1
        col += 1
      continue

    # Arrow ->
    if ch == "-" and i + 1 < n and text[i + 1] == ">":
      tokens.append(_Token("ARROW", "->", line, col))
      i += 2
      col += 2
      continue

    if ch in single_punct:
      tokens.append(_Token(single_punct[ch], ch, line, col))
      i += 1
      col += 1
      continue

    if ch == '"':
      val, next_i, next_col = _scan_string(text, i, line, col, lines)
      tokens.append(_Token("STRING", val, line, col))
      i = next_i
      col = next_col
      continue

    if ch.isdigit() or (ch == "-" and i + 1 < n and text[i + 1].isdigit()):
      num, next_i, next_col = _scan_number(text, i, line, col, lines)
      tokens.append(_Token("NUMBER", num, line, col))
      i = next_i
      col = next_col
      continue

    if ch.isascii() and ch.isalpha():
      start_i = i
      start_col = col
      while i < n:
        c = text[i]
        if c.isascii() and (c.isalnum() or c == "_"):
          i += 1
          col += 1
        elif c == "-" and not (i + 1 < n and text[i + 1] == ">"):
          i += 1
          col += 1
        else:
          break
      word = text[start_i:i]
      if word == "true":
        tokens.append(_Token("BOOL", True, line, start_col))
      elif word == "false":
        tokens.append(_Token("BOOL", False, line, start_col))
      elif word == "null":
        tokens.append(_Token("NULL", None, line, start_col))
      else:
        tokens.append(_Token("IDENT", word, line, start_col))
      continue

    raise SdlSyntaxError(
      "SDL-LEX-001",
      f"Unexpected character {ch!r}.",
      line,
      col,
      _line_context(lines, line),
    )

  eof_line = max(1, line)
  tokens.append(_Token("EOF", "", eof_line, col))
  return tokens, lines


class _Parser:
  def __init__(self, tokens: list[_Token], lines: list[str], *, validate_units: bool) -> None:
    self.tokens = tokens
    self.lines = lines
    self.validate_units = validate_units
    self.pos = 0

  def _peek(self, offset: int = 0) -> _Token:
    idx = self.pos + offset
    if idx >= len(self.tokens):
      return self.tokens[-1]
    return self.tokens[idx]

  def _advance(self) -> _Token:
    tok = self.tokens[self.pos]
    if self.pos < len(self.tokens) - 1:
      self.pos += 1
    return tok

  def _error(self, tok: _Token, code: str, message: str) -> SdlSyntaxError:
    return SdlSyntaxError(code, message, tok.line, tok.column, _line_context(self.lines, tok.line))

  def _expect(self, kind: str, *, code: str = "SDL-SYN-001", message: str | None = None) -> _Token:
    tok = self._peek()
    if tok.kind != kind:
      msg = message or f"Expected {kind}, got {tok.kind} ({tok.value!r})."
      raise self._error(tok, code, msg)
    return self._advance()

  def _parse_name(self, *, require_ident: bool = False) -> tuple[str, _Token]:
    tok = self._peek()
    if tok.kind == "IDENT":
      self._advance()
      return str(tok.value), tok
    if tok.kind == "STRING":
      self._advance()
      val = str(tok.value)
      if require_ident and not _is_valid_identifier(val):
        raise self._error(tok, "SDL-SEM-003", f"Invalid SDL identifier {val!r}.")
      if not val.strip():
        raise self._error(tok, "SDL-SEM-003", "Identifier or name must be non-empty.")
      return val, tok
    raise self._error(tok, "SDL-SYN-001", f"Expected identifier or string, got {tok.kind} ({tok.value!r}).")

  def _parse_string(self, *, allow_ident: bool = False) -> tuple[str, _Token]:
    tok = self._peek()
    if tok.kind == "STRING":
      self._advance()
      return str(tok.value), tok
    if allow_ident and tok.kind == "IDENT":
      self._advance()
      return str(tok.value), tok
    raise self._error(tok, "SDL-SYN-001", f"Expected string literal, got {tok.kind} ({tok.value!r}).")

  def _parse_value(self) -> tuple[Any, _Token]:
    tok = self._peek()
    if tok.kind in ("STRING", "NUMBER", "BOOL", "NULL"):
      self._advance()
      return tok.value, tok
    if tok.kind == "IDENT":
      if tok.value in ("NaN", "Infinity", "inf", "nan"):
        raise self._error(tok, "SDL-LEX-004", f"Non-standard numeric literal {tok.value!r} is forbidden.")
      self._advance()
      return str(tok.value), tok
    if tok.kind == "LBRACKET":
      return self._parse_list()
    if tok.kind == "LBRACE":
      return self._parse_object_body()
    raise self._error(tok, "SDL-SYN-001", f"Expected value, got {tok.kind} ({tok.value!r}).")

  def _parse_list(self) -> tuple[list[Any], _Token]:
    lbr = self._expect("LBRACKET")
    items: list[Any] = []
    while self._peek().kind != "RBRACKET":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", "Unterminated list '['.")
      val, _ = self._parse_value()
      items.append(val)
      if self._peek().kind == "COMMA":
        self._advance()
        if self._peek().kind == "RBRACKET":
          break
      elif self._peek().kind != "RBRACKET":
        raise self._error(self._peek(), "SDL-SYN-001", "Expected ',' or ']' in list.")
    self._expect("RBRACKET")
    return items, lbr

  def _parse_object_body(self) -> tuple[dict[str, Any], _Token]:
    lbrace = self._expect("LBRACE")
    obj: dict[str, Any] = {}
    while self._peek().kind != "RBRACE":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", "Unterminated block '{'.")
      key, key_tok = self._parse_name()
      if key in obj:
        raise self._error(key_tok, "SDL-SEM-002", f"Duplicate key {key!r} in block.")
      if self._peek().kind == "LBRACE":
        val, _ = self._parse_object_body()
      else:
        self._expect("EQUALS", message=f"Expected '=' or '{{' after key {key!r}.")
        val, _ = self._parse_value()
      obj[key] = val
    self._expect("RBRACE")
    return obj, lbrace

  def _parse_extension_attr(
    self,
    target: dict[str, Any],
    reserved: frozenset[str],
    *,
    explicit_attr: bool = False,
  ) -> None:
    if explicit_attr:
      self._advance()  # consume 'attr'
    key, key_tok = self._parse_name()
    if not explicit_attr and key in reserved:
      raise self._error(key_tok, "SDL-SYN-001", f"Unexpected keyword {key!r}.")
    if key in target:
      raise self._error(key_tok, "SDL-SEM-002", f"Duplicate attribute {key!r}.")
    if self._peek().kind == "LBRACE":
      val, _ = self._parse_object_body()
    else:
      self._expect("EQUALS")
      val, _ = self._parse_value()
    target[key] = val

  def _parse_attributes_block(self, target: dict[str, Any]) -> None:
    attr_tok = self._advance()  # consume 'attributes'
    if "attributes" in target:
      raise self._error(attr_tok, "SDL-SEM-002", "Duplicate 'attributes' block.")
    obj, _ = self._parse_object_body()
    target["attributes"] = obj

  def _parse_geometry_budget(self, target: dict[str, Any]) -> None:
    gb_tok = self._advance()  # consume 'geometry_budget'
    if "geometry_budget" in target:
      raise self._error(gb_tok, "SDL-SEM-002", "Duplicate 'geometry_budget' block.")
    obj, _ = self._parse_object_body()
    for metric, bounds in obj.items():
      if not isinstance(metric, str) or not metric.strip():
        raise self._error(gb_tok, "SDL-SEM-003", "Geometry budget metric name must be non-empty.")
      if not isinstance(bounds, dict):
        raise self._error(gb_tok, "SDL-SYN-001", f"Geometry budget for {metric!r} must be an object.")
      extra = set(bounds.keys()) - {"min", "max"}
      if extra:
        raise self._error(gb_tok, "SDL-SYN-001", f"Unknown keys {sorted(extra)} in geometry_budget {metric!r}.")
      for bound_key in ("min", "max"):
        if bound_key in bounds and not _is_number(bounds[bound_key]):
          raise self._error(gb_tok, "SDL-SEM-005", f"geometry_budget.{metric}.{bound_key} must be a finite number.")
      if "min" in bounds and "max" in bounds and float(bounds["min"]) > float(bounds["max"]):
        raise self._error(gb_tok, "SDL-SEM-005", f"geometry_budget.{metric} has min > max.")
    target["geometry_budget"] = obj

  def _parse_param(self, parameters: dict[str, Any]) -> None:
    self._advance()  # consume 'param'
    pname, pname_tok = self._parse_name(require_ident=True)
    if pname in parameters:
      raise self._error(pname_tok, "SDL-SEM-002", f"Duplicate parameter {pname!r}.")

    binding: dict[str, Any] = {}
    unit_tok: _Token | None = None
    value_tok: _Token | None = None

    if self._peek().kind == "EQUALS":
      self._advance()
      val, val_tok = self._parse_value()
      if not _is_number(val):
        raise self._error(val_tok, "SDL-SEM-005", f"Parameter {pname!r} value must be a finite number, not {type(val).__name__}.")
      binding["value"] = val
      value_tok = val_tok

    if self._peek().kind == "STRING":
      u_str, u_tok = self._parse_string()
      binding["unit"] = u_str
      unit_tok = u_tok

    self._expect("LBRACE", message=f"Expected '{{' for parameter {pname!r}.")
    while self._peek().kind != "RBRACE":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", f"Unterminated param block {pname!r}.")
      cur = self._peek()
      if cur.kind == "IDENT" and cur.value == "attr":
        self._parse_extension_attr(binding, _PARAM_RESERVED, explicit_attr=True)
      elif cur.kind == "IDENT" and cur.value == "attributes":
        self._parse_attributes_block(binding)
      elif cur.kind == "IDENT" and cur.value == "value":
        self._advance()
        if "value" in binding:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'value' on parameter {pname!r}.")
        self._expect("EQUALS")
        val, val_tok = self._parse_value()
        if not _is_number(val):
          raise self._error(val_tok, "SDL-SEM-005", f"Parameter {pname!r} value must be a finite number.")
        binding["value"] = val
        value_tok = val_tok
      elif cur.kind == "IDENT" and cur.value == "unit":
        self._advance()
        if "unit" in binding:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'unit' on parameter {pname!r}.")
        self._expect("EQUALS")
        u_str, u_tok = self._parse_string()
        binding["unit"] = u_str
        unit_tok = u_tok
      elif cur.kind == "IDENT" and cur.value == "state":
        self._advance()
        if "state" in binding:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'state' on parameter {pname!r}.")
        self._expect("EQUALS")
        st, st_tok = self._parse_string(allow_ident=True)
        if st not in VALUE_STATES:
          raise self._error(st_tok, "SDL-SEM-004", f"Invalid state {st!r}; expected one of {sorted(VALUE_STATES)}.")
        binding["state"] = st
      elif cur.kind == "IDENT" and cur.value == "source":
        self._advance()
        if "source" in binding:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'source' on parameter {pname!r}.")
        self._expect("EQUALS")
        src, src_tok = self._parse_string()
        if not src.strip():
          raise self._error(src_tok, "SDL-SEM-001", f"Parameter {pname!r} source must be non-empty.")
        binding["source"] = src
      else:
        self._parse_extension_attr(binding, _PARAM_RESERVED)
    self._expect("RBRACE")

    if "unit" not in binding or not str(binding["unit"]).strip():
      raise self._error(unit_tok or pname_tok, "SDL-UNIT-001", f"Missing or empty unit for parameter {pname!r}.")
    if self.validate_units and not is_valid_unit(binding["unit"]):
      raise self._error(unit_tok or pname_tok, "SDL-UNIT-002", f"Unknown or illegal unit {binding['unit']!r} for parameter {pname!r}.")
    if "state" not in binding:
      raise self._error(pname_tok, "SDL-SEM-001", f"Missing required 'state' on parameter {pname!r}.")
    if "source" not in binding:
      raise self._error(pname_tok, "SDL-SEM-001", f"Missing required 'source' on parameter {pname!r}.")

    state = binding["state"]
    if state in _VALUE_REQUIRED_STATES and "value" not in binding:
      raise self._error(pname_tok, "SDL-SEM-001", f"Parameter {pname!r} with state {state!r} requires a numeric 'value'.")
    if state in _VALUE_OPTIONAL_STATES and "value" in binding:
      raise self._error(
        value_tok or pname_tok,
        "SDL-SEM-007",
        f"Parameter {pname!r} with state {state!r} must not declare 'value'.",
      )
    parameters[pname] = binding

  def _parse_port(self, ports: dict[str, Any]) -> None:
    self._advance()  # consume 'port'
    pname, pname_tok = self._parse_name(require_ident=True)
    if pname in ports:
      raise self._error(pname_tok, "SDL-SEM-002", f"Duplicate port {pname!r}.")
    port_obj: dict[str, Any] = {}
    self._expect("LBRACE", message=f"Expected '{{' for port {pname!r}.")
    while self._peek().kind != "RBRACE":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", f"Unterminated port block {pname!r}.")
      cur = self._peek()
      if cur.kind == "IDENT" and cur.value == "attr":
        self._parse_extension_attr(port_obj, _PORT_RESERVED, explicit_attr=True)
      elif cur.kind == "IDENT" and cur.value == "attributes":
        self._parse_attributes_block(port_obj)
      elif cur.kind == "IDENT" and cur.value == "direction":
        self._advance()
        if "direction" in port_obj:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'direction' on port {pname!r}.")
        self._expect("EQUALS")
        direction, dir_tok = self._parse_string(allow_ident=True)
        if direction not in _DIRECTIONS:
          raise self._error(dir_tok, "SDL-SEM-004", f"Invalid port direction {direction!r}; expected 'in', 'out', or 'inout'.")
        port_obj["direction"] = direction
      elif cur.kind == "IDENT" and cur.value == "kind":
        self._advance()
        if "kind" in port_obj:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'kind' on port {pname!r}.")
        self._expect("EQUALS")
        kind, kind_tok = self._parse_string(allow_ident=True)
        if not kind.strip():
          raise self._error(kind_tok, "SDL-SEM-001", f"Port {pname!r} kind must be non-empty.")
        port_obj["kind"] = kind
      elif cur.kind == "IDENT" and cur.value == "max_connections":
        self._advance()
        if "max_connections" in port_obj:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'max_connections' on port {pname!r}.")
        self._expect("EQUALS")
        val, val_tok = self._parse_value()
        if type(val) is not int or val < 1:
          raise self._error(val_tok, "SDL-SEM-005", f"Port {pname!r} max_connections must be an integer >= 1.")
        port_obj["max_connections"] = val
      else:
        self._parse_extension_attr(port_obj, _PORT_RESERVED)
    self._expect("RBRACE")

    if "direction" not in port_obj:
      raise self._error(pname_tok, "SDL-SEM-001", f"Missing required 'direction' on port {pname!r}.")
    if "kind" not in port_obj:
      raise self._error(pname_tok, "SDL-SEM-001", f"Missing required 'kind' on port {pname!r}.")
    ports[pname] = port_obj

  def _parse_instance(self, instances: dict[str, Any]) -> None:
    self._advance()  # consume 'instance'
    iname, iname_tok = self._parse_name(require_ident=True)
    if iname in instances:
      raise self._error(iname_tok, "SDL-SEM-002", f"Duplicate instance {iname!r}.")

    inst_obj: dict[str, Any] = {}
    if self._peek().kind == "COLON":
      self._advance()
      comp_ref, _ = self._parse_name(require_ident=True)
      inst_obj["component"] = comp_ref

    if self._peek().kind == "LBRACE":
      self._advance()
      params: dict[str, Any] = {}
      while self._peek().kind != "RBRACE":
        if self._peek().kind == "EOF":
          raise self._error(self._peek(), "SDL-SYN-001", f"Unterminated instance block {iname!r}.")
        cur = self._peek()
        if cur.kind == "IDENT" and cur.value == "attr":
          self._parse_extension_attr(inst_obj, _INST_RESERVED, explicit_attr=True)
        elif cur.kind == "IDENT" and cur.value == "attributes":
          self._parse_attributes_block(inst_obj)
        elif cur.kind == "IDENT" and cur.value == "geometry_budget":
          self._parse_geometry_budget(inst_obj)
        elif cur.kind == "IDENT" and cur.value == "component":
          self._advance()
          if "component" in inst_obj:
            raise self._error(cur, "SDL-SEM-002", f"Duplicate 'component' on instance {iname!r}.")
          self._expect("EQUALS")
          comp_ref, _ = self._parse_name(require_ident=True)
          inst_obj["component"] = comp_ref
        elif cur.kind == "IDENT" and cur.value == "param":
          self._parse_param(params)
        else:
          self._parse_extension_attr(inst_obj, _INST_RESERVED)
      self._expect("RBRACE")
      if params:
        inst_obj["parameters"] = params

    if "component" not in inst_obj:
      raise self._error(iname_tok, "SDL-SEM-001", f"Instance {iname!r} requires ': <Component>' or 'component = <Component>'.")
    instances[iname] = inst_obj

  def _parse_endpoint(self) -> tuple[str, _Token]:
    tok = self._peek()
    if tok.kind == "STRING":
      self._advance()
      ep = str(tok.value)
      if not _ENDPOINT_RE.fullmatch(ep):
        raise self._error(tok, "SDL-SEM-003", f"Invalid endpoint {ep!r}; expected '<instance>.<port>'.")
      return ep, tok
    inst, inst_tok = self._parse_name(require_ident=True)
    self._expect("DOT", message=f"Expected '.' after instance {inst!r} in connection endpoint.")
    port, _ = self._parse_name(require_ident=True)
    return f"{inst}.{port}", inst_tok

  def _parse_connection(self, connections: list[dict[str, Any]], seen_ids: set[str]) -> tuple[dict[str, Any], _Token]:
    conn_kw = self._advance()  # consume 'connection'
    conn_obj: dict[str, Any] = {}
    id_tok: _Token | None = None
    if self._peek(1).kind == "COLON":
      cid, c_tok = self._parse_name(require_ident=True)
      if cid in seen_ids:
        raise self._error(c_tok, "SDL-SEM-002", f"Duplicate connection id {cid!r}.")
      seen_ids.add(cid)
      self._advance()  # consume ':'
      conn_obj["id"] = cid
      id_tok = c_tok

    src, _ = self._parse_endpoint()
    self._expect("ARROW", message="Expected '->' between source and target endpoints in connection.")
    dst, _ = self._parse_endpoint()
    conn_obj["from"] = src
    conn_obj["to"] = dst

    if self._peek().kind == "LBRACE":
      self._advance()
      while self._peek().kind != "RBRACE":
        if self._peek().kind == "EOF":
          raise self._error(self._peek(), "SDL-SYN-001", "Unterminated connection block.")
        cur = self._peek()
        if cur.kind == "IDENT" and cur.value == "attr":
          self._parse_extension_attr(conn_obj, frozenset({"from", "to", "id", "attributes", "attr"}), explicit_attr=True)
        elif cur.kind == "IDENT" and cur.value == "attributes":
          self._parse_attributes_block(conn_obj)
        else:
          self._parse_extension_attr(conn_obj, frozenset({"from", "to", "id", "attributes", "attr"}))
      self._expect("RBRACE")

    _check_link_fields(conn_obj, self.validate_units, connection=True)
    connections.append(conn_obj)
    return conn_obj, id_tok or conn_kw

  def _parse_net(self, nets: dict[str, Any]) -> _Token:
    net_kw = self._advance()  # consume 'net'
    nname, nname_tok = self._parse_name(require_ident=True)
    if nname in nets:
      raise self._error(nname_tok, "SDL-SEM-002", f"Duplicate net {nname!r}.")
    net_obj: dict[str, Any] = {}
    self._expect("LBRACE", message=f"Expected '{{' for net {nname!r}.")
    while self._peek().kind != "RBRACE":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", f"Unterminated net block {nname!r}.")
      cur = self._peek()
      if cur.kind == "IDENT" and cur.value == "attr":
        self._parse_extension_attr(net_obj, _NET_RESERVED, explicit_attr=True)
      elif cur.kind == "IDENT" and cur.value == "attributes":
        self._parse_attributes_block(net_obj)
      elif cur.kind == "IDENT" and cur.value == "kind":
        self._advance()
        if "kind" in net_obj:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'kind' on net {nname!r}.")
        self._expect("EQUALS")
        kind, kind_tok = self._parse_string(allow_ident=True)
        if not kind.strip():
          raise self._error(kind_tok, "SDL-SEM-001", f"Net {nname!r} kind must be non-empty.")
        net_obj["kind"] = kind
      elif cur.kind == "IDENT" and cur.value in ("members", "connections"):
        self._advance()
        if "connections" in net_obj:
          raise self._error(cur, "SDL-SEM-002", f"Duplicate 'members'/'connections' on net {nname!r}.")
        self._expect("EQUALS")
        items, list_tok = self._parse_list()
        seen_members: set[str] = set()
        members: list[str] = []
        for item in items:
          if not isinstance(item, str) or not _is_valid_identifier(item):
            raise self._error(list_tok, "SDL-SEM-003", f"Invalid net member identifier {item!r} in net {nname!r}.")
          if item in seen_members:
            raise self._error(list_tok, "SDL-SEM-002", f"Duplicate member {item!r} in net {nname!r}.")
          seen_members.add(item)
          members.append(item)
        net_obj["connections"] = members
      else:
        self._parse_extension_attr(net_obj, _NET_RESERVED)
    self._expect("RBRACE")

    if "kind" not in net_obj:
      raise self._error(nname_tok, "SDL-SEM-001", f"Missing required 'kind' on net {nname!r}.")
    if "connections" not in net_obj:
      raise self._error(nname_tok, "SDL-SEM-001", f"Missing required 'members' on net {nname!r}.")
    _check_link_fields(net_obj, self.validate_units)
    nets[nname] = net_obj
    return net_kw

  def _parse_behavior(self, comp_obj: dict[str, Any]) -> None:
    beh_tok = self._advance()  # consume 'behavior'
    if "behavior" in comp_obj:
      raise self._error(beh_tok, "SDL-SEM-002", "Duplicate 'behavior' block in component.")
    beh_obj: dict[str, Any] = {}
    params: dict[str, Any] = {}
    self._expect("LBRACE", message="Expected '{' after 'behavior'.")
    while self._peek().kind != "RBRACE":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", "Unterminated behavior block.")
      cur = self._peek()
      if cur.kind == "IDENT" and cur.value == "attr":
        self._parse_extension_attr(beh_obj, _BEH_RESERVED, explicit_attr=True)
      elif cur.kind == "IDENT" and cur.value == "attributes":
        self._parse_attributes_block(beh_obj)
      elif cur.kind == "IDENT" and cur.value == "reference":
        self._advance()
        if "reference" in beh_obj:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'reference' in behavior block.")
        self._expect("EQUALS")
        ref, ref_tok = self._parse_string()
        if not ref.strip():
          raise self._error(ref_tok, "SDL-SEM-001", "Behavior 'reference' must be non-empty.")
        beh_obj["reference"] = ref
      elif cur.kind == "IDENT" and cur.value == "state":
        self._advance()
        if "state" in beh_obj:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'state' in behavior block.")
        self._expect("EQUALS")
        st, st_tok = self._parse_string(allow_ident=True)
        if st not in VALUE_STATES:
          raise self._error(st_tok, "SDL-SEM-004", f"Invalid behavior state {st!r}; expected one of {sorted(VALUE_STATES)}.")
        beh_obj["state"] = st
      elif cur.kind == "IDENT" and cur.value == "source":
        self._advance()
        if "source" in beh_obj:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'source' in behavior block.")
        self._expect("EQUALS")
        src, src_tok = self._parse_string()
        if not src.strip():
          raise self._error(src_tok, "SDL-SEM-001", "Behavior 'source' must be non-empty.")
        beh_obj["source"] = src
      elif cur.kind == "IDENT" and cur.value == "param":
        self._parse_param(params)
      else:
        self._parse_extension_attr(beh_obj, _BEH_RESERVED)
    self._expect("RBRACE")

    for req in ("reference", "state", "source"):
      if req not in beh_obj:
        raise self._error(beh_tok, "SDL-SEM-001", f"Missing required {req!r} in behavior block.")
    beh_obj["parameters"] = params
    comp_obj["behavior"] = beh_obj

  def _parse_component(
    self,
    components: dict[str, Any],
    v2_only_tokens: list[tuple[str, _Token]],
  ) -> None:
    self._advance()  # consume 'component'
    cname, cname_tok = self._parse_name(require_ident=True)
    if cname in components:
      raise self._error(cname_tok, "SDL-SEM-002", f"Duplicate component {cname!r}.")

    comp_obj: dict[str, Any] = {}
    ports: dict[str, Any] = {}
    has_empty_ports = False
    instances: dict[str, Any] = {}
    has_empty_instances = False
    connections: list[dict[str, Any]] = []
    has_empty_connections = False
    seen_conn_ids: set[str] = set()
    nets: dict[str, Any] = {}
    has_empty_nets = False

    self._expect("LBRACE", message=f"Expected '{{' for component {cname!r}.")
    while self._peek().kind != "RBRACE":
      if self._peek().kind == "EOF":
        raise self._error(self._peek(), "SDL-SYN-001", f"Unterminated component block {cname!r}.")
      cur = self._peek()
      if cur.kind == "IDENT" and cur.value == "port":
        if has_empty_ports:
          raise self._error(cur, "SDL-SEM-002", "Cannot mix 'port' declarations with empty 'ports {}'.")
        self._parse_port(ports)
      elif cur.kind == "IDENT" and cur.value == "ports":
        self._advance()
        if ports or has_empty_ports:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'ports' declaration.")
        empty_obj, empty_tok = self._parse_object_body()
        if empty_obj:
          raise self._error(empty_tok, "SDL-SYN-001", "Use individual 'port <name> { ... }' declarations for non-empty ports.")
        has_empty_ports = True
      elif cur.kind == "IDENT" and cur.value == "instance":
        if has_empty_instances:
          raise self._error(cur, "SDL-SEM-002", "Cannot mix 'instance' declarations with empty 'instances {}'.")
        self._parse_instance(instances)
      elif cur.kind == "IDENT" and cur.value == "instances":
        self._advance()
        if instances or has_empty_instances:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'instances' declaration.")
        empty_obj, empty_tok = self._parse_object_body()
        if empty_obj:
          raise self._error(empty_tok, "SDL-SYN-001", "Use individual 'instance <name> : <Comp>' declarations for non-empty instances.")
        has_empty_instances = True
      elif cur.kind == "IDENT" and cur.value == "connection":
        if has_empty_connections:
          raise self._error(cur, "SDL-SEM-002", "Cannot mix 'connection' statements with empty 'connections = []'.")
        conn, ctok = self._parse_connection(connections, seen_conn_ids)
        if "id" in conn:
          v2_only_tokens.append(("connection id", ctok))
      elif cur.kind == "IDENT" and cur.value == "connections":
        self._advance()
        if connections or has_empty_connections:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'connections' declaration.")
        self._expect("EQUALS")
        empty_list, empty_tok = self._parse_list()
        if empty_list:
          raise self._error(empty_tok, "SDL-SYN-001", "Use individual 'connection' statements for non-empty connections.")
        has_empty_connections = True
      elif cur.kind == "IDENT" and cur.value == "net":
        if has_empty_nets:
          raise self._error(cur, "SDL-SEM-002", "Cannot mix 'net' declarations with empty 'nets {}'.")
        ntok = self._parse_net(nets)
        v2_only_tokens.append(("net", ntok))
      elif cur.kind == "IDENT" and cur.value == "nets":
        ntok = self._advance()
        if nets or has_empty_nets:
          raise self._error(ntok, "SDL-SEM-002", "Duplicate 'nets' declaration.")
        empty_obj, empty_tok = self._parse_object_body()
        if empty_obj:
          raise self._error(empty_tok, "SDL-SYN-001", "Use individual 'net <name> { ... }' declarations for non-empty nets.")
        v2_only_tokens.append(("nets", ntok))
        has_empty_nets = True
      elif cur.kind == "IDENT" and cur.value == "behavior":
        self._parse_behavior(comp_obj)
      elif cur.kind == "IDENT" and cur.value == "geometry_budget":
        self._parse_geometry_budget(comp_obj)
      elif cur.kind == "IDENT" and cur.value == "attributes":
        self._parse_attributes_block(comp_obj)
      elif cur.kind == "IDENT" and cur.value == "attr":
        self._parse_extension_attr(comp_obj, _COMP_RESERVED, explicit_attr=True)
      else:
        self._parse_extension_attr(comp_obj, _COMP_RESERVED)
    self._expect("RBRACE")

    if ports or has_empty_ports:
      comp_obj["ports"] = ports
    if instances or has_empty_instances:
      comp_obj["instances"] = instances
    if connections or has_empty_connections:
      comp_obj["connections"] = connections
    if nets or has_empty_nets:
      comp_obj["nets"] = nets
    components[cname] = comp_obj

  def parse_document(self) -> dict[str, Any]:
    doc: dict[str, Any] = {}
    components: dict[str, Any] = {}
    root_tok: _Token | None = None
    v2_only_tokens: list[tuple[str, _Token]] = []

    while self._peek().kind != "EOF":
      cur = self._peek()
      if cur.kind == "IDENT" and cur.value == "schema_version":
        self._advance()
        if "schema_version" in doc:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'schema_version' declaration.")
        if self._peek().kind == "EQUALS":
          self._advance()
        val, val_tok = self._parse_value()
        if type(val) is not int or val not in (1, 2):
          raise self._error(val_tok, "SDL-SEM-003", f"Invalid schema_version {val!r}; expected integer 1 or 2.")
        doc["schema_version"] = val
      elif cur.kind == "IDENT" and cur.value == "root":
        self._advance()
        if "root" in doc:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'root' declaration.")
        if self._peek().kind == "EQUALS":
          self._advance()
        rname, rtok = self._parse_name(require_ident=True)
        doc["root"] = rname
        root_tok = rtok
      elif cur.kind == "IDENT" and cur.value == "schema":
        self._advance()
        if "$schema" in doc:
          raise self._error(cur, "SDL-SEM-002", "Duplicate '$schema' declaration.")
        if self._peek().kind == "EQUALS":
          self._advance()
        sval, _ = self._parse_string()
        doc["$schema"] = sval
      elif cur.kind == "IDENT" and cur.value == "imports":
        self._advance()
        if "imports" in doc:
          raise self._error(cur, "SDL-SEM-002", "Duplicate 'imports' block.")
        imp_obj, imp_tok = self._parse_object_body()
        for alias, target in imp_obj.items():
          if not _is_valid_identifier(alias):
            raise self._error(imp_tok, "SDL-SEM-003", f"Invalid import alias {alias!r}.")
          if not isinstance(target, str) or not target.strip():
            raise self._error(imp_tok, "SDL-SEM-001", f"Import path for {alias!r} must be a non-empty string.")
        doc["imports"] = imp_obj
      elif cur.kind == "IDENT" and cur.value == "component":
        self._parse_component(components, v2_only_tokens)
      elif cur.kind == "IDENT" and cur.value == "attributes":
        self._parse_attributes_block(doc)
      elif cur.kind == "IDENT" and cur.value == "attr":
        self._parse_extension_attr(doc, _TOP_RESERVED, explicit_attr=True)
      else:
        self._parse_extension_attr(doc, _TOP_RESERVED)

    first_tok = self.tokens[0]
    if "schema_version" not in doc:
      raise self._error(first_tok, "SDL-SEM-001", "Missing required 'schema_version' declaration.")
    if "root" not in doc:
      raise self._error(first_tok, "SDL-SEM-001", "Missing required 'root' declaration.")
    if not components:
      raise self._error(first_tok, "SDL-SEM-001", "Document must declare at least one 'component' block.")
    if doc["root"] not in components:
      raise self._error(
        root_tok or first_tok,
        "SDL-SEM-003",
        f"Root component {doc['root']!r} is not declared in components.",
      )
    if doc["schema_version"] == 1 and v2_only_tokens:
      feat, ftok = v2_only_tokens[0]
      raise self._error(ftok, "SDL-SEM-006", f"v2 feature '{feat}' is not permitted under schema_version 1.")

    doc["components"] = components
    return doc


def parse_sdl_text(text: str, *, validate_units: bool = True) -> dict[str, Any]:
  """Parse declarative `.sdl` text into a canonical `.sdl.json`-compatible dictionary."""
  if not isinstance(text, str):
    raise SdlSyntaxError("SDL-SYN-002", f"Expected str input, got {type(text).__name__}.", 1, 1)
  if not text.strip():
    raise SdlSyntaxError("SDL-SYN-002", "SDL input text is empty.", 1, 1)
  tokens, lines = _tokenize(text)
  if tokens[0].kind == "EOF":
    raise SdlSyntaxError("SDL-SYN-002", "SDL input contains only comments or whitespace.", 1, 1)
  parser = _Parser(tokens, lines, validate_units=validate_units)
  return parser.parse_document()


def _fmt_name(name: str) -> str:
  if _is_valid_identifier(name):
    return name
  return json.dumps(name, ensure_ascii=False)


def _fmt_scalar(value: Any) -> str:
  if value is None:
    return "null"
  if type(value) is bool:
    return "true" if value else "false"
  if type(value) in (int, float):
    if type(value) is float and not math.isfinite(value):
      raise SdlSyntaxError("SDL-SEM-005", f"Non-finite float {value!r} is forbidden.", 1, 1)
    return repr(value) if type(value) is float else str(value)
  if isinstance(value, str):
    return json.dumps(value, ensure_ascii=False)
  raise SdlSyntaxError("SDL-SYN-003", f"Unsupported JSON value type {type(value).__name__}.", 1, 1)


def _fmt_value(value: Any, indent: int) -> list[str]:
  pad = "  " * indent
  if isinstance(value, list):
    if not value:
      return ["[]"]
    if all(not isinstance(item, (dict, list)) for item in value):
      joined = ", ".join(_fmt_scalar(item) for item in value)
      if len(joined) <= 80:
        return [f"[{joined}]"]
    lines = ["["]
    for idx, item in enumerate(value):
      rendered = _fmt_value(item, indent + 1)
      comma = "," if idx < len(value) - 1 else ""
      if len(rendered) == 1:
        lines.append(f"{pad}  {rendered[0]}{comma}")
      else:
        lines.append(f"{pad}  {rendered[0]}")
        lines.extend(rendered[1:-1])
        lines.append(f"{rendered[-1]}{comma}")
    lines.append(f"{pad}]")
    return lines
  if isinstance(value, dict):
    if not value:
      return ["{}"]
    lines = ["{"]
    for k in sorted(value.keys()):
      v = value[k]
      key_str = _fmt_name(str(k))
      rendered = _fmt_value(v, indent + 1)
      if isinstance(v, dict):
        if len(rendered) == 1:
          lines.append(f"{pad}  {key_str} {rendered[0]}")
        else:
          lines.append(f"{pad}  {key_str} {rendered[0]}")
          lines.extend(rendered[1:])
      else:
        lines.append(f"{pad}  {key_str} = {rendered[0]}")
        lines.extend(rendered[1:])
    lines.append(f"{pad}}}")
    return lines
  return [_fmt_scalar(value)]


def _fmt_ext_attr(key: str, value: Any, reserved: frozenset[str], indent: int) -> list[str]:
  pad = "  " * indent
  if key == "attributes" and isinstance(value, dict):
    rendered = _fmt_value(value, indent)
    return [f"{pad}attributes {rendered[0]}", *rendered[1:]]
  prefix = "attr " if (key in reserved or not _is_valid_identifier(key)) else ""
  key_str = _fmt_name(key)
  rendered = _fmt_value(value, indent)
  if isinstance(value, dict):
    return [f"{pad}{prefix}{key_str} {rendered[0]}", *rendered[1:]]
  return [f"{pad}{prefix}{key_str} = {rendered[0]}", *rendered[1:]]


def _validate_and_format_param(pname: str, binding: Any, *, validate_units: bool, indent: int) -> list[str]:
  if not isinstance(binding, dict):
    raise SdlSyntaxError("SDL-SYN-003", f"Parameter {pname!r} binding must be an object.", 1, 1)
  if not _is_valid_identifier(pname):
    raise SdlSyntaxError("SDL-SEM-003", f"Invalid parameter name {pname!r}.", 1, 1)
  unit = binding.get("unit")
  if not isinstance(unit, str) or not unit.strip():
    raise SdlSyntaxError("SDL-UNIT-001", f"Missing or empty unit for parameter {pname!r}.", 1, 1)
  if validate_units and not is_valid_unit(unit):
    raise SdlSyntaxError("SDL-UNIT-002", f"Unknown or illegal unit {unit!r} for parameter {pname!r}.", 1, 1)
  state = binding.get("state")
  if state not in VALUE_STATES:
    raise SdlSyntaxError("SDL-SEM-004", f"Invalid state {state!r} on parameter {pname!r}.", 1, 1)
  source = binding.get("source")
  if not isinstance(source, str) or not source.strip():
    raise SdlSyntaxError("SDL-SEM-001", f"Missing or empty source on parameter {pname!r}.", 1, 1)
  has_val = "value" in binding
  if state in _VALUE_REQUIRED_STATES:
    if not has_val or not _is_number(binding["value"]):
      raise SdlSyntaxError("SDL-SEM-001", f"Parameter {pname!r} with state {state!r} requires a finite numeric value.", 1, 1)
  elif has_val:
    raise SdlSyntaxError("SDL-SEM-007", f"Parameter {pname!r} with state {state!r} must not include 'value'.", 1, 1)

  pad = "  " * indent
  unit_str = json.dumps(unit, ensure_ascii=False)
  if has_val:
    header = f"{pad}param {_fmt_name(pname)} = {_fmt_scalar(binding['value'])} {unit_str} {{"
  else:
    header = f"{pad}param {_fmt_name(pname)} {unit_str} {{"
  lines = [
    header,
    f"{pad}  state = {state}",
    f"{pad}  source = {json.dumps(source, ensure_ascii=False)}",
  ]
  for extra_k in sorted(k for k in binding if k not in {"value", "unit", "state", "source"}):
    lines.extend(_fmt_ext_attr(extra_k, binding[extra_k], _PARAM_RESERVED, indent + 1))
  lines.append(f"{pad}}}")
  return lines


def _check_link_fields(data: dict, validate_units: bool, *, connection: bool = False) -> None:
  if connection and ("parameters" in data or "bindings" in data) and "id" not in data:
    raise SdlSyntaxError("SDL-SEM-001", "Connection parameters and bindings require an id.", 1, 1)
  params, bindings = data.get("parameters", {}), data.get("bindings", {})
  if not isinstance(params, dict) or not isinstance(bindings, dict):
    raise SdlSyntaxError("SDL-SYN-003", "Expected parameter and binding dictionaries.", 1, 1)
  for key, value in params.items():
    if not _is_valid_identifier(key):
      raise SdlSyntaxError("SDL-SEM-003", "Invalid parameter name.", 1, 1)
    _validate_and_format_param(key, value, validate_units=validate_units, indent=0)
  for key, target in bindings.items():
    if not _is_valid_identifier(key) or not _is_valid_identifier(target):
      raise SdlSyntaxError("SDL-SEM-003", "Expected a binding name and an instance identifier.", 1, 1)


def json_to_sdl_text(payload: str | Mapping[str, Any], *, validate_units: bool = True) -> str:
  """Convert a `.sdl.json` string or dict into canonical `.sdl` text."""
  if isinstance(payload, str):
    if not payload.strip():
      raise SdlSyntaxError("SDL-SYN-002", "JSON input string is empty.", 1, 1)
    try:
      doc = json.loads(payload)
    except json.JSONDecodeError as exc:
      raise SdlSyntaxError("SDL-SYN-003", f"Invalid JSON input: {exc.msg}", exc.lineno, exc.colno) from exc
  elif isinstance(payload, Mapping):
    doc = dict(payload)
  else:
    raise SdlSyntaxError("SDL-SYN-002", f"Expected str or Mapping, got {type(payload).__name__}.", 1, 1)

  if not isinstance(doc, dict):
    raise SdlSyntaxError("SDL-SYN-003", "SDL JSON document must be an object.", 1, 1)

  schema_version = doc.get("schema_version")
  if type(schema_version) is not int or schema_version not in (1, 2):
    raise SdlSyntaxError("SDL-SEM-003", f"Invalid schema_version {schema_version!r}; expected integer 1 or 2.", 1, 1)

  root = doc.get("root")
  if not _is_valid_identifier(root):
    raise SdlSyntaxError("SDL-SEM-003", f"Invalid or missing root component name {root!r}.", 1, 1)

  components = doc.get("components")
  if not isinstance(components, dict) or not components:
    raise SdlSyntaxError("SDL-SEM-001", "Document must contain a non-empty 'components' object.", 1, 1)
  if root not in components:
    raise SdlSyntaxError("SDL-SEM-003", f"Root component {root!r} is missing from 'components'.", 1, 1)

  lines: list[str] = []
  if "$schema" in doc:
    if not isinstance(doc["$schema"], str) or not doc["$schema"].strip():
      raise SdlSyntaxError("SDL-SEM-001", "Document '$schema' must be a non-empty string.", 1, 1)
    lines.append(f"schema {json.dumps(doc['$schema'], ensure_ascii=False)}")
  lines.append(f"schema_version {schema_version}")
  lines.append(f"root {_fmt_name(root)}")

  for extra_k in sorted(k for k in doc if k not in {"$schema", "schema_version", "root", "imports", "components"}):
    lines.extend(_fmt_ext_attr(extra_k, doc[extra_k], _TOP_RESERVED, 0))

  if "imports" in doc:
    imports = doc["imports"]
    if not isinstance(imports, dict):
      raise SdlSyntaxError("SDL-SYN-003", "'imports' must be an object.", 1, 1)
    lines.append("")
    if imports:
      lines.append("imports {")
      for alias in sorted(imports.keys()):
        target = imports[alias]
        if not _is_valid_identifier(alias):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid import alias {alias!r}.", 1, 1)
        if not isinstance(target, str) or not target.strip():
          raise SdlSyntaxError("SDL-SEM-001", f"Import target for {alias!r} must be a non-empty string.", 1, 1)
        lines.append(f"  {_fmt_name(alias)} = {json.dumps(target, ensure_ascii=False)}")
      lines.append("}")
    else:
      lines.append("imports {}")

  for cname in sorted(components.keys()):
    if not _is_valid_identifier(cname):
      raise SdlSyntaxError("SDL-SEM-003", f"Invalid component name {cname!r}.", 1, 1)
    comp = components[cname]
    if not isinstance(comp, dict):
      raise SdlSyntaxError("SDL-SYN-003", f"Component {cname!r} must be an object.", 1, 1)

    lines.append("")
    lines.append(f"component {_fmt_name(cname)} {{")
    sections: list[list[str]] = []

    ports = comp.get("ports")
    if ports is not None:
      if not isinstance(ports, dict):
        raise SdlSyntaxError("SDL-SYN-003", f"Component {cname!r} 'ports' must be an object.", 1, 1)
      if not ports:
        sections.append(["  ports {}"])
      port_lines: list[str] = []
      for idx, pname in enumerate(sorted(ports.keys())):
        if not _is_valid_identifier(pname):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid port name {pname!r} in component {cname!r}.", 1, 1)
        pdef = ports[pname]
        if not isinstance(pdef, dict):
          raise SdlSyntaxError("SDL-SYN-003", f"Port {cname}.{pname} must be an object.", 1, 1)
        direction = pdef.get("direction")
        if direction not in _DIRECTIONS:
          raise SdlSyntaxError("SDL-SEM-004", f"Invalid direction {direction!r} on port {cname}.{pname}.", 1, 1)
        kind = pdef.get("kind")
        if not isinstance(kind, str) or not kind.strip():
          raise SdlSyntaxError("SDL-SEM-001", f"Missing or empty kind on port {cname}.{pname}.", 1, 1)
        if idx > 0:
          port_lines.append("")
        port_lines.append(f"  port {_fmt_name(pname)} {{")
        port_lines.append(f"    direction = {direction}")
        port_lines.append(f"    kind = {json.dumps(kind, ensure_ascii=False)}")
        if "max_connections" in pdef:
          mc = pdef["max_connections"]
          if type(mc) is not int or mc < 1:
            raise SdlSyntaxError("SDL-SEM-005", f"Port {cname}.{pname} max_connections must be integer >= 1.", 1, 1)
          port_lines.append(f"    max_connections = {mc}")
        for extra_k in sorted(k for k in pdef if k not in {"direction", "kind", "max_connections"}):
          port_lines.extend(_fmt_ext_attr(extra_k, pdef[extra_k], _PORT_RESERVED, 2))
        port_lines.append("  }")
      if port_lines:
        sections.append(port_lines)

    instances = comp.get("instances")
    if instances is not None:
      if not isinstance(instances, dict):
        raise SdlSyntaxError("SDL-SYN-003", f"Component {cname!r} 'instances' must be an object.", 1, 1)
      if not instances:
        sections.append(["  instances {}"])
      inst_lines: list[str] = []
      for iname in sorted(instances.keys()):
        if not _is_valid_identifier(iname):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid instance name {iname!r} in component {cname!r}.", 1, 1)
        idef = instances[iname]
        if not isinstance(idef, dict):
          raise SdlSyntaxError("SDL-SYN-003", f"Instance {cname}.{iname} must be an object.", 1, 1)
        comp_ref = idef.get("component")
        if not _is_valid_identifier(comp_ref):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid component reference {comp_ref!r} on instance {cname}.{iname}.", 1, 1)
        params = idef.get("parameters")
        gb = idef.get("geometry_budget")
        extras = sorted(k for k in idef if k not in {"component", "parameters", "geometry_budget"})
        if params or gb is not None or extras:
          inst_lines.append(f"  instance {_fmt_name(iname)} : {_fmt_name(comp_ref)} {{")
          if isinstance(params, dict):
            for p_idx, pname in enumerate(sorted(params.keys())):
              if p_idx > 0:
                inst_lines.append("")
              inst_lines.extend(_validate_and_format_param(pname, params[pname], validate_units=validate_units, indent=2))
          elif params is not None:
            raise SdlSyntaxError("SDL-SYN-003", f"Instance {cname}.{iname} parameters must be an object.", 1, 1)
          if gb is not None:
            rendered_gb = _fmt_value(gb, 2)
            inst_lines.extend([f"    geometry_budget {rendered_gb[0]}", *rendered_gb[1:]])
          for extra_k in extras:
            inst_lines.extend(_fmt_ext_attr(extra_k, idef[extra_k], _INST_RESERVED, 2))
          inst_lines.append("  }")
        else:
          inst_lines.append(f"  instance {_fmt_name(iname)} : {_fmt_name(comp_ref)}")
      if inst_lines:
        sections.append(inst_lines)

    connections = comp.get("connections")
    if connections is not None:
      if not isinstance(connections, list):
        raise SdlSyntaxError("SDL-SYN-003", f"Component {cname!r} 'connections' must be a list.", 1, 1)
      if not connections:
        sections.append(["  connections = []"])
      conn_lines: list[str] = []
      seen_cids: set[str] = set()
      for cdef in connections:
        if not isinstance(cdef, dict):
          raise SdlSyntaxError("SDL-SYN-003", f"Connection in component {cname!r} must be an object.", 1, 1)
        _check_link_fields(cdef, validate_units, connection=True)
        src = cdef.get("from")
        dst = cdef.get("to")
        if not isinstance(src, str) or not _ENDPOINT_RE.fullmatch(src):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid connection 'from' endpoint {src!r} in component {cname!r}.", 1, 1)
        if not isinstance(dst, str) or not _ENDPOINT_RE.fullmatch(dst):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid connection 'to' endpoint {dst!r} in component {cname!r}.", 1, 1)
        prefix = ""
        if "id" in cdef:
          if schema_version == 1:
            raise SdlSyntaxError("SDL-SEM-006", "v2 feature 'connection id' is not permitted under schema_version 1.", 1, 1)
          cid = cdef["id"]
          if not _is_valid_identifier(cid):
            raise SdlSyntaxError("SDL-SEM-003", f"Invalid connection id {cid!r} in component {cname!r}.", 1, 1)
          if cid in seen_cids:
            raise SdlSyntaxError("SDL-SEM-002", f"Duplicate connection id {cid!r} in component {cname!r}.", 1, 1)
          seen_cids.add(cid)
          prefix = f"{_fmt_name(cid)}: "
        extras = sorted(k for k in cdef if k not in {"id", "from", "to"})
        if extras:
          conn_lines.append(f"  connection {prefix}{src} -> {dst} {{")
          for extra_k in extras:
            conn_lines.extend(_fmt_ext_attr(extra_k, cdef[extra_k], frozenset({"from", "to", "id", "attributes", "attr"}), 2))
          conn_lines.append("  }")
        else:
          conn_lines.append(f"  connection {prefix}{src} -> {dst}")
      if conn_lines:
        sections.append(conn_lines)

    nets = comp.get("nets")
    if nets is not None:
      if schema_version == 1:
        raise SdlSyntaxError("SDL-SEM-006", "v2 feature 'net' is not permitted under schema_version 1.", 1, 1)
      if not isinstance(nets, dict):
        raise SdlSyntaxError("SDL-SYN-003", f"Component {cname!r} 'nets' must be an object.", 1, 1)
      if not nets:
        sections.append(["  nets {}"])
      net_lines: list[str] = []
      for idx, nname in enumerate(sorted(nets.keys())):
        if not _is_valid_identifier(nname):
          raise SdlSyntaxError("SDL-SEM-003", f"Invalid net name {nname!r} in component {cname!r}.", 1, 1)
        ndef = nets[nname]
        if not isinstance(ndef, dict):
          raise SdlSyntaxError("SDL-SYN-003", f"Net {cname}.{nname} must be an object.", 1, 1)
        _check_link_fields(ndef, validate_units)
        nkind = ndef.get("kind")
        if not isinstance(nkind, str) or not nkind.strip():
          raise SdlSyntaxError("SDL-SEM-001", f"Missing or empty kind on net {cname}.{nname}.", 1, 1)
        members = ndef.get("connections")
        if not isinstance(members, list):
          raise SdlSyntaxError("SDL-SEM-001", f"Net {cname}.{nname} requires a 'connections' list.", 1, 1)
        seen_members: set[str] = set()
        for member in members:
          if not _is_valid_identifier(member):
            raise SdlSyntaxError("SDL-SEM-003", f"Invalid member {member!r} in net {cname}.{nname}.", 1, 1)
          if member in seen_members:
            raise SdlSyntaxError("SDL-SEM-002", f"Duplicate member {member!r} in net {cname}.{nname}.", 1, 1)
          seen_members.add(member)
        if idx > 0:
          net_lines.append("")
        net_lines.append(f"  net {_fmt_name(nname)} {{")
        net_lines.append(f"    kind = {json.dumps(nkind, ensure_ascii=False)}")
        rendered_members = _fmt_value(members, 2)
        net_lines.extend([f"    members = {rendered_members[0]}", *rendered_members[1:]])
        for extra_k in sorted(k for k in ndef if k not in {"kind", "connections"}):
          net_lines.extend(_fmt_ext_attr(extra_k, ndef[extra_k], _NET_RESERVED, 2))
        net_lines.append("  }")
      if net_lines:
        sections.append(net_lines)

    behavior = comp.get("behavior")
    if behavior is not None:
      if not isinstance(behavior, dict):
        raise SdlSyntaxError("SDL-SYN-003", f"Component {cname!r} 'behavior' must be an object.", 1, 1)
      ref = behavior.get("reference")
      state = behavior.get("state")
      source = behavior.get("source")
      params = behavior.get("parameters")
      if not isinstance(ref, str) or not ref.strip():
        raise SdlSyntaxError("SDL-SEM-001", f"Behavior in component {cname!r} requires non-empty 'reference'.", 1, 1)
      if state not in VALUE_STATES:
        raise SdlSyntaxError("SDL-SEM-004", f"Invalid behavior state {state!r} in component {cname!r}.", 1, 1)
      if not isinstance(source, str) or not source.strip():
        raise SdlSyntaxError("SDL-SEM-001", f"Behavior in component {cname!r} requires non-empty 'source'.", 1, 1)
      if not isinstance(params, dict):
        raise SdlSyntaxError("SDL-SEM-001", f"Behavior in component {cname!r} requires 'parameters' object.", 1, 1)
      beh_lines = [
        "  behavior {",
        f"    reference = {json.dumps(ref, ensure_ascii=False)}",
        f"    state = {state}",
        f"    source = {json.dumps(source, ensure_ascii=False)}",
      ]
      for extra_k in sorted(k for k in behavior if k not in {"reference", "state", "source", "parameters"}):
        beh_lines.extend(_fmt_ext_attr(extra_k, behavior[extra_k], _BEH_RESERVED, 2))
      for pname in sorted(params.keys()):
        beh_lines.append("")
        beh_lines.extend(_validate_and_format_param(pname, params[pname], validate_units=validate_units, indent=2))
      beh_lines.append("  }")
      sections.append(beh_lines)

    if "geometry_budget" in comp:
      rendered_gb = _fmt_value(comp["geometry_budget"], 1)
      sections.append([f"  geometry_budget {rendered_gb[0]}", *rendered_gb[1:]])

    comp_extras = sorted(
      k for k in comp if k not in {"ports", "instances", "connections", "nets", "behavior", "geometry_budget"}
    )
    if comp_extras:
      extra_lines: list[str] = []
      for extra_k in comp_extras:
        extra_lines.extend(_fmt_ext_attr(extra_k, comp[extra_k], _COMP_RESERVED, 1))
      sections.append(extra_lines)

    for s_idx, sec in enumerate(sections):
      if s_idx > 0:
        lines.append("")
      lines.extend(sec)
    lines.append("}")

  return "\n".join(lines) + "\n"


def format_sdl_text(text: str, *, validate_units: bool = True) -> str:
  """Parse and canonically format `.sdl` text (strictly idempotent)."""
  doc = parse_sdl_text(text, validate_units=validate_units)
  return json_to_sdl_text(doc, validate_units=validate_units)


def sdl_text_to_json(text: str, *, validate_units: bool = True, indent: int = 2) -> str:
  """Convert declarative `.sdl` text into canonical `.sdl.json` string."""
  doc = parse_sdl_text(text, validate_units=validate_units)
  return json.dumps(doc, ensure_ascii=False, indent=indent, sort_keys=True) + "\n"


__all__ = [
  "ALLOWED_UNITS",
  "SdlSyntaxError",
  "format_sdl_text",
  "is_valid_unit",
  "json_to_sdl_text",
  "parse_sdl_text",
  "sdl_text_to_json",
]
