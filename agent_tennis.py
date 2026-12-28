import os
import re
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

RAPIDAPI_KEY = os.environ["RAPIDAPI_KEY"].strip()
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
RAPID_HOST = "tennisapi1.p." + "rapidapi.com"
RAPID_BASE = "https://" + RAPID_HOST + "/api/tennis"
RAPID_HEADERS = {"x-rapidapi-key": RAPIDAPI_KEY, "x-rapidapi-host": RAPID_HOST}
WEB_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

API_CALLS = 0
MAX_CALLS = 42

def rapid_get(path):
    global API_CALLS
    if API_CALLS >= MAX_CALLS:
        return {}
    API_CALLS += 1
    try:
        return requests.get(f"{RAPID_BASE}/{path}", headers=RAPID_HEADERS, timeout=20).json()
    except Exception:
        return {}

def fetch_elo_map(page_name):
    elo = {}
    url = "https://tennisabstract." + f"com/reports/{page_name}"
    try:
        html = requests.get(url, headers=WEB_HEADERS, timeout=20).text
        for r in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
            cols = [re.sub(r"<.*?>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)]
            if len(cols) >= 12 and cols[0].isdigit():
                name = cols[1].replace("\xa0", " ").strip().lower()
                elo[name] = f"Elo:{cols[3]} | Hard:{cols[5]} | Clay:{cols[7]} | Grass:{cols[9]} | Rank:{cols[11]}"
    except Exception:
        pass
    return elo

def fetch_hb_map(page_name):
    hb = {}
    url = "https://tennisabstract." + f"com/reports/{page_name}"
    try:
        html = requests.get(url, headers=WEB_HEADERS, timeout=20).text
        for r in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
            cols = [re.sub(r"<.*?>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)]
            if len(cols) >= 10 and cols[0].isdigit():
                name = cols[1].replace("\xa0", " ").strip().lower()
                hb[name] = f"Hold:{cols[4]} | Break:{cols[7]} | H+B:{cols[8]}"
    except Exception:
        pass
    return hb
def get_player_recent_matches(player_id):
    data = rapid_get(f"player/{player_id}/events/last/0")
    events = data.get("events", [])[:5]
    out = []
    for ev in events:
        t_name = ev.get("tournament", {}).get("name", "")
        surf = ev.get("tournament", {}).get("uniqueTournament", {}).get("groundType", "")
        h = ev.get("homeTeam", {}).get("name", "")
        a = ev.get("awayTeam", {}).get("name", "")
        hs = ev.get("homeScore", {}).get("display", "")
        as_ = ev.get("awayScore", {}).get("display", "")
        status = ev.get("status", {}).get("description", "")
        out.append(f"[{t_name} - {surf}] {h} {hs}-{as_} {a} ({status})")
    return " | ".join(out) if out else "Storico recente n.d."

def get_player_news(p1, p2):
    q = requests.utils.quote(f'("{p1}" OR "{p2}") tennis injury OR retired OR withdrawal OR challenger')
    url = "https://news.google." + f"com/rss/search?q={q}&hl=en&gl=US&ceid=US:en"
    return [e.title for e in feedparser.parse(url).entries[:4]]

def analyze_with_claude(matches_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo professionista di tennis (ATP, WTA e ATP Challenger). Oggi e {TODAY}.\n"
        "Analizza i match reali di oggi basandoti ESCLUSIVAMENTE sui dati forniti qui sotto (non inventare risultati, ritiri o statistiche assenti).\n\n"
        "Applica questo modello di valutazione:\n"
        "1) Elo specifico per superficie (30%) + Metriche reali Hold% + Break% (25%).\n"
        "2) Regola pratica Challenger/ATP (45%): fatica ultimi 3 giorni / 3 set lottati, cambio rapido di superficie, ritiri recenti e motivazioni di torneo.\n\n"
        "Restituisci HTML pulito per email (senza blocchi markdown) con:\n"
        "- Tabella principale: Torneo & Superficie | Match | Elo Superficie & Hold+Break | Semaforo Regola Pratica | Lettura Tecnica (Esito, Over/Under Game, Tie-Break)\n"
        "- Sotto la tabella, schede sintetiche per i match piu rilevanti (inclusi i Challenger) con fatica recente, ritiri/news e motivazioni.\n\n"
        f"DATI MATCH DI OGGI:\n{matches_data}"
    )
    msg = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    return msg.content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Tennis ATP/WTA/Challenger (Elo + Hold/Break + Regola Pratica) - {TODAY}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP_SSL("smtp." + "gmail.com", 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    d, m, y = TODAY.split("-")[2], TODAY.split("-")[1], TODAY.split("-")[0]
    sched = rapid_get(f"events/{d}/{m}/{y}")
    events = sched.get("events", [])
    valid = [
        e for e in events
        if any(k in e.get("tournament", {}).get("category", {}).get("name", "").lower() for k in ["atp", "wta", "challenger"])
    ]
    if not valid:
        send_email(f"<p>Nessun match ATP, WTA o Challenger in programma oggi ({TODAY}).</p>")
        return

    elo_db = {**fetch_elo_map("atp_elo_ratings.html"), **fetch_elo_map("wta_elo_ratings.html")}
    hb_db = {**fetch_hb_map("atp_career_hold_break.html"), **fetch_hb_map("wta_career_hold_break.html")}

    blocks = []
    for idx, ev in enumerate(valid[:18]):
        t_name = ev.get("tournament", {}).get("name", "")
        cat = ev.get("tournament", {}).get("category", {}).get("name", "")
        surf = ev.get("tournament", {}).get("uniqueTournament", {}).get("groundType", "n.d.")
        rnd = ev.get("roundInfo", {}).get("name", "")
        p1 = ev.get("homeTeam", {}).get("name", "")
        p1_id = ev.get("homeTeam", {}).get("id")
        p2 = ev.get("awayTeam", {}).get("name", "")
        p2_id = ev.get("awayTeam", {}).get("id")

        p1_elo = elo_db.get(p1.lower(), "Elo n.d. (Challenger minore)")
        p2_elo = elo_db.get(p2.lower(), "Elo n.d. (Challenger minore)")
        p1_hb = hb_db.get(p1.lower(), "H+B n.d.")
        p2_hb = hb_db.get(p2.lower(), "H+B n.d.")

        p1_form = get_player_recent_matches(p1_id) if (idx < 10 and p1_id) else "Non scaricato (budget API)"
        p2_form = get_player_recent_matches(p2_id) if (idx < 10 and p2_id) else "Non scaricato (budget API)"
        news = get_player_news(p1, p2) if idx < 12 else []

        blocks.append(
            f"=== [{cat}] {t_name} ({surf}) - {rnd}: {p1} vs {p2} ===\n"
            f"{p1}: {p1_elo} | {p1_hb}\nUltime {p1}: {p1_form}\n"
            f"{p2}: {p2_elo} | {p2_hb}\nUltime {p2}: {p2_form}\n"
            f"News/Ritiri: {' // '.join(news) if news else 'Nessuna news recente'}\n"
        )

    html_out = analyze_with_claude("\n".join(blocks))
    footer = f"<hr><p><small>Chiamate RapidAPI usate oggi: {API_CALLS}/50 | Match trovati: {len(valid)}</small></p>"
    send_email(html_out + footer)

if __name__ == "__main__":
    main()
