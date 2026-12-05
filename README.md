# Evaluating Generative AI for Patient Education Materials
COMP 5112 - Moustafa Ibrahim (1358646), Abdelrahman Eldelngaty (1307462) - Lakehead University, Fall 2026

**Question:** can an AI rewrite public patient handouts so they are easier to read *without losing* warnings, doses and instructions?

**Design:** 12 public handouts (MedlinePlus, CDC) x 2 prompts = 24 AI rewrites, compared with the 12 originals.
One model (Gemini 3.5 Flash, temperature 0). **Prompt A** = plain rewrite. **Prompt B** = the same prompt plus one paragraph
telling the model to keep every warning, dose, timing and number. Only that paragraph differs.
Research use only. No patient data, no patient testing, no clinical approval claimed.

## What is in this folder
| Item | Content |
|---|---|
| `final_presentation.pptx` | the final presentation |
| `data/` | what the study READS: the 12 source texts + manifest (URLs, checksums), the two prompts, model settings, the list of 153 source facts |
| `results/` | what the study PRODUCED: `raw_outputs/` (the 24 AI rewrites exactly as the model wrote them), `readability_scores.csv`, the two reviewers' ratings and added-claim counts, `fidelity_by_output.csv`, `agreement.json`, `review_log.csv` + the edited text |
| `code/pipeline.py` | all processing (one function per method step) |
| `code/app.py` | the interface (Streamlit): view A/B, blinded rating, human review, results, live demo, the prompts |

## Method and where each step lives
1. **Sources** - 12 public pages saved as plain text (`data/SXX_original.txt`). Two CDC pages (S05, S09) block scripts, so they were captured through a browser.
2. **Generation** - `pipeline.py generate`. Frozen prompts and settings; outputs saved untouched in `results/raw_outputs/`.
3. **Readability** - `pipeline.py readability`. Flesch-Kincaid grade and SMOG, same text cleaning for all 36 texts.
4. **Blinding** - `blind_key()` in `pipeline.py` gives outputs the codes X01-X24 (fixed seed) so reviewers cannot tell A from B.
5. **Fact audit** - two recruited reviewers (friends of the authors, not clinicians) rated each of the 153 source facts, for each rewrite, as preserved / omitted / distorted (app, tab 2). The fact list was drafted with AI help (Claude), checked by the authors and used as the checklist.
6. **Agreement** - `pipeline.py audit`: percent agreement and Cohen's kappa.
7. **Human review gate** - a reviewer accepts, edits or rejects an AI draft and gives a reason (app, tab 3). The edit is saved separately; raw outputs are never changed.

## Results (12 sources)
| | Original | Prompt A | Prompt B |
|---|---|---|---|
| Median grade level (FKGL) | 6.6 | 4.9 | 6.2 |
| Median length (words) | 723 | 534 | 695 |
| Source facts preserved (mean) | - | 90.1% | 99.7% |
| Critical-fact errors (both reviewers) | - | 22 | 0 |

Reviewer agreement: 93.8% on 306 rated items, Cohen's kappa 0.385 (fair; errors are rare, which lowers kappa).
Example of a failure: S10, Prompt A dropped the condition "40 or older *with high cholesterol*" (logged and corrected in `results/review_log.csv`).

## How to run (Python 3.10+, from this folder)
```
pip install -r code/requirements.txt
streamlit run code/app.py
```
The app and all tables work without an API key. Only re-running the model needs one: copy `.env.example` to `.env` and paste a Gemini key.
Commands: `python code/pipeline.py readability | audit | generate | fetch`.
Careful: `fetch` overwrites the saved sources, including the two hand-captured pages.

## Limits
12 sources and one model, so no generalisation. The two reviewers are friends of the authors, not clinicians. The audit measures fidelity to the source, not clinical correctness.
Readability formulas do not measure understanding. Understandability scoring (PEMAT-P) is future work. No patient testing.

## Source text copyright
The handouts in `data/` and the AI rewrites derived from them are included for course research and reproducibility only.
MedlinePlus Medical Encyclopedia pages (S01-S04, S06-S08, S10-S12) are copyrighted by A.D.A.M., Inc.; S05 and S09 are from the CDC.
No licence to reuse that content is granted here. Original URLs are listed in `data/source_manifest.csv`.
