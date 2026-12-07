"""Persistent expected rates using a bounded, mapping-only YAML format."""

from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile


EMPTY_CONFIG = {"version": 1, "topics": {}}
NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
RATE = re.compile(rf"^({NUMBER})(?:\s*-\s*({NUMBER}))?$")
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "expected_rates.yaml"


def rate_bounds(value):
    match = RATE.fullmatch(str(value).strip())
    if not match:
        raise ValueError('Use a rate such as "20" or a range such as "10-15"')
    low, high = float(match[1]), float(match[2] or match[1])
    if not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high):
        raise ValueError("Rate bounds must be finite, nonnegative and ordered")
    return low, high


def validate_config(value):
    if not isinstance(value, dict) or set(value) != {"version", "topics"} or type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("Expected version: 1 and a topics mapping")
    topics = value["topics"]
    if not isinstance(topics, dict) or len(topics) > 2000:
        raise ValueError("Expected at most 2000 configured topics")
    result, count = {}, 0

    def name(text):
        if not isinstance(text, str) or not text.startswith("/") or len(text) > 512 or any(char.isspace() or ord(char) < 32 for char in text):
            raise ValueError("Topic and node names must start with / and contain no whitespace")

    def rate(value, optional=False):
        if value is None or value == "":
            if optional:
                return None
            raise ValueError("Publisher and subscriber rules require an expected rate")
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError("Expected a numeric rate or a rate range")
        text = str(value).strip()
        rate_bounds(text)
        return text

    for topic, settings in topics.items():
        name(topic)
        if not isinstance(settings, dict) or set(settings) - {"expected_rate", "pub", "sub"}:
            raise ValueError(f"{topic}: expected expected_rate, pub and sub mappings")
        normalized = {"expected_rate": rate(settings.get("expected_rate"), True), "pub": {}, "sub": {}}
        for side in ("pub", "sub"):
            rules = settings.get(side, {})
            if not isinstance(rules, dict):
                raise ValueError(f"{topic}: {side} must be a node-to-rate mapping")
            for node, expected in rules.items():
                name(node)
                normalized[side][node] = rate(expected)
                count += 1
        result[topic] = normalized
    if count > 10000:
        raise ValueError("Expected at most 10000 endpoint rules")
    return {"version": 1, "topics": result}


def _uncomment(line):
    """Keep # and : inside quoted scalars; reject unsupported YAML constructs."""
    quote, escaped = None, False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif quote == '"' and char == "\\":
            escaped = True
        elif char == quote:
            quote = None
        elif quote is None and char in "\"'":
            quote = char
        elif quote is None and char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index].rstrip()
    if quote:
        raise ValueError("Unclosed YAML quote")
    return line.rstrip()


def _scalar(text):
    if text == "{}":
        return {}
    if text.startswith('"'):
        return json.loads(text)
    if text.startswith("'"):
        if len(text) < 2 or not text.endswith("'") or "'" in text[1:-1].replace("''", ""):
            raise ValueError("Invalid single-quoted YAML scalar")
        return text[1:-1].replace("''", "'")
    if text in ("null", "Null", "NULL", "~"):
        return None
    if not text or text[0] in "!&*[{>|%@`" or ": " in text:
        raise ValueError("Use plain or quoted scalar values and nested mappings")
    return text


def load_yaml(text):
    """Read the config's nested mappings, quoted scalars and comments, without dependencies."""
    root = {}
    stack, indentation = [(-1, root)], {id(root): 0}
    for number, raw in enumerate(text.splitlines(), 1):
        try:
            line = _uncomment(raw)
            if not line.strip() or line.strip() in ("---", "..."):
                continue
            prefix = line[:len(line) - len(line.lstrip())]
            if "\t" in prefix:
                raise ValueError("Use spaces for YAML indentation")
            indent, body = len(prefix), line.lstrip()
            # A mapping colon is followed by whitespace or the end of the line.
            match = re.match(r'''("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^:]+):(?:\s+(.*)|$)''', body)
            if not match or match.end() != len(body):
                raise ValueError("Expected a key: value mapping")
            while stack[-1][0] >= indent:
                stack.pop()
            if not stack or (len(stack) == 1 and indent != 0):
                raise ValueError("Invalid YAML indentation")
            parent = stack[-1][1]
            if indentation.setdefault(id(parent), indent) != indent:
                raise ValueError("Inconsistent mapping indentation")
            key = _scalar(match[1].strip())
            if not isinstance(key, str) or key in parent:
                raise ValueError("Invalid or duplicate mapping key")
            scalar = match[2]
            if scalar is None or not scalar.strip():
                # Empty expected rates are null; all other empty keys introduce mappings.
                parent[key] = None if key == "expected_rate" else {}
                if isinstance(parent[key], dict):
                    stack.append((indent, parent[key]))
            else:
                parent[key] = _scalar(scalar.strip())
        except (ValueError, IndexError, TypeError) as exc:
            raise ValueError(f"YAML line {number}: {exc}") from exc
    if root.get("version") == "1":
        root["version"] = 1
    return validate_config(root)


def dump_yaml(config):
    lines = ["# Rates are Hz: a number or a range, for example 20 or 10-15.",
             "# Blank topic rates have no aggregate expectation. Node rules check each endpoint.",
             "version: 1", "topics:" if config["topics"] else "topics: {}"]
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    for topic, settings in config["topics"].items():
        lines += [f"  {quote(topic)}:", f"    expected_rate: {quote(settings['expected_rate']) if settings['expected_rate'] is not None else 'null'}"]
        for side in ("pub", "sub"):
            rules = settings[side]
            lines.append(f"    {side}:" if rules else f"    {side}: {{}}")
            lines.extend(f"      {quote(node)}: {quote(rate)}" for node, rate in rules.items())
    return "\n".join(lines) + "\n"


class ConfigConflict(ValueError):
    pass


class ExpectedRatesFile:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self.config = load_yaml(self.path.read_text()) if self.path and self.path.exists() else deepcopy(EMPTY_CONFIG)

    @property
    def revision(self):
        return hashlib.sha256(json.dumps(self.config, sort_keys=True).encode()).hexdigest()

    def document(self):
        return dict(deepcopy(self.config), revision=self.revision)

    def save(self, value, revision):
        config = validate_config(value)
        if revision != self.revision:
            raise ConfigConflict("Expected rates changed in another session. Reload before saving.")
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
                    temporary = stream.name
                    os.chmod(temporary, 0o644)
                    stream.write(dump_yaml(config))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)
        self.config = config
        return self.document()
