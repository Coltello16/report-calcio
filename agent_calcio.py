import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

FOOTBALL_DATA_TOKEN = os.environ["FOOTBALL_DATA_TOKEN"].strip()
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
FD_HEADERS = {"X-Auth-Token": FOOTBALL_DATA_TOKEN}
FD_BASE = "https://api.football-" + "data.org/v4"
API_STATUS_MSG = ""

LEAGUES_FD = {
    "SA":  {"name": "Serie A (Italia)", "hl": "it", "gl": "IT", "ceid": "IT:it", "kw": "calcio infortuni OR squalificati OR formazione"},
    "PL":  {"name": "Premier League (Inghilterra)", "hl": "en-GB", "gl": "GB", "ceid": "GB:en", "kw": "football injury OR team news OR lineup"},
    "ELC": {"name": "Championship (Inghilterra)", "hl": "en-GB", "gl": "GB", "ceid": "GB:en", "kw": "football injury OR team news OR lineup"},
    "PD":  {"name": "La Liga (Spagna)", "hl": "es", "gl": "ES", "ceid": "ES:es", "kw": "futbol lesionados OR bajas OR alineacion"},
    "BL1": {"name": "Bundesliga (Germania)", "hl": "de", "gl": "DE", "ceid": "DE:de", "kw": "fussball verletzte OR ausfaelle OR aufstellung"},
    "FL1": {"name": "Ligue 1 (Francia)", "hl": "fr", "gl": "FR", "ceid": "FR:fr", "kw": "football blesses OR absents OR composition"},
}

def get_today_matches():
    global API_STATUS_MSG
    matches = []
    try:
        res = requests.get(f"{FD_BASE}/matches", headers=FD_HEADERS, params={"date": TODAY}, timeout=20).json()
        if "message" in res:
            API_STATUS_MSG = res["message"]
        for m in res.get("matches", []):
            code = m.get("competition", {}).get("code")
            if code in LEAGUES_FD:
                m["_cfg"] = LEAGUES_FD[code]
                m["_code"] = code
                matches.append(m)
    except Exception as e:
        API_STATUS_MSG = str(e)
    return matches

def get_standings_map(comp_code):
    s_map = {}
    try:
        res = requests.get(f"{FD_BASE}/competitions/{comp_code}/standings", headers=FD_HEADERS, timeout=20).json()
        tables = res.get("standings", [])
        tot = next((t["table"] for t in tables if t["type"] == "TOTAL"), [])
        hom = {r["team"]["id"]: r for r in next((t["table"] for t in tables if t["type"] == "HOME"), [])}
        awy = {r["team"]["id"]: r for r in next((t["table"] for t in tables if t["type"] == "AWAY"), [])}
        for r in tot:
            tid = r["team"]["id"]
            hr, ar = hom.get(tid, {}), awy.get(tid, {})
            s_map[tid] = (
                f"Pos:{r['position']}° ({r['points']}pt, Forma:{r.get('form','')}) | "
                f"Casa:{hr.get('won',0)}V-{hr.get('draw',0)}N-{hr.get('lost',0)}P (GF:{hr.get('goalsFor',0)}/GS:{hr.get('goalsAgainst',0)}) | "
                f"Fuori:{ar.get('won',0)}V-{ar.get('draw',0)}N-{ar.get('lost',0)}P (GF:{ar.get('goalsFor',0)}/GS:{ar.get('goalsAgainst',0)})"
            )
    except Exception:
        pass
    return s_map

def get_local_news(team_name, cfg):
    q = requests.utils.quote(f"{team_name} {cfg['kw']}")
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={cfg['hl']}&gl={cfg['gl']}&ceid={cfg['ceid']}"
    return [e.title for e in feedparser.parse(url).entries[:5]]
def analyze_with_claude(raw_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo professionista di calcio. Analizza TUTTE le partite di oggi ({TODAY}) SOLO dai dati reali forniti sotto, senza tralasciarne nessuna.\n"
        "REGOLE DI PESO:\n"
        "- 50% Rendimento stagionale puro Casa vs Trasferta (gol fatti/subiti specifici in casa e fuori) e forma recente.\n"
        "- 30% Fattore campo, solidita difensiva/offensiva e motivazioni di classifica.\n"
        "- 20% Stampa locale tradotta in italiano (usala SOLO per infortuni/squalifiche confermati, senza amplificare polemiche).\n\n"
        "Restituisci HTML pulito e ben impaginato per email (no markdown) con:\n"
        "1) TABELLA PRINCIPALE COMPLETA con bordi leggeri (#dddddd) e queste 6 colonne:\n"
        "   Orario & Lega | Partita | Rendimento Casa/Fuori | Livello Rischio (0-100) | Lettura Esito | Tendenza Gol (U/O & GG), Corner & Cartellini.\n"
        "   Nella colonna 'Livello Rischio (0-100)', indica il punteggio e colora la cella in HTML in modo ben visibile:\n"
        "   - Rischio BASSO (0-35): sfondo verde chiaro (#d4edda) con testo verde scuro (#155724) in grassetto\n"
        "   - Rischio MEDIO (36-65): sfondo giallo chiaro (#fff3cd) con testo ambra scuro (#856404) in grassetto\n"
        "   - Rischio ALTO (66-100): sfondo rosso chiaro (#f8d7da) con testo rosso scuro (#721c24) in grassetto\n"
        "2) Sotto la tabella, evidenzia in 4-5 punti le migliori opportunita tecniche della giornata e gli infortuni chiave.\n\n" + raw_data
    )
    return client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
    ).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Calcio Multi-Lega (Casa/Fuori + News Locali) - {TODAY}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    matches = get_today_matches()
    if not matches:
        send_email(f"<p>Nessuna partita in programma oggi ({TODAY}) nei 6 campionati selezionati. Stato API: {API_STATUS_MSG or 'OK (0 gare oggi)'}</p>")
        return
    st_map = {code: get_standings_map(code) for code in set(m["_code"] for m in matches)}
    blocks = []
    for m in matches:
        cfg, code = m["_cfg"], m["_code"]
        home = m["homeTeam"]["name"]
        hid = m["homeTeam"]["id"]
        away = m["awayTeam"]["name"]
        aid = m["awayTeam"]["id"]
        kickoff = m.get("utcDate", "")[11:16] + " UTC"
        hn = get_local_news(home, cfg)
        an = get_local_news(away, cfg)
        blocks.append(
            f"=== {cfg['name']} | {home} vs {away} ({kickoff}) ===\n"
            f"Rendimento {home}: {st_map.get(code, {}).get(hid, 'n.d.')}\n"
            f"Rendimento {away}: {st_map.get(code, {}).get(aid, 'n.d.')}\n"
            f"Stampa locale {home}: {' // '.join(hn)}\n"
            f"Stampa locale {away}: {' // '.join(an)}\n"
        )
    send_email(analyze_with_claude("\n".join(blocks)))

if __name__ == "__main__":
    main()
