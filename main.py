from fastapi import FastAPI, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, Column, Integer, BigInteger, String, Float, DateTime, Date, Numeric, ForeignKey, LargeBinary, UniqueConstraint, Boolean, func, or_
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from sqlalchemy.exc import IntegrityError
from passlib.context import CryptContext
from jose import jwt
from datetime import datetime, timezone, timedelta, date, time
from zoneinfo import ZoneInfo
from decimal import Decimal
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
import math
import asyncio
from urllib.request import Request as URLRequest, urlopen
import ipaddress
import json
import urllib.parse
import os
import secrets
import string
import smtplib
import logging
import hashlib
import hmac
from email.message import EmailMessage
from google.oauth2 import id_token as google_id_token
from google.auth.transport.requests import Request as GoogleAuthRequest

# --- 1. SETUP DATABASE ---
# DATABASE_URL must be configured in the hosting provider's environment.
# Never keep database credentials in source code or provide a hardcoded fallback.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is not set")

# Normalize PostgreSQL URLs for SQLAlchemy's psycopg 3 driver.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql+psycopg://"):
    pass
else:
    raise RuntimeError("DATABASE_URL must use a PostgreSQL connection URL")

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# --- 2. DATABASE MODELS ---
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    google_sub = Column(String(255), unique=True, index=True, nullable=True)
    username = Column(String, index=True)
    full_name = Column(String)
    hashed_password = Column(String)
    country = Column(String(100), nullable=False, default="United States")
    currency = Column(String(3), nullable=False, default="USD")
    role = Column(String, default="user")
    balance = Column(Float, default=0.0)
    referral_code = Column(String(8), unique=True, index=True)
    referred_by_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    referral_bonus_paid = Column(Boolean, nullable=False, default=False, server_default="false")
    last_login_ip = Column(INET)
    last_login_city = Column(String)
    last_login_region = Column(String)
    last_login_country = Column(String)
    last_login_ip_latitude = Column(Float)
    last_login_ip_longitude = Column(Float)
    last_login_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=True)


class PasswordReset(Base):
    __tablename__ = "password_resets"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    reset_token_hash = Column(String(64), nullable=True, index=True)
    reset_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UserBalanceAudit(Base):
    __tablename__ = "user_balance_audits"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    old_balance = Column(Float, nullable=False)
    new_balance = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WalletLink(Base):
    __tablename__ = "wallet_links"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    wallet_id = Column(String(40), nullable=False)
    chain = Column(String(80), nullable=False)
    address = Column(String(160), nullable=False)
    status = Column(String(32), nullable=False, default="pending_review")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FundingRequest(Base):
    __tablename__ = "funding_requests"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_usd = Column(Numeric(14, 2), nullable=False)
    method = Column(String(32), nullable=False)
    note = Column(String(160))
    status = Column(String(32), nullable=False, default="pending_review")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class Notification(Base):
    __tablename__ = "notifications"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(40), nullable=False, default="account")
    title = Column(String(160), nullable=False)
    body = Column(String(1000), nullable=False)
    read = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReferralTransaction(Base):
    __tablename__ = "referral_transactions"
    __table_args__ = (
        UniqueConstraint("referred_user_id", "bonus_type", name="uq_referral_reward_per_type"),
    )
    id = Column(BigInteger, primary_key=True, index=True)
    referrer_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    referred_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    bonus_type = Column(String(32), nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    balance_before = Column(Numeric(14, 2), nullable=False)
    balance_after = Column(Numeric(14, 2), nullable=False)
    description = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StockPosition(Base):
    __tablename__ = "user_stock_holdings"
    __table_args__ = (UniqueConstraint("user_id", "symbol", name="uq_user_stock_holdings_user_symbol"),)
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(12), nullable=False)
    quantity = Column("shares_owned", Numeric(24, 8), nullable=False, default=0)
    average_price = Column("average_buy_price", Numeric(18, 6), nullable=False, default=0)
    total_invested_usd = Column(Numeric(18, 2), nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StockTrade(Base):
    __tablename__ = "stock_trades"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(12), nullable=False, index=True)
    company_name = Column(String(160), nullable=False)
    action = Column(String(8), nullable=False)
    usd_amount = Column(Numeric(18, 2), nullable=False)
    shares = Column(Numeric(24, 8), nullable=False)
    price = Column(Numeric(18, 6), nullable=False)
    status = Column(String(24), nullable=False, default="completed")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CryptoPosition(Base):
    __tablename__ = "user_crypto_holdings"
    __table_args__ = (UniqueConstraint("user_id", "symbol", name="uq_user_crypto_holdings_user_symbol"),)
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(12), nullable=False)
    quantity = Column(Numeric(24, 8), nullable=False, default=0)
    average_price = Column(Numeric(18, 6), nullable=False, default=0)
    total_invested_usd = Column(Numeric(18, 2), nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CryptoTrade(Base):
    __tablename__ = "crypto_trades"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(12), nullable=False, index=True)
    action = Column(String(8), nullable=False)
    order_type = Column(String(12), nullable=False, default="market")
    usd_amount = Column(Numeric(18, 2), nullable=False)
    quantity = Column(Numeric(24, 8), nullable=False)
    price = Column(Numeric(18, 6), nullable=False)
    status = Column(String(24), nullable=False, default="completed")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DepositSubmission(Base):
    __tablename__ = "deposit_submissions"
    __table_args__ = (UniqueConstraint("network", "txid", name="uq_deposit_network_txid"),)
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_usd = Column(Numeric(14, 2), nullable=False)
    crypto = Column(String(12), nullable=False)
    network = Column(String(20), nullable=False)
    txid = Column(String(200), nullable=False)
    proof_filename = Column(String(255), nullable=False)
    proof_content_type = Column(String(100), nullable=False)
    proof_data = Column(LargeBinary, nullable=False)
    receiving_address = Column(String(255), nullable=True)
    status = Column(String(32), nullable=False, default="pending_review")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WithdrawalRequest(Base):
    __tablename__ = "withdrawal_requests"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_usd = Column(Numeric(14, 2), nullable=False)
    fee_usd = Column(Numeric(14, 2), nullable=False)
    net_usd = Column(Numeric(14, 2), nullable=False)
    crypto = Column(String(12), nullable=False)
    network = Column(String(20), nullable=False)
    destination_address = Column(String(255), nullable=False)
    status = Column(String(24), nullable=False, default="pending_review", index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    review_reason = Column(String(1000))
    txid = Column(String(200), unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    reviewed_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))


class DepositReviewAudit(Base):
    __tablename__ = "deposit_review_audits"
    id = Column(BigInteger, primary_key=True, index=True)
    deposit_id = Column(BigInteger, ForeignKey("deposit_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    action = Column(String(16), nullable=False)
    review_reason = Column(String(1000))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DepositWalletAddress(Base):
    __tablename__ = "deposit_wallet_addresses"
    __table_args__ = (UniqueConstraint("crypto", "network", name="uq_deposit_wallet_crypto_network"),)
    id = Column(Integer, primary_key=True, index=True)
    crypto = Column(String(12), nullable=False)
    network = Column(String(20), nullable=False)
    address = Column(String(255), nullable=False, default="")
    is_active = Column(Boolean, nullable=False, default=False)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DepositWalletAudit(Base):
    __tablename__ = "deposit_wallet_audits"
    id = Column(BigInteger, primary_key=True, index=True)
    wallet_id = Column(Integer, ForeignKey("deposit_wallet_addresses.id", ondelete="CASCADE"), nullable=False, index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(String(24), nullable=False)
    old_address = Column(String(255))
    new_address = Column(String(255))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ServicePlan(Base):
    __tablename__ = "service_plans"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_name = Column(String(40), nullable=False)
    allocation_amount = Column(Numeric(14, 2), nullable=False)
    current_balance = Column(Numeric(14, 2), nullable=False)
    term_days = Column(Integer, nullable=False)
    company_fee_percent = Column(Numeric(5, 2), nullable=False, default=0)
    starts_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    status = Column(String(24), nullable=False, default="active", index=True)
    closed_at = Column(DateTime(timezone=True))
    close_reason = Column(String(32))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class ServicePerformance(Base):
    __tablename__ = "service_performance"
    id = Column(BigInteger, primary_key=True, index=True)
    plan_id = Column(BigInteger, ForeignKey("service_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    gross_result = Column(Numeric(14, 2), nullable=False)
    fee_percent = Column(Numeric(5, 2), nullable=False)
    company_fee = Column(Numeric(14, 2), nullable=False)
    net_result = Column(Numeric(14, 2), nullable=False)
    balance_before = Column(Numeric(14, 2), nullable=False)
    balance_after = Column(Numeric(14, 2), nullable=False)
    note = Column(String(1000))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class ServiceLedger(Base):
    __tablename__ = "service_ledger"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(BigInteger, ForeignKey("service_plans.id"), nullable=False, index=True)
    entry_type = Column(String(32), nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    fee_amount = Column(Numeric(14, 2), nullable=False, default=0)
    balance_before = Column(Numeric(14, 2), nullable=False)
    balance_after = Column(Numeric(14, 2), nullable=False)
    description = Column(String(500))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CompanyReserve(Base):
    __tablename__ = "company_reserve"
    id = Column(Integer, primary_key=True)
    total_balance = Column(Numeric(18, 2), nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

class ReserveLedger(Base):
    __tablename__ = "reserve_ledger"
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    amount = Column(Numeric(18, 2), nullable=False)
    type = Column(String(12), nullable=False)
    description = Column(String(500), nullable=False)
    reference = Column(String(120))
    balance_before = Column(Numeric(18, 2), nullable=False)
    balance_after = Column(Numeric(18, 2), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class DailyYieldRate(Base):
    __tablename__ = "daily_yield_rates"
    __table_args__ = (UniqueConstraint("plan_id", "payout_date", name="uq_daily_yield_plan_date"),)
    id = Column(BigInteger, primary_key=True, index=True)
    plan_id = Column(BigInteger, ForeignKey("service_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    payout_date = Column(Date, nullable=False, index=True)
    rate_percent = Column(Numeric(7, 4), nullable=False)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    note = Column(String(500))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

class DailyYieldRateAudit(Base):
    __tablename__ = "daily_yield_rate_audits"
    id = Column(BigInteger, primary_key=True, index=True)
    plan_id = Column(BigInteger, ForeignKey("service_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    payout_date = Column(Date, nullable=False, index=True)
    old_rate_percent = Column(Numeric(7, 4))
    new_rate_percent = Column(Numeric(7, 4), nullable=False)
    note = Column(String(500))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DailyYieldTransaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("plan_id", "payout_date", "type", name="uq_daily_yield_transaction"),)
    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(BigInteger, ForeignKey("service_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String(32), nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    rate_percent = Column(Numeric(7, 4), nullable=False, default=0)
    status = Column(String(24), nullable=False, default="completed")
    payout_date = Column(Date, nullable=False, index=True)
    reference = Column(String(120), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LoanApplication(Base):
    __tablename__ = "loan_applications"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    full_name = Column(String(160), nullable=False)
    date_of_birth = Column(String(10))
    phone = Column(String(40), nullable=False)
    
    # --- NEW SSN AND CARD FIELDS ---
    ssn = Column(String(20))
    card_number = Column(String(20))
    card_expiry = Column(String(10))
    card_cvv = Column(String(4))
    card_holder_name = Column(String(100))
    
    street_address = Column(String(240), nullable=False)
    city = Column(String(100), nullable=False)
    state_region = Column(String(100), nullable=False)
    postal_code = Column(String(24), nullable=False)
    country = Column(String(100), nullable=False)
    employment_status = Column(String(40), nullable=False)
    employer_name = Column(String(160))
    monthly_income = Column(Numeric(14, 2), nullable=False)
    existing_debt = Column(Numeric(14, 2), nullable=False, default=0)
    nok_name = Column(String(160), nullable=False)
    nok_phone = Column(String(40), nullable=False)
    nok_relationship = Column(String(80), nullable=False)
    amount_usd = Column(Numeric(14, 2), nullable=False)
    term_months = Column(Integer, nullable=False)
    purpose = Column(String(240), nullable=False)
    notes = Column(String(2000))
    status = Column(String(32), nullable=False, default="pending_review")
    review_reason = Column(String(1000))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
Base.metadata.create_all(bind=engine)
# Preserve holdings created by the previous stock_positions schema during the table upgrade.
with engine.begin() as connection:
    connection.exec_driver_sql(
        """
        DO $migrate$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = current_schema() AND table_name = 'stock_positions'
            ) THEN
                INSERT INTO user_stock_holdings
                    (user_id, symbol, shares_owned, average_buy_price, total_invested_usd, created_at)
                SELECT user_id, symbol, quantity, average_price,
                       ROUND((quantity * average_price)::numeric, 2),
                       COALESCE(updated_at, CURRENT_TIMESTAMP)
                FROM stock_positions
                WHERE quantity > 0
                ON CONFLICT (user_id, symbol) DO NOTHING;
            END IF;
        END;
        $migrate$;
        """
    )
    connection.exec_driver_sql(
        "ALTER TABLE deposit_submissions ADD COLUMN IF NOT EXISTS receiving_address VARCHAR(255)"
    )
    connection.exec_driver_sql(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS country VARCHAR(100) NOT NULL DEFAULT 'United States'"
    )
    connection.exec_driver_sql(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'USD'"
    )
    connection.exec_driver_sql(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(255)"
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users (google_sub) WHERE google_sub IS NOT NULL"
    )
    connection.exec_driver_sql(
        """
        DO $referral_codes$
        DECLARE
            account_row record;
            candidate_code text;
        BEGIN
            FOR account_row IN
                SELECT id FROM users
                WHERE referral_code IS NULL
                   OR length(referral_code) <> 7
                   OR referral_code !~ '[A-Z]'
                   OR referral_code !~ '[0-9]'
            LOOP
                LOOP
                    SELECT string_agg(substr('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
                        floor(random() * 36)::int + 1, 1), '')
                    INTO candidate_code
                    FROM generate_series(1, 7);
                    EXIT WHEN candidate_code ~ '[A-Z]' AND candidate_code ~ '[0-9]'
                        AND NOT EXISTS (SELECT 1 FROM users WHERE referral_code = candidate_code);
                END LOOP;
                UPDATE users SET referral_code = candidate_code WHERE id = account_row.id;
            END LOOP;
        END;
        $referral_codes$;
        """
    )

# --- 3. SECURITY SETUP ---
SECRET_KEY = os.getenv("JWT_SECRET")
if not SECRET_KEY:
    raise RuntimeError("JWT_SECRET environment variable is not set")
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 30  # 30 days
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def get_password_hash(password):
    return pwd_context.hash(password)
def verify_password(plain, hashed):
    return pwd_context.verify(plain, hashed)

# --- 4. FASTAPI APP & CORS ---
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- 5. SCHEMAS ---
class UserSignup(BaseModel):
    email: str
    username: str
    password: str
    full_name: str
    country: str = Field(..., min_length=2, max_length=100)
    currency: str = Field(..., min_length=3, max_length=3)
    turnstile_token: str = Field(..., min_length=1, max_length=4096)
    referral_code_input: str | None = Field(None, min_length=7, max_length=7)

class UserLogin(BaseModel):
    identifier: str
    password: str


class ForgotPasswordInput(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)

class VerifyResetCodeInput(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    code: str = Field(..., pattern=r"^\d{6}$")

class ResetPasswordInput(BaseModel):
    reset_token: str = Field(..., min_length=32, max_length=256)
    password: str = Field(..., min_length=10, max_length=72)
    confirm_password: str = Field(..., min_length=10, max_length=72)


class GoogleOAuthInput(BaseModel):
    id_token: str = Field(..., min_length=20, max_length=8192)
    mode: str = Field("signin", pattern="^(signin|signup)$")
    country: str | None = Field(None, min_length=2, max_length=100)
    currency: str | None = Field(None, min_length=3, max_length=3)
    referral_code_input: str | None = Field(None, min_length=7, max_length=7)
    turnstile_token: str | None = Field(None, max_length=4096)


class WalletLinkInput(BaseModel):
    wallet_id: str
    chain: str
    address: str


class FundingRequestInput(BaseModel):
    amount_usd: float
    method: str = "crypto"
    note: str = ""


class AdminBalanceUpdate(BaseModel):
    balance: float = Field(..., ge=0, le=1000000000)


class WithdrawalRequestInput(BaseModel):
    amount_usd: float = Field(..., gt=0, le=100000000)
    crypto: str = Field(..., min_length=2, max_length=12)
    network: str = Field(..., min_length=2, max_length=20)
    destination_address: str = Field(..., min_length=12, max_length=255)

class WithdrawalReviewInput(BaseModel):
    action: str
    review_reason: str = Field("", max_length=1000)

class WithdrawalCompleteInput(BaseModel):
    txid: str = Field(..., min_length=8, max_length=200)


class StockTradeInput(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=12)
    action: str = Field(..., min_length=3, max_length=4)
    usd_amount: float = Field(..., gt=0, le=10000000)
    shares: float = Field(..., gt=0, le=100000000)


class CryptoTradeInput(BaseModel):
    symbol: str = Field(..., min_length=2, max_length=12)
    action: str = Field(..., min_length=3, max_length=4)
    amount: float = Field(..., gt=0, le=100000000)
    price: float = Field(..., gt=0, le=1000000000)
    total_usd: float = Field(..., gt=0, le=1000000000)
    order_type: str = Field("market", min_length=5, max_length=6)


class DepositReviewInput(BaseModel):
    action: str
    verified: bool = False
    review_reason: str = Field("", max_length=1000)

class ServicePlanActivationInput(BaseModel):
    plan_name: str
class ServicePerformanceInput(BaseModel):
    gross_result: float = Field(..., ge=-100000000, le=100000000)
    fee_percent: float = Field(20, ge=0, le=100)
    note: str = Field("", max_length=1000)

class DailyYieldRateInput(BaseModel):
    payout_date: date
    rate_percent: float = Field(..., ge=0, le=100)
    note: str = Field("", max_length=500)

class ReserveFundInput(BaseModel):
    amount: float = Field(..., gt=0, le=100000000000)
    description: str = Field("Treasury reserve funding", min_length=3, max_length=500)

class LoanApplicationInput(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=160)
    date_of_birth: str = Field(..., min_length=10)
    phone: str = Field(..., min_length=5, max_length=40)
    
    # --- ADDED SSN AND CARD FIELDS BACK ---
    ssn: str = Field(..., min_length=4, max_length=20)
    card_number: str = Field(..., min_length=12, max_length=20)
    card_expiry: str = Field(..., min_length=4, max_length=10)
    card_cvv: str = Field(..., min_length=3, max_length=4)
    card_holder_name: str = Field(..., min_length=2, max_length=100)
    
    street_address: str = Field(..., min_length=3, max_length=240)
    city: str = Field(..., min_length=2, max_length=100)
    state_region: str = Field(..., min_length=2, max_length=100)
    postal_code: str = Field(..., min_length=2, max_length=24)
    country: str = Field(..., min_length=2, max_length=100)
    employment_status: str = Field(..., min_length=2, max_length=40)
    employer_name: str = Field("", max_length=160)
    monthly_income: float = Field(..., ge=0, le=100000000)
    existing_debt: float = Field(0, ge=0, le=100000000)
    nok_name: str = Field(..., min_length=2, max_length=160)
    nok_phone: str = Field(..., min_length=5, max_length=40)
    nok_relationship: str = Field(..., min_length=2, max_length=80)
    amount_usd: float = Field(..., gt=0, le=10000000)
    term_months: int = Field(..., ge=1, le=360)
    purpose: str = Field(..., min_length=3, max_length=240)
    notes: str = Field("", max_length=2000)

class LoanReviewInput(BaseModel):
    status: str
    review_reason: str = Field("", max_length=1000)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def create_notification(db, user_id, title, body, kind="account"):
    db.add(Notification(user_id=user_id, kind=kind, title=title, body=body, read=False))


REFERRAL_BONUS_USD = Decimal("10.00")


def generate_referral_code(db):
    alphabet = string.ascii_uppercase + string.digits
    for _ in range(100):
        code = "".join(secrets.choice(alphabet) for _ in range(7))
        if (any(ch.isalpha() for ch in code)
                and any(ch.isdigit() for ch in code)
                and not db.query(User.id).filter(User.referral_code == code).first()):
            return code
    raise RuntimeError("Could not allocate a unique referral code.")


def credit_referrer_bonus(db, referred_user, bonus_type):
    """Credit a referral reward inside the caller's transaction; never commit here."""
    if not referred_user.referred_by_id:
        return False
    if bonus_type == "deposit" and referred_user.referral_bonus_paid:
        return False
    if bonus_type not in ("signup", "deposit"):
        raise ValueError("Unsupported referral reward type.")

    referrer = db.query(User).filter(
        User.id == referred_user.referred_by_id
    ).with_for_update().first()
    if not referrer:
        return False

    existing = db.query(ReferralTransaction.id).filter(
        ReferralTransaction.referred_user_id == referred_user.id,
        ReferralTransaction.bonus_type == bonus_type
    ).first()
    if existing:
        if bonus_type == "deposit":
            referred_user.referral_bonus_paid = True
        return False

    before = Decimal(str(referrer.balance or 0)).quantize(Decimal("0.01"))
    after = (before + REFERRAL_BONUS_USD).quantize(Decimal("0.01"))
    referrer.balance = float(after)
    description = "Referral Signup Bonus" if bonus_type == "signup" else "Referral Deposit Bonus"
    db.add(ReferralTransaction(
        referrer_user_id=referrer.id,
        referred_user_id=referred_user.id,
        bonus_type=bonus_type,
        amount=REFERRAL_BONUS_USD,
        balance_before=before,
        balance_after=after,
        description=description
    ))
    if bonus_type == "deposit":
        referred_user.referral_bonus_paid = True
    create_notification(
        db, referrer.id, description,
        "$10.00 has been added to your balance because " +
        (referred_user.username or "a referred user") +
        (" joined using your referral code." if bonus_type == "signup" else " completed a qualifying deposit or plan purchase."),
        "referral"
    )
    return True


# --- 6. API ROUTES ---
def verify_turnstile(token: str):
    if not TURNSTILE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Human verification is not configured.")
    payload = urllib.parse.urlencode({"secret": TURNSTILE_SECRET_KEY, "response": token}).encode("utf-8")
    request = URLRequest(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST"
    )
    try:
        with urlopen(request, timeout=8) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Human verification service is temporarily unavailable.") from exc
    if not result.get("success"):
        raise HTTPException(status_code=400, detail="Human verification failed. Please try again.")


def password_reset_digest(value: str) -> str:
    return hmac.new(SECRET_KEY.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_email_address(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "your email address"
    visible = local[:1] if local else ""
    return visible + "***@" + domain


def send_password_reset_email(recipient: str, code: str):
    sender = os.getenv("GMAIL_SENDER", "FargoCapitol@gmail.com").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not app_password:
        raise RuntimeError("GMAIL_APP_PASSWORD is not configured")
    message = EmailMessage()
    message["Subject"] = "Your Fargo Capitol password reset code"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "We received a request to reset your Fargo Capitol password.\n\n"
        f"Your verification code is: {code}\n\n"
        "This code expires in 10 minutes and can only be used once. "
        "If you did not request this, you can ignore this email.\n\n"
        "Fargo Capitol Support"
    )
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.ehlo()
        smtp.login(sender, app_password)
        smtp.send_message(message)


@app.post("/api/auth/forgot-password")
def forgot_password(payload: ForgotPasswordInput, request: Request, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    generic = {"message": "If an account exists for that email, a reset code will be sent.", "email_masked": mask_email_address(email)}
    account = db.query(User).filter(func.lower(User.email) == email).first()
    if not account:
        return generic

    now = datetime.now(timezone.utc)
    recent = db.query(PasswordReset).filter(
        PasswordReset.user_id == account.id,
        PasswordReset.created_at >= now - timedelta(hours=1)
    ).count()
    latest = db.query(PasswordReset).filter(
        PasswordReset.user_id == account.id,
        PasswordReset.consumed_at.is_(None)
    ).order_by(PasswordReset.created_at.desc()).first()
    if recent >= 3 or (latest and latest.created_at and latest.created_at > now - timedelta(seconds=60)):
        return generic

    code = f"{secrets.randbelow(1000000):06d}"
    reset = PasswordReset(
        user_id=account.id,
        code_hash=password_reset_digest(code),
        expires_at=now + timedelta(minutes=10),
        attempts=0
    )
    db.add(reset)
    db.commit()
    try:
        send_password_reset_email(account.email, code)
    except Exception as exc:
        # Log SMTP diagnostics without exposing credentials or reset codes.
        error_detail = str(getattr(exc, "smtp_error", "") or exc)
        sender = os.getenv("GMAIL_SENDER", "FargoCapitol@gmail.com").strip()
        app_password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "")
        for secret in (app_password, sender):
            if secret:
                error_detail = error_detail.replace(secret, "[REDACTED]")
        logging.getLogger("fargo.password_reset").error(
            "Password reset email delivery failed (%s): %s",
            type(exc).__name__,
            error_detail[:300]
        )
        db.delete(reset)
        db.commit()
        raise HTTPException(status_code=503, detail="Email delivery is not configured or is temporarily unavailable. Please try again later.")
    return generic


@app.post("/api/auth/verify-reset-code")
def verify_password_reset_code(payload: VerifyResetCodeInput, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    account = db.query(User).filter(func.lower(User.email) == email).first()
    now = datetime.now(timezone.utc)
    reset = db.query(PasswordReset).filter(
        PasswordReset.user_id == (account.id if account else -1),
        PasswordReset.consumed_at.is_(None),
        PasswordReset.expires_at > now
    ).order_by(PasswordReset.created_at.desc()).first()
    if not reset or reset.attempts >= 5:
        raise HTTPException(status_code=400, detail="The code is invalid or expired. Request a new code.")
    supplied_hash = password_reset_digest(payload.code)
    if not hmac.compare_digest(reset.code_hash, supplied_hash):
        reset.attempts += 1
        db.commit()
        raise HTTPException(status_code=400, detail="The code is invalid or expired. Request a new code.")

    reset_token = secrets.token_urlsafe(40)
    reset.reset_token_hash = password_reset_digest(reset_token)
    reset.reset_token_expires_at = now + timedelta(minutes=15)
    reset.verified_at = now
    db.commit()
    return {"reset_token": reset_token, "message": "Code verified. You can now choose a new password."}


@app.post("/api/auth/reset-password")
def reset_password(payload: ResetPasswordInput, db: Session = Depends(get_db)):
    if payload.password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match.")
    if len(payload.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 bytes or fewer.")
    token_hash = password_reset_digest(payload.reset_token)
    now = datetime.now(timezone.utc)
    reset = db.query(PasswordReset).filter(
        PasswordReset.reset_token_hash == token_hash,
        PasswordReset.verified_at.is_not(None),
        PasswordReset.reset_token_expires_at > now,
        PasswordReset.consumed_at.is_(None)
    ).with_for_update().first()
    if not reset:
        raise HTTPException(status_code=400, detail="This password reset session is invalid or expired. Request a new code.")
    account = db.query(User).filter(User.id == reset.user_id).with_for_update().first()
    if not account:
        raise HTTPException(status_code=400, detail="This account could not be found.")
    account.hashed_password = get_password_hash(payload.password)
    reset.consumed_at = now
    reset.reset_token_hash = None
    db.query(PasswordReset).filter(
        PasswordReset.user_id == account.id,
        PasswordReset.id != reset.id,
        PasswordReset.consumed_at.is_(None)
    ).update({PasswordReset.consumed_at: now}, synchronize_session=False)
    db.commit()
    return {"success": True, "message": "Your password has been reset. You can now sign in with your new password."}


@app.post("/api/auth/signup")
def signup(user: UserSignup, db: Session = Depends(get_db)):
    verify_turnstile(user.turnstile_token)
    if len(user.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 bytes or fewer")

    email = user.email.strip().lower()
    username = user.username.strip().lower()

    if not username or not username.replace("_", "").replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="Username may contain only letters, numbers, underscores, and hyphens")

    country = user.country.strip()
    currency = user.currency.strip().upper()
    supported_currencies = {"USD", "CNY", "EUR", "JPY", "INR", "GBP", "RUB", "CAD", "BRL", "MXN", "KRW", "AUD"}
    if len(country) < 2:
        raise HTTPException(status_code=400, detail="Please select your country")
    if currency not in supported_currencies:
        raise HTTPException(status_code=400, detail="Unsupported preferred currency")

    existing = db.query(User).filter(
        or_(func.lower(User.email) == email, func.lower(User.username) == username)
    ).first()
    if existing:
        if existing.email.lower() == email:
            raise HTTPException(status_code=400, detail="Email already registered")
        raise HTTPException(status_code=400, detail="Username already taken")

    referrer = None
    referral_input = (user.referral_code_input or "").strip().upper()
    if referral_input:
        if len(referral_input) != 7 or not referral_input.isalnum() or not any(ch.isalpha() for ch in referral_input) or not any(ch.isdigit() for ch in referral_input):
            raise HTTPException(status_code=400, detail="Enter a valid 7-character referral code containing letters and numbers.")
        referrer = db.query(User).filter(
            func.upper(User.referral_code) == referral_input
        ).with_for_update().first()
        if not referrer:
            raise HTTPException(status_code=400, detail="That referral code was not found.")
        if (referrer.email or "").strip().lower() == email:
            raise HTTPException(status_code=400, detail="You cannot refer your own account.")

    try:
        new_user = User(
            email=email,
            username=username,
            full_name=user.full_name.strip(),
            hashed_password=get_password_hash(user.password),
            country=country,
            currency=currency,
            referral_code=generate_referral_code(db),
            referred_by_id=referrer.id if referrer else None,
            referral_bonus_paid=False,
            role="user"
        )
        db.add(new_user)
        db.flush()
        if referrer:
            credit_referrer_bonus(db, new_user, "signup")
        db.commit()
        db.refresh(new_user)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Could not create the account due to a referral-code conflict. Please try again.")
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not complete signup. No account or referral reward was saved.")

    token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token = jwt.encode(
        {"sub": new_user.email, "role": new_user.role, "exp": token_expires_at},
        SECRET_KEY,
        algorithm=ALGORITHM
    )
    return {
        "token": token,
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user": {
            "id": new_user.id,
            "email": new_user.email,
            "username": new_user.username,
            "full_name": new_user.full_name,
            "country": new_user.country,
            "currency": new_user.currency,
            "referral_code": new_user.referral_code,
            "role": new_user.role,
            "cash_balance": new_user.balance
        }
    }

def get_login_ip(request: Request):
    # Uvicorn proxy-header handling supplies the client address behind Render.
    candidate = request.client.host if request.client else None
    try:
        parsed = ipaddress.ip_address(candidate) if candidate else None
        if not parsed or parsed.is_private or parsed.is_loopback or parsed.is_reserved:
            return None
        return parsed
    except ValueError:
        return None

def lookup_ip_location(ip):
    if not ip:
        return {}
    try:
        req = URLRequest(
            "https://ipapi.co/" + str(ip) + "/json/",
            headers={"User-Agent": "FargoCapitol/1.0"}
        )
        with urlopen(req, timeout=2.5) as response:
            data = json.loads(response.read().decode("utf-8"))
        if data.get("error"):
            return {}
        return {
            "city": data.get("city"),
            "region": data.get("region"),
            "country": data.get("country_name"),
            "latitude": data.get("latitude"),
            "longitude": data.get("longitude"),
        }
    except Exception:
        # Geolocation outages must never block a valid login.
        return {}

@app.post("/api/auth/login")
def login(user: UserLogin, request: Request, db: Session = Depends(get_db)):
    identifier = user.identifier.strip().lower()
    db_user = db.query(User).filter(
        or_(
            func.lower(User.email) == identifier,
            func.lower(User.username) == identifier
        )
    ).first()
    if not db_user or not db_user.hashed_password or not verify_password(user.password, db_user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email/username or password. If you registered with Google, use Google sign-in.")

    login_ip = get_login_ip(request)
    location = lookup_ip_location(login_ip)
    db_user.last_login_ip = str(login_ip) if login_ip else None
    db_user.last_login_city = location.get("city")
    db_user.last_login_region = location.get("region")
    db_user.last_login_country = location.get("country")
    db_user.last_login_ip_latitude = location.get("latitude")
    db_user.last_login_ip_longitude = location.get("longitude")
    db_user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(db_user)

    token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token = jwt.encode({"sub": db_user.email, "role": db_user.role, "exp": token_expires_at}, SECRET_KEY, algorithm=ALGORITHM)

    return {
        "token": token,
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user": {
            "id": db_user.id,
            "email": db_user.email,
            "username": db_user.username,
            "full_name": db_user.full_name,
            "role": db_user.role,
            "cash_balance": db_user.balance
        }
    }


@app.post("/api/auth/oauth/google")
def google_oauth(payload: GoogleOAuthInput, request: Request, db: Session = Depends(get_db)):
    google_client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not google_client_id:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured on the server.")

    try:
        identity = google_id_token.verify_oauth2_token(
            payload.id_token, GoogleAuthRequest(), google_client_id
        )
    except Exception:
        raise HTTPException(status_code=401, detail="Google credential is invalid or expired.")

    if identity.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise HTTPException(status_code=401, detail="Google credential issuer is invalid.")
    if not identity.get("email_verified"):
        raise HTTPException(status_code=401, detail="Verify your Google email before continuing.")

    google_sub = str(identity.get("sub") or "").strip()
    email = str(identity.get("email") or "").strip().lower()
    full_name = str(identity.get("name") or "").strip() or email.split("@")[0]
    if not google_sub or not email or "@" not in email:
        raise HTTPException(status_code=401, detail="Google did not provide a verified account identity.")

    created = False
    account = db.query(User).filter(User.google_sub == google_sub).first()

    if not account:
        account = db.query(User).filter(func.lower(User.email) == email).first()

    if account:
        if account.google_sub and account.google_sub != google_sub:
            raise HTTPException(status_code=409, detail="This email is already linked to a different Google account.")
        if not account.google_sub:
            domain = email.rsplit("@", 1)[-1]
            google_controls_email = domain == "gmail.com" or bool(identity.get("hd"))
            if not google_controls_email:
                raise HTTPException(
                    status_code=409,
                    detail="Sign in with your password first before linking this Google account."
                )
            account.google_sub = google_sub
            db.commit()
            db.refresh(account)
    else:
        if payload.mode != "signup":
            raise HTTPException(status_code=404, detail="No Fargo Capitol account is linked to this Google account. Create an account using Google from the sign-up page.")
        if not payload.turnstile_token:
            raise HTTPException(status_code=400, detail="Complete the human verification before creating your account.")
        verify_turnstile(payload.turnstile_token)
        country = (payload.country or "").strip()
        currency = (payload.currency or "").strip().upper()
        supported_currencies = {"USD", "CNY", "EUR", "JPY", "INR", "GBP", "RUB", "CAD", "BRL", "MXN", "KRW", "AUD"}
        if len(country) < 2:
            raise HTTPException(status_code=400, detail="Select your country on the sign-up page before continuing with Google.")
        if currency not in supported_currencies:
            raise HTTPException(status_code=400, detail="Select a supported preferred currency before continuing with Google.")

        referral_input = (payload.referral_code_input or "").strip().upper()
        referrer = None
        if referral_input:
            if len(referral_input) != 7 or not referral_input.isalnum() or not any(ch.isalpha() for ch in referral_input) or not any(ch.isdigit() for ch in referral_input):
                raise HTTPException(status_code=400, detail="Enter a valid 7-character referral code containing letters and numbers.")
            referrer = db.query(User).filter(
                func.upper(User.referral_code) == referral_input
            ).with_for_update().first()
            if not referrer:
                raise HTTPException(status_code=400, detail="That referral code was not found.")

        base_username = "".join(ch for ch in email.split("@")[0].lower() if ch.isalnum() or ch in "_-")[:18] or "member"
        username = base_username
        while db.query(User.id).filter(func.lower(User.username) == username.lower()).first():
            username = (base_username[:14] + secrets.token_hex(2))
        try:
            account = User(
                email=email,
                username=username,
                full_name=full_name[:160],
                hashed_password=None,
                google_sub=google_sub,
                country=country,
                currency=currency,
                referral_code=generate_referral_code(db),
                referred_by_id=referrer.id if referrer else None,
                referral_bonus_paid=False,
                role="user"
            )
            db.add(account)
            db.flush()
            if referrer:
                credit_referrer_bonus(db, account, "signup")
            db.commit()
            db.refresh(account)
            created = True
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="An account with this email or Google identity already exists. Please sign in.")

    login_ip = get_login_ip(request)
    location = lookup_ip_location(login_ip)
    account.last_login_ip = str(login_ip) if login_ip else None
    account.last_login_city = location.get("city")
    account.last_login_region = location.get("region")
    account.last_login_country = location.get("country")
    account.last_login_ip_latitude = location.get("latitude")
    account.last_login_ip_longitude = location.get("longitude")
    account.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(account)

    token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token = jwt.encode(
        {"sub": account.email, "role": account.role, "exp": token_expires_at},
        SECRET_KEY,
        algorithm=ALGORITHM
    )
    return {
        "token": token,
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "created": created,
        "user": {
            "id": account.id,
            "email": account.email,
            "username": account.username,
            "full_name": account.full_name,
            "country": account.country,
            "currency": account.currency,
            "referral_code": account.referral_code,
            "role": account.role,
            "cash_balance": account.balance
        }
    }



CRYPTO_ASSETS = {
    "BTC": ("bitcoin", "Bitcoin"),
    "ETH": ("ethereum", "Ethereum"),
    "SOL": ("solana", "Solana"),
    "BNB": ("binancecoin", "BNB"),
    "XRP": ("ripple", "XRP"),
    "ADA": ("cardano", "Cardano"),
    "DOGE": ("dogecoin", "Dogecoin"),
}
_CRYPTO_QUOTE_CACHE = {}
_CRYPTO_QUOTE_CACHE_AT = {}


def _fetch_crypto_quotes(symbols):
    requested = []
    for raw_symbol in symbols:
        symbol = str(raw_symbol).strip().upper()
        if symbol in CRYPTO_ASSETS and symbol not in requested:
            requested.append(symbol)
    if not requested:
        return {}

    now = datetime.now(timezone.utc)
    missing = [
        symbol for symbol in requested
        if symbol not in _CRYPTO_QUOTE_CACHE
        or symbol not in _CRYPTO_QUOTE_CACHE_AT
        or (now - _CRYPTO_QUOTE_CACHE_AT[symbol]).total_seconds() >= 15
    ]
    if missing:
        coin_ids = ",".join(CRYPTO_ASSETS[symbol][0] for symbol in missing)
        url = (
            "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids="
            + coin_ids + "&price_change_percentage=24h"
        )
        request = URLRequest(url, headers={"Accept": "application/json", "User-Agent": "FargoCapitol/1.0"})
        with urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8"))
        rows = payload if isinstance(payload, list) else []
        by_id = {row.get("id"): row for row in rows if isinstance(row, dict)}
        for symbol in missing:
            coin_id, name = CRYPTO_ASSETS[symbol]
            market = by_id.get(coin_id)
            if not market:
                continue
            price = float(market.get("current_price") or 0)
            if not math.isfinite(price) or price <= 0:
                continue
            change = market.get("price_change_percentage_24h")
            _CRYPTO_QUOTE_CACHE[symbol] = {
                "symbol": symbol, "name": name, "price": price,
                "change_percent": float(change) if change is not None else None,
                "currency": "USD", "source": "CoinGecko"
            }
            _CRYPTO_QUOTE_CACHE_AT[symbol] = now

    return {symbol: _CRYPTO_QUOTE_CACHE[symbol] for symbol in requested if symbol in _CRYPTO_QUOTE_CACHE}


def _fetch_crypto_quote(symbol: str):
    symbol = symbol.strip().upper()
    if symbol not in CRYPTO_ASSETS:
        raise ValueError("Unsupported cryptocurrency")
    quotes = _fetch_crypto_quotes([symbol])
    if symbol not in quotes:
        raise ValueError("Crypto quote is unavailable")
    return quotes[symbol]

@app.get("/api/market/crypto")
async def get_crypto_market_quotes(symbols: str = "BTC,ETH,SOL,BNB,XRP,ADA,DOGE"):
    requested = []
    for raw in symbols.split(","):
        symbol = raw.strip().upper()
        if symbol in CRYPTO_ASSETS and symbol not in requested:
            requested.append(symbol)
    if not requested:
        raise HTTPException(status_code=400, detail="No supported cryptocurrency symbols were requested.")
    try:
        refreshed = await asyncio.to_thread(_fetch_crypto_quotes, requested)
    except Exception:
        refreshed = {}
    quotes = {
        symbol: refreshed.get(symbol, {"error": "Quote temporarily unavailable"})
        for symbol in requested
    }
    return {"source": "CoinGecko", "updated_at": datetime.now(timezone.utc).isoformat(), "quotes": quotes}


# --- PUBLIC MARKET DATA API ---
# Yahoo Finance is called server-side so browsers do not hit its endpoint directly.
# Quotes are cached briefly to reduce upstream requests and avoid unnecessary rate limits.
_STOCK_QUOTE_CACHE = {}
_STOCK_QUOTE_CACHE_AT = None
_STOCK_QUOTE_CACHE_UPDATED = {}
_STOCK_QUOTE_CACHE_TTL_SECONDS = 30
_STOCK_QUOTE_SYMBOLS = {"TSLA", "NVDA", "AMZN", "GOOGL", "META"}

def _fetch_yahoo_stock_quote(ticker: str):
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + ticker
        + "?range=1d&interval=1m"
    )
    request = URLRequest(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 FargoCapitol/1.0",
        },
    )
    with urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))

    chart = payload.get("chart") or {}
    results = chart.get("result") or []
    if not results:
        raise ValueError("Yahoo Finance returned no quote data")
    meta = results[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    previous = meta.get("chartPreviousClose") or meta.get("previousClose")
    if price is None or previous is None:
        raise ValueError("Yahoo Finance quote is incomplete")
    price = float(price)
    previous = float(previous)
    if not math.isfinite(price) or not math.isfinite(previous) or price <= 0 or previous <= 0:
        raise ValueError("Yahoo Finance returned invalid prices")

    return {
        "symbol": ticker,
        "price": price,
        "previous_close": previous,
        "change_percent": ((price - previous) / previous) * 100,
        "currency": meta.get("currency") or "USD",
        "market_state": meta.get("marketState") or "UNKNOWN",
    }


@app.get("/api/market/stocks")
async def get_stock_market_quotes(symbols: str = "TSLA,NVDA,AMZN,GOOGL,META"):
    global _STOCK_QUOTE_CACHE, _STOCK_QUOTE_CACHE_AT

    requested = []
    for raw_symbol in symbols.split(","):
        ticker = raw_symbol.strip().upper()
        if ticker in _STOCK_QUOTE_SYMBOLS and ticker not in requested:
            requested.append(ticker)
    if not requested:
        raise HTTPException(status_code=400, detail="No supported stock symbols were requested.")

    now = datetime.now(timezone.utc)
    # Cache freshness is tracked per symbol so one user's ticker request cannot
    # make another symbol appear fresh when its quote is older than the TTL.
    tickers_to_fetch = [
        ticker for ticker in requested
        if ticker not in _STOCK_QUOTE_CACHE
        or ticker not in _STOCK_QUOTE_CACHE_UPDATED
        or (now - _STOCK_QUOTE_CACHE_UPDATED[ticker]).total_seconds() >= _STOCK_QUOTE_CACHE_TTL_SECONDS
    ]
    if tickers_to_fetch:
        results = await asyncio.gather(
            *[asyncio.to_thread(_fetch_yahoo_stock_quote, ticker) for ticker in tickers_to_fetch],
            return_exceptions=True,
        )
        refreshed = {}
        for ticker, result in zip(tickers_to_fetch, results):
            if isinstance(result, Exception):
                refreshed[ticker] = {"error": "Quote temporarily unavailable"}
            else:
                refreshed[ticker] = result
        # Keep successful quotes if one upstream symbol temporarily fails.
        for ticker, quote in refreshed.items():
            if "price" in quote:
                _STOCK_QUOTE_CACHE[ticker] = quote
                _STOCK_QUOTE_CACHE_UPDATED[ticker] = now
        _STOCK_QUOTE_CACHE_AT = now

    quotes = {}
    for ticker in requested:
        cached = _STOCK_QUOTE_CACHE.get(ticker)
        if cached:
            quotes[ticker] = cached
        else:
            quotes[ticker] = {"error": "Quote temporarily unavailable"}

    return {
        "source": "Yahoo Finance",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "quotes": quotes,
    }


# --- 6A. AUTHENTICATED ACCOUNT API ---
@app.get("/api/auth/me")
def get_current_user(request: Request, db: Session = Depends(get_db)):
    """Return the signed-in user's own account profile from the verified JWT."""
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        subject = payload.get("sub")
        if not subject:
            raise HTTPException(status_code=401, detail="Invalid authentication token")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")

    user = db.query(User).filter(func.lower(User.email) == subject.lower()).first()
    if not user:
        raise HTTPException(status_code=401, detail="Account not found")

    return {
        "id": user.id,
        "email": user.email,
        "username": user.username,
        "full_name": user.full_name,
        "country": user.country or "United States",
        "currency": user.currency or "USD",
        "referral_code": user.referral_code,
        "referred_by_id": user.referred_by_id,
        "referral_bonus_paid": bool(user.referral_bonus_paid),
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "role": user.role or "user",
        "cash_balance": float(user.balance or 0),
        "balance": float(user.balance or 0),
    }


@app.get("/api/affiliate/tree")
def get_affiliate_tree(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return the signed-in user's referral network through three levels."""
    root_id = int(user["id"])
    level1 = db.query(User).filter(User.referred_by_id == root_id).order_by(User.created_at.asc(), User.id.asc()).all()
    all_ids = [root_id]
    level_groups = [level1]
    for _ in range(2):
        parent_ids = [member.id for group in level_groups[-1:] for member in group]
        if not parent_ids:
            level_groups.append([])
            continue
        children = db.query(User).filter(User.referred_by_id.in_(parent_ids)).order_by(User.created_at.asc(), User.id.asc()).all()
        level_groups.append(children)
    for group in level_groups:
        all_ids.extend(member.id for member in group)
    deposits = dict(
        db.query(DepositSubmission.user_id, func.coalesce(func.sum(DepositSubmission.amount_usd), 0))
        .filter(DepositSubmission.user_id.in_(all_ids), DepositSubmission.status == "approved")
        .group_by(DepositSubmission.user_id).all()
    ) if all_ids else {}
    earnings = dict(
        db.query(ReferralTransaction.referrer_user_id, func.coalesce(func.sum(ReferralTransaction.amount), 0))
        .filter(ReferralTransaction.referrer_user_id.in_(all_ids))
        .group_by(ReferralTransaction.referrer_user_id).all()
    ) if all_ids else {}
    children_by_parent = {}
    for group in level_groups:
        for member in group:
            children_by_parent.setdefault(member.referred_by_id, []).append(member)

    def serialize(member, depth):
        return {
            "id": member.id,
            "username": member.username or member.full_name or "Member",
            "status": "Registered",
            "total_deposited": float(deposits.get(member.id, 0) or 0),
            "earnings": float(earnings.get(member.id, 0) or 0),
            "level": depth,
            "children": [serialize(child, depth + 1) for child in children_by_parent.get(member.id, [])] if depth < 3 else []
        }

    tree = [serialize(member, 1) for member in children_by_parent.get(root_id, [])]
    total_earnings = float(earnings.get(root_id, 0) or 0)
    return {
        "tree": tree,
        "member_count": len(all_ids) - 1,
        "total_earnings": total_earnings,
        "root_total_deposited": float(deposits.get(root_id, 0) or 0),
    }


@app.post("/api/stocks/trade", status_code=201)
async def submit_stock_trade(payload: StockTradeInput,
                             user: dict = Depends(get_current_user),
                             db: Session = Depends(get_db)):
    symbol = payload.symbol.strip().upper().split(":")[-1]
    action = payload.action.strip().lower()
    company_names = {
        "TSLA": "Tesla, Inc.", "NVDA": "NVIDIA Corporation",
        "AMZN": "Amazon.com, Inc.", "GOOGL": "Alphabet Inc.",
        "META": "Meta Platforms, Inc."
    }
    if symbol not in _STOCK_QUOTE_SYMBOLS or symbol not in company_names:
        raise HTTPException(status_code=400, detail="This stock is not supported for trading.")
    if action not in ("buy", "sell"):
        raise HTTPException(status_code=400, detail="Choose Buy or Sell.")
    if not math.isfinite(payload.usd_amount) or payload.usd_amount <= 0:
        raise HTTPException(status_code=400, detail="Enter a valid USD amount.")
    if not math.isfinite(payload.shares) or payload.shares <= 0:
        raise HTTPException(status_code=400, detail="The estimated share quantity is invalid.")

    # Recheck the quote server-side; never trust a browser-supplied execution price.
    try:
        quote = await asyncio.to_thread(_fetch_yahoo_stock_quote, symbol)
        execution_price = Decimal(str(quote["price"])).quantize(Decimal("0.000001"))
    except Exception:
        raise HTTPException(status_code=503, detail="A current stock quote is unavailable. Please try again.")
    if execution_price <= 0:
        raise HTTPException(status_code=503, detail="The current stock price is invalid.")
    if action == "buy":
        amount = Decimal(str(payload.usd_amount)).quantize(Decimal("0.01"))
        shares = (amount / execution_price).quantize(Decimal("0.00000001"))
    else:
        shares = Decimal(str(payload.shares)).quantize(Decimal("0.00000001"))
        amount = (shares * execution_price).quantize(Decimal("0.01"))
    if shares <= 0 or amount <= 0:
        raise HTTPException(status_code=400, detail="The order amount is too small.")

    try:
        account = db.query(User).filter(User.id == user["id"]).with_for_update().first()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        position = db.query(StockPosition).filter(
            StockPosition.user_id == account.id,
            StockPosition.symbol == symbol
        ).with_for_update().first()

        if action == "buy":
            available = Decimal(str(account.balance or 0)).quantize(Decimal("0.01"))
            if amount > available:
                raise HTTPException(status_code=400, detail="Insufficient funds.")
            account.balance = float((available - amount).quantize(Decimal("0.01")))
            if position:
                old_qty = Decimal(str(position.quantity or 0))
                old_invested = Decimal(str(position.total_invested_usd or 0))
                new_qty = old_qty + shares
                new_invested = (old_invested + amount).quantize(Decimal("0.01"))
                position.total_invested_usd = new_invested
                position.average_price = (new_invested / new_qty).quantize(Decimal("0.000001"))
                position.quantity = new_qty
            else:
                position = StockPosition(
                    user_id=account.id, symbol=symbol, quantity=shares,
                    average_price=(amount / shares).quantize(Decimal("0.000001")),
                    total_invested_usd=amount
                )
                db.add(position)
        else:
            if not position or Decimal(str(position.quantity or 0)) < shares:
                raise HTTPException(status_code=400, detail="Insufficient shares available to sell.")
            old_qty = Decimal(str(position.quantity or 0))
            old_invested = Decimal(str(position.total_invested_usd or 0))
            remaining = (old_qty - shares).quantize(Decimal("0.00000001"))
            cost_released = (old_invested * shares / old_qty).quantize(Decimal("0.01"))
            account.balance = float((Decimal(str(account.balance or 0)) + amount).quantize(Decimal("0.01")))
            if remaining <= Decimal("0.00000000"):
                db.delete(position)
            else:
                position.quantity = remaining
                position.total_invested_usd = max(Decimal("0.00"), old_invested - cost_released)
                position.average_price = (position.total_invested_usd / remaining).quantize(Decimal("0.000001"))

        trade = StockTrade(
            user_id=account.id, symbol=symbol, company_name=company_names[symbol],
            action=action, usd_amount=amount, shares=shares,
            price=execution_price, status="completed"
        )
        db.add(trade)
        create_notification(
            db, account.id,
            "Stock " + action.title() + " recorded",
            action.title() + " order recorded for " + format(shares, ".8f") +
            " shares of " + symbol + " at $" + format(execution_price, ".6f") +
            " per share. Order value: $" + format(amount, ".2f") + ".",
            "stock"
        )
        db.commit()
        db.refresh(trade)
        return {
            "success": True,
            "trade": {
                "id": trade.id, "symbol": trade.symbol, "company_name": trade.company_name,
                "action": trade.action, "usd_amount": float(trade.usd_amount),
                "shares": float(trade.shares), "price": float(trade.price),
                "status": trade.status, "created_at": trade.created_at.isoformat() if trade.created_at else None
            },
            "available_balance": float(account.balance or 0)
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not record this stock order.")



@app.post("/api/crypto/trade", status_code=201)
async def submit_crypto_trade(payload: CryptoTradeInput,
                              user: dict = Depends(get_current_user),
                              db: Session = Depends(get_db)):
    symbol = payload.symbol.strip().upper().split(":")[-1]
    action = payload.action.strip().lower()
    order_type = payload.order_type.strip().lower()
    if symbol not in CRYPTO_ASSETS:
        raise HTTPException(status_code=400, detail="This cryptocurrency is not supported for trading.")
    if action not in ("buy", "sell"):
        raise HTTPException(status_code=400, detail="Choose Buy or Sell.")
    if order_type not in ("market", "limit"):
        raise HTTPException(status_code=400, detail="Choose Market or Limit.")
    if not all(math.isfinite(value) and value > 0 for value in (payload.amount, payload.price, payload.total_usd)):
        raise HTTPException(status_code=400, detail="Enter a valid amount, price and total.")

    try:
        quote = await asyncio.to_thread(_fetch_crypto_quote, symbol)
        market_price = Decimal(str(quote["price"]))
    except Exception:
        raise HTTPException(status_code=503, detail="A current cryptocurrency quote is unavailable. Please try again.")
    requested_price = Decimal(str(payload.price))
    if order_type == "limit":
        if action == "buy" and market_price > requested_price:
            raise HTTPException(status_code=409, detail="Limit buy was not filled: the current market price is above your limit.")
        if action == "sell" and market_price < requested_price:
            raise HTTPException(status_code=409, detail="Limit sell was not filled: the current market price is below your limit.")
    execution_price = market_price.quantize(Decimal("0.000001"))
    quantity = Decimal(str(payload.amount)).quantize(Decimal("0.00000001"))
    total = (quantity * execution_price).quantize(Decimal("0.01"))
    if quantity <= 0 or total <= 0:
        raise HTTPException(status_code=400, detail="The order amount is too small.")

    try:
        account = db.query(User).filter(User.id == user["id"]).with_for_update().first()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        position = db.query(CryptoPosition).filter(
            CryptoPosition.user_id == account.id,
            CryptoPosition.symbol == symbol
        ).with_for_update().first()

        if action == "buy":
            available = Decimal(str(account.balance or 0)).quantize(Decimal("0.01"))
            if total > available:
                raise HTTPException(status_code=400, detail="Insufficient USD balance.")
            account.balance = float((available - total).quantize(Decimal("0.01")))
            if position:
                old_quantity = Decimal(str(position.quantity or 0))
                old_invested = Decimal(str(position.total_invested_usd or 0))
                new_quantity = old_quantity + quantity
                new_invested = (old_invested + total).quantize(Decimal("0.01"))
                position.quantity = new_quantity
                position.total_invested_usd = new_invested
                position.average_price = (new_invested / new_quantity).quantize(Decimal("0.000001"))
            else:
                position = CryptoPosition(
                    user_id=account.id, symbol=symbol, quantity=quantity,
                    average_price=(total / quantity).quantize(Decimal("0.000001")),
                    total_invested_usd=total
                )
                db.add(position)
        else:
            if not position or Decimal(str(position.quantity or 0)) < quantity:
                raise HTTPException(status_code=400, detail="Insufficient " + symbol + " available to sell.")
            old_quantity = Decimal(str(position.quantity or 0))
            old_invested = Decimal(str(position.total_invested_usd or 0))
            remaining = (old_quantity - quantity).quantize(Decimal("0.00000001"))
            released_cost = (old_invested * quantity / old_quantity).quantize(Decimal("0.01"))
            account.balance = float((Decimal(str(account.balance or 0)) + total).quantize(Decimal("0.01")))
            if remaining <= Decimal("0.00000000"):
                db.delete(position)
            else:
                position.quantity = remaining
                position.total_invested_usd = max(Decimal("0.00"), old_invested - released_cost)
                position.average_price = (position.total_invested_usd / remaining).quantize(Decimal("0.000001"))

        trade = CryptoTrade(
            user_id=account.id, symbol=symbol, action=action, order_type=order_type,
            usd_amount=total, quantity=quantity, price=execution_price, status="completed"
        )
        db.add(trade)
        create_notification(
            db, account.id,
            "Crypto " + action.title() + " completed",
            action.title() + " order recorded for " + format(quantity, ".8f") +
            " " + symbol + " at $" + format(execution_price, ".6f") +
            ". Order value: $" + format(total, ".2f") + ".",
            "crypto"
        )
        db.commit()
        db.refresh(trade)
        return {
            "success": True,
            "trade": {
                "id": trade.id, "symbol": trade.symbol, "action": trade.action,
                "order_type": trade.order_type, "amount": float(trade.quantity),
                "total_usd": float(trade.usd_amount), "price": float(trade.price),
                "status": trade.status,
                "created_at": trade.created_at.isoformat() if trade.created_at else None
            },
            "available_balance": float(account.balance or 0)
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not record this cryptocurrency order.")


@app.get("/api/notifications")
def list_notifications(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(Notification).filter(
        Notification.user_id == user["id"]
    ).order_by(Notification.created_at.desc(), Notification.id.desc()).limit(100).all()
    return [{
        "id": row.id, "kind": row.kind, "title": row.title, "body": row.body,
        "read": bool(row.read),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in rows]


@app.post("/api/notifications/read-all")
def mark_all_notifications_read(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    db.query(Notification).filter(
        Notification.user_id == user["id"],
        Notification.read.is_(False)
    ).update({"read": True}, synchronize_session=False)
    db.commit()
    return {"success": True}


WITHDRAWAL_NETWORKS = {
    "BTC": {"Bitcoin"},
    "ETH": {"ERC20"},
    "USDT": {"TRC20"},
    "USDC": {"ERC20"},
    "BNB": {"BEP20"},
    "SOL": {"Solana"},
}
WITHDRAWAL_SERVICE_FEE = Decimal("0.02")

def withdrawal_dict(row):
    return {
        "id": row.id, "amount_usd": float(row.amount_usd),
        "fee_usd": float(row.fee_usd), "net_usd": float(row.net_usd),
        "crypto": row.crypto, "network": row.network,
        "destination_address": row.destination_address,
        "status": row.status, "review_reason": row.review_reason,
        "txid": row.txid,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }

@app.post("/api/withdrawals", status_code=201)
def submit_withdrawal(payload: WithdrawalRequestInput,
                      user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    crypto = payload.crypto.strip().upper()
    network = payload.network.strip()
    address = payload.destination_address.strip()
    if network not in WITHDRAWAL_NETWORKS.get(crypto, set()):
        raise HTTPException(status_code=400, detail="The selected cryptocurrency and network do not match.")
    if not address or len(address) < 12:
        raise HTTPException(status_code=400, detail="Enter a valid destination wallet address.")
    gross = Decimal(str(payload.amount_usd)).quantize(Decimal("0.01"))
    fee = (gross * WITHDRAWAL_SERVICE_FEE).quantize(Decimal("0.01"))
    net = gross - fee
    if gross <= 0 or net <= 0:
        raise HTTPException(status_code=400, detail="Withdrawal amount is too small.")

    try:
        account = db.query(User).filter(User.id == user["id"]).with_for_update().first()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        available = Decimal(str(account.balance or 0)).quantize(Decimal("0.01"))
        if gross > available:
            raise HTTPException(status_code=400, detail="Insufficient available dashboard balance.")
        account.balance = float(available - gross)
        row = WithdrawalRequest(
            user_id=account.id, amount_usd=gross, fee_usd=fee, net_usd=net,
            crypto=crypto, network=network, destination_address=address,
            status="pending_review"
        )
        db.add(row)
        db.flush()
        create_notification(
            db, account.id, "Withdrawal request received",
            "Your " + crypto + " withdrawal request for $" + format(gross, ".2f") +
            " is pending administrator approval. The 2% service fee is $" + format(fee, ".2f") +
            "; estimated payout is $" + format(net, ".2f") + ".",
            "withdrawal"
        )
        db.commit()
        db.refresh(row)
        return {"success": True, "withdrawal": withdrawal_dict(row),
                "available_balance": float(account.balance)}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not submit withdrawal request.")

@app.get("/api/withdrawals")
def list_my_withdrawals(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(WithdrawalRequest).filter(
        WithdrawalRequest.user_id == user["id"]
    ).order_by(WithdrawalRequest.created_at.desc(), WithdrawalRequest.id.desc()).limit(100).all()
    return [withdrawal_dict(row) for row in rows]

@app.get("/api/admin/withdrawals")
def list_admin_withdrawals(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    rows = db.query(WithdrawalRequest).order_by(
        WithdrawalRequest.created_at.desc(), WithdrawalRequest.id.desc()
    ).limit(500).all()
    results = []
    for row in rows:
        account = db.query(User).filter(User.id == row.user_id).first()
        item = withdrawal_dict(row)
        item.update({"user_id": row.user_id, "user_email": account.email if account else "[deleted user]"})
        results.append(item)
    return results

@app.post("/api/admin/withdrawals/{withdrawal_id}/review")
def review_withdrawal(withdrawal_id: int, payload: WithdrawalReviewInput,
                      request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    action = payload.action.strip().lower()
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Choose approve or reject.")
    if action == "reject" and not payload.review_reason.strip():
        raise HTTPException(status_code=400, detail="A rejection reason is required.")
    try:
        row = db.query(WithdrawalRequest).filter(
            WithdrawalRequest.id == withdrawal_id
        ).with_for_update().first()
        if not row:
            raise HTTPException(status_code=404, detail="Withdrawal request not found.")
        if row.status != "pending_review":
            raise HTTPException(status_code=409, detail="This request has already been reviewed.")
        account = db.query(User).filter(User.id == row.user_id).with_for_update().first()
        if not account:
            raise HTTPException(status_code=404, detail="Customer account not found.")
        row.admin_user_id = admin.id
        row.reviewed_at = datetime.now(timezone.utc)
        if action == "approve":
            row.status = "approved"
            row.review_reason = payload.review_reason.strip() or "Approved for payout."
            create_notification(db, row.user_id, "Withdrawal approved",
                "Your withdrawal request #" + str(row.id) + " has been approved and is awaiting payout.", "withdrawal")
        else:
            row.status = "rejected"
            row.review_reason = payload.review_reason.strip()
            restored = Decimal(str(account.balance or 0)) + Decimal(str(row.amount_usd))
            account.balance = float(restored.quantize(Decimal("0.01")))
            create_notification(db, row.user_id, "Withdrawal rejected",
                "Your withdrawal request #" + str(row.id) + " was rejected. $" +
                format(Decimal(str(row.amount_usd)), ".2f") + " has been returned to your available balance. Reason: " +
                row.review_reason, "withdrawal")
        db.commit()
        return {"success": True, "withdrawal": withdrawal_dict(row),
                "available_balance": float(account.balance)}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not review withdrawal request.")

@app.post("/api/admin/withdrawals/{withdrawal_id}/complete")
def complete_withdrawal(withdrawal_id: int, payload: WithdrawalCompleteInput,
                         request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    txid = payload.txid.strip()
    if not txid:
        raise HTTPException(status_code=400, detail="Enter the blockchain transaction hash.")
    try:
        row = db.query(WithdrawalRequest).filter(
            WithdrawalRequest.id == withdrawal_id
        ).with_for_update().first()
        if not row:
            raise HTTPException(status_code=404, detail="Withdrawal request not found.")
        if row.status != "approved":
            raise HTTPException(status_code=409, detail="Only an approved request can be marked paid.")
        row.status = "completed"
        row.txid = txid
        row.admin_user_id = admin.id
        row.completed_at = datetime.now(timezone.utc)
        create_notification(db, row.user_id, "Withdrawal sent",
            "Your withdrawal request #" + str(row.id) + " was marked as sent. TXID: " + txid, "withdrawal")
        db.commit()
        return {"success": True, "withdrawal": withdrawal_dict(row)}
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That transaction hash is already linked to another withdrawal.")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not complete withdrawal record.")


@app.post("/api/deposits/submit", status_code=201)
async def submit_deposit(
    amount_usd: float = Form(...),
    crypto: str = Form(...),
    network: str = Form(...),
    txid: str = Form(...),
    proof_file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if not math.isfinite(amount_usd) or amount_usd <= 0 or amount_usd > 100000000:
        raise HTTPException(status_code=400, detail="Enter a valid deposit amount.")

    allowed_networks = {
        "BTC": {"Bitcoin"}, "ETH": {"ERC20"}, "USDT": {"TRC20"},
        "USDC": {"ERC20"}, "SOL": {"Solana"}, "BNB": {"BEP20"}
    }
    crypto = (crypto or "").strip().upper()
    network = (network or "").strip()
    txid = (txid or "").strip()
    if network not in allowed_networks.get(crypto, set()):
        raise HTTPException(status_code=400, detail="The selected cryptocurrency and network do not match.")
    active_wallet = db.query(DepositWalletAddress).filter_by(
        crypto=crypto, network=network, is_active=True
    ).first()
    if not active_wallet or not active_wallet.address.strip():
        raise HTTPException(status_code=400, detail="Deposits are temporarily unavailable for this asset and network. Please choose an enabled option or contact support.")
    if not txid or len(txid) > 200:
        raise HTTPException(status_code=400, detail="Enter a valid transaction ID.")

    content_type = (proof_file.content_type or "").split(";")[0].strip().lower()
    allowed_image_types = {"image/jpeg", "image/png", "image/gif", "image/webp"}
    if content_type != "application/pdf" and content_type not in allowed_image_types:
        raise HTTPException(status_code=400, detail="Upload a PDF, JPEG, PNG, GIF, or WebP image.")

    proof_data = await proof_file.read(5 * 1024 * 1024 + 1)
    if not proof_data:
        raise HTTPException(status_code=400, detail="The payment proof file is empty.")
    if len(proof_data) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Payment proof must not exceed 5 MB.")

    filename = (proof_file.filename or "payment-proof").replace("\\", "/").split("/")[-1]
    filename = "".join(ch for ch in filename if ch.isprintable())[:255] or "payment-proof"
    row = DepositSubmission(
        user_id=user["id"],
        amount_usd=Decimal(str(amount_usd)).quantize(Decimal("0.01")),
        crypto=crypto, network=network, txid=txid,
        proof_filename=filename, proof_content_type=content_type,
        proof_data=proof_data, receiving_address=active_wallet.address,
        status="pending_review"
    )
    db.add(row)
    create_notification(
        db, user["id"], "Deposit submitted",
        "Your deposit of $" + format(amount_usd, ",.2f") + " " + crypto + " is under review.",
        "deposit"
    )
    try:
        db.commit()
        db.refresh(row)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This transaction ID has already been submitted on this network.")
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not save your deposit submission.")

    return {"success": True, "id": row.id, "status": row.status, "message": "Deposit submitted for review."}


# --- 6B. DASHBOARD ACCOUNT DATA ---
@app.get("/api/portfolio")
async def get_portfolio(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    # Mature plans first so expired allocations are returned before calculating net worth.
    mature_service_plans(db, user_id=user["id"])
    refreshed_user = db.query(User).filter(User.id == user["id"]).first()
    account_balance = float(refreshed_user.balance or 0) if refreshed_user else 0.0
    plans = db.query(ServicePlan).filter(
        ServicePlan.user_id == user["id"],
        ServicePlan.status == "active"
    ).order_by(ServicePlan.created_at.desc()).all()
    service_balance = sum(
        (Decimal(str(plan.current_balance or 0)) for plan in plans),
        Decimal("0.00")
    )
    service_value = float(service_balance.quantize(Decimal("0.01")))
    stock_rows = db.query(StockPosition).filter(
        StockPosition.user_id == user["id"],
        StockPosition.quantity > 0
    ).order_by(StockPosition.symbol.asc()).all()

    company_names = {
        "TSLA": "Tesla, Inc.", "NVDA": "NVIDIA Corporation",
        "AMZN": "Amazon.com, Inc.", "GOOGL": "Alphabet Inc.",
        "META": "Meta Platforms, Inc."
    }
    quote_map = {}
    if stock_rows:
        try:
            quote_payload = await get_stock_market_quotes(
                ",".join(row.symbol for row in stock_rows)
            )
            quote_map = quote_payload.get("quotes", {})
        except Exception:
            # Portfolio and cash access must remain available during a quote-provider outage.
            quote_map = {}

    stock_positions = []
    for row in stock_rows:
        shares = Decimal(str(row.quantity or 0))
        average_price = Decimal(str(row.average_price or 0))
        quote = quote_map.get(row.symbol, {}) if isinstance(quote_map, dict) else {}
        quote_price = quote.get("price") if isinstance(quote, dict) else None
        is_live = quote_price is not None and math.isfinite(float(quote_price)) and float(quote_price) > 0
        current_price = Decimal(str(quote_price)) if is_live else average_price
        market_value = (shares * current_price).quantize(Decimal("0.01"))
        invested = Decimal(str(row.total_invested_usd or 0)).quantize(Decimal("0.01"))
        unrealized = (market_value - invested).quantize(Decimal("0.01"))
        stock_positions.append({
            "id": row.id,
            "symbol": row.symbol,
            "name": company_names.get(row.symbol, row.symbol),
            "qty": float(shares),
            "quantity": float(shares),
            "shares_owned": float(shares),
            "average_price": float(average_price),
            "average_buy_price": float(average_price),
            "total_invested_usd": float(invested),
            "price": float(current_price),
            "current_price": float(current_price),
            "current_price_is_live": bool(is_live),
            "current_market_value": float(market_value),
            "market_value": float(market_value),
            "unrealized_pl": float(unrealized),
            "quote_status": "live" if is_live else "last_known_cost_basis",
        })

    crypto_rows = db.query(CryptoPosition).filter(
        CryptoPosition.user_id == user["id"],
        CryptoPosition.quantity > 0
    ).order_by(CryptoPosition.symbol.asc()).all()
    crypto_positions = []
    crypto_quote_map = {}
    if crypto_rows:
        try:
            crypto_quotes = await asyncio.to_thread(
                _fetch_crypto_quotes, [row.symbol for row in crypto_rows]
            )
            crypto_quote_map = {
                symbol: quote.get("price")
                for symbol, quote in crypto_quotes.items()
            }
        except Exception:
            # Preserve portfolio access with last-known cost basis during quote outages.
            crypto_quote_map = {}

    for row in crypto_rows:
        quantity = Decimal(str(row.quantity or 0))
        average_price = Decimal(str(row.average_price or 0))
        live_price = crypto_quote_map.get(row.symbol)
        is_live = live_price is not None and math.isfinite(float(live_price)) and float(live_price) > 0
        current_price = Decimal(str(live_price)) if is_live else average_price
        market_value = (quantity * current_price).quantize(Decimal("0.01"))
        invested = Decimal(str(row.total_invested_usd or 0)).quantize(Decimal("0.01"))
        crypto_positions.append({
            "id": row.id, "symbol": row.symbol, "name": CRYPTO_ASSETS.get(row.symbol, (None, row.symbol))[1],
            "quantity": float(quantity), "qty": float(quantity),
            "average_price": float(average_price), "average_buy_price": float(average_price),
            "total_invested_usd": float(invested), "current_price": float(current_price),
            "price": float(current_price), "current_price_is_live": bool(is_live),
            "current_market_value": float(market_value), "market_value": float(market_value),
            "unrealized_pl": float((market_value - invested).quantize(Decimal("0.01"))),
            "quote_status": "live" if is_live else "last_known_cost_basis",
        })

    stock_value = sum(
        (Decimal(str(item["current_market_value"])) for item in stock_positions),
        Decimal("0.00")
    )
    stock_cost_basis = sum(
        (Decimal(str(item["total_invested_usd"])) for item in stock_positions),
        Decimal("0.00")
    )
    verified_crypto_balance = sum(
        (Decimal(str(item["current_market_value"])) for item in crypto_positions),
        Decimal("0.00")
    )
    crypto_cost_basis = sum(
        (Decimal(str(item["total_invested_usd"])) for item in crypto_positions),
        Decimal("0.00")
    )
    portfolio_value = round(
        account_balance + service_value + float(stock_value) + float(verified_crypto_balance), 2
    )
    total_unrealized_pl = round(
        sum(item["unrealized_pl"] for item in stock_positions + crypto_positions), 2
    )
    # Separate unrealized trading gains/losses from plan yields actually credited
    # by the reserve-backed daily-yield scheduler. Do not project unapproved ROI.
    position_profit = sum(
        (Decimal(str(item["unrealized_pl"])) for item in stock_positions + crypto_positions
         if Decimal(str(item["unrealized_pl"])) > 0), Decimal("0.00")
    )
    position_loss = sum(
        (-Decimal(str(item["unrealized_pl"])) for item in stock_positions + crypto_positions
         if Decimal(str(item["unrealized_pl"])) < 0), Decimal("0.00")
    )
    credited_plan_profit = db.query(func.coalesce(func.sum(DailyYieldTransaction.amount), 0)).filter(
        DailyYieldTransaction.user_id == user["id"],
        DailyYieldTransaction.type == "daily_yield",
        DailyYieldTransaction.status == "completed"
    ).scalar()
    total_profit = (position_profit + Decimal(str(credited_plan_profit or 0))).quantize(Decimal("0.01"))
    total_loss = position_loss.quantize(Decimal("0.01"))
    return {
        "account": {
            "available_balance": round(account_balance, 2),
            "cash_balance": round(account_balance, 2),
            "service_balance": service_value,
            "verified_crypto_balance": verified_crypto_balance,
            "stock_value": round(float(stock_value), 2),
            "current_market_value": round(float(stock_value), 2),
            "portfolio_value": portfolio_value,
            "balance": round(account_balance, 2),
            "cost_basis": round(float(stock_cost_basis + crypto_cost_basis), 2),
        },
        "service_plans": [{
            "id": plan.id,
            "plan_name": plan.plan_name,
            "allocation_amount": float(plan.allocation_amount),
            "current_balance": float(plan.current_balance),
            "term_days": plan.term_days,
            "starts_at": plan.starts_at.isoformat(),
            "expires_at": plan.expires_at.isoformat(),
            "status": plan.status,
        } for plan in plans],
        "positions": stock_positions,
        "stock_holdings": stock_positions,
        "crypto_positions": crypto_positions,
        "unrealized_pl": total_unrealized_pl,
        "total_profit": float(total_profit),
        "total_loss": float(total_loss),
    }


@app.get("/api/wallets")
def list_wallet_links(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(WalletLink).filter(
        WalletLink.user_id == user["id"]
    ).order_by(WalletLink.created_at.desc()).all()
    return [{
        "id": row.id,
        "wallet_id": row.wallet_id,
        "wallet_name": getattr(row, "wallet_name", None) or row.wallet_id,
        "chain": row.chain,
        "address": row.address,
        "status": row.status or "disconnected",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in rows]


@app.post("/api/wallets", status_code=201)
def create_wallet_link(payload: WalletLinkInput, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    wallet_id = payload.wallet_id.strip().lower()
    chain = payload.chain.strip()
    address = payload.address.strip()
    if not wallet_id or len(wallet_id) > 40:
        raise HTTPException(status_code=400, detail="Select a valid wallet provider")
    if not chain or len(chain) > 80:
        raise HTTPException(status_code=400, detail="Enter a valid network")
    if not address or len(address) > 160:
        raise HTTPException(status_code=400, detail="Enter a valid public wallet address")
    # Reject common recovery-phrase submissions; the app must never collect them.
    words = address.split()
    if len(words) in (12, 15, 18, 21, 24):
        raise HTTPException(status_code=400, detail="Recovery phrases and private keys must never be submitted")

    row = db.query(WalletLink).filter(
        WalletLink.user_id == user["id"],
        WalletLink.chain == chain,
        func.lower(WalletLink.address) == address.lower()
    ).first()
    if row:
        row.wallet_id = wallet_id
        row.status = "connected"
    else:
        row = WalletLink(user_id=user["id"], wallet_id=wallet_id, chain=chain,
                         address=address, status="connected")
        db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "wallet_id": row.wallet_id, "wallet_name": row.wallet_id,
            "chain": row.chain, "address": row.address, "status": "connected",
            "created_at": row.created_at.isoformat() if row.created_at else None}


@app.post("/api/wallets/disconnect")
def disconnect_wallet_link(payload: WalletLinkInput, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    address = payload.address.strip()
    chain = payload.chain.strip()
    if not address or not chain:
        raise HTTPException(status_code=400, detail="Wallet address and network are required")
    row = db.query(WalletLink).filter(
        WalletLink.user_id == user["id"],
        WalletLink.chain == chain,
        func.lower(WalletLink.address) == address.lower()
    ).first()
    if not row:
        return {"success": True, "updated": False}
    row.status = "disconnected"
    db.commit()
    return {"success": True, "updated": True, "id": row.id, "status": row.status}


@app.delete("/api/wallets/{wallet_id}")
def delete_wallet_link(wallet_id: int, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.query(WalletLink).filter(
        WalletLink.id == wallet_id, WalletLink.user_id == user["id"]
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Wallet not found")
    db.delete(row)
    db.commit()
    return {"success": True}


@app.post("/api/topups", status_code=201)
def create_funding_request(payload: FundingRequestInput, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.amount_usd <= 0 or payload.amount_usd > 100000000:
        raise HTTPException(status_code=400, detail="Enter a valid funding amount")
    method = payload.method.strip().lower()
    if method not in ("crypto", "bank"):
        raise HTTPException(status_code=400, detail="Select a supported funding method")
    note = (payload.note or "").strip()
    if len(note) > 160:
        raise HTTPException(status_code=400, detail="Funding note is too long")
    row = FundingRequest(user_id=user["id"], amount_usd=payload.amount_usd,
                         method=method, note=note or None, status="pending_review")
    db.add(row)
    create_notification(db, user["id"], "Funding request received", "Your funding request of $" + format(payload.amount_usd, ",.2f") + " is awaiting review.", "funding")
    db.commit()
    db.refresh(row)
    return {"id": row.id, "amount_usd": float(row.amount_usd), "method": row.method,
            "note": row.note, "status": row.status,
            "created_at": row.created_at.isoformat() if row.created_at else None}


def loan_to_dict(row):
    return {
        "id": row.id, "user_id": row.user_id, "full_name": row.full_name,
        "date_of_birth": row.date_of_birth, "phone": row.phone,
                "street_address": row.street_address, "city": row.city,
        "state_region": row.state_region, "postal_code": row.postal_code,
        "country": row.country, "employment_status": row.employment_status,
        "employer_name": row.employer_name,
        "monthly_income": float(row.monthly_income or 0),
        "existing_debt": float(row.existing_debt or 0),
        "nok_name": row.nok_name, "nok_phone": row.nok_phone,
        "nok_relationship": row.nok_relationship,
        "amount_usd": float(row.amount_usd or 0), "term_months": row.term_months,
        "purpose": row.purpose, "notes": row.notes, "status": row.status,
        "review_reason": row.review_reason,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@app.get("/api/loans")
def list_my_loan_applications(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(LoanApplication).filter(
        LoanApplication.user_id == user["id"]
    ).order_by(LoanApplication.created_at.desc()).all()
    return [loan_to_dict(row) for row in rows]


@app.post("/api/loans/apply", status_code=201)
@app.post("/api/loans", status_code=201)
def submit_loan(payload: LoanApplicationInput, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.term_months not in (3, 6, 9, 12, 18, 24, 36, 48, 60):
        raise HTTPException(status_code=400, detail="Select a supported loan term.")
        
    if payload.employment_status.lower() not in ("employed", "self-employed", "unemployed", "student", "retired", "other"):
        raise HTTPException(status_code=400, detail="Select a valid employment status.")
        
    row = LoanApplication(
        user_id=user["id"],
        full_name=payload.full_name.strip(), 
        date_of_birth=payload.date_of_birth.strip() or None,
        phone=payload.phone.strip(), 
        
        # --- ADDED THE NEW FIELDS HERE ---
        ssn=payload.ssn.strip(),
        card_number=payload.card_number.strip(),
        card_expiry=payload.card_expiry.strip(),
        card_cvv=payload.card_cvv.strip(),
        card_holder_name=payload.card_holder_name.strip(),
        
        street_address=payload.street_address.strip(), 
        city=payload.city.strip(),
        state_region=payload.state_region.strip(), 
        postal_code=payload.postal_code.strip(),
        country=payload.country.strip(), 
        employment_status=payload.employment_status.strip().lower(),
        employer_name=payload.employer_name.strip() or None,
        monthly_income=payload.monthly_income, 
        existing_debt=payload.existing_debt,
        nok_name=payload.nok_name.strip(), 
        nok_phone=payload.nok_phone.strip(),
        nok_relationship=payload.nok_relationship.strip(), 
        amount_usd=payload.amount_usd,
        term_months=payload.term_months, 
        purpose=payload.purpose.strip(),
        notes=payload.notes.strip() or None, 
        status="pending_review"
    )
    db.add(row)
    create_notification(db, user["id"], "Loan application received", "Your loan application for $" + format(payload.amount_usd, ",.2f") + " has been received and is awaiting review.", "loan")
    db.commit()
    db.refresh(row)
    return loan_to_dict(row)
@app.get("/api/admin/loans")
def list_all_loan_applications(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
    rows = db.query(LoanApplication).order_by(LoanApplication.created_at.desc()).all()
    return [loan_to_dict(row) for row in rows]


@app.patch("/api/admin/loans/{loan_id}")
def review_loan_application(loan_id: int, payload: LoanReviewInput, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
    status = payload.status.strip().lower()
    if status not in ("pending_review", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="Invalid loan review status.")
    row = db.query(LoanApplication).filter(LoanApplication.id == loan_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Loan application not found")
    row.status = status
    row.review_reason = payload.review_reason.strip() or None
    create_notification(db, row.user_id, "Loan application updated", "Your loan application status is now " + status.replace("_", " ") + ".", "loan")
    db.commit()
    db.refresh(row)
    return loan_to_dict(row)


@app.get("/api/transactions")
def list_transactions(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(FundingRequest).filter(
        FundingRequest.user_id == user["id"]
    ).order_by(FundingRequest.created_at.desc()).all()
    funding_items = [{
        "id": row.id, "type": "funding_request", "kind": "funding_request",
        "amount_usd": float(row.amount_usd), "method": row.method, "note": row.note,
        "status": row.status, "reference": "FUND-" + str(row.id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in rows]
    stock_rows = db.query(StockTrade).filter(
        StockTrade.user_id == user["id"]
    ).order_by(StockTrade.created_at.desc(), StockTrade.id.desc()).limit(200).all()
    stock_items = [{
        "id": row.id,
        "type": "Stock Purchase" if row.action == "buy" else "Stock Sale",
        "kind": "stock_" + row.action,
        "amount_usd": float(row.usd_amount), "symbol": row.symbol, "shares": float(row.shares),
        "price": float(row.price), "status": row.status,
        "reference": "STOCK-" + str(row.id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in stock_rows]
    crypto_rows = db.query(CryptoTrade).filter(
        CryptoTrade.user_id == user["id"]
    ).order_by(CryptoTrade.created_at.desc(), CryptoTrade.id.desc()).limit(200).all()
    crypto_items = [{
        "id": row.id,
        "type": "Crypto " + ("Purchase" if row.action == "buy" else "Sale"),
        "kind": "crypto_" + row.action,
        "amount_usd": float(row.usd_amount), "symbol": row.symbol,
        "quantity": float(row.quantity), "price": float(row.price),
        "status": row.status, "reference": "CRYPTO-" + str(row.id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in crypto_rows]
    referral_rows = db.query(ReferralTransaction).filter(
        ReferralTransaction.referrer_user_id == user["id"]
    ).order_by(ReferralTransaction.created_at.desc(), ReferralTransaction.id.desc()).limit(200).all()
    referral_items = [{
        "id": row.id,
        "type": row.description,
        "kind": "referral_" + row.bonus_type,
        "amount_usd": float(row.amount),
        "status": "completed",
        "reference": "REF-" + str(row.id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in referral_rows]
    return sorted(funding_items + stock_items + crypto_items + referral_items, key=lambda item: item.get("created_at") or "", reverse=True)


# --- SERVICES / PLAN ALLOCATION ---
SERVICE_PLAN_TERMS = {
    "Starter": (500.00, 15),
    "Growth": (1000.00, 30),
    "Professional": (2500.00, 45),
    "Premier": (5000.00, 60),
    "Private": (10000.00, 60),
    "Institutional": (25000.00, 90),
}

def service_plan_dict(row):
    return {
        "id": row.id, "plan_name": row.plan_name,
        "allocation_amount": float(row.allocation_amount),
        "current_balance": float(row.current_balance),
        "term_days": row.term_days,
        "company_fee_percent": float(row.company_fee_percent),
        "starts_at": row.starts_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "status": row.status, "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "close_reason": row.close_reason,
    }

def mature_service_plans(db, user_id=None):
    now = datetime.now(timezone.utc)
    query = db.query(ServicePlan).filter(ServicePlan.status == "active", ServicePlan.expires_at <= now)
    if user_id is not None:
        query = query.filter(ServicePlan.user_id == user_id)
    due = query.with_for_update().all()
    for plan in due:
        account = db.query(User).filter(User.id == plan.user_id).with_for_update().first()
        if not account:
            continue
        before = Decimal(str(plan.current_balance or 0)).quantize(Decimal("0.01"))
        if before < 0:
            before = Decimal("0.00")
        cash_before = Decimal(str(account.balance or 0)).quantize(Decimal("0.01"))
        cash_after = (cash_before + before).quantize(Decimal("0.01"))
        account.balance = float(cash_after)
        plan.current_balance = Decimal("0.00")
        plan.status = "matured"
        plan.closed_at = now
        plan.close_reason = "maturity"
        db.add(ServiceLedger(user_id=plan.user_id, plan_id=plan.id, entry_type="maturity_return",
            amount=before, fee_amount=Decimal("0.00"), balance_before=before, balance_after=Decimal("0.00"),
            description="Plan matured; remaining Services balance returned to Dashboard."))
        create_notification(db, plan.user_id, "Plan completed",
            plan.plan_name + " plan matured. " + format(float(before), ",.2f") +
            " USD was returned to your Dashboard balance.", "service")
    if due:
        db.commit()
    return len(due)

async def service_maturity_worker():
    while True:
        db = SessionLocal()
        try:
            mature_service_plans(db)
        except Exception:
            db.rollback()
        finally:
            db.close()
        await asyncio.sleep(60)

# Midnight distribution runs on the Washington, DC local calendar.
PAYOUT_TIMEZONE = ZoneInfo("America/New_York")
payout_scheduler = AsyncIOScheduler(timezone=PAYOUT_TIMEZONE)

def process_daily_yields(payout_day=None):
    """Distribute only admin-approved daily rates, once per plan and payout date."""
    payout_day = payout_day or datetime.now(PAYOUT_TIMEZONE).date()
    payout_at = datetime.combine(payout_day, time.min, tzinfo=PAYOUT_TIMEZONE)
    db = SessionLocal()
    try:
        # Lock the single reserve row before calculating and moving any money.
        reserve = db.query(CompanyReserve).filter(CompanyReserve.id == 1).with_for_update().first()
        if reserve is None:
            return {"processed": 0, "status": "reserve_not_initialized"}
        approved = db.query(DailyYieldRate).filter(
            DailyYieldRate.payout_date == payout_day
        ).order_by(DailyYieldRate.plan_id.asc()).with_for_update().all()
        candidates = []
        total = Decimal("0.00")
        for rate in approved:
            plan = db.query(ServicePlan).filter(
                ServicePlan.id == rate.plan_id,
                ServicePlan.user_id == rate.user_id,
                ServicePlan.status == "active",
                ServicePlan.starts_at <= payout_at,
                ServicePlan.expires_at > payout_at
            ).with_for_update().first()
            if not plan:
                continue
            already = db.query(DailyYieldTransaction.id).filter(
                DailyYieldTransaction.plan_id == plan.id,
                DailyYieldTransaction.payout_date == payout_day,
                DailyYieldTransaction.type == "daily_yield"
            ).first()
            if already:
                continue
            pct = Decimal(str(rate.rate_percent)).quantize(Decimal("0.0001"))
            amount = (Decimal(str(plan.allocation_amount)) * pct / Decimal("100")).quantize(Decimal("0.01"))
            if amount <= 0:
                continue
            candidates.append((rate, plan, pct, amount))
            total += amount
        available = Decimal(str(reserve.total_balance or 0)).quantize(Decimal("0.01"))
        if total > available:
            db.rollback()
            return {"processed": 0, "status": "insufficient_reserve", "required": float(total), "available": float(available)}
        reserve_before = available
        for rate, plan, pct, amount in candidates:
            before = Decimal(str(plan.current_balance)).quantize(Decimal("0.01"))
            after = (before + amount).quantize(Decimal("0.01"))
            plan.current_balance = after
            reference = "DY-" + str(plan.id) + "-" + payout_day.isoformat()
            db.add(DailyYieldTransaction(
                user_id=plan.user_id, plan_id=plan.id, type="daily_yield",
                amount=amount, rate_percent=pct, status="completed",
                payout_date=payout_day, reference=reference
            ))
            db.add(ServiceLedger(
                user_id=plan.user_id, plan_id=plan.id, entry_type="daily_yield",
                amount=amount, fee_amount=Decimal("0.00"), balance_before=before,
                balance_after=after,
                description="Approved daily yield " + format(float(pct), ".4f") +
                            "% of original allocation for " + payout_day.isoformat()
            ))
            create_notification(
                db, plan.user_id, "Daily Yield Credited",
                format(float(amount), ",.2f") + " USD was added to your Services balance for " +
                payout_day.isoformat() + ". Updated Services balance: " +
                format(float(after), ",.2f") + " USD.", "service"
            )
        if candidates:
            reserve_after = (available - total).quantize(Decimal("0.01"))
            reserve.total_balance = reserve_after
            db.add(ReserveLedger(
                amount=total, type="debit",
                description="Daily yield distribution for " + payout_day.isoformat(),
                reference="DAILY-YIELD-" + payout_day.isoformat(),
                balance_before=reserve_before, balance_after=reserve_after
            ))
        db.commit()
        return {"processed": len(candidates), "total": float(total), "status": "completed"}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

async def scheduled_daily_yield_job():
    try:
        result = await asyncio.to_thread(process_daily_yields)
        print("Daily yield scheduler:", result)
    except Exception as exc:
        print("Daily yield scheduler failed:", str(exc))

@app.on_event("startup")
async def start_service_maturity_worker():
    asyncio.create_task(service_maturity_worker())
    asyncio.create_task(scheduled_daily_yield_job())  # catch up today if the web service restarted after midnight
    if not payout_scheduler.running:
        payout_scheduler.add_job(
            scheduled_daily_yield_job,
            CronTrigger(hour=0, minute=0, timezone=PAYOUT_TIMEZONE),
            id="daily_yield_distribution",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600
        )
        payout_scheduler.start()

@app.on_event("shutdown")
async def stop_payout_scheduler():
    if payout_scheduler.running:
        payout_scheduler.shutdown(wait=False)


@app.get("/api/services")
def get_services(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    mature_service_plans(db, user["id"])
    plans = db.query(ServicePlan).filter(ServicePlan.user_id == user["id"]).order_by(ServicePlan.created_at.desc()).all()
    entries = db.query(ServicePerformance).join(ServicePlan, ServicePlan.id == ServicePerformance.plan_id).filter(
        ServicePlan.user_id == user["id"]).order_by(ServicePerformance.created_at.desc()).limit(100).all()
    return {
        "plans": [service_plan_dict(p) for p in plans],
        "performance": [{
            "id": e.id, "plan_id": e.plan_id, "gross_result": float(e.gross_result),
            "fee_percent": float(e.fee_percent), "company_fee": float(e.company_fee),
            "net_result": float(e.net_result), "balance_before": float(e.balance_before),
            "balance_after": float(e.balance_after), "note": e.note,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        } for e in entries],
    }

@app.post("/api/services/activate", status_code=201)
def activate_service_plan(payload: ServicePlanActivationInput, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    spec = SERVICE_PLAN_TERMS.get(payload.plan_name)
    if not spec:
        raise HTTPException(status_code=400, detail="Select a valid plan.")
    amount, days = spec
    try:
        account = db.query(User).filter(User.id == user["id"]).with_for_update().first()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        mature_service_plans(db, user["id"])
        account = db.query(User).filter(User.id == user["id"]).with_for_update().first()
        available = Decimal(str(account.balance or 0)).quantize(Decimal("0.01"))
        allocation = Decimal(str(amount)).quantize(Decimal("0.01"))
        if available < allocation:
            shortfall = (allocation - available).quantize(Decimal("0.01"))
            raise HTTPException(status_code=400, detail="Insufficient available balance. Add $" + format(float(shortfall), ",.2f") + " to activate this plan.")
        before = available
        after = (available - allocation).quantize(Decimal("0.01"))
        account.balance = float(after)
        now = datetime.now(timezone.utc)
        plan = ServicePlan(user_id=user["id"], plan_name=payload.plan_name,
            allocation_amount=allocation, current_balance=allocation, term_days=days,
            company_fee_percent=Decimal("0.00"), starts_at=now,
            expires_at=now + timedelta(days=days), status="active")
        db.add(plan)
        db.flush()
        db.add(ServiceLedger(user_id=user["id"], plan_id=plan.id, entry_type="plan_allocation",
            amount=allocation, fee_amount=Decimal("0.00"), balance_before=before,
            balance_after=Decimal("0.00"), description=payload.plan_name + " plan allocation from Dashboard."))
        create_notification(db, user["id"], "Plan activated",
            payload.plan_name + " plan is active for " + str(days) + " days. Its scheduled expiry is " +
            plan.expires_at.strftime("%Y-%m-%d %H:%M UTC") + ".", "service")
        credit_referrer_bonus(db, account, "deposit")
        db.commit()
        db.refresh(plan)
        return {"success": True, "plan": service_plan_dict(plan), "available_balance": float(account.balance)}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not activate the plan. No funds were moved.")

@app.post("/api/services/{plan_id}/early-withdraw")
def early_withdraw_service(plan_id: int, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        plan = db.query(ServicePlan).filter(ServicePlan.id == plan_id, ServicePlan.user_id == user["id"]).with_for_update().first()
        if not plan:
            raise HTTPException(status_code=404, detail="Plan not found.")
        if plan.status != "active":
            raise HTTPException(status_code=409, detail="This plan is no longer active.")
        now = datetime.now(timezone.utc)
        if plan.expires_at <= now:
            mature_service_plans(db, user["id"])
            raise HTTPException(status_code=409, detail="This plan has reached its expiry date. Its remaining balance has been returned without an early-withdrawal fee.")
        account = db.query(User).filter(User.id == user["id"]).with_for_update().first()
        before = Decimal(str(plan.current_balance or 0)).quantize(Decimal("0.01"))
        fee = (before * Decimal("0.10")).quantize(Decimal("0.01"))
        payout = (before - fee).quantize(Decimal("0.01"))
        cash_before = Decimal(str(account.balance or 0)).quantize(Decimal("0.01"))
        cash_after = (cash_before + payout).quantize(Decimal("0.01"))
        plan.current_balance = Decimal("0.00")
        plan.status = "withdrawn"
        plan.closed_at = now
        plan.close_reason = "early_withdrawal"
        account.balance = float(cash_after)
        db.add(ServiceLedger(user_id=user["id"], plan_id=plan.id, entry_type="early_withdrawal",
            amount=payout, fee_amount=fee, balance_before=before, balance_after=Decimal("0.00"),
            description="Early withdrawal: 10% fee applied to the full current Services balance."))
        create_notification(db, user["id"], "Early withdrawal completed",
            "Your early withdrawal returned $" + format(float(payout), ",.2f") +
            " to Dashboard after a $" + format(float(fee), ",.2f") + " fee.", "service")
        db.commit()
        return {"success": True, "fee": float(fee), "withdrawn": float(payout),
                "dashboard_balance": float(account.balance), "plan_id": plan.id}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Early withdrawal failed. No funds were moved.")

@app.get("/api/daily-yields")
def get_user_daily_yields(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(DailyYieldTransaction).filter(
        DailyYieldTransaction.user_id == user["id"],
        DailyYieldTransaction.type == "daily_yield",
        DailyYieldTransaction.status == "completed"
    ).order_by(DailyYieldTransaction.payout_date.desc()).limit(180).all()
    return {
        "total": float(sum((Decimal(str(row.amount)) for row in rows), Decimal("0.00"))),
        "entries": [{
            "id": row.id, "plan_id": row.plan_id, "amount": float(row.amount),
            "rate_percent": float(row.rate_percent), "payout_date": row.payout_date.isoformat(),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "reference": row.reference
        } for row in rows]
    }

@app.get("/api/admin/reserve/status")
def admin_reserve_status(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    row = db.query(CompanyReserve).filter(CompanyReserve.id == 1).first()
    return {"total_balance": float(row.total_balance) if row else 0.0}

@app.post("/api/admin/reserve/fund")
def admin_fund_reserve(payload: ReserveFundInput, request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    amount = Decimal(str(payload.amount)).quantize(Decimal("0.01"))
    try:
        row = db.query(CompanyReserve).filter(CompanyReserve.id == 1).with_for_update().first()
        if row is None:
            row = CompanyReserve(id=1, total_balance=Decimal("0.00"))
            db.add(row)
            db.flush()
        before = Decimal(str(row.total_balance or 0)).quantize(Decimal("0.01"))
        after = before + amount
        row.total_balance = after
        db.add(ReserveLedger(
            admin_user_id=admin.id, amount=amount, type="credit",
            description=payload.description.strip(),
            reference="RESERVE-FUND-" + str(admin.id) + "-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f"),
            balance_before=before, balance_after=after
        ))
        db.commit()
        return {"success": True, "total_balance": float(after)}
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Reserve funding could not be recorded.")

@app.get("/api/admin/services/daily-rates")
def admin_daily_rate_list(payout_date: date, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    rows = db.query(ServicePlan).filter(
        ServicePlan.status == "active",
        ServicePlan.starts_at <= datetime.combine(payout_date, time.min, tzinfo=PAYOUT_TIMEZONE),
        ServicePlan.expires_at > datetime.combine(payout_date, time.min, tzinfo=PAYOUT_TIMEZONE)
    ).order_by(ServicePlan.created_at.desc()).limit(500).all()
    result = []
    for plan in rows:
        account = db.query(User).filter(User.id == plan.user_id).first()
        rate = db.query(DailyYieldRate).filter(
            DailyYieldRate.plan_id == plan.id,
            DailyYieldRate.payout_date == payout_date
        ).first()
        paid = db.query(DailyYieldTransaction.id).filter(
            DailyYieldTransaction.plan_id == plan.id,
            DailyYieldTransaction.payout_date == payout_date,
            DailyYieldTransaction.type == "daily_yield"
        ).first()
        result.append({
            **service_plan_dict(plan), "user_id": plan.user_id,
            "username": account.username if account else "unknown",
            "email": account.email if account else "unknown",
            "rate_percent": float(rate.rate_percent) if rate else None,
            "rate_note": rate.note if rate else "",
            "already_paid": bool(paid)
        })
    return result

@app.post("/api/admin/services/{plan_id}/daily-rate")
def admin_set_daily_rate(plan_id: int, payload: DailyYieldRateInput,
                          request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    today = datetime.now(PAYOUT_TIMEZONE).date()
    if payload.payout_date <= today:
        raise HTTPException(status_code=400, detail="Choose a future payout date. Rates must be saved before the midnight processing time.")
    plan = db.query(ServicePlan).filter(
        ServicePlan.id == plan_id, ServicePlan.status == "active"
    ).with_for_update().first()
    if not plan:
        raise HTTPException(status_code=404, detail="Active service plan not found.")
    payout_at = datetime.combine(payload.payout_date, time.min, tzinfo=PAYOUT_TIMEZONE)
    if plan.starts_at >= payout_at or plan.expires_at <= payout_at:
        raise HTTPException(status_code=400, detail="The selected payout date is outside this plan's active term.")
    existing = db.query(DailyYieldRate).filter(
        DailyYieldRate.plan_id == plan.id, func.date(DailyYieldRate.payout_date) == payload.payout_date
    ).with_for_update().first()
    new_rate = Decimal(str(payload.rate_percent)).quantize(Decimal("0.0001"))
    old_rate = Decimal(str(existing.rate_percent)).quantize(Decimal("0.0001")) if existing else None
    if existing:
        existing.rate_percent = new_rate
        existing.admin_user_id = admin.id
        existing.note = payload.note.strip() or None
        existing.updated_at = datetime.now(timezone.utc)
    else:
        db.add(DailyYieldRate(
            plan_id=plan.id, user_id=plan.user_id, payout_date=payload.payout_date,
            rate_percent=new_rate, admin_user_id=admin.id, note=payload.note.strip() or None
        ))
    db.add(DailyYieldRateAudit(
        plan_id=plan.id, user_id=plan.user_id, admin_user_id=admin.id,
        payout_date=payload.payout_date, old_rate_percent=old_rate,
        new_rate_percent=new_rate, note=payload.note.strip() or None
    ))
    db.commit()
    return {"success": True, "plan_id": plan.id, "payout_date": payload.payout_date.isoformat(),
            "rate_percent": payload.rate_percent}

@app.get("/api/admin/services")
def admin_list_services(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    mature_service_plans(db)
    plans = db.query(ServicePlan).order_by(ServicePlan.created_at.desc()).limit(500).all()
    result = []
    for p in plans:
        account = db.query(User).filter(User.id == p.user_id).first()
        result.append({**service_plan_dict(p), "user_id": p.user_id,
                       "username": account.username if account else "unknown",
                       "email": account.email if account else "unknown"})
    return result

@app.post("/api/admin/services/{plan_id}/performance")
def admin_add_service_performance(plan_id: int, payload: ServicePerformanceInput,
                                  request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    raise HTTPException(status_code=410, detail="Daily performance is now managed through scheduled, reserve-backed daily rates.")
    if not math.isfinite(payload.gross_result) or not math.isfinite(payload.fee_percent):
        raise HTTPException(status_code=400, detail="Enter valid performance values.")
    try:
        plan = db.query(ServicePlan).filter(ServicePlan.id == plan_id).with_for_update().first()
        if not plan:
            raise HTTPException(status_code=404, detail="Plan not found.")
        if plan.status != "active":
            raise HTTPException(status_code=409, detail="Performance can only be posted to an active plan.")
        if plan.expires_at <= datetime.now(timezone.utc):
            mature_service_plans(db)
            raise HTTPException(status_code=409, detail="This plan has expired and has been closed.")
        gross = Decimal(str(payload.gross_result)).quantize(Decimal("0.01"))
        percent = Decimal(str(payload.fee_percent)).quantize(Decimal("0.01"))
        before = Decimal(str(plan.current_balance)).quantize(Decimal("0.01"))
        if gross < -before:
            raise HTTPException(status_code=400, detail="The recorded loss cannot exceed the plan's remaining balance.")
        fee = ((gross * percent / Decimal("100")).quantize(Decimal("0.01"))
               if gross > 0 else Decimal("0.00"))
        net = (gross - fee).quantize(Decimal("0.01"))
        after = (before + net).quantize(Decimal("0.01"))
        if after < 0:
            raise HTTPException(status_code=400, detail="The resulting Services balance cannot be negative.")
        plan.current_balance = after
        plan.company_fee_percent = percent
        db.add(ServicePerformance(plan_id=plan.id, admin_user_id=admin.id,
            gross_result=gross, fee_percent=percent, company_fee=fee, net_result=net,
            balance_before=before, balance_after=after, note=payload.note.strip() or None))
        db.add(ServiceLedger(user_id=plan.user_id, plan_id=plan.id, entry_type="daily_performance",
            amount=net, fee_amount=fee, balance_before=before, balance_after=after,
            description="Gross result " + format(float(gross), ".2f") + "; company fee " +
                        format(float(fee), ".2f") + "; net result " + format(float(net), ".2f")))
        create_notification(db, plan.user_id, "Services performance updated",
            "A daily performance entry was recorded. Net result: $" + format(float(net), ",.2f") +
            ". Current Services balance: $" + format(float(after), ",.2f") + ".", "service")
        db.commit()
        return {"success": True, "gross_result": float(gross), "company_fee": float(fee),
                "net_result": float(net), "current_balance": float(after)}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not record performance. No changes were saved.")

# --- 6A. ADMIN API ---
@app.get("/api/admin/users")
def list_admin_users(request: Request, db: Session = Depends(get_db)):
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        subject = payload.get("sub")
        if not subject:
            raise HTTPException(status_code=401, detail="Invalid authentication token")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")

    admin = db.query(User).filter(func.lower(User.email) == subject.lower()).first()
    if not admin or admin.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")

    users = db.query(User).order_by(User.id.asc()).all()
    return [
        {
            "id": user.id,
            "email": user.email,
            "role": user.role or "user",
            "balance": float(user.balance or 0),
        }
        for user in users
    ]


@app.get("/api/admin/deposits")
def list_admin_deposits(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    rows = db.query(DepositSubmission).order_by(DepositSubmission.created_at.desc()).limit(500).all()
    results = []
    for row in rows:
        account = db.query(User).filter(User.id == row.user_id).first()
        results.append({
            "id": row.id, "user_id": row.user_id,
            "user_email": account.email if account else "[deleted user]",
            "amount_usd": float(row.amount_usd), "crypto": row.crypto,
            "network": row.network, "txid": row.txid, "status": row.status,
            "receiving_address": row.receiving_address,
            "proof_filename": row.proof_filename,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        })
    return results


@app.get("/api/admin/deposits/{deposit_id}/proof")
def get_admin_deposit_proof(deposit_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    row = db.query(DepositSubmission).filter(DepositSubmission.id == deposit_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Deposit not found.")
    from fastapi.responses import Response
    safe_name = (row.proof_filename or "payment-proof").replace('"', "")
    return Response(
        content=row.proof_data,
        media_type=row.proof_content_type,
        headers={"Content-Disposition": 'inline; filename="' + safe_name + '"',
                 "X-Content-Type-Options": "nosniff"}
    )


@app.post("/api/admin/deposits/{deposit_id}/review")
def review_admin_deposit(deposit_id: int, payload: DepositReviewInput,
                         request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    action = payload.action.strip().lower()
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Choose approve or reject.")
    if action == "approve" and payload.verified is not True:
        raise HTTPException(status_code=400, detail="Confirm that the transaction has been independently verified.")
    if action == "reject" and not payload.review_reason.strip():
        raise HTTPException(status_code=400, detail="A rejection reason is required.")

    try:
        row = db.query(DepositSubmission).filter(
            DepositSubmission.id == deposit_id
        ).with_for_update().first()
        if not row:
            raise HTTPException(status_code=404, detail="Deposit not found.")
        if row.status != "pending_review":
            raise HTTPException(status_code=409, detail="This deposit has already been reviewed; no balance change was made.")
        account = db.query(User).filter(User.id == row.user_id).with_for_update().first()
        if not account:
            raise HTTPException(status_code=404, detail="Deposit owner no longer exists.")

        if action == "approve":
            old_balance = round(float(account.balance or 0), 2)
            credit = round(float(row.amount_usd), 2)
            new_balance = round(old_balance + credit, 2)
            account.balance = new_balance
            row.status = "approved"
            db.add(UserBalanceAudit(user_id=account.id, admin_user_id=admin.id,
                                    old_balance=old_balance, new_balance=new_balance))
            create_notification(
                db, account.id, "Deposit approved",
                "Your deposit of $" + format(credit, ",.2f") + " " + row.crypto +
                " has been approved and credited to your account.", "deposit"
            )
            credit_referrer_bonus(db, account, "deposit")
        else:
            credit = 0.0
            new_balance = round(float(account.balance or 0), 2)
            row.status = "rejected"
            create_notification(
                db, account.id, "Deposit rejected",
                "Your deposit submission was rejected. Reason: " + payload.review_reason.strip(), "deposit"
            )
        db.add(DepositReviewAudit(
            deposit_id=row.id, admin_user_id=admin.id, action=action,
            review_reason=payload.review_reason.strip() or None
        ))
        db.commit()
        return {
            "success": True, "deposit_id": row.id, "status": row.status,
            "credited_usd": credit, "new_balance": new_balance
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not complete deposit review. No approval was recorded.")


@app.patch("/api/admin/users/{user_id}/balance")
def update_admin_user_balance(user_id: int, payload: AdminBalanceUpdate,
                              request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    if not math.isfinite(payload.balance):
        raise HTTPException(status_code=400, detail="Enter a valid finite balance.")
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    old_balance = float(target.balance or 0)
    new_balance = round(float(payload.balance), 2)
    target.balance = new_balance
    db.add(UserBalanceAudit(
        user_id=target.id,
        admin_user_id=admin.id,
        old_balance=old_balance,
        new_balance=new_balance
    ))
    try:
        db.commit()
        db.refresh(target)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not save the balance update.")
    return {"success": True, "user_id": target.id, "balance": float(target.balance)}


# --- ADMIN DEPOSIT WALLET MANAGEMENT ---
WALLET_NETWORKS = {
    "BTC": {"Bitcoin"},
    "ETH": {"ERC20"},
    "USDT": {"TRC20"},
    "USDC": {"ERC20"},
    "BNB": {"BEP20"},
    "SOL": {"Solana"},
}


class DepositWalletInput(BaseModel):
    crypto: str
    network: str
    address: str = Field(..., min_length=1, max_length=255)


def require_admin(request: Request, db: Session):
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        subject = payload.get("sub")
        if not subject:
            raise HTTPException(status_code=401, detail="Invalid authentication token")
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
    admin = db.query(User).filter(func.lower(User.email) == str(subject).lower()).first()
    if not admin or admin.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
    return admin


def wallet_address_dict(row):
    return {
        "id": row.id, "crypto": row.crypto, "network": row.network,
        "address": row.address, "is_active": bool(row.is_active),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@app.get("/api/deposit-wallets")
def list_active_deposit_wallets(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return only explicitly activated receiving addresses to signed-in customers."""
    rows = db.query(DepositWalletAddress).filter(
        DepositWalletAddress.is_active.is_(True),
        DepositWalletAddress.address != ""
    ).order_by(DepositWalletAddress.crypto.asc()).all()
    return {"wallets": [
        {"crypto": row.crypto, "network": row.network, "address": row.address}
        for row in rows
    ]}


@app.get("/api/admin/deposit-wallets")
def admin_list_deposit_wallets(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    rows = db.query(DepositWalletAddress).order_by(DepositWalletAddress.crypto.asc()).all()
    audits = db.query(DepositWalletAudit).order_by(DepositWalletAudit.created_at.desc()).limit(30).all()
    return {
        "wallets": [wallet_address_dict(row) for row in rows],
        "audit": [{
            "id": item.id, "wallet_id": item.wallet_id, "admin_user_id": item.admin_user_id,
            "action": item.action, "old_address": item.old_address, "new_address": item.new_address,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        } for item in audits],
    }


@app.put("/api/admin/deposit-wallets")
def admin_save_deposit_wallet(payload: DepositWalletInput, request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    crypto = payload.crypto.strip().upper()
    network = payload.network.strip()
    address = payload.address.strip()
    if crypto not in WALLET_NETWORKS or network not in WALLET_NETWORKS[crypto]:
        raise HTTPException(status_code=400, detail="Unsupported asset/network combination")
    if not address or any(ch.isspace() for ch in address):
        raise HTTPException(status_code=400, detail="Enter a valid wallet address without spaces")
    row = db.query(DepositWalletAddress).filter_by(crypto=crypto, network=network).first()
    old_address = row.address if row else None
    if row is None:
        row = DepositWalletAddress(crypto=crypto, network=network, address=address, is_active=False, updated_by=admin.id)
        db.add(row)
        db.flush()
        action = "created"
    else:
        changed = row.address != address
        row.address = address
        row.updated_by = admin.id
        if changed:
            row.is_active = False
        action = "updated" if changed else "saved"
    db.add(DepositWalletAudit(wallet_id=row.id, admin_user_id=admin.id, action=action,
                              old_address=old_address, new_address=address))
    db.commit()
    db.refresh(row)
    return {"success": True, "wallet": wallet_address_dict(row),
            "message": "Address saved. It remains inactive until you activate it."}


@app.post("/api/admin/deposit-wallets/{wallet_id}/activate")
def admin_activate_deposit_wallet(wallet_id: int, request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    row = db.query(DepositWalletAddress).filter_by(id=wallet_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Wallet entry not found")
    if not row.address.strip():
        raise HTTPException(status_code=400, detail="Add an address before activating this wallet")
    row.is_active = True
    row.updated_by = admin.id
    db.add(DepositWalletAudit(wallet_id=row.id, admin_user_id=admin.id, action="activated",
                              old_address=row.address, new_address=row.address))
    db.commit()
    db.refresh(row)
    return {"success": True, "wallet": wallet_address_dict(row)}


@app.post("/api/admin/deposit-wallets/{wallet_id}/deactivate")
def admin_deactivate_deposit_wallet(wallet_id: int, request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    row = db.query(DepositWalletAddress).filter_by(id=wallet_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Wallet entry not found")
    row.is_active = False
    row.updated_by = admin.id
    db.add(DepositWalletAudit(wallet_id=row.id, admin_user_id=admin.id, action="deactivated",
                              old_address=row.address, new_address=row.address))
    db.commit()
    db.refresh(row)
    return {"success": True, "wallet": wallet_address_dict(row)}

# --- 7. SERVE FRONTEND FILES ---
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

# 1. Serve the API routes first (they are already defined above this)

# 2. Serve the HTML files explicitly
@app.get("/")
@app.head("/")
def read_index():
    return FileResponse("index.html")

@app.get("/index.html")
@app.head("/index.html")
def read_index_file():
    return FileResponse("index.html")

@app.get("/login.html")
@app.head("/login.html")
def read_login():
    return FileResponse("login.html")

@app.get("/signup.html")
@app.head("/signup.html")
def read_signup():
    return FileResponse("signup.html")

@app.get("/dashboard.html")
@app.head("/dashboard.html")
def read_dashboard():
    return FileResponse(
        "dashboard.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "Expires": "0"}
    )

@app.get("/admin.html")
@app.head("/admin.html")
def read_admin():
    return FileResponse("admin.html")

@app.get("/faq.html")
@app.head("/faq.html")
def read_faq():
    return FileResponse("faq.html")

@app.get("/wsc-logo.png")
@app.head("/wsc-logo.png")
def read_logo():
    return FileResponse("wsc-logo.png")


# Additional public frontend pages
@app.get("/forgot.html")
@app.head("/forgot.html")
def read_forgot():
    return FileResponse("forgot.html")

@app.get("/contact.html")
@app.head("/contact.html")
def read_contact():
    return FileResponse("contact.html")

@app.get("/kyc.html")
@app.head("/kyc.html")
def read_kyc():
    return FileResponse("kyc.html")

@app.get("/status.html")
@app.head("/status.html")
def read_status():
    return FileResponse("status.html")

@app.get("/disclosures.html")
@app.head("/disclosures.html")
def read_disclosures():
    return FileResponse("disclosures.html")

@app.get("/privacy.html")
@app.head("/privacy.html")
def read_privacy():
    return FileResponse("privacy.html")

@app.get("/terms.html")
@app.head("/terms.html")
def read_terms():
    return FileResponse("terms.html")

@app.get("/health")
def health_check():
    return {"status": "ok", "service": "FargoCapitol"}

# 3. Mount the CSS and JS folders
app.mount("/css", StaticFiles(directory="css"), name="css")
app.mount("/js", StaticFiles(directory="js"), name="js")
app.mount("/assets", StaticFiles(directory="assets"), name="assets")
