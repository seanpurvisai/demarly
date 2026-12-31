"""Prompt-safety helpers: keep untrusted text clearly delimited before it reaches a model.

Carried over from the first Demarly backend (`backend/agents/core/prompt_safety.py`).

Text from knowledge pages, connector results or agents is untrusted. Never interpolate it into
instructions for a model without `wrap_untrusted`; use `sanitize_inline` for short values such as
names. Neither is a complete defence against prompt injection. They raise the bar and keep the
boundary visible; actions with outside effects stay behind approvals regardless.

Closing delimiters are matched the way a reader would match them, not byte for byte: the
neutralisation is case-insensitive and tolerates whitespace inside the tag.
"""

from __future__ import annotations

import re
from functools import lru_cache

# ASCII control characters except \n and \t, plus the invisible and bidirectional-control code points
# that let text render as something other than what it is.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩﻿]")
_TAG_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")


@lru_cache(maxsize=64)
def _tag_pattern(tag: str) -> re.Pattern[str]:
    """Every spelling of `<tag>` or `</tag>` a model would read as the delimiter."""
    return re.compile(rf"<(\s*/?\s*{re.escape(tag)}\b[^>]*)>", re.IGNORECASE)


def sanitize_inline(value: str | None, max_length: int = 500) -> str:
    """Clean a short untrusted value for inline use: no control characters, one line, bounded."""
    if not value:
        return ""
    cleaned = _CONTROL_CHARS.sub("", value)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_length]


def _recent_lines(summary: str, limit: int) -> str:
    """Keep the newest complete lines within the budget, or the end of a single long line."""
    if len(summary) <= limit:
        return summary
    start = len(summary) - limit
    if summary[start - 1] != "\n":
        # A single overlong line still contributes its most recent text.
        boundary = summary.find("\n", start, len(summary) - 1)
        if boundary >= 0:
            start = boundary + 1
    return summary[start:]


def wrap_untrusted(
    text: str | None, tag: str = "untrusted_content", max_length: int = 8000, *, keep_recent_lines: bool = False
) -> str:
    """Wrap free-form untrusted text in delimiter tags.

    Strips control and invisible characters, neutralises any copy of the delimiter inside the
    content (opening or closing, any case, with inner whitespace) and truncates.
    """
    if not _TAG_NAME.match(tag):
        raise ValueError(f"invalid delimiter tag: {tag!r}")
    if not text:
        return f"<{tag}></{tag}>"
    cleaned = _CONTROL_CHARS.sub("", text)
    # Keep the matched text readable for a reviewer; only break the angle bracket.
    cleaned = _tag_pattern(tag).sub(lambda m: "<\\" + m.group(1) + ">", cleaned)
    if keep_recent_lines:
        # Apply the budget after escaping, which can expand text containing a delimiter.
        cleaned = _recent_lines(cleaned, max_length)
    elif len(cleaned) > max_length:
        cleaned = cleaned[:max_length] + "\n[truncated]"
    return f"<{tag}>\n{cleaned}\n</{tag}>"
