# -*- coding: utf-8 -*-
"""Hjälpskript för den schemalagda uppgiften veckoforslag-recept.

Talar direkt med produktionsappen (oscarssons-recept.duckdns.org), så att
förslaget bygger på familjens riktiga betyg och veckans erbjudanden och syns
i appen. Ingen lokal server startas längre. Inloggningen läses från samma
netrc-fil som hamta_erbjudanden.py använder.

    python -I veckoforslag.py profil
        Skriver ut som JSON (bara ASCII): smakprofilen, de tolv senaste
        förslagen (senaste_forslag), veckans erbjudanden på råvaror
        (veckans_erbjudanden) och de recept i samlingen som matchar flest
        erbjudanden (recept_pa_extrapris).

    python -I veckoforslag.py spara FIL.json
        Sparar förslaget i FIL.json (UTF-8) via POST /api/suggestions, läser
        tillbaka det via GET /api/suggestions och jämför tecken för tecken.

FIL.json ska innehålla: recipe_name, description, reason, category och
eventuellt source_url. Texten går via en fil eftersom svenska tecken skadas
både som kommandoradsargument och i en pipe från PowerShell på Windows.

Slutkoder: 0 = klart, 1 = fel (inloggning saknas, anropet misslyckades
eller texten i appen stämmer inte med filen).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # skriptet körs med -I, som annars utesluter projektmappen

import requests  # noqa: E402

from hamta_erbjudanden import APP_URL, _inloggning  # noqa: E402

KATEGORIER = {"fisk", "kött", "kyckling", "vegetariskt", "pasta", "soppa", "sallad"}
FALT = ("recipe_name", "description", "reason", "category")
# Erbjudanden i de här ICA-kategorierna är sällan middagsråvaror
_EJ_RAVAROR = ("chokladkaka", "kaffe", "läsk", "pepparkakor", "knäckebröd", "godis", "chips")


def _session() -> requests.Session:
    s = requests.Session()
    s.auth = _inloggning()
    return s


def _get(s, path, **params):
    r = s.get(f"{APP_URL}{path}", params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def profil():
    s = _session()
    data = _get(s, "/api/taste-profile")
    data["senaste_forslag"] = [
        {k: f[k] for k in ("id", "year", "week", "category", "status", "recipe_name")}
        for f in _get(s, "/api/suggestions", limit=12)
    ]
    deals = _get(s, "/api/deals")
    data["veckans_erbjudanden"] = [
        {"produkt": d["product"], "pris": d["price"], "ord_pris": d["original_price"]}
        for d in deals
        if not any(w in d["product"].lower() for w in _EJ_RAVAROR)
    ]
    matcher = _get(s, "/api/deals/matches")
    data["recept_pa_extrapris"] = [
        {
            "recept": m["recipe_name"],
            "kategori": m["category"],
            "betyg": m["avg_rating"],
            "poang": m.get("weighted_score"),
            "ingredienser_pa_extrapris": sorted({x["ingredient"] for x in m["matched_ingredients"]}),
        }
        for m in matcher[:15]
    ]
    if not deals:
        data["varning"] = "Inga erbjudanden finns för veckan i appen (har hamta_erbjudanden.py körts?)"
    # ensure_ascii: utskriften klarar vilken konsolkodning som helst.
    print(json.dumps(data, ensure_ascii=True, indent=1))


def spara(fil: str):
    with open(fil, encoding="utf-8-sig") as f:
        forslag = json.load(f)
    saknas = [k for k in FALT if not str(forslag.get(k, "")).strip()]
    if saknas:
        raise SystemExit(f"FEL: filen saknar {', '.join(saknas)}")
    if forslag["category"] not in KATEGORIER:
        raise SystemExit("FEL: okänd kategori " + ascii(forslag["category"]))
    if any(chr(0xFFFD) in str(forslag[k]) for k in FALT):
        raise SystemExit("FEL: filen innehåller redan skadade tecken (U+FFFD)")

    s = _session()
    data = {k: forslag[k] for k in FALT}
    data["source_url"] = forslag.get("source_url", "")
    r = s.post(f"{APP_URL}/api/suggestions", data=data, timeout=60)
    r.raise_for_status()
    ny_id = r.json()["id"]

    rad = next((f for f in _get(s, "/api/suggestions", limit=20) if f["id"] == ny_id), None)
    fel = rad is None or any(rad[k] != forslag[k] for k in FALT)
    print("SKADAD TEXT" if fel else "OK", "id", ny_id,
          "vecka", rad["week"] if rad else "?", rad["year"] if rad else "?",
          ascii(rad["recipe_name"]) if rad else "(raden saknas)")
    if fel:
        raise SystemExit(1)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("profil", "spara") \
            or (sys.argv[1] == "spara" and len(sys.argv) != 3):
        raise SystemExit(__doc__)
    try:
        if sys.argv[1] == "profil":
            profil()
        else:
            spara(sys.argv[2])
    except requests.RequestException as e:
        raise SystemExit(f"FEL: anropet till {APP_URL} misslyckades: {e}")


if __name__ == "__main__":
    main()
