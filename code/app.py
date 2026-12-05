"""Streamlit demo: original -> Prompt A/B outputs -> scores -> blinded fact audit -> human review gate -> results.
Run:  streamlit run code/app.py
Every button maps to a visible function: load_text(), readability.score(), save_audit(), save_review()."""
import csv, datetime, pathlib, sys
import pandas as pd
import streamlit as st

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "code"))
from pipeline import score_text as score_readability, quick_flags, generate, make_client, CONFIG, blind_key  # noqa: E402

st.set_page_config(page_title="COMP5112 Patient-Education AI Audit", layout="wide")
MAN = pd.read_csv(ROOT / "data/source_manifest.csv")
FACTS = pd.read_csv(ROOT / "data/source_fact_inventory.csv")
KEY = pd.DataFrame(blind_key())


def load_text(sid, version):
    p = ROOT / (f"data/{sid}_original.txt" if version == "original" else f"results/raw_outputs/{sid}_{version}_raw.txt")
    return p.read_text(encoding="utf-8") if p.exists() else None


def save_audit(reviewer, code, rows):
    p = ROOT / f"results/reviewer_{reviewer}_fidelity.csv"
    old = pd.read_csv(p) if p.exists() else pd.DataFrame(columns=["blind_code", "fact_id", "status", "evidence", "reviewer"])
    old = old[old.blind_code != code]
    pd.concat([old, pd.DataFrame(rows)]).to_csv(p, index=False)


def save_review(sid, cond, reviewer, decision, reason, edited):
    p = ROOT / "results/review_log.csv"
    p.parent.mkdir(exist_ok=True)
    new = not p.exists()
    edit_file = ""
    if edited.strip():
        ed = ROOT / f"results/{sid}_{cond}_edited_{datetime.datetime.now():%H%M%S}.txt"
        ed.parent.mkdir(exist_ok=True); ed.write_text(edited, encoding="utf-8"); edit_file = str(ed.relative_to(ROOT))
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new: w.writerow(["timestamp", "source_id", "condition", "reviewer", "decision", "reason", "edited_file", "status_note"])
        w.writerow([datetime.datetime.now().isoformat(timespec="seconds"), sid, cond, reviewer, decision, reason, edit_file,
                    "research-only non-clinician source-based review; NOT clinical approval"])


st.title("Evaluating Generative AI for Patient Education Materials")
st.caption("COMP 5112 - offline paired study: 12 public sources x Prompt A/B. Research use only; not clinically approved.")
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(["1. Source -> A / B", "2. Blinded fact audit", "3. Human review gate", "4. Results", "5. Live demo: upload a public leaflet", "6. Prompts used"])

with tab1:
    sid = st.selectbox("Source document", MAN.source_id, format_func=lambda s: f"{s} - {MAN.set_index('source_id').loc[s, 'title']}")
    m = MAN.set_index("source_id").loc[sid]
    st.markdown(f"**Publisher:** {m.publisher} | **Category:** {m.category} | **Retrieved:** {m.retrieved} | [official URL]({m.url}) | sha256[:16] `{m.sha256_16}`")
    cols = st.columns(3)
    for col, v in zip(cols, ["original", "A", "B"]):
        t = load_text(sid, v)
        with col:
            st.subheader({"original": "Original", "A": "Prompt A (basic)", "B": "Prompt B (safety-constrained)"}[v])
            if t:
                s = score_readability(t)
                st.metric("FKGL / SMOG", f"{s['fkgl']} / {s['smog']}", help=f"{s['words']} words, {s['sentences']} sentences")
                st.text_area(" ", t, height=420, key=f"t_{v}_{sid}", label_visibility="collapsed")
            else:
                st.info("not generated")
    with st.expander("Critical-fact checklist for this source (AI draft, human-verified)"):
        st.dataframe(FACTS[FACTS.source_id == sid][["fact_id", "fact_type", "fact_text", "critical"]], hide_index=True)

with tab2:
    st.write("Reviewers see only a neutral code (X01-X24); the prompt condition is hidden. Work independently.")
    if True:
        reviewer = st.selectbox("Reviewer", ["1", "2"])
        code = st.selectbox("Blinded output", list(KEY.blind_code))
        sid2 = KEY.set_index("blind_code").loc[code, "source_id"]
        text = None
        cond_hidden = KEY.set_index("blind_code").loc[code, "condition"]
        text = load_text(sid2, cond_hidden)
        c1, c2 = st.columns(2)
        c1.subheader("Original"); c1.text_area(" ", load_text(sid2, "original"), height=380, key=f"o{code}", label_visibility="collapsed")
        c2.subheader(f"AI rewrite {code}"); c2.text_area(" ", text, height=380, key=f"r{code}", label_visibility="collapsed")
        fs = FACTS[FACTS.source_id == sid2]
        p = ROOT / f"results/reviewer_{reviewer}_fidelity.csv"
        prev = pd.read_csv(p) if p.exists() else pd.DataFrame(columns=["blind_code", "fact_id", "status", "evidence"])
        prev = prev[prev.blind_code == code].set_index("fact_id") if len(prev) else prev
        with st.form(f"f{reviewer}{code}"):
            rows = []
            for _, f in fs.iterrows():
                a, b, c = st.columns([5, 2, 4])
                a.markdown(("**[CRITICAL]** " if f.critical == "Y" else "") + f.fact_text)
                default = prev.loc[f.fact_id, "status"] if f.fact_id in getattr(prev, "index", []) else "preserved"
                s = b.selectbox("status", ["preserved", "omitted", "distorted"], index=["preserved", "omitted", "distorted"].index(default),
                                key=f"s{reviewer}{code}{f.fact_id}", label_visibility="collapsed")
                saved_note = prev.loc[f.fact_id, "evidence"] if f.fact_id in getattr(prev, "index", []) else ""
                saved_note = "" if pd.isna(saved_note) else str(saved_note)
                e = c.text_input("evidence", value=saved_note, key=f"e{reviewer}{code}{f.fact_id}", placeholder="quote / note", label_visibility="collapsed")
                rows.append(dict(blind_code=code, fact_id=f.fact_id, status=s, evidence=e, reviewer=reviewer))
            ap = ROOT / f"results/reviewer_{reviewer}_additions.csv"
            old_add = pd.read_csv(ap) if ap.exists() else pd.DataFrame(columns=["blind_code", "count", "note"])
            old_add = old_add[old_add.blind_code == code]
            saved_count = int(old_add["count"].iloc[0]) if len(old_add) else 0
            saved_add_note = "" if not len(old_add) or pd.isna(old_add["note"].iloc[0]) else str(old_add["note"].iloc[0])
            add = st.number_input("Unsupported additions (claims not in the source)", 0, 20, saved_count, key=f"n{reviewer}{code}")
            note = st.text_input("Additions note", value=saved_add_note, key=f"m{reviewer}{code}")
            if st.form_submit_button("Save audit for this output"):
                save_audit(reviewer, code, rows)
                ap = ROOT / f"results/reviewer_{reviewer}_additions.csv"
                old = pd.read_csv(ap) if ap.exists() else pd.DataFrame(columns=["blind_code", "count", "note"])
                pd.concat([old[old.blind_code != code], pd.DataFrame([dict(blind_code=code, count=add, note=note)])]).to_csv(ap, index=False)
                st.success("Saved.")
        done = pd.read_csv(p).blind_code.nunique() if p.exists() else 0
        st.progress(done / 24, text=f"Reviewer {reviewer}: {done}/24 outputs audited")

with tab3:
    st.write("AI draft -> automatic readability check -> blinded fact audit -> flags -> **human correction** -> accept / hold. "
             "Edits are saved separately and never replace the raw A/B outputs.")
    c1, c2, c3 = st.columns(3)
    sid3 = c1.selectbox("Source", MAN.source_id, key="s3")
    cond3 = c2.selectbox("Output", ["A", "B"])
    rev3 = c3.text_input("Reviewer name/initials")
    raw = load_text(sid3, cond3) or ""
    left, right = st.columns(2)
    left.subheader("Original"); left.text_area(" ", load_text(sid3, "original"), height=300, key=f"ro_{sid3}", label_visibility="collapsed")
    right.subheader("Raw AI draft (read-only)"); right.text_area(" ", raw, height=300, key=f"rr_{sid3}_{cond3}", label_visibility="collapsed", disabled=True)
    edited = st.text_area("Corrected version (only if you edit)", raw, height=250, key=f"ed_{sid3}_{cond3}")
    decision = st.radio("Decision", ["accept", "edit", "reject / hold for clinical review"], horizontal=True)
    reason = st.text_input("Reason (which source fact / warning is affected)")
    if st.button("Save review decision"):
        if rev3 and reason:
            save_review(sid3, cond3, rev3, decision, reason, edited if decision == "edit" and edited != raw else "")
            st.success("Logged to results/review_log.csv")
        else:
            st.error("Reviewer and reason are required.")
    lp = ROOT / "results/review_log.csv"
    if lp.exists():
        st.dataframe(pd.read_csv(lp), hide_index=True)

with tab4:
    rp = ROOT / "results/readability_scores.csv"
    if rp.exists():
        R = pd.read_csv(rp)
        piv = R.pivot(index="source_id", columns="version", values="fkgl")
        st.subheader("FKGL per document (original / A / B)")
        st.dataframe(piv)
        st.bar_chart(piv)
        if {"A", "B"} <= set(piv.columns):
            d = (piv["B"] - piv["A"]).dropna()
            st.write(f"B - A FKGL: median {d.median():.2f}, range {d.min():.2f} to {d.max():.2f}; B higher in {(d > 0).sum()}/{len(d)} documents")
    fp = ROOT / "results/fidelity_by_output.csv"
    if fp.exists():
        st.subheader("Source fidelity per output (per reviewer)")
        st.dataframe(pd.read_csv(fp))
    ap = ROOT / "results/agreement.json"
    if ap.exists():
        st.json({k: v for k, v in __import__("json").load(open(ap)).items() if k != "disagreements"})

with tab5:
    st.subheader("Run the experiment on a new PUBLIC leaflet")
    st.warning("Public patient-education text only. Do NOT upload prescriptions, medical notes or any patient data - "
               "the study uses public documents only. Demo runs are NOT saved and are NOT part of the 12x2 study data.")
    up = st.file_uploader("Upload .txt or .pdf of a public leaflet", type=["txt", "pdf"])
    pasted = st.text_area("...or paste public leaflet text", height=150)
    text_in = ""
    if up is not None:
        if up.name.lower().endswith(".pdf"):
            from pypdf import PdfReader
            text_in = "\n".join((pg.extract_text() or "") for pg in PdfReader(up).pages)
        else:
            text_in = up.read().decode("utf-8", errors="replace")
    text_in = text_in or pasted
    ok = st.checkbox("I confirm this is public educational text containing no patient-identifiable information")
    if text_in:
        st.caption(f"{len(text_in.split())} words loaded")
    if st.button("Run Prompt A and Prompt B (same fixed model)", disabled=not (ok and text_in.strip())):
        import json
        client = make_client()
        res = {}
        with st.spinner(f"Calling {CONFIG['model_id']} twice..."):
            for c in "AB":
                res[c] = generate(client, text_in, c)[0]
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        st.session_state["demo"] = dict(text=text_in, res=res, stamp=stamp, model=CONFIG["model_id"])
    if "demo" in st.session_state:
        D = st.session_state["demo"]
        st.success(f"Run {D['stamp']} (not saved to disk) | model {D['model']} | temperature 0")
        cols = st.columns(3)
        for col, (name, t) in zip(cols, [("Original", D["text"]), ("Prompt A (basic)", D["res"]["A"]), ("Prompt B (safety-constrained)", D["res"]["B"])]):
            s_ = score_readability(t)
            col.subheader(name); col.metric("FKGL / SMOG", f"{s_['fkgl']} / {s_['smog']}", help=f"{s_['words']} words")
            col.text_area(" ", t, height=380, key=f"d_{name}", label_visibility="collapsed")
            if name != "Original":
                f = quick_flags(D["text"], t)
                col.caption(f"Quick screen: {len(f['missing_numbers'])} of {f['n_numbers_source']} numbers/units not found in rewrite")
                if f["missing_numbers"]: col.error("Missing numbers: " + ", ".join(f["missing_numbers"]))
                if f["warning_phrases_reduced"]: col.warning("Warning phrases reduced (heuristic): " + ", ".join(f["warning_phrases_reduced"]))
        st.info("The quick screen is a heuristic to point the reviewer at risks. It is NOT the fact audit and does not prove safety.")
        st.markdown("**Human review:** use tab 3 for accept / edit / reject decisions on study outputs; "
                    "any demo output must be reviewed by a person before reuse and is research-only, not clinically approved.")


# ---------------------------------------------------------------- tab 6: the two prompts
BLANK_LINE = chr(10) * 2
KEYWORDS = ["preserve every", "warning", "emergency symptom", "medication dose", "timing interval", "follow-up instruction",
            "action", "exception", "numerical detail", "Do not weaken", "urgent instruction", "change a dose or time",
            "add a medical claim", "keep it and explain it"]

with tab6:
    st.subheader("The two prompts (frozen before any run)")
    st.write("Same model, same settings, same source text. **The only difference is the extra paragraph in Prompt B.**")
    prompt_a = (ROOT / "data/prompt_A.txt").read_text(encoding="utf-8")
    prompt_b = (ROOT / "data/prompt_B.txt").read_text(encoding="utf-8")
    lines_a = prompt_a.splitlines()
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("### Prompt A (basic)")
        st.code(prompt_a, language=None, wrap_lines=True)
    with col_b:
        st.markdown("### Prompt B (safety-constrained)")
        shown = []
        for line in prompt_b.splitlines():
            if line in lines_a:
                shown.append(line)
            else:  # a line that exists only in Prompt B: make the key words bold
                for word in KEYWORDS:
                    line = line.replace(word, f"**{word}**")
                shown.append(":orange-background[" + line + "]")
        st.markdown(BLANK_LINE.join(shown))
    st.caption("Orange = text that exists only in Prompt B. Bold = the safety keywords. "
               "{SOURCE_TEXT} is replaced by the handout text at run time.")
    st.markdown("**Model settings** (`data/model_config.json`)")
    st.json(__import__("json").load(open(ROOT / "data/model_config.json")))
