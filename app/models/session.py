from typing import List

class SessionDict(dict):
    """Typed helper for mypy/IDE only."""
    patient_phone: str
    patient_name: str
    current_step: int
    responses: List[str]
    repeat_count: int
    fail_count: int
