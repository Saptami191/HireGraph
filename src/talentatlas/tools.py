from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from langchain_core.tools import tool
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import Settings
from .salary import salary_from_ad
from .schemas import (
    JobPosting,
    RunWarning,
    SearchArgs,
    SearchPlan,
    ToolResult,
)

PAGE_SIZE = 50


@dataclass
class Budget:
    remaining: int
    attempts: list[dict] = field(default_factory=list)


class SearchFailure(Exception):
    def __init__(self, code, message, status=None):
        self.warning = RunWarning(code=code, message=message, status=status)
        super().__init__(message)


class TransientFailure(SearchFailure):
    def __init__(self, code, message, status=None, retry_after=0.0):
        super().__init__(code, message, status)
        self.retry_after = retry_after


def retry_delay(value):
    if not value:
        return 0.0
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(
                0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
            )
        except (ValueError, TypeError, OverflowError):
            return 0.0


def posting_from_ad(raw, secrets=()):
    location = raw.get("location") or {}
    provider_id = str(raw["id"])
    if not provider_id.isprintable():
        raise ValueError("Invalid provider ID")
    url = urlsplit(raw["redirect_url"])
    query = [
        (key, value)
        for key, value in parse_qsl(url.query, keep_blank_values=True)
        if key.casefold() in {"v", "se", "utm_medium", "utm_source"}
        and value not in secrets
    ]
    description = (raw.get("description") or "")[:500]
    return JobPosting(
        provider_id=provider_id,
        title=raw["title"],
        url=urlunsplit(
            (url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, urlencode(query), "")
        ),
        created=raw["created"],
        employer=(raw.get("company") or {}).get("display_name") or "",
        location=location.get("display_name") or "",
        area=location.get("area") or [],
        description=description,
        contract_type=raw.get("contract_type"),
        contract_time=raw.get("contract_time"),
        salary=salary_from_ad(raw, raw["title"] + " " + description),
    )


class Adzuna:
    def __init__(
        self, settings: Settings, transport: httpx.BaseTransport | None = None
    ):
        self.settings = settings
        self.transport = transport

    def _page(self, transport, args, page, budget):
        if budget.remaining <= 0:
            raise SearchFailure(
                "http_budget", "The run reached its Adzuna HTTP request limit."
            )
        budget.remaining -= 1
        attempt = {
            "title": args.title,
            "country": args.country,
            "location": args.location,
            "max_days_old": args.max_days_old,
            "page": page,
            "status": None,
            "outcome": "transport_error",
            "provider_rows": None,
        }
        budget.attempts.append(attempt)
        params = {
            "title_only": args.title,
            "max_days_old": args.max_days_old,
            "results_per_page": PAGE_SIZE,
            "sort_by": "relevance",
            "app_id": self.settings.adzuna_id,
            "app_key": self.settings.adzuna_key,
        }
        if args.location:
            params["where"] = args.location
        url = httpx.URL(
            f"https://api.adzuna.com/v1/api/jobs/{args.country}/search/{page}",
            params=params,
        )
        request = httpx.Request(
            "GET",
            url,
            headers={"Accept": "application/json"},
            extensions={"timeout": httpx.Timeout(10, connect=4).as_dict()},
        )
        try:
            # The transport avoids HTTPX client's INFO logging of credential-bearing URLs.
            response = transport.handle_request(request)
            try:
                status = response.status_code
                attempt.update(status=status, outcome="http_response")
                if status == 429 or status >= 500:
                    delay = retry_delay(response.headers.get("Retry-After"))
                    code = (
                        "adzuna_rate_limit" if status == 429 else "adzuna_unavailable"
                    )
                    message = f"Adzuna returned HTTP {status}."
                    if delay > 10:
                        raise SearchFailure(
                            code, message + " Retry-After exceeds 10 seconds.", status
                        )
                    raise TransientFailure(code, message, status, delay)
                if status != 200:
                    raise SearchFailure(
                        "adzuna_http", f"Adzuna returned HTTP {status}.", status
                    )
                response.read()
                rows = response.json()["results"]
                if not isinstance(rows, list):
                    raise TypeError
                attempt["provider_rows"] = len(rows)
                return rows
            finally:
                response.close()
        except httpx.TransportError:
            attempt["outcome"] = "transport_error"
            raise TransientFailure(
                "adzuna_network", "Adzuna connection failed or timed out."
            ) from None
        except (KeyError, ValueError, TypeError):
            attempt["outcome"] = "invalid_response"
            raise SearchFailure(
                "adzuna_response", "Adzuna returned an invalid response."
            ) from None

    def search(self, transport, args, budget, seen):
        result = ToolResult()
        exponential = wait_exponential(multiplier=0.5, max=4)
        for page in range(args.start_page, min(args.start_page + args.pages, 11)):
            query = (args.title, args.max_days_old, page)
            if query in seen:
                continue
            seen.add(query)
            retry = Retrying(
                retry=retry_if_exception_type(TransientFailure),
                stop=lambda state: (
                    stop_after_attempt(3)(state) or budget.remaining <= 0
                ),
                wait=lambda state: max(
                    exponential(state), state.outcome.exception().retry_after
                ),
                reraise=True,
            )
            try:
                rows = retry(self._page, transport, args, page, budget)
            except SearchFailure as error:
                result.warnings.append(error.warning)
                break
            invalid = 0
            for row in rows:
                try:
                    result.postings.append(
                        posting_from_ad(
                            row,
                            (
                                self.settings.adzuna_id,
                                self.settings.adzuna_key,
                                self.settings.google_key,
                            ),
                        )
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    invalid += 1
            if invalid:
                result.warnings.append(
                    RunWarning(
                        code="invalid_posting",
                        message=f"Skipped {invalid} malformed ads.",
                    )
                )
            if len(rows) < PAGE_SIZE:
                break
        return result

    def bindable_tool(self, plan: SearchPlan, transport, budget: Budget, seen: set):
        @tool(args_schema=SearchArgs)
        def search_adzuna(title, country, location, max_days_old, start_page, pages):
            """Search real Adzuna job postings for a planned title and page range."""
            args = SearchArgs(
                title=title,
                country=country,
                location=location,
                max_days_old=max_days_old,
                start_page=start_page,
                pages=pages,
            )
            if (
                args.title not in plan.title_variants
                or args.country != plan.country
                or args.location != plan.location
                or args.max_days_old != plan.max_days_old
                or args.start_page + args.pages > 11
            ):
                return ToolResult(
                    warnings=[
                        RunWarning(
                            code="out_of_plan",
                            message="Tool arguments fell outside the search plan.",
                        )
                    ]
                )
            return self.search(transport, args, budget, seen)

        return search_adzuna
