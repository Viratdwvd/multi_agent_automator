### START - paste entire block below (replace file) ###
# fact_check.py
from typing import List, Dict
import re

def simple_claims_from_text(text: str) -> List[str]:
    """
    Extract simple candidate claims from text by splitting on sentences.
    This is a heuristic; for production you'd use an NLP pipeline.
    """
    sents = re.split(r'(?<=[.!?])\s+', text.strip())
    # filter short sentences that look factual (heuristic)
    claims = [s.strip() for s in sents if 10 < len(s) < 200]
    return claims[:6]  # limit claims

def fact_check_claims(claims: List[str], sources: List[Dict]) -> List[Dict]:
    """
    For each claim, search the sources for supporting evidence (substring match in snippets).
    If evidence found, mark as supported, else unsupported.
    """
    results = []
    for c in claims:
        supported = False
        for s in sources:
            text = (s.get("snippet", "") + " " + s.get("title", "")).lower()
            # naive token match: check first few words of claim against source text
            claim_tokens = c.split()[:6]
            if any(tok.lower() in text for tok in claim_tokens):
                supported = True
                break
        results.append({"claim": c, "supported": supported})
    return results

def fact_check_pipeline(report_text: str, sources: List[Dict]) -> str:
    """
    High-level: extract claims, check them against sources. Return a short verdict string.
    """
    claims = simple_claims_from_text(report_text)
    checks = fact_check_claims(claims, sources)
    summary_lines = []
    for ch in checks:
        status = "SUPPORTED" if ch["supported"] else "NOT SUPPORTED"
        summary_lines.append(f"- {ch['claim']}  => {status}")
    return "\n".join(summary_lines)
### END ###
