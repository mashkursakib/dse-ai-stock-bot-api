"""Fundamentals dataclass, vendored from the DSE AI Stock Bot.

Fields: pe (P/E ratio), eps (EPS growth % YoY, NOT a taka EPS
value), div (dividend yield %), cap (market-cap string, reference
only, not scored), sector (reference only), name (display name).
There is no NAV field.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"


@dataclass(frozen=True)
class Fundamentals:
    pe: float
    eps: float  # EPS growth % YoY
    div: float  # dividend yield %
    cap: str = ""
    sector: str = ""
    name: str = ""


# Indicative fundamentals for the 17 major symbols, ported verbatim
# from the web artifact. These are indicative snapshots, not live
# values. They supply the eps (EPS growth %) used in the bundled
# fundamentals.json, because the live DSE Intelligence table has no
# eps growth column in the form this API consumes.
FUNDAMENTALS: dict[str, Fundamentals] = {
    "GP": Fundamentals(11.4, 6.2, 5.2, "30,571", "Telecom",
                       "Grameenphone"),
    "SQURPHARMA": Fundamentals(13.8, 11.5, 3.1, "19,394", "Pharma",
                               "Square Pharmaceuticals"),
    "BRACBANK": Fundamentals(8.6, 14.8, 2.4, "14,667", "Bank",
                             "BRAC Bank"),
    "BATBC": Fundamentals(16.9, -3.5, 6.0, "10,114", "Food",
                          "British American Tobacco Bangladesh"),
    "RENATA": Fundamentals(21.5, 4.1, 1.2, "5,454", "Pharma",
                           "Renata"),
    "BEXIMCO": Fundamentals(12.3, -12.4, 0.5, "1,806", "Conglomerate",
                            "BEXIMCO"),
    "CITYBANK": Fundamentals(7.9, 9.7, 2.8, "3,902", "Bank",
                             "City Bank"),
    "EBL": Fundamentals(8.3, 8.9, 3.4, "3,189", "Bank",
                        "Eastern Bank"),
    "OLYMPIC": Fundamentals(14.6, 3.4, 3.8, "2,710", "Food",
                            "Olympic Industries"),
    "ROBI": Fundamentals(19.4, 16.3, 1.8, "15,661", "Telecom",
                         "Robi Axiata"),
    "RDFOOD": Fundamentals(39.0, 3.6, 0.5, "1,934", "Food",
                           "Rangpur Dairy & Food Products"),
    "ACI": Fundamentals(28.4, -2.8, 1.4, "1,572", "Pharma",
                        "Advanced Chemical Industries"),
    "BERGERPBL": Fundamentals(21.5, 4.5, 2.7, "6,863", "Chemicals",
                              "Berger Paints Bangladesh"),
    "GRAMEENS2": Fundamentals(9.0, 3.0, 5.5, "530", "Mutual Fund",
                              "Grameen One: Scheme Two"),
    "MARICO": Fundamentals(18.2, 8.0, 5.5, "8,379", "Consumer",
                           "Marico Bangladesh"),
    "UPGDCL": Fundamentals(11.8, 3.5, 4.0, "6,547", "Power",
                           "United Power Generation & Distribution"),
    "WALTONHIL": Fundamentals(8.6, 5.0, 3.0, "10,005", "Engineering",
                              "Walton Hi-Tech Industries"),
}


def _load_bundled() -> dict[str, Fundamentals]:
    path = DATA_DIR / "fundamentals.json"
    if not path.is_file():
        return dict(FUNDAMENTALS)
    raw = json.loads(path.read_text())
    out: dict[str, Fundamentals] = {}
    for symbol, row in raw.items():
        out[symbol.upper()] = Fundamentals(
            pe=float(row["pe"]), eps=float(row.get("eps", 0.0)),
            div=float(row["div"]), cap=str(row.get("cap", "")),
            sector=str(row.get("sector", "")),
            name=str(row.get("name", symbol)))
    return out


_BUNDLED = _load_bundled()


def get_fundamentals(symbol: str) -> Fundamentals | None:
    """Bundled fundamentals (live P/E and div yield where available).

    Returns None when the symbol has no bundled row; the caller then
    scores technical-only (out of 80).
    """
    return _BUNDLED.get(symbol.upper())


def bundled_symbols() -> list[str]:
    return sorted(_BUNDLED)
