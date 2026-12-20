import json

from findhub_contract import PROBLEM_STATUS, ProblemCode

from findhub_gateway.api.problems import problem_response
from findhub_gateway.errors import ProblemError


def test_problem_response_shape() -> None:
    resp = problem_response(ProblemError(ProblemCode.LOCATE_TIMEOUT, "late", title="Too slow"))
    assert resp.status_code == 504
    assert resp.media_type == "application/problem+json"
    assert json.loads(bytes(resp.body)) == {
        "type": "https://findhub.local/problems/locate_timeout",
        "title": "Too slow",
        "status": 504,
        "code": "locate_timeout",
        "detail": "late",
    }


def test_every_code_has_default_title_and_status() -> None:
    for code in ProblemCode:
        resp = problem_response(ProblemError(code))
        assert resp.status_code == PROBLEM_STATUS[code]
        assert json.loads(bytes(resp.body))["title"]
