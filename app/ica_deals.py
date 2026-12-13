"""Hämtar erbjudanden från ICA Maxi Östersund.

ICA bäddar in veckans erbjudanden i butikens erbjudandesida, i
window.__INITIAL_DATA__.offers.weeklyOffers. Det tidigare API:et
(apimgw-pub.ica.se/.../offerreader/v1/offers/store/13422) svarar 404 sedan
december 2026 och används inte längre.
"""
import json
import logging
import requests
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

ICA_STORE_ID = 13422
ICA_OFFERS_PAGE = "https://www.ica.se/erbjudanden/maxi-ica-stormarknad-ostersund-1003733/"

_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# ICA numrerar om articleGroupId ibland (senast december 2026), så filtret
# går på kategorinamnet. Allt utom dessa räknas som mat.
_NON_FOOD_CATEGORIES = {"hem & fritid", "hälsa & skönhet"}

# Nyckelord för icke-matprodukter (sekundärt filter)
_NON_FOOD_WORDS = [
    "schampo", "balsam", "tandkräm", "tvål", "tvättmedel", "sköljmedel",
    "bomullsrondell", "bomullspinnar", "hundpåsar", "kattmat", "kattfoder",
    "wc rengöring", "wc-rengöring", "ansiktsvård", "dagcreme", "dagkräm",
    "nattcreme", "nattkräm", "ögoncreme", "ögonkräm", "duschcreme",
    "duschkräm", "hudvård", "ansiktskräm", "deodorant", " deo,",
    "eltandborste", "tandborstrefill", "hushållspapper", "toalettpapper",
    "servetter", "tuggpinnar", "hundgodis", "kattgodis",
]

_MARKER = '"weeklyOffers":['


class IcaFetchError(RuntimeError):
    """ICA-sidan gick inte att hämta eller tolka."""


def _extract_weekly_offers(html: str) -> list[dict]:
    """Plockar ut weeklyOffers-listan ur sidans inbäddade data.

    Datat är ett JavaScript-objekt, inte ren JSON: det innehåller värdet
    undefined. Listan läses tecken för tecken, och undefined utanför
    strängar byts mot null innan json.loads.
    """
    i = html.find(_MARKER)
    if i < 0:
        raise IcaFetchError("hittade inte weeklyOffers på ICA-sidan (sidans struktur har ändrats)")
    i += len(_MARKER) - 1  # står på '['
    out, depth, in_str, esc = [], 0, False, False
    j = i
    n = len(html)
    while j < n:
        c = html[j]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif c in "[{":
            depth += 1
            out.append(c)
        elif c in "]}":
            depth -= 1
            out.append(c)
            if depth == 0:
                break
        elif html.startswith("undefined", j):
            out.append("null")
            j += len("undefined") - 1
        else:
            out.append(c)
        j += 1
    else:
        raise IcaFetchError("weeklyOffers-listan tar aldrig slut på ICA-sidan")
    try:
        offers = json.loads("".join(out))
    except ValueError as e:
        raise IcaFetchError(f"kunde inte tolka weeklyOffers: {e}") from e
    if not isinstance(offers, list):
        raise IcaFetchError("weeklyOffers är inte en lista")
    return offers


def fetch_ica_offers_raw() -> list[dict]:
    """Hämtar ICA-sidan och returnerar alla erbjudanden som de ser ut där.

    Kastar IcaFetchError om sidan inte går att hämta eller tolka, så att
    ett fel inte ser ut som en vecka utan erbjudanden.
    """
    try:
        resp = requests.get(ICA_OFFERS_PAGE, timeout=30, allow_redirects=True, headers={
            "User-Agent": _USER_AGENT,
        })
        resp.raise_for_status()
    except requests.RequestException as e:
        raise IcaFetchError(f"kunde inte hämta ICA-sidan: {e}") from e
    offers = _extract_weekly_offers(resp.text)
    if not offers:
        raise IcaFetchError("ICA-sidan innehöll inga erbjudanden")
    return offers


def fetch_ica_deals(food_only: bool = True) -> list[dict]:
    """Hämtar veckans erbjudanden från ICA Maxi Östersund.

    Args:
        food_only: Om True, filtreras icke-matprodukter bort.

    Returnerar lista med dicts:
        product_name, price, original_price, category, valid_from, valid_to

    Vid fel loggas orsaken och en tom lista returneras.
    """
    try:
        offers = fetch_ica_offers_raw()
    except IcaFetchError as e:
        logger.error(f"ICA-erbjudanden: {e}")
        return []

    results = []
    for offer in offers:
        parsed = _parse_offer(offer, food_only)
        if parsed:
            results.append(parsed)

    logger.info(f"Hämtade {len(results)} av {len(offers)} erbjudanden från ICA Maxi Östersund")
    return results


def _parse_offer(offer: dict, food_only: bool) -> dict | None:
    """Parsar ett enskilt erbjudande från API-svaret."""
    details = offer.get("details") or {}
    category_info = offer.get("category") or {}

    name = (details.get("name") or "").strip()
    if not name:
        return None

    # Filtrera på matkategorier + nyckelordfilter
    if food_only:
        group_name = (category_info.get("articleGroupName") or "").strip().lower()
        if group_name in _NON_FOOD_CATEGORIES:
            return None
        name_lower = name.lower()
        if any(w in name_lower for w in _NON_FOOD_WORDS):
            return None

    # Produktnamn med märke
    brand = (details.get("brand") or "").strip()
    package_info = (details.get("packageInformation") or "").strip()
    full_name = name
    if brand:
        full_name = f"{name}, {brand}"
    if package_info:
        full_name = f"{full_name}, {package_info}"

    # Pristext
    price = details.get("mechanicInfo", "")
    if not price:
        parsed_mech = offer.get("parsedMechanics", {})
        v1 = parsed_mech.get("value1", "")
        v2 = parsed_mech.get("value2", "")
        if v1 and v2:
            price = f"{v1} {v2} kr"

    # Ordinarie pris
    original_price = ""
    stores = offer.get("stores", [])
    if stores:
        ref_text = stores[0].get("referencePriceText", "")
        if ref_text:
            original_price = ref_text.replace("Ord.pris ", "").rstrip(".")
        else:
            price_from = stores[0].get("regularPriceFrom", 0)
            price_to = stores[0].get("regularPriceTo", 0)
            if price_from:
                if price_from == price_to:
                    original_price = f"{price_from:.2f} kr".replace(".", ":")
                else:
                    original_price = f"{price_from:.2f}-{price_to:.2f} kr".replace(".", ":")

    # Giltighetsdatum
    valid_from = (offer.get("validFrom") or "")[:10]
    valid_to = (offer.get("validTo") or "")[:10]

    # Kategori
    category = category_info.get("articleGroupName", "")

    return {
        "product_name": full_name,
        "price": price,
        "original_price": original_price,
        "category": category,
        "valid_from": valid_from,
        "valid_to": valid_to,
    }


def save_deals_to_db(db, deals: list[dict]) -> dict:
    """Sparar hämtade erbjudanden till databasen.

    Returnerar {"saved": int, "week": int, "year": int, "cleared": int}
    """
    from app.models import Deal

    now = datetime.now(timezone.utc)
    year, week, _ = now.isocalendar()

    cleared = db.query(Deal).filter(
        Deal.year == year,
        Deal.week_number == week,
    ).delete()

    saved = 0
    for deal_data in deals:
        deal = Deal(
            product_name=deal_data["product_name"],
            price=deal_data["price"],
            original_price=deal_data.get("original_price") or None,
            week_number=week,
            year=year,
            valid_from=deal_data.get("valid_from") or None,
            valid_to=deal_data.get("valid_to") or None,
        )
        db.add(deal)
        saved += 1

    db.commit()
    return {"saved": saved, "week": week, "year": year, "cleared": cleared}
