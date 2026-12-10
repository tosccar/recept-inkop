# -*- coding: utf-8 -*-
"""Hjälpskript för den schemalagda uppgiften veckoforslag-recept.

Startar den lokala receptservern om den inte redan svarar, gör anropet och
stoppar servern igen om skriptet självt startade den. En server som redan
kördes lämnas orörd.

    python veckoforslag.py profil
        Skriver ut smakprofilen och de senaste förslagen som JSON (bara ASCII).

    python veckoforslag.py spara FIL.json
        Sparar förslaget i FIL.json (UTF-8) via /api/suggestions och jämför
        sedan raden i databasen med filen, tecken för tecken.

FIL.json ska innehålla: recipe_name, description, reason, category och
eventuellt source_url. Texten går via en fil eftersom svenska tecken skadas
både som kommandoradsargument och i en pipe från PowerShell på Windows.

Slutkoder: 0 = klart, 1 = fel (servern startade inte, anropet misslyckades
eller texten i databasen stämmer inte med filen).
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = "127.0.0.1"
PORT = 8011  # registrerad i ~/.claude/rules/project-ports.md
BASE = f"http://{HOST}:{PORT}"
DB = os.path.join(HERE, "recipes.db")
KATEGORIER = {"fisk", "kött", "kyckling", "vegetariskt", "pasta", "soppa", "sallad"}
FALT = ("recipe_name", "description", "reason", "category")


def svarar() -> bool:
    try:
        with urllib.request.urlopen(f"{BASE}/api/taste-profile", timeout=5) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        # Servern svarar men släpper inte in oss (t.ex. 401) – starta ingen till.
        raise SystemExit(f"FEL: servern på {BASE} svarade HTTP {e.code}")
    except OSError:
        return False


def starta():
    """Startar uvicorn på 127.0.0.1 och väntar tills den svarar."""
    logg = open(os.path.join(HERE, "server.log"), "ab")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(PORT)],
        cwd=HERE, stdout=logg, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for _ in range(60):
        if proc.poll() is not None:
            raise SystemExit(f"FEL: servern avslutades direkt (kod {proc.returncode}), se server.log")
        if svarar():
            return proc
        time.sleep(1)
    stoppa(proc)
    raise SystemExit("FEL: servern svarade inte inom 60 sekunder, se server.log")


def stoppa(proc):
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()


def profil():
    with urllib.request.urlopen(f"{BASE}/api/taste-profile", timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rader = c.execute(
        "select id, year, week_number, category, status, recipe_name "
        "from suggestions order by id desc limit 12"
    ).fetchall()
    c.close()
    data["senaste_forslag"] = [
        dict(zip(("id", "year", "week", "category", "status", "recipe_name"), r)) for r in rader
    ]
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

    data = {k: forslag[k] for k in FALT}
    data["source_url"] = forslag.get("source_url", "")
    body = urllib.parse.urlencode(data, encoding="utf-8").encode("utf-8")
    req = urllib.request.Request(
        f"{BASE}/api/suggestions", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        ny = json.loads(r.read().decode("utf-8"))

    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rad = c.execute(
        "select recipe_name, description, reason, category, week_number, year "
        "from suggestions where id=?", (ny["id"],)
    ).fetchone()
    c.close()
    fel = rad is None or any(rad[i] != forslag[k] for i, k in enumerate(FALT))
    print("SKADAD TEXT" if fel else "OK", "id", ny["id"],
          "vecka", rad[4] if rad else "?", rad[5] if rad else "?",
          ascii(rad[0]) if rad else "(raden saknas)")
    if fel:
        raise SystemExit(1)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("profil", "spara") \
            or (sys.argv[1] == "spara" and len(sys.argv) != 3):
        raise SystemExit(__doc__)
    proc = None if svarar() else starta()
    print("server:", "startad av skriptet" if proc else "kördes redan", file=sys.stderr)
    try:
        if sys.argv[1] == "profil":
            profil()
        else:
            spara(sys.argv[2])
    finally:
        if proc:
            stoppa(proc)
            print("server: stoppad", file=sys.stderr)


if __name__ == "__main__":
    main()
