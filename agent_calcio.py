import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

FOOTBALL_API_KEY = os.environ["FOOTBALL_API_KEY"].strip()
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

# Configurazione dei 6 campionati con ricerca stampa nella lingua locale del paese
LEAGUES_CONFIG = {
    135: {"name": "Serie A (Italia)", "hl": "it", "gl": "IT", "ceid": "IT:it", "kw": "calcio infortuni OR crisi OR formazione"},
    39:  {"name": "Premier League (Inghilterra)", "hl": "en-GB", "gl": "GB", "ceid": "GB:en", "kw": "football injury OR crisis OR lineup"},
    140: {"name": "La Liga (Spagna)", "hl": "es", "gl": "ES", "ceid": "ES:es", "kw": "futbol lesionados OR crisis OR alineacion"},
    78:  {"name": "Bundesliga (Germania)", "hl": "de", "gl": "DE", "ceid": "DE:de", "kw": "fussball verletzte OR krise OR aufstellung"},
    61:  {"name": "Ligue 1 (Francia)", "hl": "fr", "gl": "FR", "ceid": "FR:fr", "kw": "football blesses OR crise OR composition"},
    94:  {"name": "Primeira Liga (Portogallo)", "hl": "pt-PT", "gl": "PT", "ceid": "PT:pt-150", "kw": "futebol lesoes OR crise OR onze"},
}

SEASON = 2026
TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")

HEADERS_FOOTBALL = {"x-apisports-key": FOOTBALL_API_KEY}
BASE_URL = "https://v3.football." + "api-sports.io"

# Contatore chiamate API per non superare il tetto gratuito giornaliero (100/giorno)
API_CALLS_USED = 0
MAX_API_CALLS = 88


def api_get(endpoint, params):
    global API_CALLS_USED
    if API_CALLS_USED >= MAX_API_CALLS:
        return {}
    API_CALLS_USED += 1
    try:
        res = requests.get(
            f"{BASE_URL}/{endpoint}",
            headers=HEADERS_FOOTBALL,
            params=params,
            timeout=20,
        )
        return res.json()
    except Exception:
        return {}


def get_today_fixtures():
    fixtures = []
    for league_id, cfg in LEAGUES_CONFIG.items():
        data = api_get("fixtures", {"date": TODAY, "league": league_id, "season": SEASON})
        for item in data.get("response", []):
            item["_league_cfg"] = cfg
            item["_league_id"] = league_id
            fixtures.append(item)
    return fixtures


def get_standings_map(league_id):
    data = api_get("standings", {"league": league_id, "season": SEASON})
    standings_map = {}
    try:
        table = data["response"][0]["league"]["standings"][0]
        for row in table:
            tid = row["team"]["id"]
            rank = row["rank"]
            pts = row["points"]
            form = row.get("form", "")
            gf = row["all"]["goals"]["for"]
            ga = row["all"]["goals"]["against"]
            standings_map[tid] = f"Pos: {rank}° ({pts} pt, GF:{gf}/GS:{ga}, Forma:{form})"
    except Exception:
        pass
    return standings_map


def get_injuries(fixture_id):
    data = api_get("injuries", {"fixture": fixture_id})
    injuries = []
    for item in data.get("response", []):
        player = item["player"]["name"]
        team = item["team"]["name"]
        reason = item["player"].get("reason", "Indisponibile")
        injuries.append(f"{team}: {player} ({reason})")
    return injuries


def get_team_recent_games_and_stats(team_id, deep_stats=True):
    data = api_get("fixtures", {"team": team_id, "last": 4})
    games = data.get("response", [])
    summary = []
    stats_accum = {"corners": [], "yellow": [], "red": [], "fouls": [], "xg": [], "shots": []}

    for idx, f in enumerate(games):
        fid = f["fixture"]["id"]
        comp = f["league"]["name"]
        home = f["teams"]["home"]["name"]
        away = f["teams"]["away"]["name"]
        gh = f["goals"]["home"]
        ga = f["goals"]["away"]
        date = f["fixture"]["date"][:10]
        summary.append(f"{date} [{comp}] {home} {gh}-{ga} {away}")

        # Scarica statistiche avanzate (xG, corner, cartellini, falli) sulle ultime 2 gare se c'è budget API
        if deep_stats and idx < 2 and API_CALLS_USED < MAX_API_CALLS:
            st_data = api_get("fixtures/statistics", {"fixture": fid, "team": team_id})
            for team_st in st_data.get("response", []):
                for s in team_st.get("statistics", []):
                    stype = s.get("type", "")
                    val = s.get("value")
                    if val is None:
                        continue
                    try:
                        if stype == "Corner Kicks":
                            stats_accum["corners"].append(float(val))
                        elif stype == "Yellow Cards":
                            stats_accum["yellow"].append(float(val))
                        elif stype == "Red Cards":
                            stats_accum["red"].append(float(val))
                        elif stype == "Fouls":
                            stats_accum["fouls"].append(float(val))
                        elif stype == "expected_goals":
                            stats_accum["xg"].append(float(val))
                        elif stype == "Total Shots":
                            stats_accum["shots"].append(float(val))
                    except Exception:
                        pass

    def avg(lst):
        return f"{sum(lst)/len(lst):.1f}" if lst else "n.d."

    metrics_str = (
        f"Media ultime gare -> xG: {avg(stats_accum['xg'])}, Tiri: {avg(stats_accum['shots'])}, "
        f"Corner: {avg(stats_accum['corners'])}, Falli: {avg(stats_accum['fouls'])}, "
        f"Gialli: {avg(stats_accum['yellow'])}, Rossi: {avg(stats_accum['red'])}"
    )
    return summary, metrics_str


def get_local_news(team_name, cfg):
    query = requests.utils.quote(f"{team_name} {cfg['kw']}")
    url = (
        "https://news.google."
        + f"com/rss/search?q={query}&hl={cfg['hl']}&gl={cfg['gl']}&ceid={cfg['ceid']}"
    )
    feed = feedparser.parse(url)
    headlines = [entry.title for entry in feed.entries[:5]]
    return headlines


def analyze_with_claude(raw_matches_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = f"""
Sei un analista sportivo professionista specializzato in dati calcistici avanzati, gestione rosa, disciplina arbitrale e stampa locale internazionale.
Analizza le partite di oggi ({TODAY}) basandoti ESCLUSIVAMENTE sui dati reali forniti qui sotto (non inventare infortuni, statistiche o notizie non presenti nei dati).

Per ciascuna partita valuta:
1. Indice di Criticità Squadra (0-100, dove 100 = massima emergenza) pesando:
   - 30% Deficit rosa e impatto degli infortuni/squalifiche
   - 25% Fatica e impegni ravvicinati extra-campionato/coppe
   - 20% Fattore campo e classifica/motivazioni reali
   - 15% Problemi interni/societari o spogliatoio
   - 10% Clima e sentiment della stampa locale (traducendo per me i punti chiave dai giornali esteri)
2. Tendenze sui 4 mercati richiesti (in chiave puramente statistica e di lettura gara, senza garantire esiti):
   - Sviluppo Gara & Esito (equilibrio, vantaggio campo, emergenze)
   - Gol / Under-Over (incrociando xG, gol fatti/subiti e assenze offensive/difensive)
   - Calci d'Angolo / Corner (incrociando media corner, tiri e atteggiamento tattico)
   - Cartellini & Disciplina (incrociando arbitro designato, falli medi, gialli/rossi e tensione classifica/derby)

Restituisci il risultato in HTML pulito, ben formattato e leggibile da email (senza blocchi markdown), strutturato così:
- Una tabella principale con bordi leggeri e colonne:
  Partita & Arbitro | Criticità Casa / Trasferta | Lettura Sviluppo Gara | Tendenza Gol (U/O) | Tendenza Corner | Tendenza Cartellini
- Subito sotto la tabella, una scheda sintetica per ogni partita con:
  * Assenti principali e impatto tattico
  * Stanchezza / coppe e motivazioni di classifica
  * Sintesi in italiano di ciò che dice la stampa locale del paese

DATI RACCOLTI OGGI:
{raw_matches_data}
"""
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    return message.content[0].text


def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Calcio Multi-Lega (Gol, Corner, Cartellini) - {TODAY}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))

    smtp_host = "smtp." + "gmail.com"
    with smtplib.SMTP_SSL(smtp_host, 465) as server:
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())


def main():
    fixtures = get_today_fixtures()
    if not fixtures:
        send_email(
            f"<p>Nessuna partita in programma oggi ({TODAY}) nei 6 campionati selezionati "
            f"(Serie A, Premier League, La Liga, Bundesliga, Ligue 1, Primeira Liga).</p>"
        )
        return

    # Scarica le classifiche solo per i campionati che giocano oggi
    active_leagues = set(f["_league_id"] for f in fixtures)
    standings_by_league = {lid: get_standings_map(lid) for lid in active_leagues}

    # Attiva le statistiche profonde se ci sono fino a 12 partite oggi
    use_deep_stats = len(fixtures) <= 12

    report_input = []
    for f in fixtures:
        fid = f["fixture"]["id"]
        referee = f["fixture"].get("referee") or "Non ancora designato"
        kickoff = f["fixture"]["date"][11:16] + " UTC"
        home = f["teams"]["home"]["name"]
        home_id = f["teams"]["home"]["id"]
        away = f["teams"]["away"]["name"]
        away_id = f["teams"]["away"]["id"]
        lid = f["_league_id"]
        cfg = f["_league_cfg"]

        st_map = standings_by_league.get(lid, {})
        home_standing = st_map.get(home_id, "Classifica n.d.")
        away_standing = st_map.get(away_id, "Classifica n.d.")

        injuries = get_injuries(fid)
home_form, home_metrics = get_team_recent_games_and_stats(home_id, deep_stats=use_deep_stats)
away_form, away_metrics = get_team_recent_games_and_stats(away_id, deep_stats=use_deep_stats)
home_news = get_local_news(home, cfg)
away_news = get_local_news(away, cfg)
block = f"""
=== {cfg['name']} | {home} vs {away} ({kickoff}) | Arbitro: {referee} ===
Classifica {home}: {home_standing}
Classifica {away}: {away_standing}
Infortuni/Squalifiche: {', '.join(injuries) if injuries else 'Nessuno segnalato'}
Ultime gare {home} (incluse coppe): {' | '.join(home_form)}
Metriche {home}: {home_metrics}
Ultime gare {away} (incluse coppe): {' | '.join(away_form)}
Metriche {away}: {away_metrics}
Stampa locale {home}: {' // '.join(home_news)}
Stampa locale {away}: {' // '.join(away_news)}
"""
report_input.append(block)
analysis_html = analyze_with_claude("\n".join(report_input))
footer = f"Chiamate API-Football utilizzate oggi: {API_CALLS_USED}/100"
send_email(analysis_html + footer)
if name == "main":
main()
