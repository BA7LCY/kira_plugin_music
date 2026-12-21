from __future__ import annotations

import re

_UNICODE_ESCAPE_PATTERN = re.compile(r"\\u([0-9a-fA-F]{4})")
_COMMENT_NOISE_PATTERN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ue000-\uf8ff]")
_COMMENT_EMOJI_PATTERN = re.compile(r"\[[a-zA-Z]+\]e\d+\[/[a-zA-Z]+\]|(?:e\d{6})+")


def clean_comment_text(content: str) -> str:
    """Restore escape sequences and strip control/private-use characters from comments."""
    content = _UNICODE_ESCAPE_PATTERN.sub(lambda m: chr(int(m.group(1), 16)), content)
    content = content.encode("utf-16", "surrogatepass").decode("utf-16", "ignore")
    content = _COMMENT_NOISE_PATTERN.sub("", content)
    content = _COMMENT_EMOJI_PATTERN.sub("", content)
    return re.sub(r"\[[^\]]*]", "", content).replace("\\n", "\n").strip()


def format_duration(duration_ms: int | None) -> str:
    """Format a millisecond duration as m:ss or h:mm:ss."""
    if not duration_ms:
        return "0:00"
    total_seconds = max(0, int(duration_ms) // 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"
