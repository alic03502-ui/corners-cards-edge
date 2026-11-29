
"""GOAL API client for Corners & Cards Edge."""

import os
from typing import Any, Optional

import requests

BASE_URL = "https://api.goal-api.com/v1"
DEFAULT_TIMEOUT = 20


class GoalAPIError(Exception):
    """Raised when a GOAL API request fails."""


class GoalAPIClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = BASE_URL,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        if not api_key:
            raise ValueError("GOAL_API_KEY is missing.")

        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

        self.session.headers.update({
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        })

        self.request_limit: Optional[int] = None
        self.request_count = 0

    def set_request_budget(self, limit: Optional[int]) -> None:
        """Start a fresh API request budget."""
        if limit is not None and limit < 1:
            raise ValueError("Request budget must be positive.")

        self.request_limit = limit
        self.request_count = 0

    def get_request_usage(self) -> dict:
        remaining = None

        if self.request_limit is not None:
            remaining = max(
                0,
                self.request_limit - self.request_count,
            )

        return {
            "requests_used": self.request_count,
            "request_limit": self.request_limit,
            "requests_remaining": remaining,
        }

    def get(
        self,
        path: str,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:

        # Hard protection: no request can pass this check
        # once the configured budget has been consumed.
        if (
            self.request_limit is not None
            and self.request_count >= self.request_limit
        ):
            raise GoalAPIError(
                f"Local API request budget exhausted "
                f"({self.request_limit} requests)."
            )

        # Count every attempt, including failed requests.
        self.request_count += 1

        url = f"{self.base_url}/{path.lstrip('/')}"

        try:
            response = self.session.get(
                url,
                params=params,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GoalAPIError(
                f"Could not reach GOAL API: {exc}"
            ) from exc

        if not response.ok:
            raise GoalAPIError(
                f"GOAL API HTTP {response.status_code}: "
                f"{response.text[:500]}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise GoalAPIError(
                "GOAL API returned a non-JSON response."
            ) from exc

        if not isinstance(payload, dict):
            raise GoalAPIError(
                "Unexpected API response format."
            )

        if payload.get("success") is False:
            message = (
                payload.get("message")
                or payload.get("error")
                or "Unknown API error"
            )
            raise GoalAPIError(str(message))

        return payload

    def get_live_fixtures(self):
        return self.get("/fixtures/live")

    def get_results(
        self,
        date_from: str,
        date_to: str,
        limit: int = 500,
        offset: int = 0,
        extra_params: Optional[dict] = None,
    ):
        params = {
            "from": date_from,
            "to": date_to,
            "limit": limit,
            "offset": offset,
        }

        if extra_params:
            params.update(extra_params)

        return self.get("/results", params=params)

    def get_fixture_statistics(
        self,
        fixture_id: str,
        half: str = "full",
    ):
        return self.get(
            f"/fixtures/{fixture_id}/statistics",
            params={"half": half},
        )

    def get_fixture_cards(self, fixture_id: str):
        return self.get(f"/fixtures/{fixture_id}/cards")

    def get_fixture_events(self, fixture_id: str):
        return self.get(f"/fixtures/{fixture_id}/events")


def client_from_streamlit_secrets():
    """Load the API key from Streamlit secrets or environment."""

    api_key = ""

    try:
        import streamlit as st
        api_key = str(
            st.secrets.get("GOAL_API_KEY", "")
        ).strip()
    except Exception:
        pass

    if not api_key:
        api_key = os.getenv("GOAL_API_KEY", "").strip()

    return GoalAPIClient(api_key)

