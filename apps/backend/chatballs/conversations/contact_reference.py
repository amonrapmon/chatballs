"""Conservative, transport-bound phone evidence for delegated contact references."""
import re

_OWNED = re.compile(r"\+[1-9][0-9]{6,14}\Z")
_FORMATTING = re.compile(r"[ ().-]")


def normalize_owner_phone(value: str) -> str:
    phone = _FORMATTING.sub("", value)
    return phone if _OWNED.fullmatch(phone) else ""
