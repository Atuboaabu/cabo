import re

DISPLAY_NAME_PATTERN = re.compile(r"^[\w-]{2,20}$", re.UNICODE)
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def normalize_email(raw: str) -> str:
    return raw.strip().casefold()


def normalize_display_name(raw: str) -> str:
    return raw.strip().casefold()


def validate_display_name(raw: str) -> str:
    name = raw.strip()
    if not DISPLAY_NAME_PATTERN.fullmatch(name):
        raise ValueError("display name must be 2-20 letters, digits, _ or -")
    return name


def validate_password(raw: str) -> str:
    if not (PASSWORD_MIN_LENGTH <= len(raw) <= PASSWORD_MAX_LENGTH):
        raise ValueError(
            f"password must be {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters"
        )
    return raw
