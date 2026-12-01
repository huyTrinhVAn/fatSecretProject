import httpx
import pytest

from nutriguard.fatsecret import DiskCache, FatSecretClient, FatSecretError
from tests.conftest import load


class FakeFatSecret:
    """httpx MockTransport handler that imitates the token + REST endpoints."""

    def __init__(self, routes: dict, token_status: int = 200):
        self.routes = routes  # path -> list of JSON bodies, returned in order
        self.token_status = token_status
        self.token_requests = 0
        self.api_requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth.fatsecret.com":
            self.token_requests += 1
            assert request.headers["authorization"].startswith("Basic ")
            assert b"grant_type=client_credentials" in request.content
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_client"})
            return httpx.Response(
                200,
                json={
                    "access_token": f"tok{self.token_requests}",
                    "token_type": "Bearer",
                    "expires_in": 86400,
                },
            )
        path = request.url.path.removeprefix("/rest/")
        self.api_requests.append((path, dict(request.url.params), request.headers["authorization"]))
        bodies = self.routes[path]
        return httpx.Response(200, json=bodies.pop(0) if len(bodies) > 1 else bodies[0])


def make_client(fake, cache=None):
    return FatSecretClient(
        "id", "secret", cache=cache, http=httpx.Client(transport=httpx.MockTransport(fake))
    )


def test_search_and_get(tmp_path):
    fake = FakeFatSecret(
        {"foods/search/v1": [load("search_yogurt.json")], "food/v5": [load("food_yogurt.json")]}
    )
    c = make_client(fake)
    results = c.search_foods("greek yogurt")
    assert [r.food_id for r in results] == ["1001", "1002"]
    assert results[1].brand == "Acme"
    food = c.get_food("1001")
    assert food.name == "Test Greek Yogurt"
    # one token reused for both calls, sent as Bearer, format=json added
    assert fake.token_requests == 1
    assert all(auth == "Bearer tok1" for _, _, auth in fake.api_requests)
    assert all(params["format"] == "json" for _, params, _ in fake.api_requests)


def test_search_single_result_object():
    fake = FakeFatSecret({"foods/search/v1": [load("search_single.json")]})
    assert [r.name for r in make_client(fake).search_foods("banana")] == ["Test Banana"]


def test_search_no_results():
    fake = FakeFatSecret({"foods/search/v1": [{"foods": {"total_results": "0"}}]})
    assert make_client(fake).search_foods("zzzz") == []


def test_invalid_token_refreshes_once():
    fake = FakeFatSecret(
        {
            "food/v5": [
                {"error": {"code": 13, "message": "Invalid token"}},
                load("food_yogurt.json"),
            ]
        }
    )
    food = make_client(fake).get_food("1001")
    assert food.food_id == "1001"
    assert fake.token_requests == 2
    assert fake.api_requests[1][2] == "Bearer tok2"


RATE = {"error": {"code": 12, "message": "User is performing too many actions"}}


def test_rate_limit_retries_with_backoff():
    fake = FakeFatSecret({"food/v5": [RATE, RATE, load("food_yogurt.json")]})
    c = make_client(fake)
    slept = []
    c._sleep = slept.append
    assert c.get_food("1001").food_id == "1001"
    assert slept == [1.0, 2.0] and c.rate_limited == 2


def test_rate_limit_gives_up_after_backoffs():
    fake = FakeFatSecret({"food/v5": [RATE, RATE, RATE, RATE, RATE]})
    c = make_client(fake)
    c._sleep = lambda s: None
    with pytest.raises(FatSecretError) as e:
        c.get_food("1")
    assert e.value.code == 12


def test_api_error_raises_with_code():
    fake = FakeFatSecret({"foods/search/v6": [{}], "food/v5": [
        {"error": {"code": 14, "message": "Missing scope: scope 'premier'"}}
    ]})
    with pytest.raises(FatSecretError) as e:
        make_client(fake).get_food("1")
    assert e.value.code == 14


def test_token_failure_mentions_status():
    fake = FakeFatSecret({}, token_status=400)
    with pytest.raises(FatSecretError, match="HTTP 400"):
        make_client(fake).search_foods("x")


def test_cache_avoids_second_request(tmp_path):
    fake = FakeFatSecret({"food/v5": [load("food_yogurt.json")]})
    cache = DiskCache(tmp_path, ttl_hours=24)
    c = make_client(fake, cache)
    c.get_food("1001")
    c.get_food("1001")
    assert len(fake.api_requests) == 1
    assert c.api_calls == 1


def test_cache_expires(tmp_path):
    cache = DiskCache(tmp_path, ttl_hours=0)
    cache.set("food/v5", {"food_id": "1"}, {"x": 1})
    assert cache.get("food/v5", {"food_id": "1"}) is None


def test_missing_credentials():
    with pytest.raises(ValueError):
        FatSecretClient("", "")
