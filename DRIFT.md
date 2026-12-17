# Drift: Recept & Inköp på No-Ack

| | |
|---|---|
| Server | No-Ack, `ssh noack` (användare `customer`). Kör ssh från PowerShell, inte Git Bash |
| Adress | https://oscarssons-recept.duckdns.org |
| Mapp på servern | `~/apps/recept-inkop`, en git-klon av GitHub-repot `tosccar/recept-inkop` (`master`) |
| Container | `recept-inkop`, port 8080 internt, Docker-nätet `web`, ingen publicerad port |
| Proxy | Caddy i `nis2_ledning_v2-caddy-1`, Caddyfile `~/apps/NIS2_Ledning_v2/Caddyfile` |
| Data | `~/apps/recept-inkop/data` (databas, bilder, PDF:er), ägs av `customer` (nummer 1000) |

Ett steg i taget.

## Uppdatera appen

1. Pusha ändringarna till GitHub från datorn.
2. Hämta och bygg på servern. Den gamla containern kör under bygget:

   ```bash
   ssh noack "cd ~/apps/recept-inkop && git pull --ff-only && docker tag recept-inkop:latest recept-inkop:fore-ÅÅÅÅ-MM-DD && docker compose build --pull --no-cache"
   ```

   Bygg inte samtidigt som en annan app på servern byggs. Minnet (knappt 1 GB) räcker inte till två byggen.
3. Starta om: `ssh noack "cd ~/apps/recept-inkop && docker compose up -d"`. Kontrollera att
   `docker inspect -f '{{.State.Health.Status}}' recept-inkop` ger `healthy`.
4. Tillbaka till förra versionen: `docker tag recept-inkop:fore-ÅÅÅÅ-MM-DD recept-inkop:latest && docker compose up -d`.

### Återgångspunkter

Nyast först. Taggarna finns bara på servern (`docker images recept-inkop`).

| Tagg | Är versionen före | Datum |
|---|---|---|
| `recept-inkop:fore-tolkning-2026-12-17` | Rättningen av AI-matchningens tolkning av Claudes svar (`6d46773`). Varje lista i svaret läses nu för sig; förut föll en hel omgång när svaret hade mer än en lista. Vecka 51 gick från 110 till 134 matchningar | 2026-12-17 |
| `recept-inkop:fore-hardning-2026-12-17` | Härdningen (se avsnittet Härdning). Imagen har CVE-rättningen men kör utan härdning | 2026-12-17 |
| `recept-inkop:fore-cve-2026-12-17` | CVE-rättningen av `passwd` och `login.defs` | 2026-12-17 |

Går du tillbaka förbi `fore-tolkning-2026-12-17` kommer det gamla felet i AI-matchningen tillbaka. Går du
förbi `fore-hardning-2026-12-17` räcker inte taggen: härdningen står i `docker-compose.yml`, så även
filens version från före `dc9ddbf` behövs. Appen kör då som root igen, och filer den skapar i `data/` ägs av
root och måste byta ägare (kommandot under Härdning) innan härdningen slås på igen.

## Tester

Körs i den byggda imagen. Kommandot står överst i `tests/test_smoke.py`. Imagen saknar pip och kör som
användaren `app`, så testverktygen installeras med `--user root` i en tillfällig container.

## Härdning (sedan 2026-12-17)

Som DSO-rapportgenerator och Familjedashboard. Appen kör som användaren `app` (nummer 1000, samma som
`customer`). Filsystemet är skrivskyddat utom `/data` och `/tmp`. Containern har `no-new-privileges`,
`cap_drop: ALL`, ett minnestak på 512 MB och ett loggtak (se `docker-compose.yml`).

- Appen skriver bara i `/data` (databas, `recipe_images`, `recipes_pdf`, Keep-token) och `/tmp`
  (nedladdade receptbilder). En ny skrivväg någon annanstans ger ett fel när appen kör. Lägg den under
  `/data`, eller lägg till en volym eller ett tmpfs för den i `docker-compose.yml`. `/tmp` töms vid varje start.
- `upload_temp` (filer som kopieras till `data/recipes_pdf` vid start, se `start.sh`) ligger sedan
  2026-12-17 i `/app/upload_temp` i stället för `/tmp/upload_temp`, eftersom tmpfs döljer det som byggts in under `/tmp`.
- Filer i `data/` måste ägas av 1000. Har något skapats som root (till exempel med `docker run` utan
  `--user`), byt ägare:

  ```bash
  ssh noack "cd ~/apps/recept-inkop && docker run --rm --user root -v \$PWD/data:/data --entrypoint chown recept-inkop:latest -R 1000:1000 /data"
  ```

  2026-12-17 gällde det 35 filer, mest PDF:er. Appen skriver över en PDF med samma namn, och det misslyckas
  om filen ägs av root.
- Provat 2026-12-17: alla 29 tester gröna i imagen under samma härdning, plus skrivprov i `/data`,
  bild- och PDF-mapparna, databasen och `/tmp` i den riktiga containern.

## Sårbarheter (CVE-rutan i Kuma)

`~/bin/check_cve.sh` skannar varje natt alla images som kör med Trivy, även `recept-inkop:latest`.
Fynd i Debianpaket rättas av en ombyggnad med `--pull --no-cache` (Dockerfile kör `apt-get upgrade`).
Kontrollera för hand:

```bash
ssh noack "TRIVY_DB_REPOSITORY=ghcr.io/aquasecurity/trivy-db:2 ~/bin/trivy image -q --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed recept-inkop:latest"
```

CVE-rutan blir grön först vid nästa körning av `~/bin/check_cve.sh` (04:10). För hand: logga in med
`ssh noack` och kör med **hela** cron-raden, inklusive `KUMA_URL`, `TRIVY_DB_REPOSITORY` och
`CVE_IGNOREFILE`, annars blir rutan falskt röd:

```bash
eval "$(crontab -l | grep check_cve | cut -d' ' -f6-)" && tail -1 ~/logs/check_cve.log
```

Raden ska börja med `up:`.

- 2026-12-17: `passwd` och `login.defs` (CVE-2026-150246, 2 HIGH) rättades så, utan ny kod. Trivy visade
  noll fynd efteråt. Återgångspunkter: `recept-inkop:fore-cve-2026-12-17` (före rättningen) och
  `recept-inkop:fore-hardning-2026-12-17` (rättad men utan härdning).
