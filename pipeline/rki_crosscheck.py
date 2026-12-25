#!/usr/bin/env python3
"""Weekly cross-check of Berlin's wastewater-based prevalence against RKI's ARE-Wochenbericht.

The frozen wastewater conversion was fitted to an independent estimate (methods/pipeline/anchor.py):
    GrippeWeb ARE incidence (region "Osten", all ages)  x  sentinel SARS-CoV-2 positivity (Wochenbericht Tab. 1)
converted to prevalence with the methods project's multiplier. This module rebuilds that estimate
for the newest weeks, every time the feed is built, and compares it with what the wastewater
conversion says for the same ISO week. It never changes the readout; it only reports whether the
two still agree.

Rule (backtested on the 119 calibration weeks, 2024-W15 to 2026-W41: never fired; a x1.41 band
would have fired four times):
  a week is "out" when the wastewater estimate lies outside the reference's 95% sampling interval
  widened by x10^(1.5 * residual scatter of the fit) (about x1.67);
  the check reports a divergence when the two newest comparable weeks are out on the same side.

Differences from the methods project's anchor, all because this runs live:
  - positivity is pooled over weeks t-1, t, t+1 where they exist; the newest week has no t+1 yet
    and is marked provisional. RKI also revises the counts of recent weeks in later reports.
  - the interval is a Monte Carlo over the stdlib's beta/normal generators (no scipy).

RKI's own printed figure ("rund 600 COVID-19-Erkrankungen pro 100.000 Einw.") is recorded when a
report states one. It is national and RKI does not print it every week, so it is shown for context
and not used in the rule.

State: data/rki_wochenbericht.json keeps the parsed table of every report already read, so each
run downloads only reports it has not seen. Needs `curl` and `pdftotext` (poppler-utils).
"""
import csv, datetime as dt, io, json, math, os, random, re, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "methods" / "pipeline"))
import sentinel  # noqa: E402  (the methods project's Wochenbericht scraper, stdlib only)

GRIPPEWEB_URL = ("https://raw.githubusercontent.com/robert-koch-institut/"
                 "GrippeWeb_Daten_des_Wochenberichts/main/GrippeWeb_Daten_des_Wochenberichts.tsv")
REGION = "Osten"
STATE_FILE = "rki_wochenbericht.json"
BOOTSTRAP_REPORTS = 8          # reports read on the first run (each repeats 3-4 weeks)
WEEKS_SHOWN = 8
SD_MULTIPLE = 1.5              # width of the tolerance band, in residual-scatter SDs of the fit
N_DRAWS = 4000
PUBLISHED_RE = re.compile(r"bei rund ([\d.]+) COVID-19- ?Erkrankungen pro 100\.000")


def _iso_week(label):          # "2026-W50" -> Monday
    y, w = label.split("-W")
    return dt.date.fromisocalendar(int(y), int(w), 1)


def _one_in(p):
    n = 1 / p
    step = 1 if n < 20 else 5 if n < 100 else 10 if n < 300 else 50 if n < 1000 else 100
    return f"1 in {int(round(n / step) * step):,}"


def update_reports(state):
    """Read reports not yet in `state["reports"]`; returns the newest report's key."""
    today = dt.date.today()
    y, w, _ = today.isocalendar()
    season = sentinel.season_of_week(y, w)
    reports = sentinel.list_reports(sentinel.previous_season(season))[-BOOTSTRAP_REPORTS:]
    with tempfile.TemporaryDirectory() as tmp:
        for rep in reports:
            if rep["key"] in state["reports"]:
                continue
            text, _ = sentinel.report_text(rep, Path(tmp), refresh=True)
            parsed = sentinel.parse_report(text, rep)
            flat = re.sub(r"\s+", " ", text)
            m = PUBLISHED_RE.search(flat)
            state["reports"][rep["key"]] = {
                "year": rep["year"], "week": rep["week"], "url": rep["url"],
                "stand": parsed["stand"].isoformat() if parsed["stand"] else None,
                "weeks": [{"isoWeek": sentinel.iso_week_label(yy, ww), "samples": s, "positives": p}
                          for (yy, ww), s, p in zip(parsed["weeks"], parsed["samples"], parsed["sars_cov_2"])],
                "publishedCovidPer100k": int(m.group(1).replace(".", "")) if m else None,
            }
    return max(state["reports"], key=lambda k: (state["reports"][k]["year"], state["reports"][k]["week"]))


def sentinel_weeks(state):
    """{iso_week: (samples, positives)}, each week from the newest report that shows it."""
    out = {}
    for key in sorted(state["reports"], key=lambda k: (state["reports"][k]["year"], state["reports"][k]["week"])):
        for w in state["reports"][key]["weeks"]:
            out[w["isoWeek"]] = (w["samples"], w["positives"])
    return out


def grippeweb(raw):
    """{iso_week: (ARE per 100k, number of reports)} for REGION, all ages."""
    out = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t"):
        if r["Erkrankung"] == "ARE" and r["Altersgruppe"] == "00+" and r["Region"] == REGION:
            out[r["Kalenderwoche"]] = (float(r["Inzidenz"]), float(r["Meldungen"]))
    return out


def reference_week(week, sent, gw, multiplier, rng):
    """Reference prevalence for one ISO week with a 95% sampling interval, or None."""
    if week not in sent or week not in gw:
        return None
    monday = _iso_week(week)
    pool = [sent[k] for k in (sentinel.iso_week_label(*(monday + dt.timedelta(days=d)).isocalendar()[:2]) for d in (-7, 0, 7))
            if k in sent]
    n, x = sum(s for s, _ in pool), sum(p for _, p in pool)
    if n == 0:
        return None
    are, reports = gw[week]
    share = are / 1e5
    se = math.sqrt(share * (1 - share) / reports) if reports > 0 else 0.0
    draws = sorted(rng.betavariate(x + 0.5, n - x + 0.5) * max(rng.gauss(share, se), 0.0) * multiplier
                   for _ in range(N_DRAWS))
    return {"prevalence": x / n * share * multiplier, "lo": draws[int(0.025 * N_DRAWS)], "hi": draws[int(0.975 * N_DRAWS)],
            "samples": n, "positives": x, "poolWeeks": len(pool), "arePer100k": are}


def build(berlin_weekly, out_dir, fetch=sentinel.http_get):
    """Cross-check block for Berlin's COVID pathogen. `berlin_weekly`: the feed's weekly list
    (weekEnd = Sunday of the ISO week, prevalence from the frozen conversion)."""
    path = Path(out_dir) / STATE_FILE
    state = json.loads(path.read_text()) if path.exists() else {"reports": {}}
    newest_key = update_reports(state)
    path.write_text(json.dumps(state, indent=1, ensure_ascii=False))
    newest = state["reports"][newest_key]

    sent = sentinel_weeks(state)
    gw = grippeweb(fetch(GRIPPEWEB_URL))
    multiplier = json.loads((ROOT / "methods/data/prevalence_params.json").read_text())["multiplier_best"]
    scatter = json.loads((ROOT / "methods/data/fit_params.json").read_text())["residual_scatter_sd_log10"]
    band = 10 ** (SD_MULTIPLE * scatter)
    ww = {w["weekEnd"]: w.get("prevalence") for w in berlin_weekly}
    rng = random.Random(20261225)

    last_sentinel = max(sent, key=_iso_week)
    weeks = []
    for week in sorted(sent, key=_iso_week):
        ref = reference_week(week, sent, gw, multiplier, rng)
        p = ww.get((_iso_week(week) + dt.timedelta(days=6)).isoformat())
        if ref is None or not p or ref["prevalence"] <= 0:
            continue
        verdict = "higher" if p > ref["hi"] * band else "lower" if p < ref["lo"] / band else "consistent"
        weeks.append({"isoWeek": week, "weekEnd": (_iso_week(week) + dt.timedelta(days=6)).isoformat(),
                      "wastewaterPrevalence": p, "referencePrevalence": ref["prevalence"],
                      "referenceLo": ref["lo"], "referenceHi": ref["hi"], "ratio": round(p / ref["prevalence"], 2),
                      "verdict": verdict, "provisional": week == last_sentinel,
                      "samples": ref["samples"], "positives": ref["positives"], "arePer100k": ref["arePer100k"]})
    weeks = weeks[-WEEKS_SHOWN:]

    block = {"source": "RKI ARE-Wochenbericht (sentinel, Tab. 1) × GrippeWeb, region Osten",
             "sourceUrl": sentinel.INDEX_URL, "reportWeek": sentinel.iso_week_label(newest["year"], newest["week"]),
             "reportUrl": newest["url"], "toleranceFactor": round(band, 2), "weeks": weeks,
             "rkiPublished": None, "status": "unavailable", "headline": None, "detail": None}
    pub = [(k, r) for k, r in state["reports"].items() if r["publishedCovidPer100k"]]
    if pub:
        k, r = max(pub, key=lambda kr: (kr[1]["year"], kr[1]["week"]))
        block["rkiPublished"] = {"isoWeek": sentinel.iso_week_label(r["year"], r["week"]), "per100k": r["publishedCovidPer100k"],
                                 "prevalence": r["publishedCovidPer100k"] / 1e5 * multiplier, "scope": "Germany"}
    if not weeks:
        block["detail"] = "No week yet where both the wastewater series and RKI's weekly report have data."
        return block
    last = weeks[-1]
    two = [w["verdict"] for w in weeks[-2:]]
    diverging = len(two) == 2 and two[0] == two[1] and two[0] != "consistent"
    block["status"] = f"wastewater_{two[0]}" if diverging else "consistent"
    kw = int(last["isoWeek"].split("W")[1])
    both = (f"wastewater about {_one_in(last['wastewaterPrevalence'])}, RKI sentinel about {_one_in(last['referencePrevalence'])} "
            f"(range {_one_in(last['referenceHi'])} to {_one_in(last['referenceLo'])})")
    if diverging:
        block["headline"] = f"Wastewater reads {two[0]} than RKI's weekly report"
        block["detail"] = (f"Week {kw}: {both}. Two weeks in a row outside the expected range; "
                           "the wastewater conversion may be drifting.")
    else:
        block["headline"] = "Consistent with RKI's weekly report"
        note = "" if last["verdict"] == "consistent" else " This week is outside the expected range; one week alone is not flagged."
        block["detail"] = f"Week {kw}: {both}.{note}"
    return block


if __name__ == "__main__":      # python3 pipeline/rki_crosscheck.py [data dir]: print the block for the current feed
    d = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data")
    covid = next(p for p in json.load(open(os.path.join(d, "berlin.json")))["pathogens"] if p["id"] == "covid")
    print(json.dumps(build(covid["weekly"], d), indent=1, ensure_ascii=False))
