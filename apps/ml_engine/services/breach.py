"""Leaked password check (ALFRED 3.0: L3-BREACH) with Pwned Passwords from Have I Been Pwned.

The browser hashes what is typed and gives this server only the first five characters of the SHA-1 hash, so the password never
arrives here to be stored or logged. The answer is every known ending for those five; the browser looks for its own. Padding
hides the size of the answer. Free, no key: https://haveibeenpwned.com/API/v3#PwnedPasswords (read 2026-12-31)
"""
import re

from alfred_ai.services.public_http import request


def endings(prefix):
    """{hash ending: times seen in leaks} for the first five characters. ValueError when it is anything else."""
    if not isinstance(prefix, str) or not re.fullmatch(r"[0-9A-F]{5}", prefix):
        raise ValueError
    answer = request("GET", f"https://api.pwnedpasswords.com/range/{prefix}", headers={"Add-Padding": "true"}, content_types=("text/plain",), max_bytes=1_000_000)
    found = re.findall(r"^([0-9A-F]{35}):(\d+)\s*$", answer.content.decode("ascii", "replace"), re.M)
    if not found:
        raise ValueError
    return {ending: int(times) for ending, times in found if int(times)}  # zero times: padding
