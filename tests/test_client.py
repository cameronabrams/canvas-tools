import pytest

from canvas_tools.client import AuthError, Canvas, CanvasError, encode_params, parse_link_header

from fake_canvas import GOOD_TOKEN, FakeCanvas


@pytest.fixture
def fake():
    f = FakeCanvas({"courses": [{"id": i} for i in range(25)], "users/self": {"id": 7, "name": "Prof"}})
    yield f
    f.close()


def test_encode_params_expands_lists():
    assert encode_params({"include[]": ["a", "b"], "grouped": True, "x": None}) == \
        "include%5B%5D=a&include%5B%5D=b&grouped=true"


def test_parse_link_header():
    h = '<https://x/api/v1/c?page=2>; rel="next", <https://x/api/v1/c?page=5>; rel="last"'
    assert parse_link_header(h) == {"next": "https://x/api/v1/c?page=2", "last": "https://x/api/v1/c?page=5"}


def test_get_all_follows_every_page(fake):
    canvas = Canvas(fake.base_url, GOOD_TOKEN)
    assert [c["id"] for c in canvas.get_all("courses", per_page=10)] == list(range(25))
    assert len(fake.requests) == 3


def test_throttled_requests_are_retried(fake):
    fake.throttle_remaining = 2
    slept = []
    canvas = Canvas(fake.base_url, GOOD_TOKEN, sleep=slept.append)
    assert canvas.whoami()["name"] == "Prof"
    assert len(slept) == 2


def test_throttling_gives_up_eventually(fake):
    fake.throttle_remaining = 10
    canvas = Canvas(fake.base_url, GOOD_TOKEN, max_retries=2, sleep=lambda s: None)
    with pytest.raises(CanvasError) as e:
        canvas.whoami()
    assert e.value.status == 429


def test_bad_token_is_an_auth_error(fake):
    with pytest.raises(AuthError):
        Canvas(fake.base_url, "nope").whoami()


def test_token_not_in_repr():
    assert GOOD_TOKEN not in repr(Canvas("https://x", GOOD_TOKEN))


def test_requests_slow_down_as_the_quota_runs_low(fake):
    slept = []
    canvas = Canvas(fake.base_url, GOOD_TOKEN, sleep=slept.append)
    fake.rate_remaining = 650.0
    canvas.whoami()
    assert slept == []
    fake.rate_remaining = 40.0
    canvas.whoami()
    assert slept == [4.0]


def test_graphql_errors_are_raised():
    f = FakeCanvas({"/api/graphql": {"data": None, "errors": [{"message": "insufficient permissions"}]}})
    try:
        with pytest.raises(CanvasError, match="GraphQL: insufficient permissions"):
            Canvas(f.base_url, GOOD_TOKEN).graphql("mutation { x }")
    finally:
        f.close()
