"""AI-baserad matchning mellan ingredienser och veckans erbjudanden."""
import json
import logging
import os
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


_AI_BATCH = 200  # ingredienser per anrop till Claude


def generate_ai_matches(db, force: bool = False) -> int:
    """Genererar AI-matchningar mellan alla unika ingredienser och veckans erbjudanden.

    Ingredienserna skickas i omgångar om _AI_BATCH, så att alla kommer med
    (tidigare skickades bara de 200 första i bokstavsordning). Bara
    ingrediensnamn och produktnamn skickas, inga personuppgifter.

    force=True tar bort veckans tidigare AI-matchningar först, t.ex. när
    erbjudandena har hämtats på nytt.

    Returnerar antal matchningar som sparades.
    """
    from app.models import Ingredient, Deal, DealMatch

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        logger.warning("ANTHROPIC_API_KEY saknas, kan inte göra AI-matchning")
        return 0

    now = datetime.now(timezone.utc)
    year, week, _ = now.isocalendar()

    week_filter = (DealMatch.year == year, DealMatch.week_number == week)
    if force:
        db.query(DealMatch).filter(*week_filter).delete()
        db.commit()
    else:
        existing = db.query(DealMatch).filter(*week_filter).count()
        if existing > 0:
            logger.info(f"AI-matchningar finns redan för v{week} ({existing} st)")
            return existing

    # Hämta veckans erbjudanden
    deals = db.query(Deal).filter(Deal.year == year, Deal.week_number == week).all()
    if not deals:
        return 0

    # Hämta alla unika ingredienser
    ingredients = db.query(Ingredient.name).distinct().all()
    unique_ings = sorted(set(ing[0].strip().lower() for ing in ingredients if ing[0] and ing[0].strip()))

    # Filtrera triviala
    from app.crud import _TRIVIAL_INGREDIENTS
    unique_ings = [i for i in unique_ings if i not in _TRIVIAL_INGREDIENTS]
    known_ings = set(unique_ings)

    # Erbjudandena numreras, så att svaret kan kopplas till exakt rätt rad
    deal_list = [f"{n}. {d.product_name} ({d.price})" for n, d in enumerate(deals, 1)]

    saved = 0
    seen = set()
    for i in range(0, len(unique_ings), _AI_BATCH):
        batch = unique_ings[i:i + _AI_BATCH]
        for match in _ask_claude_for_matches(api_key, batch, deal_list):
            ingredient = str(match.get("ingredient", "")).lower().strip()
            try:
                nr = int(match.get("deal_nr"))
            except (TypeError, ValueError):
                continue
            if not 1 <= nr <= len(deals):
                continue
            deal = deals[nr - 1]
            if ingredient not in known_ings or ingredient in seen:
                continue
            seen.add(ingredient)
            db.add(DealMatch(
                ingredient=ingredient,
                deal_product=deal.product_name,
                deal_price=deal.price,
                week_number=week,
                year=year,
            ))
            saved += 1

    db.commit()
    logger.info(f"Sparade {saved} AI-matchningar för v{week} ({len(unique_ings)} ingredienser, {len(deals)} erbjudanden)")
    return saved


def _ask_claude_for_matches(api_key: str, ingredients: list[str], deals: list[str]) -> list[dict]:
    """Frågar Claude vilka ingredienser som matchar vilka erbjudanden."""
    import anthropic
    from app.claude_client import claude_request_kwargs, response_text

    # Begränsa storlek
    ing_text = "\n".join(f"- {i}" for i in ingredients)
    deal_text = "\n".join(deals)

    prompt = f"""Jag har en lista med ingredienser från mina recept och en lista med veckans erbjudanden från ICA.

Matcha ingredienser mot erbjudanden där produkten rimligen kan användas som den ingrediensen.

REGLER:
- Samma djurslag krävs: kycklingfärs matchar INTE nötfärs
- Liknande styckdelar OK: fläskfilé matchar fläskytterfilé
- Generella termer matchar specifika: "kyckling" matchar "kycklingbröstfilé"
- "färs" utan specifikation matchar "blandfärs" eller "nötfärs"
- Mejeriprodukter: "grädde" matchar "vispgrädde", "mjölk" matchar "laktosfri mjölk"
- Grönsaker: "tomater" matchar "plommontomater", "paprika" matchar "röd paprika"
- Matcha INTE om produkterna är fundamentalt olika
- Snacks, kex, kakor, godis och färdiga röror matchar INTE råvaror: "bröd" matchar inte knäckebröd, "majs" inte majskakor

Returnera BARA en JSON-lista, där deal_nr är erbjudandets nummer i listan nedan
och ingredient är ingrediensen exakt som den står i listan:
[{{"ingredient": "ingrediensnamn", "deal_nr": 12}}]

Om ingen matchning finns för en ingrediens, hoppa över den.

INGREDIENSER:
{ing_text}

ERBJUDANDEN:
{deal_text}"""

    try:
        client = anthropic.Anthropic(api_key=api_key)
        msg = client.messages.create(
            **claude_request_kwargs(),
            messages=[{"role": "user", "content": prompt}],
        )

        return _parse_matches(response_text(msg))

    except Exception as e:
        logger.error(f"Claude matchnings-fel: {e}")

    return []


def _parse_matches(response: str) -> list[dict]:
    """Läser matchningarna ur Claudes svar.

    Svaret kan ha kodstaket, text runt listan eller flera listor efter varandra.
    Förut lästes allt från första [ till sista ], och då föll hela omgången
    ("Extra data") så fort svaret hade mer än en lista. Nu läses varje lista
    för sig, och det som inte går att läsa hoppas över. Varje matchning
    kontrolleras ändå i generate_ai_matches.
    """
    decoder = json.JSONDecoder()
    matches: list[dict] = []
    pos = response.find("[")
    while pos >= 0:
        try:
            value, end = decoder.raw_decode(response, pos)
        except json.JSONDecodeError:
            pos = response.find("[", pos + 1)
            continue
        if isinstance(value, list):
            matches.extend(m for m in value if isinstance(m, dict))
        pos = response.find("[", end)
    if not matches and response.strip():
        logger.warning("Claude-svaret innehöll ingen läsbar matchningslista")
    return matches


def get_ai_match(db, ingredient_name: str) -> dict | None:
    """Hämtar AI-matchning för en ingrediens för aktuell vecka."""
    from app.models import DealMatch
    now = datetime.now(timezone.utc)
    year, week, _ = now.isocalendar()

    match = db.query(DealMatch).filter(
        DealMatch.ingredient == ingredient_name.lower().strip(),
        DealMatch.year == year,
        DealMatch.week_number == week,
    ).first()

    if match:
        return {
            "deal": match.deal_product,
            "price": match.deal_price,
        }
    return None


def get_all_ai_matches(db) -> dict:
    """Hämtar alla AI-matchningar för aktuell vecka som dict: ingredient -> deal_info."""
    from app.models import DealMatch
    now = datetime.now(timezone.utc)
    year, week, _ = now.isocalendar()

    matches = db.query(DealMatch).filter(
        DealMatch.year == year,
        DealMatch.week_number == week,
    ).all()

    return {
        m.ingredient: {"deal": m.deal_product, "price": m.deal_price}
        for m in matches
    }
