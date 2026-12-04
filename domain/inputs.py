"""Validate physical ceramic measurements and references at command boundaries."""
import hashlib
import json
import re
from unicodedata import normalize

from runtime.errors import BusinessError

FINISHES = {"gloss", "matte"}
DIMENSIONS = ("lightness", "a_axis", "b_axis", "height_mm", "finish")


def text(body, key, minimum=1, maximum=230):
    value = body.get(key)
    if not isinstance(value, str):
        raise BusinessError(f"Invalid {key}", 422, code="input")
    word = normalize("NFKC", value).strip()
    if not minimum <= len(word) <= maximum or any(ord(ch) < 32 for ch in word):
        raise BusinessError(f"Invalid {key}", 422, code="input")
    return word


def ref(body, key):
    code = text(body, key, 3, 35)
    if not re.fullmatch(r"[A-Z0-9-]+", code):
        raise BusinessError(f"Invalid receipt or physical identifier {key}", 422, code="input")
    return code


def number(body, key, lower, upper, *, whole=False):
    value = body.get(key)
    valid = type(value) is int if whole else type(value) in (float, int)
    if not valid or not lower <= value <= upper:
        raise BusinessError(f"{key} is outside the supported measuring range", 422, code="input")
    return value


def choice(body, key, allowed):
    found = text(body, key)
    if found not in allowed:
        raise BusinessError(f"Unsupported {key}", 422, code="input")
    return found


def measure(body):
    return {
        "lightness": number(body, "lightness", 0, 100),
        "a_axis": number(body, "a_axis", -128, 128),
        "b_axis": number(body, "b_axis", -128, 128),
        "height_mm": number(body, "height_mm", 10, 400),
        "finish": choice(body, "finish", FINISHES),
    }


def clock(conn):
    return conn.execute("SELECT CAST(strftime('%s','now') AS integer)").fetchone()[0]


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(value):
    return hashlib.sha256(pack(value).encode()).hexdigest()
