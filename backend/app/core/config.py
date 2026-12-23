from pathlib import Path
from typing import Literal
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AI·StyleLink API"
    app_env: str = "development"
    debug: bool = True
    database_url: str
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 1440
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str
    smtp_password: str
    smtp_from: str
    gigachat_credentials: str
    gigachat_model: str

    # Pilot defaults preserve the legacy source; enable paid providers explicitly.
    catalog_provider: Literal["yandex_market", "bhapi_wb"] = "bhapi_wb"
    yandex_brand_filter_enabled: bool = False
    yandex_context_brand_filter_enabled: bool = False
    brand_registry_path: Path = Path(__file__).resolve().parents[1] / "data" / "brand_registry.json"
    yandex_size_filter_enabled: bool = False
    yandex_size_registry_path: Path = Path(__file__).resolve().parents[1] / "data" / "yandex_size_registry.json"
    yandex_gender_filter_enabled: bool = False
    yandex_season_relevance_enabled: bool = False
    yandex_gender_registry_path: Path = Path(__file__).resolve().parents[1] / "data" / "yandex_gender_registry.json"
    office_v013_enabled: bool = False
    office_v013_prompt_variant: Literal["A", "B"] = "B"
    office_experiment_iteration3_enabled: bool = False
    office_experiment_plan_review_enabled: bool = False
    office_experiment_card_sizes_enabled: bool = False
    office_experiment_standalone_shirt_blouse_enabled: bool = False
    office_experiment_walk_enabled: bool = False
    office_experiment_alternative_search_enabled: bool = False
    style_techniques_enabled: bool = False
    multi_outfit_planning_enabled: bool = False
    style_techniques_path: Path = Path(__file__).resolve().parents[1] / "data/office/style_techniques_v1.json"
    office_experiment_model_interprets_request: bool = True
    office_experiment_allow_unknown_unit_contents: bool = False
    office_experiment_allow_unknown_gender_after_filter: bool = False
    office_experiment_legacy_budget: bool = False
    office_experiment_diagnostic_constraint_transfer: bool = False
    office_experiment_clean_service_tokens: bool = False
    office_experiment_open_query_types: bool = False
    office_experiment_optional_cotton_fraction: bool = False
    office_experiment_repair_missing_categories: bool = False
    office_experiment_localize_season: bool = False
    office_experiment_localize_style: bool = True
    yandex_request_interval_seconds: float = Field(default=5.0, ge=1.0, le=60.0)
    yandex_request_interval_max_seconds: float | None = Field(default=None, ge=1.0, le=60.0)
    yandex_deferred_retry_enabled: bool = False
    yandex_deferred_retry_initial_seconds: float = Field(default=30.0, gt=0)
    yandex_deferred_retry_step_seconds: float = Field(default=15.0, gt=0)
    yandex_search_max_pages: int = Field(default=3, ge=1, le=5)
    reviews_provider: Literal["yandex_market", "mpdown", "apify", "none"] = "yandex_market"
    bhapi_wb_token: SecretStr = SecretStr("")
    mpdown_api_key: SecretStr = SecretStr("")
    apify_api_token: SecretStr = SecretStr("")
    apify_run_cap_usd: float = Field(default=0.15, gt=0, le=1)
    apify_generation_cap_usd: float = Field(default=1.0, gt=0, le=5)
    apify_reviews_timeout_seconds: float = Field(default=90, gt=0, le=180)
    apify_allow_group_reviews: bool = False
    wb_pickup_point_id: int | None = Field(default=None, gt=0)
    marketplace_search_limit: int = Field(default=20, ge=1, le=30)
    marketplace_max_calls: int = Field(default=150, ge=1, le=500)
    marketplace_max_searches: int = Field(default=6, ge=1, le=6)
    marketplace_timeout_seconds: float = Field(default=120, gt=0, le=240)
    marketplace_review_limit: int = Field(default=20, ge=1, le=20)
    marketplace_review_max_pages: int = Field(default=2, ge=1, le=10)
    outfit_count: int = Field(default=3, ge=1, le=5)
    # Presentation is independent of the existing size_shift_v1 experiment.
    outfit_results_layout: Literal["collage", "cards", "ab"] = "collage"
    polza_api_key: SecretStr = SecretStr("")

    # FashionCLIP ML service
    fashion_clip_url: str = "http://127.0.0.1:8001"
    fashion_clip_timeout_seconds: float = 60.0

    size_shift_url: str = "http://127.0.0.1:8002"
    size_shift_timeout_seconds: float = 60.0

    survey_test_mode: bool = False
    survey_test_period_minutes: int = 10
    survey_period_days: int = 14
    survey_test_email_delay_minutes: int = 15
    survey_email_delay_days: int = 5
    survey_token_lifetime_days: int = 14

    survey_frontend_url: str = "http://localhost:3000/survey"
    survey_reminder_delay_days: int = 3
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
