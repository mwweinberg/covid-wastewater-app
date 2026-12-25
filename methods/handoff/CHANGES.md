# Changes to the handoff

## 2026-12-25 (made in the app repo, not yet reviewed in the methods project)

1. **NYC `METHOD_CHECK` false alarm fixed.** NYC's readout was withheld from about 10 December.
   - *Cause:* CDC rescaled six NYC plants (Jamaica Bay, Oakwood Beach, Port Richmond, Red Hook, Rockaway, Tallman Island) from the week ending 2024-03-09 on and left earlier weeks untouched. `restatement_map()` fits one line over the whole history, so four of them failed (residual SD 0.085–0.131 against a limit of 0.05). Within the changed period the rescaling is clean.
   - *Change:* `restatement_map()` takes `last_weeks`; `nyc_series()` fits and checks the newest 26 shared weeks (`cdc_restatement.nyc_recent_weeks`), because NYC only applies the mapping to the newest weeks (intercept window and CDC fill-in). Residual SD on that window is at most 0.012 for all 14 plants. DC is unchanged: it maps its whole series, so a segmented restatement there must still raise `RESTATEMENT_CHECK`.
   - *Checked:* every week NYC has measured is identical to the last good build (2026-11-30). The CDC fill-in path had no weeks to fill on the day of the fix, so it was not exercised with the new mapping.
   - *Open:* a restatement that applies only to weeks after the snapshot would not show up in this check; only the ×1.5 drift check would catch it.
2. **Weekly cross-check for Berlin** (`pipeline/rki_crosscheck.py`, feed field `crossCheck` on Berlin's COVID pathogen).
   - Rebuilds the anchor (GrippeWeb ARE "Osten" × sentinel positivity from Tab. 1, 3-week pool, × prevalence multiplier) for the newest weeks at every feed build and compares it with the wastewater-based prevalence for the same ISO week.
   - A week is out when the wastewater estimate lies outside the anchor's 95% sampling interval widened by ×10^(1.5 × residual scatter) ≈ ×1.67; a divergence is reported after two weeks out on the same side. On the 119 calibration weeks this never fires (in-sample); a ×1.41 band fires four times.
   - Informational only: it does not change the readout, the alert or the notifications.
   - RKI's printed national figure is recorded when a report gives one (weeks 47–49 of 2026 gave none; week 50: about 600 per 100,000).

## 2026-11-02 (after the maintainer's review)

Replace `wastewater_threshold.py` with the new version. `threshold_config.json` is unchanged. `HANDOFF.md` sections 2.1–2.2 are updated.

1. **NYC trend includes the CDC fill-in weeks** (your point A, solved differently).
   - `_trend()` no longer skips provisional weeks, and `readout()` returns a new `trend_provisional`; mark the trend as provisional, like the reading.
   - *Why not the newest six measured weeks:* tested on past data, the trend NYC's own data later showed for the same week:

     | CDC fill-in weeks | Measured weeks only | Including fill-in |
     |---|---|---|
     | 1 | agrees 71%, backwards 0.9% | 96%, 0% |
     | 4 (typical) | 40%, 13.9% | 92%, 0% |

     The measured-weeks trend describes the situation 4–8 weeks ago.
   - *Today:* NYC shows "rising" (provisional).
2. **Phase badge and colour for COVID** (your point B, agreed with one addition).
   - Keep the badge, the high-mark slider (for phase logic, flu and RSV) and drop the 100k reference-line toggle.
   - *Addition:* for COVID, hide the badge when the phase is **Quiet**, and take the card and widget colour from the **category**. Otherwise a green "Quiet" card sits next to "Well above the threshold": NYC 49 of 165 weeks, DC 12 of 96, Berlin 8 of 109.
   - Rising, Peaking and Declining show as before. Badge-vs-trend contradictions are rare (at most one week per city).
