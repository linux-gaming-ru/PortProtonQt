import re
from collections.abc import Iterator, Mapping
from functools import lru_cache
from importlib.resources import files

import orjson

from portprotonqt.logger import get_logger

logger = get_logger(__name__)

_FALLBACK_LAYOUTS = {
    'en': {
        'normal': [
            ['`', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '='],
            ['TAB', 'q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '[', ']', '\\'],
            ['CAPS', 'a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', ';', "'"],
            ['⬆', 'z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '/']
        ],
        'shift': [
            ['~', '!', '@', '#', '$', '%', '^', '&&', '*', '(', ')', '_', '+'],
            ['TAB', 'Q', 'W', 'E', 'R', 'T', 'Y', 'U', 'I', 'O', 'P', '{', '}', '|'],
            ['CAPS', 'A', 'S', 'D', 'F', 'G', 'H', 'J', 'K', 'L', ':', '"'],
            ['⬆', 'Z', 'X', 'C', 'V', 'B', 'N', 'M', '<', '>', '?']
        ]
    },
    'ru': {
        'normal': [
            ['ё', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '='],
            ['TAB', 'й', 'ц', 'у', 'к', 'е', 'н', 'г', 'ш', 'щ', 'з', 'х', 'ъ', '\\'],
            ['CAPS', 'ф', 'ы', 'в', 'а', 'п', 'р', 'о', 'л', 'д', 'ж', 'э'],
            ['⬆', 'я', 'ч', 'с', 'м', 'и', 'т', 'ь', 'б', 'ю', '.']
        ],
        'shift': [
            ['Ё', '!', '"', '№', ';', '%', ':', '?', '*', '(', ')', '_', '+'],
            ['TAB', 'Й', 'Ц', 'У', 'К', 'Е', 'Н', 'Г', 'Ш', 'Щ', 'З', 'Х', 'Ъ', '/'],
            ['CAPS', 'Ф', 'Ы', 'В', 'А', 'П', 'Р', 'О', 'Л', 'Д', 'Ж', 'Э'],
            ['⬆', 'Я', 'Ч', 'С', 'М', 'И', 'Т', 'Ь', 'Б', 'Ю', ',']
        ]
    },
    'fr': {
        'normal': [
            ['²', '&', 'é', '"', "'", '(', '-', 'è', '_', 'ç', 'à', ')', '='],
            ['TAB', 'a', 'z', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '^', '$', '*'],
            ['CAPS', 'q', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'm', 'ù'],
            ['⬆', 'w', 'x', 'c', 'v', 'b', 'n', ',', ';', ':', '!']
        ],
        'shift': [
            ['', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '°', '+'],
            ['TAB', 'A', 'Z', 'E', 'R', 'T', 'Y', 'U', 'I', 'O', 'P', '¨', '£', 'µ'],
            ['CAPS', 'Q', 'S', 'D', 'F', 'G', 'H', 'J', 'K', 'L', 'M', '%'],
            ['⬆', 'W', 'X', 'C', 'V', 'B', 'N', '?', '.', '/', '§']
        ]
    },
    'es': {
        'normal': [
            ['º', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', "'", '¡'],
            ['TAB', 'q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '`', '+', '\\'],
            ['CAPS', 'a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'ñ', "'", 'ç'],
            ['⬆', 'z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '-']
        ],
        'shift': [
            ['ª', '!', '"', '·', '$', '%', '&', '/', '(', ')', '=', '?', '¿'],
            ['TAB', 'Q', 'W', 'E', 'R', 'T', 'Y', 'U', 'I', 'O', 'P', '^', '*', '|'],
            ['CAPS', 'A', 'S', 'D', 'F', 'G', 'H', 'J', 'K', 'L', 'Ñ', '"', 'Ç'],
            ['⬆', 'Z', 'X', 'C', 'V', 'B', 'N', 'M', ';', ':', '_']
        ]
    },
    'de': {
        'normal': [
            ['^', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', 'ß', '´'],
            ['TAB', 'q', 'w', 'e', 'r', 't', 'z', 'u', 'i', 'o', 'p', 'ü', '+', '#'],
            ['CAPS', 'a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'ö', 'ä'],
            ['⬆', '<', 'y', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '-']
        ],
        'shift': [
            ['°', '!', '"', '§', '$', '%', '&', '/', '(', ')', '=', '?', '`'],
            ['TAB', 'Q', 'W', 'E', 'R', 'T', 'Z', 'U', 'I', 'O', 'P', 'Ü', '*', '\''],
            ['CAPS', 'A', 'S', 'D', 'F', 'G', 'H', 'J', 'K', 'L', 'Ö', 'Ä'],
            ['⬆', '>', 'Y', 'X', 'C', 'V', 'B', 'N', 'M', ';', ':', '_']
        ]
    }
}


def _read_layout_index() -> dict[str, bytes]:
    """Index the generated object without decoding any of its key rows."""
    try:
        raw = files("portprotonqt").joinpath("keyboard_layouts.json").read_bytes().strip()
    except FileNotFoundError:
        logger.warning("Generated keyboard layouts file not found")
        return {}

    # Only top-level values are objects; each layer contains arrays of strings.
    entries = list(re.finditer(rb'(?:\A\{|\}\s*,)\s*("(?:[^"\\]|\\.)*")\s*:\s*(?=\{)', raw))
    if not entries or entries[0].start() != 0 or not raw.endswith(b"}"):
        logger.warning("Generated keyboard layouts file is invalid")
        return {}
    ends = [entry.start() + 1 for entry in entries[1:]] + [len(raw) - 1]
    try:
        return {
            orjson.loads(entry[1]): raw[entry.end():end]
            for entry, end in zip(entries, ends, strict=True)
        }
    except orjson.JSONDecodeError as exc:
        logger.warning("Generated keyboard layout index is invalid: %s", exc)
        return {}


class _KeyboardLayouts(Mapping[str, dict[str, list[list[str]]]]):
    def __init__(self) -> None:
        self._encoded = _read_layout_index()
        self._keys = dict.fromkeys((*_FALLBACK_LAYOUTS, *self._encoded))
        self._decode = lru_cache(maxsize=16)(orjson.loads)

    def __getitem__(self, name: str) -> dict[str, list[list[str]]]:
        encoded = self._encoded.get(name)
        if encoded is not None:
            try:
                return self._decode(encoded)
            except orjson.JSONDecodeError as exc:
                logger.warning("Generated keyboard layout %s is invalid: %s", name, exc)
        return _FALLBACK_LAYOUTS[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._keys)

    def __len__(self) -> int:
        return len(self._keys)


keyboard_layouts = _KeyboardLayouts()
