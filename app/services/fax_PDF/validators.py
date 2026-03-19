# app/validators.py
from datetime import date, datetime
import re

US_STATES = { "AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA","KS",
"KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND",
"OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY" }

def valid_dob(iso: str | None) -> bool:
    if not iso: return False
    try:
        d = datetime.strptime(iso, "%Y-%m-%d").date()
        return date(1900,1,1) <= d <= date.today()
    except: return False

def valid_phone(e164: str | None) -> bool:
    return bool(e164 and re.fullmatch(r"\+1\d{10}", e164))

def valid_zip(z: str | None) -> bool:
    return bool(z and re.fullmatch(r"\d{5}(-\d{4})?", z))

def valid_state(s: str | None) -> bool:
    return bool(s and s.upper() in US_STATES)

def valid_email(s: str | None) -> bool:
    return bool(s and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", s))
