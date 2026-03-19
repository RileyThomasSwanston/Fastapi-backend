from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import BigInteger, Text, DateTime
from datetime import datetime

class Base(DeclarativeBase):
    pass

class PatientInsurance(Base):
    __tablename__ = "patient_insurance"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    insurance_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    hierarchy: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    subscriber_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    relationship_with: Mapped[str | None] = mapped_column(Text, nullable=True)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    update_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, default=datetime.utcnow)
