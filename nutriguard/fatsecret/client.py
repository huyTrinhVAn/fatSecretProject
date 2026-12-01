"""fatsecret Platform client (OAuth2 client credentials, Basic tier).

Basic tier, tested 2026-11-30: foods.search only works on v1; food.get works on v2-v6.
"""

import time

import httpx

from .cache import DiskCache
from .models import Food, FoodSummary, as_list

TOKEN_URL = "https://oauth.fatsecret.com/connect/token"
API_BASE = "https://platform.fatsecret.com/rest"
SEARCH_PATH = "foods/search/v1"
GET_PATH = "food/v5"

ERR_INVALID_TOKEN = 13
ERR_RATE_LIMIT = 12  # "User is performing too many actions" (seen in eval run 20261130-230807)
RATE_LIMIT_BACKOFF_S = (1.0, 2.0, 4.0)


class FatSecretError(Exception):
    def __init__(self, code: int | None, message: str):
        super().__init__(f"fatsecret error {code}: {message}")
        self.code = code
        self.message = message


class FatSecretClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        cache: DiskCache | None = None,
        http: httpx.Client | None = None,
        scope: str = "basic",
    ):
        if not client_id or not client_secret:
            raise ValueError("FATSECRET_CLIENT_ID / FATSECRET_CLIENT_SECRET are not set")
        self._auth = (client_id, client_secret)
        self._scope = scope
        self._cache = cache
        self._http = http or httpx.Client(timeout=20)
        self._token: str | None = None
        self._token_expires_at = 0.0
        self.api_calls = 0  # real HTTP calls to the data API (not cache hits)
        self.rate_limited = 0  # times fatsecret answered with error 12 / HTTP 429
        self._sleep = time.sleep  # replaced in tests

    # --- auth -------------------------------------------------------------
    def _get_token(self, force: bool = False) -> str:
        if not force and self._token and time.time() < self._token_expires_at - 300:
            return self._token
        try:
            r = self._http.post(
                TOKEN_URL,
                auth=self._auth,
                data={"grant_type": "client_credentials", "scope": self._scope},
            )
        except httpx.HTTPError as e:
            raise FatSecretError(None, f"token request failed: {e}") from e
        if r.status_code != 200:
            # Most common cause: this machine's IP is not in the fatsecret IP allow-list.
            raise FatSecretError(None, f"token request HTTP {r.status_code}: {r.text[:200]}")
        body = r.json()
        self._token = body["access_token"]
        self._token_expires_at = time.time() + float(body.get("expires_in", 86400))
        return self._token

    # --- raw call ---------------------------------------------------------
    def _call(self, path: str, params: dict) -> dict:
        params = {**params, "format": "json"}
        if self._cache and (hit := self._cache.get(path, params)) is not None:
            return hit

        refreshed = False
        backoffs = list(RATE_LIMIT_BACKOFF_S)
        while True:
            token = self._get_token(force=refreshed)
            try:
                r = self._http.get(
                    f"{API_BASE}/{path}",
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.HTTPError as e:
                raise FatSecretError(None, f"request failed: {e}") from e
            self.api_calls += 1
            if r.status_code == 429:
                err = {"code": ERR_RATE_LIMIT, "message": "HTTP 429"}
            elif r.status_code >= 400:
                raise FatSecretError(None, f"HTTP {r.status_code}: {r.text[:200]}")
            else:
                body = r.json()
                err = body.get("error")
            if not err:
                break
            code = err.get("code")
            if code == ERR_INVALID_TOKEN and not refreshed:
                refreshed = True  # token expired or revoked: refresh once
                continue
            if code == ERR_RATE_LIMIT and backoffs:
                self.rate_limited += 1
                self._sleep(backoffs.pop(0))
                continue
            raise FatSecretError(code, err.get("message", ""))

        if self._cache:
            self._cache.set(path, params, body)
        return body

    # --- public API ---------------------------------------------------------
    def search_foods(self, query: str, max_results: int = 5) -> list[FoodSummary]:
        body = self._call(
            SEARCH_PATH, {"search_expression": query, "max_results": max(1, min(max_results, 50))}
        )
        foods = (body.get("foods") or {}).get("food")
        return [FoodSummary.from_api(f) for f in as_list(foods)]

    def get_food(self, food_id: str) -> Food:
        body = self._call(GET_PATH, {"food_id": str(food_id)})
        if "food" not in body:
            raise FatSecretError(None, f"no food in response for id {food_id}")
        return Food.from_api(body["food"])
