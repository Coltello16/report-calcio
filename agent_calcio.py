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
    135: {"name": "Serie A (Italia)", "hl": "it", "gl": "IT", "ceid": "IT:it", "kw": "calcio infortuni OR squalificati OR formazione"},
    39:  {"name": "Premier League (Inghilterra)", "hl": "en-GB", "gl": "GB", "ceid": "GB:en", "kw": "football injury OR team news OR lineup"},
    140: {"name": "La Liga (Spagna)", "hl": "es", "gl": "ES", "ceid": "ES:es", "kw": "futbol lesionados OR bajas OR alineacion"},
    78:  {"name": "Bundesliga (Germania)", "hl": "de", "gl": "DE", "ceid": "DE:de", "kw": "fussball verletzte OR ausfaelle OR aufstellung"},
    61:  {"name": "Ligue 1 (Francia)", "hl": "fr", "gl": "FR", "ceid": "FR:fr", "kw": "football blesses OR absents OR composition"},
    94:  {"name": "Primeira Liga (Portogallo)", "hl": "pt-PT", "gl": "PT", "ceid": "PT:pt-150", "kw": "futebol lesoes OR baixas OR onze"},
}

SEASON = 2026
TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
HEADERS_FOOTBALL = {"x-apisports-key": FOOTBALL_API_KEY}
BASE_URL = "https://v3.football." + "api-sports.io"
API_CALLS_USED = 0
MAX_API_CALLS = 90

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
        lg = item.get("league", {})
        league_id = lg.get("id")
        country = lg.get("country", "")
        lname = lg.get("name", "")
        if country == "Portugal" and ("Primeira" in lname or "Liga Portugal" in lname):
            league_id = 94
        if league_id in LEAGUES_CONFIG:
            item["_league_cfg"] = LEAGUES_CONFIG[league_id]
            item["_league_id"] = league_id
            fixtures.append(item)
    return fixtures


def get_standings_map(league_id):
    data = api_get("standings", {"league": league_id, "season": SEASON})
    s_map = {}
    try:
        for row in data["response"][0]["league"]["standings"][0]:
            tid = row["team"]["id"]
            h, a = row.get("home", {}), row.get("away", {})
            s_map[tid] = (
                f"Pos:{row['rank']}° ({row['points']}pt) | "
                f"Casa: {h.get('win',0)}V-{h.get('draw',0)}N-{h.get('lose',0)}P (GF:{h.get('goals',{}).get('for',0)}/GS:{h.get('goals',{}).get('against',0)}) | "
                f"Fuori: {a.get('win',0)}V-{a.get('draw',0)}N-{a.get('lose',0)}P (GF:{a.get('goals',{}).get('for',0)}/GS:{a.get('goals',{}).get('against',0)})"
            )
    except Exception:
        pass
    return s_map

def get_market_odds(fixture_id):
    data = api_get("odds", {"fixture": fixture_id})
    try:
        bookmakers = data["response"][0]["bookmakers"]
        if not bookmakers:
            return "Quote alle 12:00 n.d."
        bk_name = bookmakers[0].get("name", "Bookmaker")
        bets = bookmakers[0]["bets"]
        out_parts = []
        for b in bets:
            bname = b.get("name", "")
            vals = b.get("values", [])
            if bname == "Match Winner":
                out_parts.append("1X2: " + " | ".join([f"{v['value']} @{v['odd']}" for v in vals]))
            elif bname == "Goals Over/Under":
                ou25 = [f"{v['value']} @{v['odd']}" for v in vals if "2.5" in v["value"]]
                if ou25:
                    out_parts.append("U/O 2.5: " + " | ".join(ou25))
            elif bname == "Both Teams Score":
                out_parts.append("GG/NG: " + " | ".join([f"{v['value']} @{v['odd']}" for v in vals]))
            elif "Corner" in bname and len(out_parts) < 5:
                c_vals = [f"{v['value']} @{v['odd']}" for v in vals[:2]]
                out_parts.append(f"{bname}: " + " | ".join(c_vals))
            elif "Card" in bname and len(out_parts) < 6:
                k_vals = [f"{v['value']} @{v['odd']}" for v in vals[:2]]
                out_parts.append(f"{bname}: " + " | ".join(k_vals))
        return f"Quote ore 12:00 ({bk_name}) -> " + " ; ".join(out_parts) if out_parts else "Quote alle 12:00 n.d."
    except Exception:
        return "Quote alle 12:00 n.d."

def get_injuries(fixture_id):
    data = api_get("injuries", {"fixture": fixture_id})
    return [f"{i['team']['name']}: {i['player']['name']} ({i['player'].get('reason', 'Indisponibile')})" for i in data.get("response", [])]
def get_team_recent_games_and_stats(team_id, deep_stats=True):
    games = api_get("fixtures", {"team": team_id, "last": 5}).get("response", [])
    summary = []
    st = {"corners": [], "yellow": [], "red": [], "fouls": [], "xg": [], "shots": []}
    for idx, f in enumerate(games):
        fid = f["fixture"]["id"]
        is_home = f["teams"]["home"]["id"] == team_id
        dove = "CASA" if is_home else "FUORI"
        summary.append(f"{f['fixture']['date'][:10]} ({dove}) [{f['league']['name']}] {f['teams']['home']['name']} {f['goals']['home']}-{f['goals']['away']} {f['teams']['away']['name']}")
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
    return [e.title for e in feedparser.parse(url).entries[:4]]

def analyze_with_claude(raw_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Analista quantitativo di calcio: analizza le gare di oggi ({TODAY}) SOLO dai dati oggettivi forniti.\n"
        "REGOLE DI PESO:\n"
        "- 40% Rendimento puro Casa vs Trasferta e classifica.\n"
        "- 25% Metriche tecniche (xG, tiri, fatica da coppe) e assenti titolari reali.\n"
        "- 20% Controllo di Realta tramite Quote delle 12:00.\n"
        "- 15% Clima stampa locale (solo per confermare infortuni dell'ultimo minuto).\n\n"
        "ISTRUZIONE FONDAMENTALE SULLE QUOTE: Nella tabella qui sotto, ACCANTO A OGNI SINGOLA LETTURA/ESITO nelle colonne (Esito 1X2, Gol/Under-Over, Corner, Cartellini), "
        "devi riportare esplicitamente la quota esatta rilevata alle 12:00 tra parentesi (es. '1 (@1.85)' oppure 'Over 2.5 (@1.92) / GG (@1.75)'), "
        "cosi l'utente puo confrontare nel pomeriggio/sera se la quota e salita o scesa. Se un mercato secondario non ha la quota nei dati, scrivi '(quota n.d.)'.\n\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "1) Tabella: Partita & Quote 1X2 (12:00) | Rendimento Casa/Fuori | Criticita (0-100) | Lettura Esito (+ quota 12:00) | Tendenza Gol U/O & GG (+ quota 12:00) | Tendenza Corner & Cartellini (+ quota 12:00).\n"
        "2) Scheda sintetica per partita con numeri Casa vs Fuori, impatto assenti reali e confronto con le quote.\n\n" + raw_data
    )
    return client.messages.create(model="claude-sonnet-4-6", max_tokens=4000, messages=[{"role": "user", "content": prompt}]).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Calcio Ore 12:00 (Quote + Casa/Fuori + xG) - {TODAY}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP_SSL("smtp." + "gmail.com", 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    test_raw = api_get("fixtures", {"date": TODAY})
    err_msg = test_raw.get("errors", {})
    fixtures = []
    for item in test_raw.get("response", []):
        lg = item.get("league", {})
        lid = lg.get("id")
        if lg.get("country") == "Portugal" and ("Primeira" in lg.get("name", "") or "Liga Portugal" in lg.get("name", "")):
            lid = 94
        if lid in LEAGUES_CONFIG:
            item["_league_cfg"] = LEAGUES_CONFIG[lid]
            item["_league_id"] = lid
            fixtures.append(item)
    if not fixtures:
        send_email(f"<p>Nessuna partita trovata per {TODAY}. Risposta tecnica API-Football: <b>{err_msg}</b> | Totale partite nel mondo lette dall'API: {len(test_raw.get('response', []))}</p>")
        return

    st_by_league = {lid: get_standings_map(lid) for lid in set(f["_league_id"] for f in fixtures)}
    deep = len(fixtures) <= 10
    blocks = []
    for f in fixtures:
        fid, lid, cfg = f["fixture"]["id"], f["_league_id"], f["_league_cfg"]
        h, hid = f["teams"]["home"]["name"], f["teams"]["home"]["id"]
        a, aid = f["teams"]["away"]["name"], f["teams"]["away"]["id"]
        hf, hm = get_team_recent_games_and_stats(hid, deep)
        af, am = get_team_recent_games_and_stats(aid, deep)
        odds = get_market_odds(fid)
        blocks.append(
            f"=== {cfg['name']} | {h} vs {a} | Arb: {f['fixture'].get('referee') or 'n.d.'} ===\n"
            f"{odds}\n"
            f"Rendimento Stagionale: {h} [{st_by_league.get(lid, {}).get(hid, 'n.d.')}] vs {a} [{st_by_league.get(lid, {}).get(aid, 'n.d.')}]\n"
            f"Assenti ufficiali: {', '.join(get_injuries(fid)) or 'Nessuno'}\n"
            f"Ultime {h}: {' | '.join(hf)} | Stats: {hm}\nUltime {a}: {' | '.join(af)} | Stats: {am}\n"
            f"News {h}: {' // '.join(get_local_news(h, cfg))}\nNews {a}: {' // '.join(get_local_news(a, cfg))}\n"
        )
    send_email(analyze_with_claude("\n".join(blocks)) + f"<hr><small>API usate: {API_CALLS_USED}/100</small>")

if __name__ == "__main__":
    main()
