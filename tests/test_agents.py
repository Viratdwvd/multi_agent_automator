# tests/test_agents.py
import pytest
from agents import ResearchAgent
from fact_check import simple_claims_from_text, fact_check_claims

def test_search_returns_list():
    ra = ResearchAgent(num_results=2)
    res = ra.search('python programming language')
    assert isinstance(res, list)
    if res:
        assert 'title' in res[0] and 'snippet' in res[0] and 'link' in res[0]

def test_fact_check_simple():
    report = 'EV adoption is growing quickly. Charging infrastructure remains lacking.'
    claims = simple_claims_from_text(report)
    assert isinstance(claims, list)
    sources = [{'title':'EV news','snippet':'EV adoption is growing in cities'}, {'title':'Charging','snippet':'Many areas lack charging'}]
    checks = fact_check_claims(claims, sources)
    assert isinstance(checks, list)
    assert all('claim' in c and 'supported' in c for c in checks)
