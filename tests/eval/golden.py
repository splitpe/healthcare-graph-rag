# (query, hops, [expected edge ids that must be retrieved])
GOLDEN = [
 ("Which drugs are contraindicated with clarithromycin?", 1, ["E:simvastatin-CONTRAINDICATED_WITH-clarithromycin"]),
 ("What enzyme does warfarin depend on?", 1, ["E:warfarin-METABOLIZED_BY-cyp2c9"]),
 ("What monitoring does warfarin need?", 1, ["E:warfarin-MONITORED_BY-inr"]),
 ("Which policy governs simvastatin?", 1, ["E:simvastatin-GOVERNED_BY-PA-STATIN-02"]),
 ("Does apixaban need prior authorization?", 1, ["E:apixaban-REQUIRES_PRIOR_AUTH-PA-ANTICOAG-01"]),
 ("What is metformin indicated for?", 1, ["E:metformin-INDICATED_FOR-t2dm"]),
 ("Which policy governs PHI disclosure?", 1, ["E:PHI-GOVERNED_BY-hipaa164502"]),
 # multi-hop (2-3 hop dependency chains)
 ("Simvastatin with clarithromycin: what outcome risk and which enzyme is involved?", 2,
  ["E:clarithromycin-INCREASES_RISK_OF-rhabdo", "E:clarithromycin-INHIBITS-cyp3a4"]),
 ("For a CKD stage 4 patient on apixaban, what dose rule and prior authorization policy apply?", 2,
  ["E:apixaban-REQUIRES_DOSE_ADJUSTMENT_IN-ckd4", "E:apixaban-REQUIRES_PRIOR_AUTH-PA-ANTICOAG-01"]),
 ("Metformin in CKD stage 4: contraindication, lactic acidosis risk and governing renal policy?", 2,
  ["E:metformin-CONTRAINDICATED_WITH-ckd4", "E:metformin-INCREASES_RISK_OF-lactic", "E:ckd4-GOVERNED_BY-RENAL-DOSE-03"]),
 ("Warfarin co-prescribed with fluconazole: bleeding risk and warfarin monitoring?", 2,
  ["E:fluconazole-INCREASES_RISK_OF-bleeding", "E:warfarin-MONITORED_BY-inr"]),
 ("Apixaban and ketoconazole: contraindication and the enzyme ketoconazole inhibits?", 2,
  ["E:apixaban-CONTRAINDICATED_WITH-ketoconazole", "E:ketoconazole-INHIBITS-cyp3a4"]),
 ("Which monitoring does the renal dosing policy for CKD stage 4 require?", 2, ["E:RENAL-DOSE-03-REQUIRES-creatinine"]),
 ("Spironolactone hyperkalemia risk and its renal dose adjustment?", 2,
  ["E:spironolactone-INCREASES_RISK_OF-hyperkalemia", "E:spironolactone-REQUIRES_DOSE_ADJUSTMENT_IN-ckd4"]),
]
