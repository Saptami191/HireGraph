import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    google_key: str = field(repr=False)
    adzuna_id: str = field(repr=False)
    adzuna_key: str = field(repr=False)
    model: str = "gemini-3.5-flash-lite"
    target: int = 225
    http_budget: int = 36
    batch_size: int = 20
    text_budget: int = 16000
    analysis_concurrency: int = 4
    analysis_requests: int = 40
    recommendation_min_sample: int = 15
    recommendation_min_coverage: float = 0.40
    recommendation_max_quality_issues: float = 0.10

    def __post_init__(self):
        if not 200 <= self.target <= 250 or not 1 <= self.http_budget <= 60:
            raise ValueError("Set target to 200–250 and HTTP budget to 1–60.")

        if (
            not 1 <= self.batch_size <= 50
            or not 1000 <= self.text_budget <= 64000
            or not 1 <= self.analysis_concurrency <= 16
            or not 1 <= self.analysis_requests <= 120
        ):
            raise ValueError(
                "Invalid posting-analysis batch, text, concurrency or request budget."
            )

        if (
            self.recommendation_min_sample < 3
            or not 0 < self.recommendation_min_coverage <= 1
            or not 0 <= self.recommendation_max_quality_issues < 1
        ):
            raise ValueError("Invalid salary recommendation thresholds.")

    @classmethod
    def from_env(cls, overrides=None):
        load_dotenv()
        overrides = overrides or {}

        def lookup(name, default=""):
            return str(overrides.get(name, os.getenv(name, default)))

        names = ("GOOGLE_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY")
        values = [lookup(name).strip() for name in names]
        missing = [name for name, value in zip(names, values) if not value]
        if missing:
            raise ValueError("Missing credentials: " + ", ".join(missing))
        try:
            target = int(lookup("TALENTATLAS_TARGET", "225"))
            budget = int(lookup("TALENTATLAS_HTTP_BUDGET", "36"))
            batch = int(lookup("TALENTATLAS_BATCH_SIZE", "20"))
            text_budget = int(lookup("TALENTATLAS_TEXT_BUDGET", "16000"))
            concurrency = int(lookup("TALENTATLAS_ANALYSIS_CONCURRENCY", "4"))
            requests = int(lookup("TALENTATLAS_ANALYSIS_REQUESTS", "40"))
            minimum = int(lookup("TALENTATLAS_RECOMMENDATION_MIN_SAMPLE", "15"))
            coverage = float(lookup("TALENTATLAS_RECOMMENDATION_MIN_COVERAGE", "0.40"))
            issues = float(
                lookup("TALENTATLAS_RECOMMENDATION_MAX_QUALITY_ISSUES", "0.10")
            )
        except ValueError:
            raise ValueError("Target and HTTP budget must be integers.") from None
        return cls(
            *values,
            lookup("GEMINI_MODEL").strip() or "gemini-3.5-flash-lite",
            target,
            budget,
            batch,
            text_budget,
            concurrency,
            requests,
            minimum,
            coverage,
            issues,
        )
