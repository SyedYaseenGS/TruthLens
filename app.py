from pathlib import Path
from datetime import date
import calendar
import json
import os
import re
from urllib.parse import quote

import joblib
import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from google import genai


# ============================================================
# TRUTHLENS 4.0 - EVIDENCE-FIRST FACT CHECKING
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

GOOGLE_FACTCHECK_API_KEY = os.getenv("GOOGLE_FACTCHECK_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
NEWSDATA_API_KEY = os.getenv("NEWSDATA_API_KEY")
NEWSDATA_URL = "https://newsdata.io/api/2/news"

FACTCHECK_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
WIKI_SEARCH_URL = "https://en.wikipedia.org/w/rest.php/v1/search/page"
WIKI_SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/"
WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"

HEADERS = {
    "User-Agent": "TruthLens/4.0 (educational fact-checking project)"
}

MODEL_PATH = BASE_DIR / "models" / "fake_news_pipeline.joblib"
METRICS_PATH = BASE_DIR / "models" / "metrics.json"

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False

if not MODEL_PATH.exists():
    raise FileNotFoundError(f"Trained model not found: {MODEL_PATH}")

model = joblib.load(MODEL_PATH)
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

STOP_WORDS = {
    "the", "is", "are", "was", "were", "a", "an", "and", "or", "but",
    "of", "to", "in", "on", "for", "from", "by", "with", "as", "at",
    "it", "this", "that", "has", "have", "had", "be", "been", "being",
    "during", "after", "before", "about", "their", "his", "her", "they",
    "he", "she", "who", "what", "which", "while", "do", "does", "did",
    "can", "could", "would", "should", "will", "according", "reportedly",
    "claims", "claim", "says", "said", "news", "article", "report"
}

ALLOWED_VERDICTS = {"TRUE", "FALSE", "PARTLY TRUE", "UNVERIFIED"}


# ============================================================
# COMMON HELPERS
# ============================================================

def clean_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def tokenize(value):
    words = re.findall(r"[a-z0-9]+", clean_text(value).lower())
    return {word for word in words if word not in STOP_WORDS and len(word) > 2}


def safe_json_from_gemini(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Gemini did not return a JSON object.")
    return json.loads(text[start:end + 1])


def get_ml_prediction(news_text):
    prediction = int(model.predict([news_text])[0])
    probabilities = model.predict_proba([news_text])[0]
    return {
        "prediction": "LIKELY FAKE" if prediction == 0 else "LIKELY REAL",
        "confidence": round(float(max(probabilities)) * 100, 2),
        "note": "This is a text-pattern prediction, not evidence that the claim is true or false."
    }


def normalize_claim_key(claim):
    parsed = parse_capital_claim(claim)
    if parsed:
        return (
            "capital|"
            + parsed["country"].casefold()
            + "|"
            + parsed["claimed_capital"].casefold()
        )
    return re.sub(r"[^a-z0-9]+", " ", clean_text(claim).lower()).strip()


# ============================================================
# DETERMINISTIC CAPITAL-CLAIM RECOGNITION
# ============================================================

def _clean_entity_name(value):
    value = clean_text(value).strip(" \t\r\n.,;:!?()[]{}\"'")
    value = re.sub(r"^(?:the|a|an)\s+", "", value, flags=re.IGNORECASE)
    return value.strip()


def parse_capital_claim(text):
    """Parse common capital-city statements without relying on an LLM."""
    text = clean_text(text)
    patterns = [
        (
            r"^(?:the\s+)?capital\s+of\s+(?P<country>[\w\s.,'’()\-]+?)"
            r"\s+is\s+(?P<capital>[\w\s.,'’()\-]+?)\s*[.!?]*$"
        ),
        (
            r"^(?P<capital>[\w\s.,'’()\-]+?)\s+is\s+(?:the\s+)?"
            r"(?:national\s+)?capital\s+of\s+(?P<country>[\w\s.,'’()\-]+?)\s*[.!?]*$"
        ),
        (
            r"^(?P<country>[\w\s.,()\-]+?)(?:'s|’s)\s+"
            r"(?:national\s+)?capital\s+is\s+(?P<capital>[\w\s.,'’()\-]+?)\s*[.!?]*$"
        ),
        (
            r"^(?P<capital>[\w\s.,'’()\-]+?)\s+is\s+"
            r"(?P<country>[\w\s.,()\-]+?)(?:'s|’s)\s+"
            r"(?:national\s+)?capital\s*[.!?]*$"
        )
    ]

    for pattern in patterns:
        match = re.match(pattern, text, flags=re.IGNORECASE)
        if not match:
            continue

        country = _clean_entity_name(match.group("country"))
        capital = _clean_entity_name(match.group("capital"))

        if country and capital:
            return {
                "country": country,
                "claimed_capital": capital
            }

    return None


def find_capital_claims(news_text):
    """Find explicit capital claims in the original text and standardise them."""
    found = []
    seen = set()

    sentences = re.split(r"(?<=[.!?])\s+|\n+", news_text)
    for sentence in sentences:
        parsed = parse_capital_claim(sentence)
        if not parsed:
            continue

        standard_claim = (
            f"The capital of {parsed['country']} is {parsed['claimed_capital']}."
        )
        key = normalize_claim_key(standard_claim)
        if key in seen:
            continue

        seen.add(key)
        found.append({
            "claim": standard_claim,
            "search_query": f"current capital of {parsed['country']}"
        })

    return found


# ============================================================
# CLAIM EXTRACTION
# ============================================================

def extract_claims(news_text):
    # Rule-based capital extraction comes first. This prevents an LLM from
    # returning fragments such as "capital of Australia Sydney".
    capital_claims = find_capital_claims(news_text)

    if not gemini_client:
        sentences = [
            clean_text(sentence)
            for sentence in re.split(r"(?<=[.!?])\s+", news_text)
            if len(clean_text(sentence)) >= 25
        ][:5]

        combined = capital_claims + [
            {"claim": sentence, "search_query": sentence[:180]}
            for sentence in sentences
        ]
        unique = []
        seen = set()
        for item in combined:
            key = normalize_claim_key(item["claim"])
            if key not in seen:
                seen.add(key)
                unique.append(item)

        return {
            "claims": unique[:5] or [{"claim": news_text[:500], "search_query": news_text[:180]}],
            "warnings": ["Gemini is unavailable; rule-based sentence extraction was used."]
        }

    prompt = f"""
Extract up to 5 specific, checkable factual claims from this text.
Do not correct the claims, add facts, or include opinions or predictions.
Keep each claim as a complete grammatical sentence and preserve names,
dates, numbers, and the exact relationship being claimed.
For a capital-city statement, preserve the full wording, such as:
"The capital of Australia is Sydney."
Do not return fragments such as "capital of Australia Sydney".
Return JSON only in this shape:
{{"claims":[{{"claim":"Complete factual sentence","search_query":"Neutral query"}}]}}

TEXT:
{news_text[:12000]}
"""

    try:
        response = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt
        )
        data = safe_json_from_gemini(response.text)
        extracted = []

        for item in data.get("claims", [])[:5]:
            if not isinstance(item, dict):
                continue
            claim = clean_text(item.get("claim"))
            query = clean_text(item.get("search_query"))
            if len(claim) >= 15:
                extracted.append({
                    "claim": claim[:700],
                    "search_query": (query or claim)[:200]
                })

        combined = capital_claims + extracted
        unique = []
        seen = set()
        for item in combined:
            key = normalize_claim_key(item["claim"])
            if key not in seen:
                seen.add(key)
                unique.append(item)

        if unique:
            return {"claims": unique[:5], "warnings": []}

    except Exception:
        pass

    sentences = [
        clean_text(sentence)
        for sentence in re.split(r"(?<=[.!?])\s+", news_text)
        if len(clean_text(sentence)) >= 25
    ][:5]

    combined = capital_claims + [
        {"claim": sentence, "search_query": sentence[:180]}
        for sentence in sentences
    ]
    unique = []
    seen = set()
    for item in combined:
        key = normalize_claim_key(item["claim"])
        if key not in seen:
            seen.add(key)
            unique.append(item)

    return {
        "claims": unique[:5] or [{"claim": news_text[:500], "search_query": news_text[:180]}],
        "warnings": ["Automatic claim extraction failed; sentence-based extraction was used."]
    }


# ============================================================
# WIKIDATA - CURRENT CAPITAL FACT CHECK
# ============================================================

def search_wikidata_entity(name):
    """Find an exact-label Wikidata item; do not guess from fuzzy matches."""
    try:
        response = requests.get(
            WIKIDATA_API_URL,
            params={
                "action": "wbsearchentities",
                "search": name,
                "language": "en",
                "type": "item",
                "format": "json",
                "limit": 10
            },
            headers=HEADERS,
            timeout=15
        )
        response.raise_for_status()
        results = response.json().get("search", [])
        exact = [
            item for item in results
            if clean_text(item.get("label")).casefold() == name.casefold()
        ]

        if not exact:
            return None

        # When exact labels are duplicated, prefer an item described as a
        # country/sovereign state. Otherwise use the first exact label.
        country_like = [
            item for item in exact
            if any(term in clean_text(item.get("description")).lower()
                   for term in ("country", "sovereign state", "nation"))
        ]
        return (country_like or exact)[0]

    except (requests.RequestException, ValueError):
        return None


def get_wikidata_entities(entity_ids):
    """Fetch several Wikidata entities in one request."""
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}

    try:
        response = requests.get(
            WIKIDATA_API_URL,
            params={
                "action": "wbgetentities",
                "ids": "|".join(ids),
                "props": "labels|claims|descriptions",
                "languages": "en",
                "format": "json"
            },
            headers=HEADERS,
            timeout=20
        )
        response.raise_for_status()
        return response.json().get("entities", {})

    except (requests.RequestException, ValueError):
        return {}


def _qualifier_dates(statement, property_id, is_end=False):
    """Read Wikidata time qualifiers, including year/month-only dates."""
    dates = []
    qualifiers = statement.get("qualifiers", {})

    for snak in qualifiers.get(property_id, []):
        try:
            raw_time = snak["datavalue"]["value"]["time"]
            match = re.match(r"^[+-](\d+)-(\d{2})-(\d{2})", raw_time)
            if not match:
                continue

            year = int(match.group(1).lstrip("0") or "0")
            month = int(match.group(2))
            day = int(match.group(3))

            if year <= 0:
                continue

            if month == 0:
                month = 12 if is_end else 1
                day = 31 if is_end else 1
            elif day == 0:
                day = calendar.monthrange(year, month)[1] if is_end else 1

            dates.append(date(year, month, day))

        except (KeyError, TypeError, ValueError, OverflowError):
            continue

    return dates


def statement_is_current(statement, today=None):
    """Exclude deprecated statements and statements outside their date range."""
    today = today or date.today()

    if statement.get("rank") == "deprecated":
        return False

    end_dates = _qualifier_dates(statement, "P582", is_end=True)
    if end_dates and min(end_dates) <= today:
        return False

    start_dates = _qualifier_dates(statement, "P580", is_end=False)
    if start_dates and min(start_dates) > today:
        return False

    return True


def get_current_capital_ids(country_entity):
    """Get current P36 (capital) values, filtering expired historical values."""
    statements = country_entity.get("claims", {}).get("P36", [])
    current = [item for item in statements if statement_is_current(item)]

    # Wikidata's preferred rank takes precedence over normal-rank statements.
    preferred = [item for item in current if item.get("rank") == "preferred"]
    if preferred:
        current = preferred

    capital_ids = []
    for statement in current:
        try:
            value = statement["mainsnak"]["datavalue"]["value"]
            if value.get("entity-type") == "item" and value.get("id"):
                capital_ids.append(value["id"])
        except (KeyError, TypeError, AttributeError):
            continue

    return list(dict.fromkeys(capital_ids))


def verify_capital_claim(claim_text):
    """Check a clear capital-city statement against current Wikidata P36 data."""
    parsed = parse_capital_claim(claim_text)
    if not parsed:
        return None

    country_name = parsed["country"]
    claimed_capital = parsed["claimed_capital"]

    country_result = search_wikidata_entity(country_name)
    if not country_result or not country_result.get("id"):
        return None

    country_id = country_result["id"]
    country_data = get_wikidata_entities([country_id]).get(country_id)
    if not country_data or "missing" in country_data:
        return None

    capital_ids = get_current_capital_ids(country_data)
    if not capital_ids:
        return None

    capital_entities = get_wikidata_entities(capital_ids)
    current_capitals = []

    for capital_id in capital_ids:
        entity = capital_entities.get(capital_id)
        if not entity or "missing" in entity:
            continue
        label = clean_text(
            entity.get("labels", {}).get("en", {}).get("value")
        )
        if label and label.casefold() not in {x.casefold() for x in current_capitals}:
            current_capitals.append(label)

    if not current_capitals:
        return None

    country_label = clean_text(
        country_data.get("labels", {}).get("en", {}).get("value")
    ) or country_name

    matched = any(
        claimed_capital.casefold() == actual.casefold()
        for actual in current_capitals
    )

    current_capitals_text = ", ".join(current_capitals)

    if matched:
        verdict = "TRUE"
        explanation = (
            f"Wikidata's current capital data lists {claimed_capital} "
            f"as a capital of {country_label}."
        )
    else:
        verdict = "FALSE"
        explanation = (
            f"Wikidata's current capital data lists {current_capitals_text} "
            f"as the capital of {country_label}, not {claimed_capital}. "
            "Historical entries with an end-time qualifier are excluded."
        )

    return {
        "claim": claim_text,
        "verdict": verdict,
        "explanation": explanation,
        "country": country_label,
        "claimed_capital": claimed_capital,
        "current_capitals": current_capitals,
        "source_name": "Wikidata",
        "source_title": f"Current capital data for {country_label}",
        "source_url": f"https://www.wikidata.org/wiki/{country_id}",
        "property_id": "P36",
        "checked_on": date.today().isoformat(),
        "source_type": "Structured data"
    }


def verify_structured_claims(claims):
    results = []
    for item in claims:
        result = verify_capital_claim(item.get("claim", ""))
        if result:
            results.append(result)
    return results


# ============================================================
# GOOGLE FACT-CHECK API - PUBLISHED REVIEWS ONLY
# ============================================================

def relevance_score(claim, candidate):
    a = tokenize(claim)
    b = tokenize(candidate)
    if not a or not b:
        return 0.0, False

    overlap = a & b
    coverage = len(overlap) / len(a)
    precision = len(overlap) / len(b) if b else 0
    score = round((coverage * 70) + (precision * 30), 2)
    relevant = len(overlap) >= 3 and coverage >= 0.45
    return score, relevant


def fact_check_search(claim_text):
    if not GOOGLE_FACTCHECK_API_KEY:
        return [], ["Google Fact Check API key is not configured."]

    try:
        response = requests.get(
            FACTCHECK_URL,
            params={
                "query": claim_text,
                "languageCode": "en",
                "pageSize": 10,
                "key": GOOGLE_FACTCHECK_API_KEY
            },
            headers=HEADERS,
            timeout=20
        )

        if response.status_code == 429:
            return [], ["Google Fact Check temporarily rate-limited the request."]
        if response.status_code != 200:
            return [], [f"Google Fact Check returned HTTP {response.status_code}."]

        output = []
        for claim in response.json().get("claims", []):
            reviewed = clean_text(claim.get("text"))
            score, relevant = relevance_score(claim_text, reviewed)

            for review in claim.get("claimReview", []):
                publisher = review.get("publisher") or {}
                output.append({
                    "claim": reviewed,
                    "publisher": clean_text(publisher.get("name")) or "Unknown",
                    "rating": clean_text(review.get("textualRating")) or "Not provided",
                    "title": clean_text(review.get("title")) or "Fact-check review",
                    "url": clean_text(review.get("url")),
                    "review_date": clean_text(review.get("reviewDate")),
                    "matched_query": claim_text,
                    "relevance_score": score,
                    "is_relevant_match": relevant,
                    "source_type": "Published fact-check"
                })

        return output, []

    except requests.RequestException:
        return [], ["Google Fact Check could not be reached."]
    except (ValueError, TypeError):
        return [], ["Google Fact Check returned unreadable data."]


def search_fact_checks(claims):
    all_results, warnings = [], []
    for item in claims:
        results, issues = fact_check_search(item["claim"])
        all_results.extend(results)
        warnings.extend(issues)

    unique, seen = [], set()
    for item in all_results:
        key = (item["url"], item["publisher"], item["rating"])
        if key not in seen:
            seen.add(key)
            unique.append(item)

    unique.sort(
        key=lambda item: (item["is_relevant_match"], item["relevance_score"]),
        reverse=True
    )
    return unique[:25], list(dict.fromkeys(warnings))



# ============================================================
# NEWSDATA.IO - PUBLISHER NEWS COVERAGE
# ============================================================

# NewsData.io Free/Basic plans allow up to five source domains per request.
# These are search targets, not a guarantee that every publisher has coverage.
NEWSDATA_PUBLISHERS = [
    "bbc.com",
    "aljazeera.com",
    "indianexpress.com",
    "reuters.com",
    "apnews.com",
]


def search_publisher_news(claims):
    """Find potentially related reporting from selected publishers."""
    if not NEWSDATA_API_KEY:
        return [], ["NewsData.io API key is not configured."]

    all_results = []
    warnings = []

    for item in claims[:5]:
        claim_text = clean_text(item.get("claim"))
        query = clean_text(item.get("search_query")) or claim_text
        query = query[:250]

        if not query:
            continue

        try:
            response = requests.get(
                NEWSDATA_URL,
                params={
                    "apikey": NEWSDATA_API_KEY,
                    "q": query,
                    "language": "en",
                    "source_url": ",".join(NEWSDATA_PUBLISHERS),
                    "size": 10,
                    "sort": "relevancy",
                    "remove_duplicate": 1,
                    "timezone": "Asia/Kolkata",
                },
                headers=HEADERS,
                timeout=25,
            )

            if response.status_code == 429:
                warnings.append("NewsData.io rate limit reached; publisher search was paused.")
                continue

            if response.status_code != 200:
                warnings.append(f"NewsData.io returned HTTP {response.status_code}.")
                continue

            payload = response.json()
            if payload.get("status") != "success":
                message = clean_text(payload.get("message")) or "The provider returned an API error."
                warnings.append("NewsData.io: " + message[:220])
                continue

            for article in payload.get("results", []):
                source = article.get("source") or {}
                title = clean_text(article.get("title"))
                description = clean_text(article.get("meta_description"))
                content = clean_text(article.get("content"))

                # Free plans may return a paid-plan notice instead of article text.
                if "ONLY AVAILABLE IN PAID PLANS" in content.upper():
                    content = ""

                candidate_text = " ".join(part for part in [title, description] if part)
                score, relevant = relevance_score(claim_text, candidate_text)

                url = clean_text(article.get("url"))
                if not title or not url or not url.startswith(("https://", "http://")):
                    continue

                all_results.append({
                    "claim": claim_text,
                    "title": title,
                    "description": description[:1000],
                    "publisher": clean_text(source.get("name")) or clean_text(source.get("url")) or "News publisher",
                    "publisher_url": clean_text(source.get("url")),
                    "url": url,
                    "published_at": clean_text(article.get("published_at")),
                    "language": clean_text(article.get("language")),
                    "country": article.get("country") if isinstance(article.get("country"), list) else [],
                    "duplicate": bool(article.get("duplicate", False)),
                    "relevance_score": score,
                    "is_relevant_match": relevant,
                    "source_type": "Publisher news report",
                    "content_available": bool(content),
                })

        except requests.Timeout:
            warnings.append("NewsData.io request timed out for one claim.")
        except requests.RequestException:
            warnings.append("NewsData.io could not be reached.")
        except (ValueError, TypeError):
            warnings.append("NewsData.io returned unreadable data.")

    unique = []
    seen = set()
    for article in all_results:
        key = article["url"].casefold()
        if key not in seen:
            seen.add(key)
            unique.append(article)

    unique.sort(
        key=lambda article: (article["is_relevant_match"], article["relevance_score"]),
        reverse=True,
    )
    return unique[:30], list(dict.fromkeys(warnings))



# ============================================================
# WIKIPEDIA - SECONDARY BACKGROUND ONLY
# ============================================================

def wikipedia_search_for_claim(claim_item):
    claim = claim_item["claim"]
    query = claim_item.get("search_query") or claim

    try:
        response = requests.get(
            WIKI_SEARCH_URL,
            params={"q": query, "limit": 15},
            headers=HEADERS,
            timeout=15
        )
        if response.status_code == 429:
            return [], ["Wikipedia temporarily rate-limited the search."]
        if response.status_code != 200:
            return [], [f"Wikipedia search returned HTTP {response.status_code}."]

        candidates = []
        for page in response.json().get("pages", []):
            title = clean_text(page.get("title"))
            description = clean_text(page.get("description"))
            excerpt = clean_text(page.get("excerpt"))
            if not title:
                continue

            score, relevant = relevance_score(
                claim,
                title + " " + description + " " + excerpt
            )

            claim_terms = tokenize(claim)
            title_terms = tokenize(title)
            if "capital" in claim_terms and "punishment" in title_terms:
                relevant = False

            if relevant:
                candidates.append({"title": title, "score": score})

        candidates.sort(key=lambda item: item["score"], reverse=True)
        results, seen = [], set()

        for candidate in candidates:
            title = candidate["title"]
            if title.casefold() in seen:
                continue
            seen.add(title.casefold())

            summary_response = requests.get(
                WIKI_SUMMARY_URL + quote(title, safe=""),
                headers=HEADERS,
                timeout=15
            )
            if summary_response.status_code == 429:
                return results, ["Wikipedia temporarily rate-limited article summaries."]
            if summary_response.status_code != 200:
                continue

            summary = summary_response.json()
            extract = clean_text(summary.get("extract"))
            if not extract:
                continue

            page_url = (
                summary.get("content_urls", {})
                .get("desktop", {})
                .get("page", "")
            ) or (
                "https://en.wikipedia.org/wiki/"
                + quote(title.replace(" ", "_"), safe="()")
            )

            results.append({
                "title": summary.get("title", title),
                "extract": extract[:1800],
                "url": page_url,
                "relevance_score": candidate["score"],
                "matched_claim": claim,
                "source_type": "Wikipedia background"
            })

            if len(results) >= 3:
                break

        return results, []

    except requests.RequestException:
        return [], ["Wikipedia could not be reached."]
    except (ValueError, TypeError):
        return [], ["Wikipedia returned unreadable data."]


def search_wikipedia(claims, verified_structured_claims=None):
    """Do not add broad Wikipedia search noise for directly checked claims."""
    skip_keys = {
        normalize_claim_key(item.get("claim", ""))
        for item in (verified_structured_claims or [])
    }

    all_results, warnings = [], []
    for item in claims:
        if normalize_claim_key(item["claim"]) in skip_keys:
            continue
        results, issues = wikipedia_search_for_claim(item)
        all_results.extend(results)
        warnings.extend(issues)

    unique, seen = [], set()
    for item in all_results:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)

    unique.sort(key=lambda item: item["relevance_score"], reverse=True)
    return unique[:10], list(dict.fromkeys(warnings))


# ============================================================
# EVIDENCE ASSESSMENT
# ============================================================

def assess_evidence(news_text, claims, fact_checks, wiki_results, wikidata_results, news_articles):
    # For a single, directly parsed capital claim, the structured P36 check
    # determines the verdict. Gemini cannot override the database comparison.
    if len(claims) == 1 and len(wikidata_results) == 1:
        direct = wikidata_results[0]
        return {
            "verdict": direct["verdict"],
            "summary": direct["explanation"],
            "claim_assessments": [{
                "claim": direct["claim"],
                "verdict": direct["verdict"],
                "reason": direct["explanation"]
            }],
            "evidence_notes": [
                "Wikidata current capital property P36 was checked. "
                "Statements with an end-time qualifier are excluded. "
                f"Source: {direct['source_url']}"
            ],
            "limitations": [
                "This direct check verifies a capital-city relationship only. "
                "It does not verify unrelated claims in an article."
            ]
        }

    if not gemini_client:
        return {
            "verdict": "UNVERIFIED",
            "summary": "There is not enough evidence to assess all claims.",
            "claim_assessments": [
                {
                    "claim": item["claim"],
                    "verdict": item["verdict"],
                    "reason": item["explanation"]
                }
                for item in wikidata_results
            ],
            "evidence_notes": [],
            "limitations": ["GEMINI_API_KEY is missing; multi-claim assessment is unavailable."]
        }

    relevant_reviews = [
        item for item in fact_checks
        if item.get("is_relevant_match")
    ]
    relevant_news = [
        item for item in news_articles
        if item.get("is_relevant_match")
    ]

    prompt = f"""
You are TruthLens, an evidence-first fact-checking assistant.
You do not have general live web search. Use only the supplied evidence.

RULES:
- Machine-learning predictions are not evidence.
- A published fact-check is usable only if it addresses the same claim and context.
- Wikidata capital results are structured database evidence for that exact capital claim.
- Publisher news reports are supporting context, not automatic proof.
- Treat articles from the same wire service or syndicated copies as potentially non-independent.
- Use only the supplied headlines, descriptions, dates and links; do not pretend to have read full articles.
- Wikipedia is background only, not an independent fact-check.
- Never infer that a claim is true because no result was found.
- Never invent facts, sources, dates, quotations or URLs.
- If evidence is missing, indirect, stale or conflicting, use UNVERIFIED.
- Assess each extracted claim separately. Do not let one verified claim verify the entire article.
- Use PARTLY TRUE only when some material claims are supported and others are contradicted.

NEWS TEXT:
{news_text[:12000]}

EXTRACTED CLAIMS:
{json.dumps(claims, ensure_ascii=False, indent=2)}

DIRECT STRUCTURED WIKIDATA CHECKS:
{json.dumps(wikidata_results, ensure_ascii=False, indent=2)}

RELEVANT PUBLISHED FACT-CHECK REVIEWS:
{json.dumps(relevant_reviews[:15], ensure_ascii=False, indent=2)}

POTENTIALLY RELEVANT PUBLISHER NEWS REPORTS (HEADLINES/DESCRIPTIONS, NOT FULL ARTICLE TEXT):
{json.dumps(relevant_news[:20], ensure_ascii=False, indent=2)}

WIKIPEDIA BACKGROUND:
{json.dumps(wiki_results[:10], ensure_ascii=False, indent=2)}

Return valid JSON only:
{{
  "verdict": "TRUE | FALSE | PARTLY TRUE | UNVERIFIED",
  "summary": "Short evidence-based explanation.",
  "claim_assessments": [
    {{"claim":"Claim text","verdict":"TRUE | FALSE | PARTLY TRUE | UNVERIFIED","reason":"Evidence-based reason."}}
  ],
  "evidence_notes": ["Specific evidence and source type."],
  "limitations": ["What is missing or uncertain."]
}}
"""

    try:
        response = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt
        )
        data = safe_json_from_gemini(response.text)

        verdict = clean_text(data.get("verdict")).upper()
        if verdict not in ALLOWED_VERDICTS:
            verdict = "UNVERIFIED"

        assessments = data.get("claim_assessments", [])
        notes = data.get("evidence_notes", [])
        limitations = data.get("limitations", [])

        if not isinstance(assessments, list):
            assessments = []
        if not isinstance(notes, list):
            notes = []
        if not isinstance(limitations, list):
            limitations = []

        return {
            "verdict": verdict,
            "summary": clean_text(data.get("summary")) or "The available evidence does not support a clear conclusion.",
            "claim_assessments": assessments[:5],
            "evidence_notes": [clean_text(x) for x in notes[:6] if clean_text(x)],
            "limitations": [clean_text(x) for x in limitations[:6] if clean_text(x)]
        }

    except Exception:
        return {
            "verdict": "UNVERIFIED",
            "summary": "The evidence assessment could not be completed. No reliable conclusion is available.",
            "claim_assessments": [],
            "evidence_notes": [],
            "limitations": ["Gemini returned an error or an unreadable response."]
        }


# ============================================================
# FLASK ROUTES
# ============================================================

@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/metrics")
def get_metrics():
    try:
        with open(METRICS_PATH, "r", encoding="utf-8") as file:
            return jsonify(json.load(file))
    except (OSError, ValueError):
        return jsonify({"error": "Metrics could not be loaded."}), 500


@app.route("/api/predict", methods=["POST"])
def predict():
    data = request.get_json(silent=True) or {}
    news_text = clean_text(data.get("text"))

    if len(news_text) < 30:
        return jsonify({"error": "Please enter at least 30 characters."}), 400

    try:
        return jsonify({"status": "success", **get_ml_prediction(news_text)})
    except Exception:
        return jsonify({"error": "Machine-learning prediction failed."}), 500


@app.route("/api/fact-check", methods=["POST"])
def fact_check():
    data = request.get_json(silent=True) or {}
    news_text = clean_text(data.get("text"))

    if len(news_text) < 30:
        return jsonify({"error": "Please enter at least 30 characters."}), 400

    extraction = extract_claims(news_text)
    claims = extraction["claims"]
    wikidata_results = verify_structured_claims(claims)
    fact_checks, fact_warnings = search_fact_checks(claims)
    news_articles, news_warnings = search_publisher_news(claims)

    return jsonify({
        "status": "success",
        "claims": claims,
        "results": fact_checks,
        "news_articles": news_articles,
        "wikidata_results": wikidata_results,
        "warnings": extraction["warnings"] + fact_warnings + news_warnings
    })


@app.route("/api/verify", methods=["POST"])
def verify():
    data = request.get_json(silent=True) or {}
    news_text = clean_text(data.get("text"))

    if len(news_text) < 30:
        return jsonify({"error": "Please enter at least 30 characters."}), 400
    if len(news_text) > 12000:
        return jsonify({"error": "Please keep the text under 12,000 characters."}), 400

    try:
        ml_result = get_ml_prediction(news_text)
    except Exception:
        ml_result = {
            "prediction": "UNAVAILABLE",
            "confidence": None,
            "note": "Machine-learning prediction was unavailable."
        }

    extraction = extract_claims(news_text)
    claims = extraction["claims"]

    # The capital-city comparison is deterministic and separate from Gemini.
    wikidata_results = verify_structured_claims(claims)

    # Google results contain only third-party published fact-check reviews.
    fact_checks, fact_warnings = search_fact_checks(claims)

    # Search selected publishers for potentially related news coverage.
    news_articles, news_warnings = search_publisher_news(claims)

    # Do not add unrelated Wikipedia pages for claims already directly checked.
    wiki_results, wiki_warnings = search_wikipedia(
        claims,
        verified_structured_claims=wikidata_results
    )

    assessment = assess_evidence(
        news_text,
        claims,
        fact_checks,
        wiki_results,
        wikidata_results,
        news_articles
    )

    warnings = list(dict.fromkeys(
        extraction["warnings"] + fact_warnings + wiki_warnings
    ))

    return jsonify({
        "status": "success",
        "prediction": ml_result["prediction"],
        "confidence": ml_result["confidence"],
        "ml_note": ml_result["note"],
        "verdict": assessment["verdict"],
        "summary": assessment["summary"],
        "claim_assessments": assessment["claim_assessments"],
        "evidence_notes": assessment["evidence_notes"],
        "limitations": assessment["limitations"],
        "claims": claims,
        "wikidata_results": wikidata_results,
        "fact_checks": fact_checks,
        "news_articles": news_articles,
        "wikipedia_results": wiki_results,
        "warnings": warnings + news_warnings
    })


if __name__ == "__main__":
    app.run(debug=True)
