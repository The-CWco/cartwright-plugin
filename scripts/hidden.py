"""Characters that hide, reverse or fake what a person reads."""

import re

# Control characters and direction marks. Joiners stay: Indian scripts and emoji need them.
HIDDEN = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u200b\\u200e\\u200f\\u2028-\\u202e\\u2060-\\u2069\\ufeff\\U000e0000-\\U000e007f]")


def reveal(text):
    """``text`` with each such character shown as its code."""
    return HIDDEN.sub(lambda found: f"[U+{ord(found.group()):04X}]", text)
