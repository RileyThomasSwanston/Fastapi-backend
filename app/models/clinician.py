from typing import List

class ClinicianDict(dict):
    """Typed helper for mypy/IDE only."""
    
    # Define the fields for the clinician data
    id: int
    first_name: str
    last_name: str
    dob: str  # or `date` if you want to use datetime.date
    gender: str
    is_hourly: bool
    clinician_type: str
    lymphedema_certification: str
    start_date: str  # or `date` if using `datetime.date`
    ladder_level_id: int
    regional_manager: str
    direct_supervisor: str
    license: str
    driver_license: str
    prior_experience: int
    job_title_id: int
    termination_date: str  # or `date` if using `datetime.date`
    termination_reason: str
    internal_peak_n: int
    px_worker_id: str

    def __init__(self, row: dict):
        # Initialize the object with the values from the dictionary (row)
        self.id = row.get("id")
        self.first_name = row.get("first_name")
        self.last_name = row.get("last_name")
        self.dob = row.get("dob")
        self.gender = row.get("gender")
        self.is_hourly = row.get("is_hourly", False)
        self.clinician_type = row.get("clinician_type")
        self.lymphedema_certification = row.get("lymphedema_ce")
        self.start_date = row.get("start_date")
        self.ladder_level_id = row.get("ladder_level_id")
        self.regional_manager = row.get("regional_manag")
        self.direct_supervisor = row.get("direct_supervis")
        self.license = row.get("license")
        self.driver_license = row.get("driver_license")
        self.prior_experience = row.get("prior_experience")
        self.job_title_id = row.get("job_title_id")
        self.termination_date = row.get("termination_date")
        self.termination_reason = row.get("termination_rea")
        self.internal_peak_n = row.get("internal_peak_n")
        self.px_worker_id = row.get("px_worker_id")

    @property
    def full_name(self) -> str:
        """Get full name of the clinician"""
        return f"{self.first_name} {self.last_name}" if self.first_name and self.last_name else "Unknown Name"

    def to_dict(self) -> dict:
        """Convert the clinician instance to a dictionary"""
        return {
            "id": self.id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "dob": self.dob,
            "gender": self.gender,
            "is_hourly": self.is_hourly,
            "clinician_type": self.clinician_type,
            "lymphedema_certification": self.lymphedema_certification,
            "start_date": self.start_date,
            "ladder_level_id": self.ladder_level_id,
            "regional_manager": self.regional_manager,
            "direct_supervisor": self.direct_supervisor,
            "license": self.license,
            "driver_license": self.driver_license,
            "prior_experience": self.prior_experience,
            "job_title_id": self.job_title_id,
            "termination_date": self.termination_date,
            "termination_reason": self.termination_reason,
            "internal_peak_n": self.internal_peak_n,
            "px_worker_id": self.px_worker_id,
        }