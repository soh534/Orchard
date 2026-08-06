// Curated subsector peer groups — the GICS depth our data lacks, hand-maintained for the names
// in the user's orbit. This exists because "Information Technology" contains BOTH sides of the
// 2026 rotation: MU (+751%/yr, memory) and INTU (−58%, software) share a sector label, so a
// sector-relative view blends a stock's true peers with its opposite trade. Peer definition is
// half of any relative-strength measurement.
//
// Rules: groups may CROSS sectors deliberately (that is their power — "AI power & grid" spans
// utilities and industrials). A ticker may appear in ONE group only (SUBSEC_OF is a function).
// Names not in the loaded universe are harmless — composites filter to loaded stocks at build.
// Unlisted tickers simply have no subsector; the panes say so instead of guessing.
const SUBSECTORS = {
  "memory & storage": ["MU", "WDC", "STX", "SNDK"],
  "semiconductors": ["NVDA", "AMD", "INTC", "AVGO", "QCOM", "TXN", "ADI", "MCHP", "NXPI", "MPWR", "ON", "SWKS", "QRVO", "MRVL"],
  "semi equipment": ["AMAT", "LRCX", "KLAC", "TER", "ENTG"],
  "software (apps)": ["CRM", "ADBE", "INTU", "NOW", "TYL", "PTC", "ANSS", "ADSK", "WDAY", "HUBS"],
  "software (infra & sec)": ["MSFT", "ORCL", "PANW", "FTNT", "CRWD", "DDOG", "GEN", "VRSN", "AKAM", "PLTR"],   // PLTR by CO-MOVEMENT (0.49, tied with platforms; defense composite scored 0.19 — the defense-tech framing is narrative, not correlation)
  "internet platforms": ["GOOGL", "GOOG", "META", "NFLX", "UBER", "ABNB", "EBAY", "BKNG", "DASH"],
  "AI hardware & datacenter": ["SMCI", "DELL", "HPE", "ANET", "GLW", "CSCO", "NTAP", "JNPR"],
  "AI power & grid": ["GEV", "VST", "CEG", "NRG", "ETN", "PWR", "HUBB", "VRT"],
  "payments & fintech": ["V", "MA", "PYPL", "FIS", "FI", "GPN", "AXP", "COIN"],
  "pharma & biotech": ["LLY", "MRK", "PFE", "ABBV", "BMY", "AMGN", "GILD", "VRTX", "REGN", "BIIB", "MRNA"],
  "solar & clean-tech mfg": ["TE", "FSLR", "ENPH", "SEDG"],   // TE by CO-MOVEMENT (0.448 vs this composite, ahead of semi equipment 0.403) — GICS/SIC file solar cell makers under semiconductors, and the tape agrees it's chip-complex-adjacent, but its truest peers are the other solar makers
};
const SUBSEC_OF = {};
for (const g in SUBSECTORS) { for (const t of SUBSECTORS[g]) { SUBSEC_OF[t] = g; } }
