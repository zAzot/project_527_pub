from pydantic import BaseModel, field_validator
from typing import Optional, Dict, Any, List
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship, Mapped, mapped_column
from database import Base

class UserCreate(BaseModel):
    username: str
    email: str
    password: str
    @field_validator('username')
    def username_alphanumeric(cls, v):
        if not v.isalnum():
            raise ValueError('Username must be alphanumeric')
        return v
    @field_validator('email')
    def email_format(cls, v):
        if '@' not in v or '.' not in v:
            raise ValueError('Invalid email format')
        return v
    @field_validator('password')
    def password_min_length(cls, v):
        if len(v) < 6:
            raise ValueError('Password must be at least 6 characters')
        return v

class AdminCreate(BaseModel):
    username: str
    email: str
    password: str
    admin_code: str
    @field_validator('username')
    def username_alphanumeric(cls, v):
        if not v.isalnum():
            raise ValueError('Username must be alphanumeric')
        return v
    @field_validator('email')
    def email_format(cls, v):
        if '@' not in v or '.' not in v:
            raise ValueError('Invalid email format')
        return v
    @field_validator('password')
    def password_min_length(cls, v):
        if len(v) < 6:
            raise ValueError('Password must be at least 6 characters')
        return v

class HospitalAddRequest(BaseModel):
    name: str
    address: str
    metadata: Optional[Dict[str, Any]] = None

class HospitalRemoveRequest(BaseModel):
    hospital_id: int

class StaffAddRequest(BaseModel):
    hospital_id: int
    username: str
    email: str
    password: str
    position: str
    @field_validator('username')
    def username_alphanumeric(cls, v):
        if not v.isalnum():
            raise ValueError('Username must be alphanumeric')
        return v
    @field_validator('email')
    def email_format(cls, v):
        if '@' not in v or '.' not in v:
            raise ValueError('Invalid email format')
        return v
    @field_validator('password')
    def password_min_length(cls, v):
        if len(v) < 6:
            raise ValueError('Password must be at least 6 characters')
        return v

class StaffUpdateRequest(BaseModel):
    hospital_id: Optional[int] = None
    position: Optional[str] = None
    fired_at: Optional[str] = None

class StaffRemoveRequest(BaseModel):
    staff_id: int

class QueueAddRequest(BaseModel):
    hospital_id: int
    doctor_id: int
    room_number: int
    @field_validator('room_number')
    def validate_room(cls, v):
        if not 1 <= v <= 5:
            raise ValueError('Room number must be between 1 and 5')
        return v

class QueueRemoveRequest(BaseModel):
    hospital_id: int
    doctor_id: int
    room_number: int

class RoomStatusUpdateRequest(BaseModel):
    hospital_id: int
    doctor_id: int
    room_number: int
    is_active: bool
    reason: Optional[str] = ""

class AdminRoomStatusUpdateRequest(BaseModel):
    hospital_id: int
    doctor_id: int
    room_number: int
    is_active: bool
    reason: Optional[str] = ""

class QueuePositionResponse(BaseModel):
    position: int
    queue_length: int
    estimated_wait_minutes: Optional[int]

class AdminQueueUserResponse(BaseModel):
    queue_id: int
    user_id: int
    username: str
    email: str
    position: int
    created_at: str

class StaffCompleteRequest(BaseModel):
    hospital_id: int
    doctor_id: int
    room_number: int
    patient_id: int
    user_id: int
    visit_notes: str
    diagnosis: Optional[str] = None
    prescription: Optional[str] = None

class HospitalResponse(BaseModel):
    id: int
    name: str
    address: str
    metadata: Optional[Dict[str, Any]]

class AdminDeleteRequest(BaseModel):
    email: str
    admin_code: str

class UserLogin(BaseModel):
    login: str
    password: str

class UserResponse(BaseModel):
    username: str
    email: str
    role: str
    hospital_id: Optional[int]
    position: Optional[str]
    hired_at: Optional[str]
    fired_at: Optional[str]
    created_at: str

class Token(BaseModel):
    access_token: str
    token_type: str

class TokenData(BaseModel):
    email: Optional[str] = None
    role: Optional[str] = None

class TaskResponse(BaseModel):
    task_id: str
    status: str
    message: str

class ReportRequest(BaseModel):
    report_type: str
    date_from: Optional[str] = None
    date_to: Optional[str] = None

class AccountDeleteRequest(BaseModel):
    password: str

class UsernameUpdateRequest(BaseModel):
    new_username: str

class PasswordUpdateRequest(BaseModel):
    old_password: str
    new_password: str

class EmailUpdateRequest(BaseModel):
    new_email: str
    password: str
class HospitalORM(Base):
    __tablename__ = "Hospitals"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    address: Mapped[str] = mapped_column(String, nullable=False)
    metadata_: Mapped[Optional[Dict[str, Any]]] = mapped_column("metadata", JSONB, default=dict)
    accounts: Mapped[List["AccountORM"]] = relationship(back_populates="hospital")
    def to_pydantic(self) -> "HospitalResponse":
        return HospitalResponse(id=self.id, name=self.name, address=self.address, metadata=self.metadata_ or {})
class AccountORM(Base):
    __tablename__ = "Accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    hospital_id: Mapped[Optional[int]] = mapped_column(ForeignKey("Hospitals.id", ondelete="SET NULL"))
    position: Mapped[Optional[str]] = mapped_column(String)
    hired_at: Mapped[Optional[str]] = mapped_column(String)
    fired_at: Mapped[Optional[str]] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    hospital: Mapped[Optional["HospitalORM"]] = relationship(back_populates="accounts")
    def to_pydantic(self) -> "UserResponse":
        return UserResponse(
            username=self.username,
            email=self.email,
            role=self.role,
            hospital_id=self.hospital_id,
            position=self.position,
            hired_at=self.hired_at,
            fired_at=self.fired_at,
            created_at=self.created_at
        )
class PatientORM(Base):
    __tablename__ = "patients"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("Accounts.id", ondelete="CASCADE"))
    medical_history: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSONB, default=list)
    account: Mapped["AccountORM"] = relationship()
class SaltTableORM(Base):
    __tablename__ = "salt_table"
    id: Mapped[int] = mapped_column(primary_key=True)
    salt: Mapped[bytes] = mapped_column()
class AsyncUserUpdateRequest(BaseModel):
    new_username: Optional[str] = None
    new_email: Optional[str] = None
    password: str