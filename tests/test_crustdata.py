"""The Crustdata client never attaches a loosely matched company to a buyer."""
from dlra.integrations import crustdata


class Reply:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def company(domain, qoq):
    return {"confidence_score": 0.9, "company_data": {
        "basic_info": {"primary_domain": domain, "all_domains": [domain]},
        "headcount": {"growth_percent": {"qoq": qoq}}}}


def fetch(monkeypatch, matches, domain="kaveri-agro.com"):
    monkeypatch.setenv("CRUSTDATA_API_KEY", "test")
    seen = {}

    def post(url, **kwargs):
        seen.update(kwargs)
        return Reply([{"matches": matches}])

    return crustdata.fetch(domain, post=post), seen


def test_only_a_company_that_owns_the_domain_is_returned(monkeypatch):
    data, seen = fetch(monkeypatch, [company("other.com.br", 5.0), company("kaveri-agro.com", -12.5)])
    assert crustdata.to_fixture("K-1", "KAV", data, "u")["headcount_change_pct"] == -12.5
    assert seen["headers"]["authorization"] == "Bearer test" and seen["headers"]["x-api-version"]
    assert fetch(monkeypatch, [company("other.com.br", 5.0)])[0] == {}
    assert fetch(monkeypatch, [])[0] == {}
