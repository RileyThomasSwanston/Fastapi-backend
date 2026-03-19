# app/normalize.py
import re
from datetime import datetime

def norm_date(s: str | None) -> str | None:
    if not s: return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y"):
        try: return datetime.strptime(s.strip(), fmt).strftime("%Y-%m-%d")
        except: pass
    return None

def norm_phone(s: str | None) -> str | None:
    if not s: return None
    nums = re.sub(r"\D+", "", s)
    if len(nums) == 11 and nums.startswith("1"): nums = nums[1:]
    return f"+1{nums}" if len(nums) == 10 else None

def norm_zip(s: str | None) -> str | None:
    if not s: return None
    m = re.match(r"^\s*(\d{5})(?:[-\s]?(\d{4}))?\s*$", s)
    return f"{m.group(1)}-{m.group(2)}" if m and m.group(2) else (m.group(1) if m else None)

def norm_gender(s: str | None) -> str | None:
    if not s: return None
    t = s.strip().lower()
    if t.startswith("m"): return "Male"
    if t.startswith("f"): return "Female"
    if "non" in t or "other" in t: return "Other"
    return "Unknown"

def norm_contact_type(s: str | None) -> str | None:
    """Normalize contact type to one of: 'Emergency Contact', 'Caregiver', or 'Both'"""
    if not s: return None
    t = s.strip().lower()
    if "both" in t or ("emergency" in t and "caregiver" in t):
        return "Both"
    if "caregiver" in t:
        return "Caregiver"
    if "emergency" in t or "emergency contact" in t:
        return "Emergency Contact"
    # Default to Emergency Contact if unclear
    return "Emergency Contact"

def norm_relationship(s: str | None) -> str | None:
    """Normalize relationship to one of the valid options"""
    if not s: return None
    t = s.strip().lower()
    
    # Valid options: None, Aunt, Caretaker, Cousin, Daughter, Fiancé, Friend, Other, Parent, Relative, Sibling, Son, Spouse
    
    # Direct matches
    valid_relationships = {
        "none": "None",
        "aunt": "Aunt",
        "caretaker": "Caretaker",
        "cousin": "Cousin",
        "daughter": "Daughter",
        "fiancé": "Fiancé",
        "fiance": "Fiancé",
        "friend": "Friend",
        "other": "Other",
        "parent": "Parent",
        "relative": "Relative",
        "sibling": "Sibling",
        "son": "Son",
        "spouse": "Spouse"
    }
    
    if t in valid_relationships:
        return valid_relationships[t]
    
    # Common variations (order matters - check specific before general)
    if t in ["mom", "mother", "dad", "father"]:
        return "Parent"
    if t in ["wife", "husband", "partner"]:
        return "Spouse"
    if t in ["brother", "sister"]:
        return "Sibling"
    if t in ["uncle", "nephew", "niece"]:
        return "Relative"
    if t == "son":
        return "Son"
    if t == "daughter":
        return "Daughter"
    if t == "caregiver":
        return "Caretaker"
    
    # If no match found, return "Other"
    return "Other"

def norm_ict_type(s: str | None) -> str | None:
    """Normalize ICT type to one of: 'Authorizing PCP', 'Referring PCP', 'Specialist', 'Insurance CM', or None"""
    if not s: return None
    t = s.strip().lower()
    
    # Direct matches (most common first for performance)
    valid_types = {
        "referring pcp": "Referring PCP",
        "referring physician": "Referring PCP",
        "referring doctor": "Referring PCP",
        "referring provider": "Referring PCP",
        "authorizing pcp": "Authorizing PCP",
        "authorizing physician": "Authorizing PCP",
        "authorizing doctor": "Authorizing PCP",
        "pcp": "Authorizing PCP",
        "primary care physician": "Authorizing PCP",
        "primary care provider": "Authorizing PCP",
        "specialist": "Specialist",
        "specialty": "Specialist",
        "specialist doctor": "Specialist",
        "insurance cm": "Insurance CM",
        "insurance case manager": "Insurance CM",
        "case manager": "Insurance CM",
        "cm": "Insurance CM"
    }
    
    # Check for exact matches first (fastest path)
    if t in valid_types:
        return valid_types[t]
    
    # Check for partial matches (order matters - more specific first)
    if "referring" in t:
        return "Referring PCP"
    if "authorizing" in t or ("primary" in t and "care" in t):
        return "Authorizing PCP"
    if "specialist" in t or "specialty" in t:
        return "Specialist"
    if "case manager" in t or ("insurance" in t and "manager" in t):
        return "Insurance CM"
    if "insurance" in t:
        return "Insurance CM"
    
    # If no match found, return None
    return None

def norm_ict_name(s: str | None) -> str | None:
    """Normalize ICT contact name by removing medical titles like MD, DO, NP, PA, etc."""
    if not s: return None
    
    # Strip leading/trailing whitespace
    name = s.strip()
    if not name:
        return None
    
    # Common medical titles (abbreviations and full forms with dots)
    # These will be matched at the end of the name, optionally preceded by comma and/or space
    # Examples: "Jason Acosta, MD" -> "Jason Acosta", "Jason Acosta MD" -> "Jason Acosta"
    medical_titles = [
        r'M\.?D\.?',          # MD or M.D.
        r'D\.?O\.?',          # DO or D.O.
        r'N\.?P\.?',          # NP or N.P.
        r'P\.?A\.?',          # PA or P.A.
        r'R\.?N\.?',          # RN or R.N.
        r'L\.?P\.?N\.?',      # LPN or L.P.N.
        r'D\.?D\.?S\.?',      # DDS or D.D.S.
        r'D\.?M\.?D\.?',      # DMD or D.M.D.
        r'PharmD',            # PharmD
        r'Ph\.?D\.?',         # PhD or Ph.D.
        r'M\.?S\.?',          # MS or M.S.
        r'M\.?S\.?W\.?',      # MSW or M.S.W.
        r'C\.?N\.?P\.?',      # CNP or C.N.P.
        r'C\.?R\.?N\.?P\.?',  # CRNP or C.R.N.P.
        r'A\.?P\.?N\.?P\.?',  # APNP or A.P.N.P.
        r'F\.?N\.?P\.?',      # FNP or F.N.P.
        r'P\.?N\.?P\.?',      # PNP or P.N.P.
    ]
    
    # Build pattern to match titles preceded by comma (with optional spaces) or space
    # Match at end of string or followed by whitespace/punctuation
    # Handles: "Name, MD", "Name,MD", "Name MD", "Name, M.D.", "Name M.D.", etc.
    title_pattern = r'(?:,\s*|\s+)(?:' + '|'.join(medical_titles) + r')(?:\s*$|\b)'
    
    # Remove medical titles (case-insensitive) - apply multiple times to catch all variations
    while True:
        new_name = re.sub(title_pattern, '', name, flags=re.IGNORECASE)
        if new_name == name:
            break
        name = new_name
    
    # Clean up any trailing commas, spaces, periods, dashes, or other punctuation
    name = re.sub(r'[\s,\.\-]+\s*$', '', name)
    name = name.strip()  # Final cleanup of leading/trailing whitespace
    
    return name if name else None