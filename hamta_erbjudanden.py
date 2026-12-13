# -*- coding: utf-8 -*-
"""Hämtar veckans ICA-erbjudanden från den här datorn och skickar dem till appen.

ica.se svarar 403 till VPS:ens IP-adress, så hämtningen kan inte göras på
servern. Det här skriptet körs i stället på hemdatorn (Windows schemaläggare,
måndagar) och skickar erbjudandena till produktionsappen via dess API:

    1. hämtar erbjudandena från ICA:s butikssida (app.ica_deals)
    2. POST /api/deals/clear-week   – tömmer innevarande vecka
    3. POST /api/deals              – ett anrop per erbjudande
    4. POST /api/deals/ai-match     – AI-matchning ingredienser -> erbjudanden

    python -I hamta_erbjudanden.py            hämta och skicka
    python -I hamta_erbjudanden.py --torr     hämta och visa, skicka inget

Inloggningen läses från en netrc-fil (standard %USERPROFILE%\\.recept-inkop.netrc,
kan ändras med miljövariabeln RECEPT_NETRC):

    machine oscarssons-recept.duckdns.org
    login familjen
    password <lösenordet>

Lösenordet ska bara finnas i den filen, aldrig i koden eller i git.
Loggen skrivs till logs/hamta_erbjudanden.log i projektmappen.

Slutkoder: 0 = klart, 1 = fel (inga erbjudanden, inloggning saknas, API-fel).
"""
import logging
import netrc
import os
import sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # skriptet körs med -I, som annars utesluter projektmappen

import requests  # noqa: E402

from app.ica_deals import fetch_ica_deals  # noqa: E402

APP_URL = os.environ.get("RECEPT_URL", "https://oscarssons-recept.duckdns.org")
NETRC = os.environ.get(
    "RECEPT_NETRC", os.path.join(os.path.expanduser("~"), ".recept-inkop.netrc")
)
LOGG = os.path.join(HERE, "logs", "hamta_erbjudanden.log")

log = logging.getLogger("hamta_erbjudanden")


def _setup_logging():
    os.makedirs(os.path.dirname(LOGG), exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for h in (logging.FileHandler(LOGG, encoding="utf-8"), logging.StreamHandler()):
        h.setFormatter(fmt)
        logging.getLogger().addHandler(h)
    logging.getLogger().setLevel(logging.INFO)


def _inloggning() -> tuple[str, str]:
    host = urlparse(APP_URL).hostname
    if not os.path.exists(NETRC):
        raise SystemExit(f"FEL: inloggningsfilen {NETRC} saknas (se instruktionen överst i skriptet)")
    post = netrc.netrc(NETRC).authenticators(host)
    if not post or not post[0] or not post[2]:
        raise SystemExit(f"FEL: {NETRC} saknar login/password för {host}")
    return post[0], post[2]


def skicka(deals: list[dict]) -> int:
    s = requests.Session()
    s.auth = _inloggning()
    r = s.post(f"{APP_URL}/api/deals/clear-week", timeout=30)
    r.raise_for_status()
    log.info("Tömde vecka %s: %s gamla erbjudanden", r.json().get("week"), r.json().get("cleared"))

    sparade = 0
    for d in deals:
        r = s.post(f"{APP_URL}/api/deals", timeout=30, data={
            "product_name": d["product_name"],
            "price": d["price"],
            "original_price": d.get("original_price") or "",
            "valid_from": d.get("valid_from") or "",
            "valid_to": d.get("valid_to") or "",
        })
        r.raise_for_status()
        sparade += 1

    # AI-matchningen (ingredienser -> erbjudanden) görs på servern. Ett fel
    # här stoppar inget: textmatchningen fungerar ändå.
    try:
        r = s.post(f"{APP_URL}/api/deals/ai-match", timeout=600)
        r.raise_for_status()
        log.info("AI-matchningar för veckan: %s", r.json().get("ai_matches"))
    except requests.RequestException as e:
        log.warning("AI-matchningen misslyckades (textmatchningen gäller ändå): %s", e)
    return sparade


def main():
    _setup_logging()
    torr = "--torr" in sys.argv[1:]
    deals = fetch_ica_deals()
    if not deals:
        log.error("Inga erbjudanden hämtades från ICA – inget skickat (se felet ovan)")
        raise SystemExit(1)
    log.info("Hämtade %d matvaror från ICA", len(deals))

    if torr:
        for d in deals:
            print(f"  {d['product_name']} | {d['price']} | ord. {d['original_price']}")
        log.info("Torrkörning – inget skickat till %s", APP_URL)
        return

    try:
        n = skicka(deals)
    except requests.RequestException as e:
        log.error("Fel mot appen %s: %s", APP_URL, e)
        raise SystemExit(1)
    log.info("Skickade %d erbjudanden till %s", n, APP_URL)


if __name__ == "__main__":
    main()
