from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    field_validator,
)

Country = Literal[
    "gb",
    "us",
    "at",
    "au",
    "be",
    "br",
    "ca",
    "ch",
    "de",
    "es",
    "fr",
    "in",
    "it",
    "mx",
    "nl",
    "nz",
    "pl",
    "sg",
    "za",
]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Level = Literal[
    "intern",
    "junior",
    "mid",
    "senior",
    "lead",
    "staff",
    "principal",
    "manager",
    "director",
    "executive",
    "any",
]
Requirement = Literal["role", "geography", "seniority"]


_url_adapter = TypeAdapter(HttpUrl)


def normalize_posting_url(value: str) -> str:
    return str(_url_adapter.validate_python(value))


PostingUrl = Annotated[str, AfterValidator(normalize_posting_url)]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HiringRequest(Schema):
    role: Text | None = None
    country: str | None = None
    location: Text | None = None
    nationwide: bool = False
    seniority: Level = "any"
    max_days_old: int | None = Field(default=None, ge=1, le=365)

    @field_validator("seniority", mode="before")
    @classmethod
    def default_seniority(cls, value):
        # Older reports and structured model responses can use null.
        return "any" if value is None else value


class ClarificationQuestion(Schema):
    field: Requirement
    question: str


class ClarificationResult(Schema):
    questions: list[ClarificationQuestion]
    answer: str


class SearchPlan(Schema):
    title_variants: list[Text] = Field(min_length=1, max_length=8)
    country: Country
    location: Text | None
    seniority: Level
    max_days_old: int = Field(ge=1, le=365)
    target: int = Field(ge=200, le=250)


class SearchArgs(Schema):
    title: Text
    country: Country
    location: Text | None
    max_days_old: int = Field(ge=1, le=365)
    start_page: int = Field(ge=1, le=10, strict=True)
    pages: int = Field(ge=1, le=5, strict=True)


class SalaryInformation(Schema):
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)
    predicted: bool | None = None
    raw_minimum: str | None = None
    raw_maximum: str | None = None
    raw_prediction: str | None = None
    currency: str | None = None
    inferred_currency: str | None = None
    period: Literal["annual", "monthly", "weekly", "daily", "hourly"] | None = None
    period_source: str = "unknown"
    period_metadata: dict[str, str] = Field(default_factory=dict)


class SalaryDecision(Schema):
    provider_id: str
    currency: str | None
    currency_source: Literal["provider", "matched_ad_text", "country_feed"]
    employment: str
    predicted: bool | None
    period: str | None
    period_source: str
    reason: str
    factor: int | None = None
    annual_midpoint: float | None = None


class JobPosting(Schema):
    provider_id: Text
    title: Text
    url: PostingUrl
    created: AwareDatetime
    employer: str = ""
    location: str = ""
    area: list[str] = Field(default_factory=list)
    description: str = ""
    contract_type: str | None = None
    contract_time: str | None = None
    salary: SalaryInformation = Field(default_factory=SalaryInformation)


class RunWarning(Schema):
    code: str
    message: str
    status: int | None = None


class ToolResult(Schema):
    postings: list[JobPosting] = Field(default_factory=list)
    warnings: list[RunWarning] = Field(default_factory=list)


class MarketInsight(Schema):
    statement: str
    confidence: Literal["High", "Medium", "Low"]
    evidence_count: int = Field(ge=0)


class Compensation(Schema):
    currency: str
    sample_size: int
    median_midpoint: float
    median_minimum: float | None = None
    median_maximum: float | None = None
    q1: float | None = None
    q3: float | None = None


class Evidence(Schema):
    provider_id: str
    title: str
    employer: str
    location: str
    url: PostingUrl
    created: AwareDatetime
    salary: SalaryInformation
    area: list[str] = Field(default_factory=list)
    contract_type: str | None = None
    contract_time: str | None = None


class MarketAnalysis(Schema):
    summary: str
    retrieved_count: int
    relevant_count: int
    oldest_posting: datetime | None
    newest_posting: datetime | None
    recent_count_30_days: int
    top_employers: dict[str, int]
    skills: dict[str, int]
    compensation: Compensation | None
    insights: list[MarketInsight]
    suggested_title: str | None
    suggested_salary_band: tuple[float, float] | None
    salary_recommendation_reason: str | None = None
    suggested_skills: list[str]
    outlook: Literal["Favourable", "Competitive", "Hard to fill"]
    outlook_basis: str
    evidence: list[Evidence]
    salary_exclusions: dict[str, int] = Field(default_factory=dict)


class MarketBrief(MarketAnalysis):
    synthetic: bool = False
    request: HiringRequest
    search_plan: SearchPlan | None
    clarification_history: list[ClarificationResult]
    notes: list[str]
    assumptions: list[str]
    warnings: list[RunWarning]


CHECKPOINT_SCHEMA_TYPES = (
    HiringRequest,
    ClarificationQuestion,
    ClarificationResult,
    SearchPlan,
    SearchArgs,
    SalaryInformation,
    SalaryDecision,
    JobPosting,
    RunWarning,
    ToolResult,
    MarketInsight,
    Compensation,
    Evidence,
    MarketAnalysis,
    MarketBrief,
)
