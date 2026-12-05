"""ALL the processing code of the project, in one file. The app (app.py) calls the functions here.

Run one step from the project folder:   python code/pipeline.py <step>
  fetch        1  download the 12 source pages            -> data/
  generate     2  rewrite each with Prompt A and B        -> results/
  readability  3  FKGL + SMOG for all 36 texts            -> results/readability_scores.csv
  audit        6  compare the two reviewers               -> results/fidelity_by_output.csv, agreement.json
  models          list the Gemini models your key can use
(Step 5, the human rating, is done in the app: streamlit run code/app.py)
"""
import csv
import datetime
import hashlib
import json
import os
import pathlib
import random
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RESULTS = ROOT / "results"
RAW = RESULTS / "raw_outputs"  # the 24 AI rewrites, exactly as the model wrote them

CONFIG = json.loads((DATA / "model_config.json").read_text())
PROMPTS = {
    "A": (DATA / "prompt_A.txt").read_text(encoding="utf-8"),
    "B": (DATA / "prompt_B.txt").read_text(encoding="utf-8"),
}


def read_csv(path):
    """Read a csv file into a list of dictionaries."""
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows):
    """Write a list of dictionaries to a csv file."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


# =====================================================================================
# STEP 1 - FETCH: download the 12 public pages and clean them into plain text
# =====================================================================================
SOURCES = [
    ("S01", "chronic_self_care", "Type 2 diabetes - self-care", "MedlinePlus", "https://medlineplus.gov/ency/patientinstructions/000328.htm"),
    ("S02", "chronic_self_care", "Controlling your high blood pressure", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000101.htm"),
    ("S03", "chronic_self_care", "COPD - adults - discharge", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000009.htm"),
    ("S04", "chronic_self_care", "Asthma management", "MedlinePlus", "https://medlineplus.gov/ency/article/000141.htm"),
    ("S05", "medication_safety", "Take Charge of Your Diabetes Medicines", "CDC", "https://www.cdc.gov/diabetes/articles/diabetes-and-your-medicines.html"),
    ("S06", "medication_safety", "High blood pressure medications", "MedlinePlus", "https://www.medlineplus.gov/ency/article/007484.htm"),
    ("S07", "medication_safety", "Surgical wound care - open", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000040.htm"),
    ("S08", "medication_safety", "Medicine safety during your hospital stay", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000501.htm"),
    ("S09", "prevention_followup", "Your Diabetes Care Schedule", "CDC", "https://www.cdc.gov/diabetes/treatment/your-diabetes-care-schedule.html"),
    ("S10", "prevention_followup", "Diabetes tests and checkups", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000082.htm"),
    ("S11", "prevention_followup", "Leaving the hospital - your discharge plan", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000867.htm"),
    ("S12", "prevention_followup", "Laceration - sutures or staples - at home", "MedlinePlus", "https://www.medlineplus.gov/ency/patientinstructions/000498.htm"),
]
SKIP_HEADINGS = {"patient instructions", "alternative names", "review date", "update date", "related medlineplus health topics"}
END_HEADINGS = {"images", "references"}  # stop reading when we reach these


def html_to_text(html):
    """Keep the title and the article body. Headings and list items each go on their own line."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "form", "noscript", "aside", "button"]):
        tag.decompose()
    title = (soup.find("h1") or soup.find("title")).get_text(" ", strip=True)
    body = (soup.select_one("#d-article") or soup.select_one("article") or soup.select_one("main")
            or soup.select_one("#main-content") or soup.body)
    lines = []
    for el in body.find_all(["h1", "h2", "h3", "p", "li"]):
        if el.name == "li" and el.find_parent("li"):
            continue  # nested list item: already inside its parent
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        if text == "":
            continue
        if el.name in ("h2", "h3"):
            if text.lower() in END_HEADINGS:
                break
            if text.lower() in SKIP_HEADINGS:
                continue
            lines.append("\n" + text)
        elif el.name == "li":
            lines.append("- " + text)
        elif el.name != "h1":
            lines.append(text)
    result = title + "\n" + "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", result).strip() + "\n"


def fetch_sources():
    import requests
    (DATA).mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "Mozilla/5.0 (academic course project; contact via course)"}
    manifest = []
    for source_id, category, title, publisher, url in SOURCES:
        status, error, words, checksum = "ok", "", 0, ""
        try:
            page = requests.get(url, headers=headers, timeout=30)
            page.raise_for_status()
            text = html_to_text(page.content.decode("utf-8"))
            (DATA / f"{source_id}_original.txt").write_text(text, encoding="utf-8")
            words = len(text.split())
            checksum = hashlib.sha256(text.encode()).hexdigest()[:16]
        except Exception as e:
            status, error = "error", str(e)
        manifest.append({"source_id": source_id, "category": category, "title": title, "publisher": publisher,
                         "url": url, "retrieved": datetime.date.today().isoformat(), "word_count": words,
                         "sha256_16": checksum, "status": status, "error": error})
        print(source_id, status, words, error)
    write_csv(DATA / "source_manifest.csv", manifest)


# =====================================================================================
# STEP 2 - GENERATE: ask the model to rewrite each text with Prompt A and Prompt B
# =====================================================================================
LOG_FILE = RESULTS / "run_log.csv"
LOG_COLUMNS = ["run_id", "source_id", "prompt_condition", "model_id", "temperature", "generation_timestamp",
               "output_file", "status", "input_tokens", "output_tokens", "error"]


def make_client():
    from dotenv import load_dotenv
    from google import genai
    load_dotenv(ROOT / ".env")  # reads GEMINI_API_KEY
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def generate(client, source_text, condition):
    """Rewrite one text. condition is 'A' or 'B'. Returns (new_text, input_tokens, output_tokens). The app uses this too."""
    from google.genai import types
    prompt = PROMPTS[condition].replace("{SOURCE_TEXT}", source_text)
    response = client.models.generate_content(
        model=CONFIG["model_id"],
        contents=prompt,
        config=types.GenerateContentConfig(temperature=CONFIG["temperature"], top_p=CONFIG["top_p"],
                                           max_output_tokens=CONFIG["max_output_tokens"], seed=CONFIG["seed"]),
    )
    usage = response.usage_metadata
    return response.text, usage.prompt_token_count, usage.candidates_token_count


def generate_with_retry(client, source_text, condition):
    """Try up to 4 times (the API sometimes says 'rate limit'), waiting longer each time."""
    for attempt in range(4):
        try:
            return generate(client, source_text, condition)
        except Exception:
            if attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))


def run_generation():
    """Fill in every missing run. If it stops half way, run it again: finished runs are skipped."""
    client = make_client()
    RAW.mkdir(parents=True, exist_ok=True)
    rows = [r for r in read_csv(LOG_FILE) if r["status"] == "ok"] if LOG_FILE.exists() else []  # run_log.csv is optional

    for i in range(1, 13):
        source_id = f"S{i:02d}"
        source_text = (DATA / f"{source_id}_original.txt").read_text(encoding="utf-8")
        for condition in ["A", "B"]:
            if (RAW / f"{source_id}_{condition}_raw.txt").exists():
                continue  # this run is already finished
            output_file = f"results/raw_outputs/{source_id}_{condition}_raw.txt"
            row = {"run_id": f"R{len(rows) + 1:02d}", "source_id": source_id, "prompt_condition": condition,
                   "model_id": CONFIG["model_id"], "temperature": CONFIG["temperature"],
                   "generation_timestamp": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                   "output_file": output_file, "status": "ok", "input_tokens": "", "output_tokens": "", "error": ""}
            try:
                text, tokens_in, tokens_out = generate_with_retry(client, source_text, condition)
                if not text:
                    raise RuntimeError("empty response")
                (ROOT / output_file).write_text(text, encoding="utf-8")  # saved exactly as the model wrote it
                row["input_tokens"], row["output_tokens"] = tokens_in, tokens_out
            except Exception as error:
                row["status"], row["error"] = "error", str(error)[:300]
            print(row["run_id"], source_id, condition, row["status"], row["error"])
            if row["status"] == "ok":
                rows.append(row)
            write_csv(LOG_FILE, rows)
            time.sleep(2)


def list_models():
    for m in make_client().models.list():
        if "generateContent" in (m.supported_actions or []):
            print(m.name)


# =====================================================================================
# STEP 3 - READABILITY: FKGL and SMOG for the 12 originals + 24 rewrites
# =====================================================================================
def clean_text(raw):
    """Same cleaning for every text, so the comparison is fair: remove markdown symbols and
    make every line end with a full stop (so a bullet or heading counts as one sentence)."""
    lines = []
    for line in raw.splitlines():
        line = re.sub(r"^\s*(#+|[-*•]|\d+[.)])\s*", "", line.strip())  # bullet / heading marks
        line = re.sub(r"[*_`]+", "", line).strip()                       # bold / italic marks
        if line == "":
            continue
        if line.endswith(":"):
            line = line.rstrip(":") + "."
        elif line[-1] not in ".!?":
            line = line + "."
        lines.append(line)
    return " ".join(lines)


def score_text(raw):
    """Reading-level scores for one text. The app uses this too."""
    import textstat
    text = clean_text(raw)
    sentences = textstat.sentence_count(text)
    return {"words": textstat.lexicon_count(text), "sentences": sentences,
            "fkgl": round(textstat.flesch_kincaid_grade(text), 2),
            "smog": round(textstat.smog_index(text), 2),
            "smog_short": sentences < 30}  # SMOG is only reliable for 30+ sentences


def run_readability():
    rows = []
    for i in range(1, 13):
        source_id = f"S{i:02d}"
        files = {"original": DATA / f"{source_id}_original.txt",
                 "A": RAW / f"{source_id}_A_raw.txt",
                 "B": RAW / f"{source_id}_B_raw.txt"}
        for version, path in files.items():
            rows.append({"source_id": source_id, "version": version, **score_text(path.read_text(encoding="utf-8"))})
    RESULTS.mkdir(parents=True, exist_ok=True)
    write_csv(RESULTS / "readability_scores.csv", rows)
    print(len(rows), "texts scored -> results/readability_scores.csv")


# =====================================================================================
# STEP 4 - BLIND: secret codes so reviewers cannot tell A from B (computed in memory, see blind_key)
# =====================================================================================
def blind_key():
    """The secret codes X01-X24 for the 24 outputs, as a list of rows.
    The seed is fixed, so the same codes come out every time (no file needed). Reviewers must not look at this."""
    outputs = [(f"S{i:02d}", c) for i in range(1, 13) for c in "AB"]
    random.Random(20261123).shuffle(outputs)
    return [{"blind_code": f"X{n:02d}", "source_id": s, "condition": c} for n, (s, c) in enumerate(outputs, 1)]


# =====================================================================================
# STEP 6 - AUDIT: compare what the two reviewers decided for every source fact
# =====================================================================================
def load_ratings(reviewer):
    """{(blind_code, fact_id): status} where status is preserved / omitted / distorted."""
    rows = read_csv(RESULTS / f"reviewer_{reviewer}_fidelity.csv")
    return {(r["blind_code"], r["fact_id"]): r["status"] for r in rows}


def per_output_table(reviewer, ratings, key, facts):
    """For each AI output, count preserved / omitted / distorted facts."""
    table = []
    for code, info in key.items():
        source_facts = [f for f in facts if f["source_id"] == info["source_id"]]
        statuses = [ratings[(code, f["fact_id"])] for f in source_facts]
        critical_total, critical_errors = 0, 0  # critical error = a critical fact that was not preserved
        for fact, status in zip(source_facts, statuses):
            if fact["critical"] == "Y":
                critical_total += 1
                if status != "preserved":
                    critical_errors += 1
        table.append({"reviewer": reviewer, "source_id": info["source_id"], "condition": info["condition"],
                      "blind_code": code, "facts": len(source_facts),
                      "preserved": statuses.count("preserved"), "omitted": statuses.count("omitted"),
                      "distorted": statuses.count("distorted"),
                      "pct_preserved": round(100 * statuses.count("preserved") / len(source_facts), 1),
                      "critical_facts": critical_total, "critical_errors": critical_errors})
    return table


def run_audit():
    from sklearn.metrics import cohen_kappa_score
    key = {r["blind_code"]: r for r in blind_key()}
    facts = read_csv(DATA / "source_fact_inventory.csv")
    r1, r2 = load_ratings("1"), load_ratings("2")

    # 1) results per output, for each reviewer
    table = per_output_table("1", r1, key, facts) + per_output_table("2", r2, key, facts)
    write_csv(RESULTS / "fidelity_by_output.csv", table)

    # 2) agreement between the two reviewers on the same (output, fact) items
    items = sorted(set(r1) & set(r2))
    a = [r1[i] for i in items]
    b = [r2[i] for i in items]
    result = {"n_items_both": len(items),
              "percent_agreement": round(100 * sum(x == y for x, y in zip(a, b)) / len(items), 1),
              "cohen_kappa": round(cohen_kappa_score(a, b), 3),
              "disagreements": [list(i) + [r1[i], r2[i]] for i in items if r1[i] != r2[i]]}
    with open(RESULTS / "agreement.json", "w") as f:
        json.dump(result, f, indent=1)
    print("items:", result["n_items_both"], "| agreement:", result["percent_agreement"], "% | kappa:", result["cohen_kappa"])


# =====================================================================================
# QUICK CHECK - used only by the live-demo tab. NOT part of the study results.
# =====================================================================================
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:%|mg|mcg|ml|mmhg|minutes?|mins?|hours?|days?|weeks?|months?|years?|°\s?[FC]|cm|inches|in\b)?", re.I)
WARNING_PHRASES = ["call 911", "emergency", "right away", "immediately", "never", "do not", "don't", "go to the er",
                   "seek medical", "call your doctor", "call your provider", "contact your provider", "stop taking"]


def quick_flags(source, rewrite):
    """Numbers and warning phrases that are in the source but missing from the rewrite."""
    squash = lambda s: re.sub(r"[\s,]+", "", s.lower().replace("°", ""))
    source_numbers = sorted({squash(m.group()) for m in NUMBER.finditer(source) if re.search(r"\d", m.group())})
    rewrite_squashed = squash(rewrite)
    missing = [n for n in source_numbers if n not in rewrite_squashed and re.sub(r"[^\d.]", "", n) not in rewrite_squashed]
    counts = {w: (source.lower().count(w), rewrite.lower().count(w)) for w in WARNING_PHRASES if source.lower().count(w)}
    reduced = {w: c for w, c in counts.items() if c[1] < c[0]}
    return {"missing_numbers": missing, "n_numbers_source": len(source_numbers),
            "warning_phrase_counts": counts, "warning_phrases_reduced": reduced}


# =====================================================================================
STEPS = {"fetch": fetch_sources, "generate": run_generation, "readability": run_readability,
         "audit": run_audit, "models": list_models}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in STEPS:
        sys.exit(__doc__)
    STEPS[sys.argv[1]]()
