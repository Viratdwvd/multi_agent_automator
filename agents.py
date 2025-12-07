# # agents.py
# agents.py
import os
import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Optional
import sqlite3
import hashlib
import json
import logging
from datetime import datetime, timedelta

# Local HF model placeholders (lazy loaded)
_hf_model = None
_hf_tokenizer = None

CACHE_DB = os.getenv("CACHE_DB", "./cache.db")
CACHE_TTL_HOURS = 24  # refresh cached search results after 24 hours

# -------------- SQLite cache helpers --------------
def _get_db_conn():
    conn = sqlite3.connect(CACHE_DB, check_same_thread=False)
    conn.execute(
        """
    CREATE TABLE IF NOT EXISTS search_cache (
        qhash TEXT PRIMARY KEY,
        query TEXT,
        result_json TEXT,
        created_at TEXT
    );
    """
    )
    conn.commit()
    return conn


def _hash_query(q: str) -> str:
    return hashlib.sha256(q.encode("utf-8")).hexdigest()


def _read_cache(q: str) -> Optional[List[Dict]]:
    try:
        conn = _get_db_conn()
        qh = _hash_query(q)
        row = conn.execute(
            "SELECT result_json, created_at FROM search_cache WHERE qhash = ?", (qh,)
        ).fetchone()
        conn.close()
        if row:
            created = datetime.fromisoformat(row[1])
            if datetime.utcnow() - created < timedelta(hours=CACHE_TTL_HOURS):
                return json.loads(row[0])
    except Exception as e:
        logging.exception("Cache read error: %s", e)
    return None


def _write_cache(q: str, results: List[Dict]):
    try:
        conn = _get_db_conn()
        qh = _hash_query(q)
        conn.execute(
            "INSERT OR REPLACE INTO search_cache (qhash, query, result_json, created_at) VALUES (?, ?, ?, ?)",
            (qh, q, json.dumps(results), datetime.utcnow().isoformat()),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logging.exception("Cache write error: %s", e)

import json
import re

def fact_check_pipeline(report_md: str, research_results: List[Dict]) -> str:
    """
    Use Gemini (via llm_call) to fact-check key claims from the markdown report
    against the provided research_results.

    Returns a human-readable multi-line string with emojis + verdicts.
    """

    # Build a compact plain-text view of sources for the LLM
    sources_text_lines = []
    for i, src in enumerate(research_results, start=1):
        title = src.get("title", "").strip()
        snippet = src.get("snippet", "").strip()
        link = src.get("link", "").strip()
        line = f"[{i}] {title} — {snippet}"
        if link:
            line += f" (URL: {link})"
        sources_text_lines.append(line)
    sources_text = "\n".join(sources_text_lines) if sources_text_lines else "NO_SOURCES"

    system = (
        "You are a meticulous fact-checking assistant. "
        "You receive a Markdown report and a list of web research snippets. "
        "Your job is to extract the main factual claims from the report and verify each one "
        "using ONLY the provided sources. "
        "Be strict and avoid hallucinations."
    )

    user = (
        "Report (in Markdown):\n"
        f"{report_md}\n\n"
        "Sources:\n"
        f"{sources_text}\n\n"
        "Instructions:\n"
        "1. Extract the main factual claims from the report (especially numeric / time-bound / strong statements).\n"
        "2. For each claim, classify it as one of:\n"
        "   - 'supported' (clearly backed by the sources)\n"
        "   - 'partially_supported' (some evidence but not fully precise)\n"
        "   - 'not_supported' (contradicted or not found in sources)\n"
        "3. For each claim, provide a short rationale referencing relevant source numbers.\n\n"
        "Output format:\n"
        'Return ONLY a JSON array (no extra text), like:\n'
        "[\n"
        '  {\n'
        '    \"claim\": \"India EV sales exceeded 2 million units in 2024.\",\n'
        '    \"verdict\": \"supported\",\n'
        '    \"rationale\": \"Matches source [1] which states EV sales surpassed 2 million units in 2024.\"\n'
        "  },\n"
        '  {\n'
        '    \"claim\": \"India has already achieved 30% EV penetration.\",\n'
        '    \"verdict\": \"not_supported\",\n'
        '    \"rationale\": \"Sources state the target is 30% by 2030, not already achieved.\"\n'
        "  }\n"
        "]"
    )

    raw = llm_call(system, user, max_length=768, temperature=0.2)

    # Try to parse JSON robustly
    data = []
    try:
        data = json.loads(raw)
    except Exception:
        # Attempt to extract a JSON array substring
        m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(0))
            except Exception:
                data = []

    if not isinstance(data, list):
        data = []

    verdict_emoji = {
        "supported": "✅",
        "partially_supported": "⚠️",
        "not_supported": "❌",
    }

    lines = []
    if data:
        for item in data:
            claim = str(item.get("claim", "")).strip()
            verdict = str(item.get("verdict", "")).strip().lower()
            rationale = str(item.get("rationale", "")).strip()

            emoji = verdict_emoji.get(verdict, "❓")
            if not claim:
                continue

            block = [
                f"{emoji} {claim}",
                f"Verdict: {verdict or 'unknown'}",
                f"Reason: {rationale or 'No rationale provided.'}",
            ]
            lines.append("\n".join(block))
    else:
        lines.append(
            "Fact-checking could not be completed reliably based on the provided sources. "
            "Either the model returned invalid JSON or there were no usable sources."
        )

    return "\n\n".join(lines)


# -------------- Research Agent (DuckDuckGo scrape + cache) --------------
class ResearchAgent:
    def __init__(self, num_results: int = 5):
        self.num_results = num_results

    def search(self, query: str) -> List[Dict]:
        # Check cache first
        cached = _read_cache(query)
        if cached:
            return cached

        results: List[Dict] = []
        try:
            url = "https://html.duckduckgo.com/html/"
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0 Safari/537.36"
                )
            }
            r = requests.post(url, data={"q": query}, headers=headers, timeout=10)
            r.raise_for_status()

            soup = BeautifulSoup(r.text, "html.parser")

            # Links
            links = soup.find_all("a", class_="result__a", limit=self.num_results)
            # Snippets are sometimes in <a class="result__snippet"> or <div class="result__snippet">
            snippet_tags = soup.find_all(class_="result__snippet", limit=self.num_results)

            for i, a in enumerate(links):
                title = a.get_text(strip=True)
                href = a.get("href")
                snippet = ""
                if i < len(snippet_tags):
                    snippet = snippet_tags[i].get_text(strip=True)
                results.append(
                    {
                        "title": title,
                        "snippet": snippet,
                        "link": href,
                    }
                )

            # Simple debug if nothing found
            if not results:
                logging.warning("ResearchAgent: no results parsed for query=%r", query)

        except Exception as e:
            logging.exception("ResearchAgent error: %s", e)

        _write_cache(query, results)
        return results




# -------------- LLM wrapper with echo-protection & retry --------------
def llm_call(system: str, user: str, max_length: int = 768, temperature: float = 0.7) -> str:
    """
    LLM wrapper:

      1) Gemini via GOOGLE_API_KEY  (preferred)
         - model name taken from GEMINI_MODEL env var, or sensible default
      2) Local HuggingFace seq2seq fallback (flan-t5-small or HF_MODEL_NAME)

    Returns a plain text string (no JSON parsing here).
    """
    google_key = os.getenv("GOOGLE_API_KEY", "").strip()

    # ---------- 1) GEMINI (preferred) ----------
    if google_key:
        try:
            import google.generativeai as genai

            genai.configure(api_key=google_key)

            # Allow overriding via env; otherwise use a modern default you know is enabled
            model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

            # Some SDKs like plain id ("gemini-2.5-flash"), some use "models/..."
            # Try both forms transparently.
            candidate_names = [model_name]
            if not model_name.startswith("models/"):
                candidate_names.append(f"models/{model_name}")

            last_error = None
            for name in candidate_names:
                try:
                    model = genai.GenerativeModel(name)
                    prompt = f"System: {system}\nUser: {user}"
                    resp = model.generate_content(prompt)

                    text = ""
                    if hasattr(resp, "text") and resp.text:
                        text = resp.text
                    elif getattr(resp, "candidates", None):
                        # Fallback: extract first candidate text if available
                        cand = resp.candidates[0]
                        if getattr(cand, "content", None) and getattr(cand.content, "parts", None):
                            parts = [p.text for p in cand.content.parts if hasattr(p, "text")]
                            text = " ".join(parts)

                    if text:
                        return text.strip()
                except Exception as e2:
                    last_error = e2
                    logging.debug("Gemini model '%s' failed: %s", name, e2)

            if last_error:
                raise last_error

        except Exception as e:
            logging.exception("Gemini call failed: %s", e)
            # fall through to local HF

    # ---------- 2) LOCAL HUGGINGFACE FALLBACK ----------
    global _hf_model, _hf_tokenizer
    try:
        from transformers import AutoTokenizer, AutoModelForSeq2SeqLM, pipeline

        if _hf_model is None:
            model_name = os.getenv("HF_MODEL_NAME", "google/flan-t5-small")
            _hf_tokenizer = AutoTokenizer.from_pretrained(model_name)
            _hf_model = AutoModelForSeq2SeqLM.from_pretrained(model_name)

        pipe = pipeline(
            "text2text-generation",
            model=_hf_model,
            tokenizer=_hf_tokenizer,
            device=-1
        )

        prompt = f"System: {system}\nUser: {user}"
        out = pipe(
            prompt,
            max_length=max_length,
            do_sample=True,
            top_k=50,
            top_p=0.95,
            temperature=float(temperature),
        )

        if isinstance(out, list):
            return out[0].get("generated_text", "").strip()
        return str(out).strip()

    except Exception as e:
        logging.exception("Local HF fallback failed: %s", e)
        return f"[LLM ERROR] {e}"


# -------------- Analysis Agent (strict JSON output) --------------
class AnalysisAgent:
    def __init__(self):
        pass

    def summarize_research(self, research: List[Dict]) -> str:
        """
        Ask the LLM to return ONLY valid JSON with keys:
          - trends: [..] (3 short strings)
          - evidence: [..] (3 short strings referencing sources)
          - actions: [..] (3 short strings)
        Return normalized JSON string if successful, else return raw model output.
        """
        # Build research text
        parts = []
        for r in research:
            t = r.get("title", "")
            s = r.get("snippet", "")
            l = r.get("link", "")
            if t or s:
                parts.append(f"Title: {t}\nSnippet: {s}\nLink: {l}")
        research_text = "\n\n".join(parts) if parts else "No sources found."

        system = "You are an analyst that extracts trends, evidence and actions from the research text."
        user = (
            "Research:\n\n"
            f"{research_text}\n\n"
            "OUTPUT SPEC (VERY IMPORTANT): Reply ONLY with a valid JSON object and nothing else. "
            "The JSON must have exactly three keys: 'trends', 'evidence', 'actions'. "
            "- 'trends' is a list of 3 short strings (<= 100 chars each). "
            "- 'evidence' is a list of 3 short strings each referencing a source line as evidence. "
            "- 'actions' is a list of 3 short action strings.\n\n"
            "Example (must match this shape exactly):\n"
            '{"trends": ["t1","t2","t3"], "evidence": ["e1","e2","e3"], "actions": ["a1","a2","a3"]}\n\n'
            "Do NOT include any commentary or markdown — ONLY the JSON."
        )

        out = llm_call(system, user, max_length=900, temperature=0.7)

        # Try robust JSON extraction
        try:
            start = out.find("{")
            end = out.rfind("}")
            if start != -1 and end != -1 and end > start:
                candidate = out[start:end + 1]
                parsed = json.loads(candidate)
                if all(k in parsed for k in ("trends", "evidence", "actions")):
                    # Normalize and return JSON string
                    return json.dumps(parsed)
        except Exception:
            logging.debug("AnalysisAgent: JSON parse failed for output: %s", out[:400])

        # Fallback: return raw output
        return out


# -------------- Writer Agent (parse JSON -> local Markdown) --------------
class WriterAgent:
    def __init__(self):
        pass

    def make_report(self, insights_text: str) -> str:
        """
        insights_text is expected to be a JSON string produced by AnalysisAgent.
        Parse and generate Markdown locally to avoid echo behavior.
        If JSON parse fails, request a strict conversion from the LLM as fallback.
        """
        # Try parsing as JSON first
        try:
            payload = json.loads(insights_text)
            trends = payload.get("trends", [])
            evidence = payload.get("evidence", [])
            actions = payload.get("actions", [])

            md_lines = []
            md_lines.append("# Automated Report")
            md_lines.append("")
            md_lines.append("## Executive Summary")
            if trends:
                md_lines.append("This report summarizes the top trends and recommended actions found in the research.")
            else:
                md_lines.append("No clear trends were extracted from the research.")
            md_lines.append("")
            md_lines.append("## Key Insights")
            for i, t in enumerate(trends, start=1):
                ev = evidence[i - 1] if i - 1 < len(evidence) else ""
                md_lines.append(f"{i}. **{t}**  \n   Evidence: {ev}")
            md_lines.append("")
            md_lines.append("## Recommended Actions")
            for a in actions:
                md_lines.append(f"- {a}")
            return "\n".join(md_lines)

        except Exception as e:
            logging.debug("WriterAgent: JSON parse failed, falling back to LLM conversion: %s", e)
            # Fallback: strict conversion via LLM
            system = "You are a formatter: convert the input to a concise MARKDOWN report."
            user = (
                f"Input analysis (convert to MARKDOWN ONLY):\n\n{insights_text}\n\n"
                "IMPORTANT: Output ONLY the MARKDOWN report text — no commentary or instructions."
            )
            md = llm_call(system, user, max_length=900, temperature=0.7)
            # Safety check
            if any(tok in md.lower() for tok in ("please", "output", "instructions")) and len(md) < 50:
                return "[WRITER ERROR] LLM returned instructions instead of markdown. Consider using hosted model."
            return md


# -------------- Orchestrator helper (optional local test helper) --------------
if __name__ == "__main__":
    # Simple local test when running agents.py directly
    ra = ResearchAgent()
    sample = ra.search("India electric vehicle market 2024")
    ana = AnalysisAgent()
    w = WriterAgent()
    insights = ana.summarize_research(sample)
    report = w.make_report(insights)
    print("=== INSIGHTS RAW ===")
    print(insights[:2000])
    print("\n=== REPORT ===")
    print(report)

# import os
# import requests
# from bs4 import BeautifulSoup
# from typing import List, Dict, Optional
# import sqlite3
# import hashlib
# import json
# import logging
# from datetime import datetime, timedelta

# # local HF model placeholders (lazy loaded)
# _hf_model = None
# _hf_tokenizer = None

# CACHE_DB = os.getenv('CACHE_DB', './cache.db')
# CACHE_TTL_HOURS = 24  # refresh cached search results after 24 hours

# def _get_db_conn():
#     conn = sqlite3.connect(CACHE_DB, check_same_thread=False)
#     conn.execute('''
#     CREATE TABLE IF NOT EXISTS search_cache (
#         qhash TEXT PRIMARY KEY,
#         query TEXT,
#         result_json TEXT,
#         created_at TEXT
#     );
#     ''')
#     conn.commit()
#     return conn

# def _hash_query(q: str) -> str:
#     return hashlib.sha256(q.encode('utf-8')).hexdigest()

# def _read_cache(q: str):
#     try:
#         conn = _get_db_conn()
#         qh = _hash_query(q)
#         row = conn.execute('SELECT result_json, created_at FROM search_cache WHERE qhash = ?', (qh,)).fetchone()
#         conn.close()
#         if row:
#             created = datetime.fromisoformat(row[1])
#             if datetime.utcnow() - created < timedelta(hours=CACHE_TTL_HOURS):
#                 return json.loads(row[0])
#     except Exception as e:
#         logging.exception('Cache read error: %s', e)
#     return None

# def _write_cache(q: str, results: List[Dict]):
#     try:
#         conn = _get_db_conn()
#         qh = _hash_query(q)
#         conn.execute(
#             'INSERT OR REPLACE INTO search_cache (qhash, query, result_json, created_at) VALUES (?, ?, ?, ?)',
#             (qh, q, json.dumps(results), datetime.utcnow().isoformat())
#         )
#         conn.commit()
#         conn.close()
#     except Exception as e:
#         logging.exception('Cache write error: %s', e)

# class ResearchAgent:
#     def __init__(self, num_results: int = 5):
#         self.num_results = num_results

#     def search(self, query: str) -> List[Dict]:
#         cached = _read_cache(query)
#         if cached:
#             return cached

#         results = []
#         try:
#             url = 'https://html.duckduckgo.com/html/'
#             r = requests.post(url, data={'q': query}, timeout=10)
#             soup = BeautifulSoup(r.text, 'html.parser')
#             links = soup.find_all('a', class_='result__a', limit=self.num_results)
#             snippets = soup.find_all('a', class_='result__snippet', limit=self.num_results)
#             for i, a in enumerate(links):
#                 title = a.get_text(strip=True)
#                 href = a.get('href')
#                 snippet = snippets[i].get_text(strip=True) if i < len(snippets) else ''
#                 results.append({'title': title, 'snippet': snippet, 'link': href})
#         except Exception as e:
#             logging.exception('ResearchAgent error: %s', e)

#         _write_cache(query, results)
#         return results

# def llm_call(system: str, user: str, max_length: int = 512, temperature: float = 0.7) -> str:
#     """
#     LLM wrapper with small-model safety:
#     - Uses local HF pipeline by default
#     - Logs prompt + response for debugging
#     - Detects echoing of instructions and retries with a strict "produce-only" prompt
#     """
#     google_key = os.getenv('GOOGLE_API_KEY', '').strip()
#     openai_key = os.getenv('OPENAI_API_KEY', '').strip()

#     global _hf_model, _hf_tokenizer
#     try:
#         from transformers import AutoTokenizer, AutoModelForSeq2SeqLM, pipeline

#         if _hf_model is None:
#             # Change model_name to flan-t5-base if you already downloaded it
#             model_name = 'google/flan-t5-base'  # use base for better quality; change to '-small' if you must
#             _hf_tokenizer = AutoTokenizer.from_pretrained(model_name)
#             _hf_model = AutoModelForSeq2SeqLM.from_pretrained(model_name)

#         pipe = pipeline('text2text-generation', model=_hf_model, tokenizer=_hf_tokenizer, device=-1)

#         # Primary prompt (clean newlines, explicit structure)
#         primary_prompt = (
#             f"System: {system}\n"
#             f"User: {user}\n\n"
#             "INSTRUCTIONS TO MODEL: Produce a MARKDOWN document only. DO NOT repeat or echo these instructions. "
#             "Output must have: Title (one line), Executive summary (1-2 short paragraphs), "
#             "Three numbered insights (1-2 lines each) with one-line evidence, and Three bullet action items. "
#             "Respond ONLY with the MARKDOWN content (no preface, no explanation, no quoting of the prompt)."
#         )

#         debug_print = True  # set False to suppress prompt/response printing to console
#         if debug_print:
#             print("[LLM DEBUG] Primary prompt sent:")
#             print(primary_prompt[:1000])  # print truncated prompt for safety

#         gen_kwargs = {
#             "max_length": max(768, max_length),
#             "do_sample": True,
#             "top_k": 50,
#             "top_p": 0.95,
#             "temperature": float(temperature)
#         }

#         out = pipe(primary_prompt, **gen_kwargs)
#         out_text = out[0].get('generated_text', '').strip() if isinstance(out, list) else str(out).strip()

#         if debug_print:
#             print("[LLM DEBUG] Primary response (first 1000 chars):")
#             print(out_text[:1000])

#         # Simple echo-detection heuristics:
#         echo_indicators = [
#             "please output", "please output a markdown", "return the requested", 
#             "retrieve the requested", "insights:n", "Insights:n", "Please output",
#             "System:", "User:"
#         ]
#         is_echo = False
#         low = out_text.lower()
#         for tok in echo_indicators:
#             if tok in low:
#                 is_echo = True
#                 break
#         # Also if response is extremely short / exactly the instruction text:
#         if len(out_text) < 40 or out_text.lower().startswith("retrieve the requested"):
#             is_echo = True

#         # If the model echoed the prompt or produced instruction text, retry with a stricter prompt
#         if is_echo:
#             if debug_print:
#                 print("[LLM DEBUG] Echo detected. Retrying with strict 'produce-only' prompt...")

#             strict_prompt = (
#                 "You are a disciplined writer. DO NOT repeat instructions or quote the user's prompt. "
#                 "Using ONLY the research text provided below, produce the final MARKDOWN report. "
#                 "Output only the MARKDOWN (no commentary):\n\n"
#                 f"{user}\n\n"
#                 "Be concise and factual. Return Title, Executive summary, 3 numbered insights (with 1-line evidence each), "
#                 "and 3 bullet action items."
#             )
#             if debug_print:
#                 print("[LLM DEBUG] Strict prompt:")
#                 print(strict_prompt[:1000])

#             # stronger sampling on retry
#             retry_kwargs = {**gen_kwargs, "max_length": max(900, max_length), "temperature": 0.8}
#             out2 = pipe(strict_prompt, **retry_kwargs)
#             out_text2 = out2[0].get('generated_text', '').strip() if isinstance(out2, list) else str(out2).strip()

#             if debug_print:
#                 print("[LLM DEBUG] Retry response (first 1000 chars):")
#                 print(out_text2[:1000])

#             # final fallback: if still echoing, return a clear failure message for debugging
#             final_low = out_text2.lower()
#             if any(tok in final_low for tok in echo_indicators) or len(out_text2) < 20:
#                 return "[LLM ERROR] Model kept echoing instructions. Consider using a hosted model (Gemini/OpenAI) or a larger local model."
#             return out_text2

#         return out_text

#     except Exception as e:
#         logging.exception('Local HF error: %s', e)
#         return f'[LLM ERROR] {e}'


# import json   # ensure this is near the top of agents.py (already imported)

# class AnalysisAgent:
#     def __init__(self):
#         pass

#     def summarize_research(self, research: List[Dict]) -> str:
#         """
#         Ask the LLM to produce strict JSON:
#         { "trends": [..], "evidence": ["..."], "actions": ["..."] }
#         Return the JSON string (not parsed) so WriterAgent will consume it.
#         """
#         # build plain text input from research
#         parts = []
#         for r in research:
#             title = r.get("title", "")
#             snippet = r.get("snippet", "")
#             link = r.get("link", "")
#             parts.append(f"Title: {title}\nSnippet: {snippet}\nLink: {link}")
#         research_text = "\n\n".join(parts) if parts else "No sources found."

#         system = "You are an analyst. Extract the top trends, supporting evidence, and recommended actions from the research."
#         user = (
#             "Research:\n\n"
#             f"{research_text}\n\n"
#             "OUTPUT SPEC (VERY IMPORTANT): Reply ONLY with a valid JSON object and nothing else. "
#             "The JSON must have exactly three keys: 'trends', 'evidence', 'actions'. "
#             "- 'trends' is a list of 3 short strings (each <= 80 chars). "
#             "- 'evidence' is a list of 3 short strings each referencing a source line as evidence. "
#             "- 'actions' is a list of 3 short action strings.\n\n"
#             "Example JSON:\n"
#             "{\"trends\": [\"trend1\",\"trend2\",\"trend3\"], \"evidence\": [\"ev1\",\"ev2\",\"ev3\"], \"actions\": [\"act1\",\"act2\",\"act3\"]}\n\n"
#             "Do NOT include any extra commentary, explanation, or markdown — only the JSON."
#         )

#         out = llm_call(system, user, max_length=600, temperature=0.7)
#         # sometimes the model may add stray characters; try to extract JSON substring
#         try:
#             # find first { and last } to be safe
#             start = out.find('{')
#             end = out.rfind('}')
#             if start != -1 and end != -1 and end > start:
#                 candidate = out[start:end+1]
#                 # validate JSON
#                 parsed = json.loads(candidate)
#                 # ensure keys exist
#                 if all(k in parsed for k in ("trends", "evidence", "actions")):
#                     return json.dumps(parsed)  # return normalized JSON string
#         except Exception:
#             pass

#         # fallback: return raw output (WriterAgent will handle fallback)
#         return out




# class WriterAgent:
#     def __init__(self):
#         pass

#     def make_report(self, insights_text: str) -> str:
#         """
#         insights_text is expected to be a JSON string produced by AnalysisAgent.
#         Parse it and generate Markdown locally. If JSON parsing fails, ask LLM
#         (strict conversion) to convert the text into Markdown.
#         """
#         # Try parse JSON first
#         try:
#             payload = json.loads(insights_text)
#             trends = payload.get("trends", [])
#             evidence = payload.get("evidence", [])
#             actions = payload.get("actions", [])
#             # Build markdown locally (deterministic, avoids echo)
#             md_lines = []
#             md_lines.append("# Automated Report")
#             md_lines.append("")
#             md_lines.append("## Executive Summary")
#             if trends:
#                 md_lines.append("Short summary: This report identifies key trends and recommended actions based on web research.")
#             else:
#                 md_lines.append("No clear trends identified from research.")
#             md_lines.append("")
#             md_lines.append("## Key Insights")
#             for i, t in enumerate(trends, start=1):
#                 ev = evidence[i-1] if i-1 < len(evidence) else ""
#                 md_lines.append(f"{i}. **{t}**  \n   Evidence: {ev}")
#             md_lines.append("")
#             md_lines.append("## Recommended Actions")
#             for a in actions:
#                 md_lines.append(f"- {a}")

#             return "\n".join(md_lines)

#         except Exception:
#             # Fallback: model might have returned text instead of JSON — ask LLM to convert it strictly
#             system = "You are a report formatter. Convert the following analysis output into a concise MARKDOWN report."
#             user = (
#                 f"Input (may be JSON or plaintext):\n\n{insights_text}\n\n"
#                 "IMPORTANT: respond ONLY with a MARKDOWN document containing Title, Executive Summary, 3 numbered insights (with short evidence), and 3 bullet actions. No commentary."
#             )
#             md = llm_call(system, user, max_length=900, temperature=0.7)
#             # If the model again echoes instructions, return an error indicator to debug
#             if "please" in md.lower() and "output" in md.lower():
#                 return "[WRITER ERROR] LLM returned instructions instead of markdown. Consider switching to a hosted model."
#             return md


