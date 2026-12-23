"""The text GLS accepts: which characters a field may not hold, and an opt-in repair."""

from __future__ import annotations

import unicodedata

__all__ = ["FORBIDDEN_CHARACTERS", "clean_text", "first_forbidden", "shown_character"]

#: The characters GLS refuses in a text field, and the backslash, which its documentation leaves
#: unclear and no real address needs. Control characters are refused on top of these.
FORBIDDEN_CHARACTERS = frozenset('"{},;()|\\')


def _is_refused(char: str) -> bool:
    # Zl and Zp are the line and paragraph separators, line breaks by another name; Cs is a lone
    # surrogate, which has no UTF-8 form and could not be sent at all.
    return char in FORBIDDEN_CHARACTERS or unicodedata.category(char) in {"Cc", "Zl", "Zp", "Cs"}


def first_forbidden(text: str) -> str | None:
    """Return the first character GLS would refuse in ``text``, or None.

    Args:
        text: The value of a text field.

    Returns:
        The character, or None when the text can be sent.

    Examples:
        >>> first_forbidden("Sample Street 1")
        >>> first_forbidden("Example, Erika")
        ','
    """
    return next((char for char in text if _is_refused(char)), None)


def shown_character(char: str) -> str:
    """Return ``char`` fit for a message: itself in quotes, or its code point when it does not print.

    Args:
        char: One character.

    Returns:
        The text to put into a message.

    Examples:
        >>> shown_character(";"), shown_character(chr(10))
        ("';'", 'U+000A')
    """
    return f"'{char}'" if char.isprintable() else f"U+{ord(char):04X}"


def clean_text(text: str, *, replacement: str = " ") -> str:
    """Return ``text`` with every character GLS refuses replaced, runs of blanks collapsed, ends stripped.

    Opt-in: the library itself never changes a text, because an address changed in silence sends
    a parcel to the wrong place. The text is never shortened.

    Args:
        text: The text to repair.
        replacement: What takes the place of each refused character; it may be empty.

    Returns:
        The repaired text.

    Raises:
        ValueError: ``replacement`` itself holds a character GLS refuses.

    Examples:
        >>> clean_text("Example, Erika (2nd floor)")
        'Example Erika 2nd floor'
        >>> clean_text("A;B", replacement="-")
        'A-B'
    """
    refused = first_forbidden(replacement)
    if refused is not None:
        raise ValueError(f"replacement holds {shown_character(refused)}, which GLS refuses")
    replaced = "".join(replacement if _is_refused(char) else char for char in text)
    return " ".join(replaced.split())
