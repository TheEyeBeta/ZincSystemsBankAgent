from pydantic_settings import BaseSettings
from enum import Enum


class Environment(str, Enum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    database_url: str = "postgresql://user:password@localhost:5432/zinc_bank_recon"
    openai_api_key: str = ""
    sendgrid_api_key: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    environment: Environment = Environment.DEVELOPMENT

    # Matching engine thresholds
    fuzzy_match_date_tolerance_days: int = 3
    fuzzy_match_description_threshold: float = 0.85
    rounding_tolerance: float = 0.02
    suspicious_round_amount_threshold: float = 5000.00
    anomaly_unmatched_percentage: float = 0.50

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
