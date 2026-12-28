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
API_CALLS_USED = 0
MAX_API_CALLS = 88

def api_get(endpoint, params):
    global API_CALLS_USED
    if API_CALLS_USED >= MAX_API_CALLS:
        return {}
    API_CALLS_USED += 1
    try:
        return requests.get(f"{BASE_URL}/{endpoint}", headers=HEADERS_FOOTBALL, params=params, timeout=20).json()
    except Exception:
        return {}
def get_today_fixtures():
    fixtures = []
    data = api_get("fixtures", {"date": TODAY})
    for item in data.get("response", []):
        league_id = item.get("league", {}).get("id")
        if league_id in LEAGUES_CONFIG:
            item["_league_cfg"] = LEAGUES_CONFIG[league_id]
            item["_league_id"] = league_id
            fixtures.append(item)
    return fixtures

def get_standings_map(league_id):
    data = api_get("standings", {"league": league_id, "season": SEASON})
    standings_map = {}
    try:
        for row in data["response"][0]["league"]["standings"][0]:
            tid = row["team"]["id"]
            standings_map[tid] = f"Pos: {row['rank']}° ({row['points']} pt, GF:{row['all']['goals']['for']}/GS:{row['all']['goals']['against']}, Forma:{row.get('form', '')})"
    except Exception:
        pass
    return standings_map

def get_injuries(fixture_id):
    data = api_get("injuries", {"fixture": fixture_id})
    return [f"{i['team']['name']}: {i['player']['name']} ({i['player'].get('reason', 'Indisponibile')})" for i in data.get("response", [])]
def get_team_recent_games_and_stats(team_id, deep_stats=True):
    games = api_get("fixtures", {"team": team_id, "last": 4}).get("response", [])
    summary = []
    st = {"corners": [], "yellow": [], "red": [], "fouls": [], "xg": [], "shots": []}
    for idx, f in enumerate(games):
        fid = f["fixture"]["id"]
        summary.append(f"{f['fixture']['date'][:10]} [{f['league']['name']}] {f['teams']['home']['name']} {f['goals']['home']}-{f['goals']['away']} {f['teams']['away']['name']}")
        if deep_stats and idx < 2 and API_CALLS_USED < MAX_API_CALLS:
            for team_st in api_get("fixtures/statistics", {"fixture": fid, "team": team_id}).get("response", []):
                for s in team_st.get("statistics", []):
                    val = s.get("value")
                    if val is None:
                        continue
                    try:
                        t = s.get("type", "")
                        if t == "Corner Kicks": st["corners"].append(float(val))
                        elif t == "Yellow Cards": st["yellow"].append(float(val))
                        elif t == "Red Cards": st["red"].append(float(val))
                        elif t == "Fouls": st["fouls"].append(float(val))
                        elif t == "expected_goals": st["xg"].append(float(val))
                        elif t == "Total Shots": st["shots"].append(float(val))
                    except Exception:
                        pass
    avg = lambda l: f"{sum(l)/len(l):.1f}" if l else "n.d."
    return summary, f"xG:{avg(st['xg'])}, Tiri:{avg(st['shots'])}, Corner:{avg(st['corners'])}, Falli:{avg(st['fouls'])}, Gialli:{avg(st['yellow'])}, Rossi:{avg(st['red'])}"

def get_local_news(team_name, cfg):
    q = requests.utils.quote(f"{team_name} {cfg['kw']}")
    url = "https://news.google." + f"com/rss/search?q={q}&hl={cfg['hl']}&gl={cfg['gl']}&ceid={cfg['ceid']}"
    return [e.title for e in feedparser.parse(url).entries[:5]]

def analyze_with_claude(raw_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Analista calcistico: analizza le gare di oggi ({TODAY}) SOLO dai dati forniti. "
        "Calcola Indice Criticita (0-100) pesando: 30% infortuni/rosa, 25% fatica/coppe, 20% campo/classifica, 15% crisi interne, 10% stampa locale. "
        "Restituisci HTML pulito per email (no markdown) con: "
        "1) Tabella: Partita & Arbitro | Criticita Casa/Trasferta | Sviluppo Gara & Esito | Tendenza Gol (U/O) | Tendenza Corner | Tendenza Cartellini. "
        "2) Scheda sintetica per gara con assenti, fatica/motivazioni e sintesi in italiano della stampa locale.\n\n" + raw_data
    )
    return client.messages.create(model="claude-sonnet-4-6", max_tokens=4000, messages=[{"role": "user", "content": prompt}]).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Calcio Multi-Lega (Gol, Corner, Cartellini) - {TODAY}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP_SSL("smtp." + "gmail.com", 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    fixtures = get_today_fixtures()
    if not fixtures:
        send_email(f"<p>Nessuna partita oggi ({TODAY}) nei 6 campionati selezionati.</p>")
        return
    st_by_league = {lid: get_standings_map(lid) for lid in set(f["_league_id"] for f in fixtures)}
    deep = len(fixtures) <= 12
    blocks = []
    for f in fixtures:
        fid, lid, cfg = f["fixture"]["id"], f["_league_id"], f["_league_cfg"]
        h, hid = f["teams"]["home"]["name"], f["teams"]["home"]["id"]
        a, aid = f["teams"]["away"]["name"], f["teams"]["away"]["id"]
        hf, hm = get_team_recent_games_and_stats(hid, deep)
        af, am = get_team_recent_games_and_stats(aid, deep)
        blocks.append(
            f"=== {cfg['name']} | {h} vs {a} | Arb: {f['fixture'].get('referee') or 'n.d.'} ===\n"
            f"Classifica: {h} ({st_by_league.get(lid, {}).get(hid, 'n.d.')}) vs {a} ({st_by_league.get(lid, {}).get(aid, 'n.d.')})\n"
            f"Assenti: {', '.join(get_injuries(fid)) or 'Nessuno'}\n"
            f"Ultime {h}: {' | '.join(hf)} | Stats: {hm}\nUltime {a}: {' | '.join(af)} | Stats: {am}\n"
            f"News {h}: {' // '.join(get_local_news(h, cfg))}\nNews {a}: {' // '.join(get_local_news(a, cfg))}\n"
        )
    send_email(analyze_with_claude("\n".join(blocks)) + f"<hr><small>API usate: {API_CALLS_USED}/100</small>")

if __name__ == "__main__":
    main()
