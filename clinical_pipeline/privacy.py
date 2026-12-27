"""Made-up IDs, date offsets, and the scanner that looks for leaked identifiers."""
import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

DEFAULT_KEY_FILE = Path(".secrets/pseudonym.key")
MAX_SHIFT_DAYS = 730
MAX_AGE = 90  # ages from 90 up are published as 90


def load_key(path: Path | None = None) -> bytes:
    """Read the secret key, creating it on first use. It never enters the output."""
    path = Path(path or os.environ.get("CLINICAL_KEY_FILE") or DEFAULT_KEY_FILE)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="ascii")
    key = path.read_text(encoding="ascii").strip()
    if len(key) < 32:
        raise ValueError(f"The key in {path} is too short; delete the file to generate a new one")
    return key.encode()


class Pseudonymizer:
    """The same key and input always give the same ID, so IDs are stable between runs.

    A plain hash would not be private: anyone holding a list of real IDs could hash
    them all and match. HMAC needs the key as well.
    """

    def __init__(self, key: bytes):
        self._key = key

    def _digest(self, kind: str, raw: str) -> bytes:
        return hmac.new(self._key, f"{kind}\x1f{raw}".encode(), hashlib.sha256).digest()

    def token(self, kind: str, raw: str) -> str:
        return f"{kind}-{self._digest(kind, raw).hex()[:20]}"

    def shift_days(self, raw_patient_id: str) -> int:
        """Days to move this patient's dates back: 1 to MAX_SHIFT_DAYS."""
        number = int.from_bytes(self._digest("shift", raw_patient_id)[:8], "big")
        return 1 + number % MAX_SHIFT_DAYS


_PATTERNS = re.compile(
    r"\b\d{3}-\d{2}-\d{4}\b"  # social security number
    r"|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b"  # phone number
    r"|[\w.+-]+@[\w-]+\.\w+"  # email address
    r"|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",  # UUID
    re.I,
)
_WORD = re.compile(r"[^\W_][\w-]*")


class IdentifierScanner:
    """Finds identifiers from the input files inside any text we might publish.

    Names are matched as whole words with their capitals. A surname such as "Brown"
    can cause a false alarm; losing a harmless row is better than leaking a name.
    """

    def __init__(self, ids: set[str], names: set[str], addresses: set[str]):
        self.words = {i for i in ids if len(i) >= 4} | {n for n in names if len(n) >= 3}
        self.phrases = {a.lower() for a in addresses if len(a) >= 6}

    def found_in(self, text: str | None) -> bool:
        if not text:
            return False
        if text in self.words or _PATTERNS.search(text):
            return True
        if any(word in self.words for word in _WORD.findall(text)):
            return True
        lowered = text.lower()
        return any(phrase in lowered for phrase in self.phrases)
