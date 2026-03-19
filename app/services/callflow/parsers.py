"""
Input parsing and normalization functions for callflow.
"""
import re
from typing import Optional, Tuple, List
from datetime import datetime, timedelta

# Constants for parsing
YES_WORDS = {"yes", "yeah", "yep", "correct", "right", "affirmative", "ya", "sure", "ok", "okay", "confirm", "i am", "it is"}
NO_WORDS = {"no", "nope", "nah", "negative", "incorrect", "not", "isn't", "isnt", "i'm not", "i am not"}

_FIRST_NAME_VARIANTS = r"(?:first|1st|fast|plus|press|fir?st)"
_LAST_NAME_VARIANTS = r"(?:last|2nd|second|lust|lost|las?t)"


def parse_yes_no(text: str) -> Optional[bool]:
    """Parse yes/no from text input."""
    t = text.lower()
    if re.search(r"\b(yes|yeah|yep|affirmative|correct|right|sure|ok|okay)\b", t):
        return True
    if re.search(r"\b(no|nope|nah|negative|incorrect)\b", t):
        return False
    if any(kw in t for kw in YES_WORDS):
        return True
    if any(kw in t for kw in NO_WORDS):
        return False
    return None


def parse_language_code(text: str) -> Optional[str]:
    """Parse language code (en/es) from text."""
    t = text.lower().strip()
    if re.search(r"\b(english|inglés|ingles)\b", t) or t in {"1", "one"}:
        return "en"
    if re.search(r"\b(spanish|español|espanol)\b", t) or t in {"2", "two"}:
        return "es"
    return None


def parse_primary_language(text: str, call_language: str) -> Optional[str]:
    """Parse primary language from text."""
    t = text.lower().strip()
    # direct
    if re.search(r"\b(english|inglés|ingles)\b", t):
        return "English"
    if re.search(r"\b(spanish|español|espanol)\b", t):
        return "Spanish"
    # yes/no to "Is English your primary language?"
    yn = parse_yes_no(t)
    if yn is True:
        return "English" if call_language != "es" else "Spanish"
    if yn is False:
        return "Spanish" if call_language == "en" else "English"
    return None


def _letters_to_word(tokens: List[str]) -> str:
    """Convert letter tokens to a word."""
    letters = [tok.upper() for tok in tokens if re.fullmatch(r"[A-Za-z]", tok)]
    return "".join(letters).title() if letters else ""


def _extract_first_last_from_text(t: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract first and last name from text."""
    m = re.search(r"\bmy\s+name\s+is\s+([A-Za-z][A-Za-z'\-]+)(?:\s+([A-Za-z][A-Za-z'\-]+))?", t, flags=re.I)
    if m:
        first = m.group(1).title()
        last = m.group(2).title() if m.group(2) else None
        return first, last

    first = None
    last = None
    m1 = re.search(rf"\b{_FIRST_NAME_VARIANTS}\s+name\s+(?:is|=)?\s*([A-Za-z][A-Za-z'\-]+(?:\s+[A-Za-z])*)", t, flags=re.I)
    m2 = re.search(rf"\b{_LAST_NAME_VARIANTS}\s+name\s+(?:is|=)?\s*([A-Za-z][A-Za-z'\-]+(?:\s+[A-Za-z])*)", t, flags=re.I)
    if m1:
        chunk = m1.group(1).strip()
        toks = re.split(r"[^\w']+", chunk)
        first = (_letters_to_word(toks) or chunk.split()[0]).title()
    if m2:
        chunk = m2.group(1).strip()
        toks = re.split(r"[^\w']+", chunk)
        last = (_letters_to_word(toks) or chunk.split()[0]).title()

    if not (first or last):
        toks = re.split(r"[^\w']+", t)
        if toks and sum(len(tok) == 1 for tok in toks) >= 4:
            break_idxs = [i for i, tok in enumerate(toks) if tok.lower() in {"space", "dash", "hyphen", "last", "name"}]
            split_at = break_idxs[0] if break_idxs else len(toks) // 2
            first = _letters_to_word(toks[:split_at])
            last = _letters_to_word(toks[split_at:])
            if not first and not last:
                word = _letters_to_word(toks)
                if word:
                    first = word

    return first, last


def parse_full_name(text: str) -> Optional[str]:
    """Parse full name from text."""
    t = text.strip()
    if not t:
        return None
    first, last = _extract_first_last_from_text(t)
    if first and last:
        return f"{first} {last}"
    if first and not last:
        return first
    m = re.search(r"\b(?:this\s+is|i'?m|i\s+am)\s+([A-Za-z][A-Za-z'\-]+)(?:\s+([A-Za-z][A-Za-z'\-]+))?", t, flags=re.I)
    if m:
        f = m.group(1).title()
        l = m.group(2).title() if m.group(2) else None
        return f"{f} {l}" if l else f
    m2 = re.search(r"\b([A-Za-z][A-Za-z'\-]+)\s+([A-Za-z][A-Za-z'\-]+)\b", t)
    if m2:
        return f"{m2.group(1).title()} {m2.group(2).title()}"
    return None


def digits_only(text: str) -> Optional[str]:
    """Extract only digits from text."""
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    return digits or None


def normalize_dob(text: str) -> Optional[str]:
    """Normalize date of birth to YYYY-MM-DD format."""
    if not text:
        return None
    t = text.strip()
    m = re.search(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})\b", t)
        if m:
            mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if y < 100:
                y = 1900 + y if y >= 30 else 2000 + y
        else:
            m = re.search(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b", t)
            if not m:
                return None
            month_map = {m: i for i, m in enumerate(
                ["january","february","march","april","may","june","july","august","september","october","november","december"], start=1)}
            mo = month_map.get(m.group(1).lower(), 0)
            d = int(m.group(2)); y = int(m.group(3))
            if mo == 0:
                return None
    try:
        return datetime(y, mo, d).strftime("%Y-%m-%d")
    except Exception:
        return None


def parse_relative_date(text: str, today: Optional[datetime] = None) -> Optional[str]:
    """Parse relative dates like 'friday', 'yesterday', 'today'. Returns YYYY-MM-DD."""
    if not text:
        return None
    t = text.lower().strip()
    now = today or datetime.utcnow()
    base = now.date()

    # simple keywords
    if "today" in t:
        return base.strftime("%Y-%m-%d")
    if "yesterday" in t:
        return (base - timedelta(days=1)).strftime("%Y-%m-%d")

    # last Xday / this Xday / Xday
    weekdays = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"]
    for idx, wd in enumerate(weekdays):
        if wd in t:
            # find most recent occurrence (<= today) by default
            offset = (base.weekday() - idx) % 7
            if "last" in t and offset == 0:
                offset = 7
            return (base - timedelta(days=offset)).strftime("%Y-%m-%d")

    # numeric dates already handled by normalize_dob; try that too
    exact = normalize_dob(text)
    return exact


def smart_merge_address(old: Optional[str], new: str) -> str:
    """Merge address components, avoiding duplicates."""
    new = new.strip().strip(",")
    if not old:
        return new
    # Avoid duplicates
    if new.lower() in old.lower():
        return old
    if any(new.lower() == seg.strip().lower() for seg in old.split(",")):
        return old
    return f"{old}, {new}"

