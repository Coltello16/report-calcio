import os
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

RAPIDAPI_KEY = os.environ["RAPIDAPI_KEY"].strip()
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

TZ_ROME = timezone(timedelta(hours=1))
NOW_ROME = datetime.now(TZ_ROME)
TODAY_STR = NOW_ROME.strftime("%Y-%m-%d")
TOMORROW_STR = (NOW_ROME + timedelta(days=1)).strftime("%Y-%m-%d")
HOUR_NOW = NOW_ROME.strftime("%H:%M")

RAPID_HOST = "tennisapi1.p." + "rapidapi." + "com"
RAPID_BASE = "https://" + RAPID_HOST + "/api/tennis"
RAPID_HEADERS = {"x-rapidapi-key": RAPIDAPI_KEY, "x-rapidapi-host": RAPID_HOST}
WEB_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

API_CALLS = 0
MAX_CALLS = 44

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
    q = requests.utils.quote(f'("{p1}" OR "{p2}") tennis injury OR retired OR withdrawal OR qualifying')
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl=en&gl=US&ceid=US:en"
    return [e.title for e in feedparser.parse(url).entries[:4]]

def analyze_with_claude(matches_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo professionista di tennis (ATP, WTA, Grand Slam, Qualificazioni e Challenger). Ora attuale: {HOUR_NOW} IT ({TODAY_STR}).\n"
        "Analizza i match NON ANCORA INIZIATI di oggi e della prossima notte/domani SOLO dai dati forniti (non inventare statistiche o ritiri).\n\n"
        "REGOLE OBBLIGATORIE:\n"
        "1) Nella prima colonna indica chiaramente l'orario italiano e specifica SEMPRE in maiuscolo se il match e [QUALIFICAZIONI] oppure [TABELLONE PRINCIPALE].\n"
        "2) Applica il modello: 30% Elo superficie + 25% Hold%/Break% + 45% Regola pratica (fatica ultimi 3 giorni, cambio superficie/fuso orario, ritiri e motivazioni nelle qualificazioni).\n\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "- Tabella con bordi leggeri: Ora IT & Fase (QUALIFICAZIONI / MAIN DRAW) | Torneo & Superficie | Match | Elo Superficie & H+B | Livello Rischio (BASSO/MEDIO/ALTO colorato) | Lettura Tecnica (Esito, Over/Under Game, Tie-Break).\n"
        "- Sotto la tabella, schede sintetiche per i match piu interessanti.\n\n"
        f"DATI MATCH IN PROGRAMMA:\n{matches_data}"
    )
    msg = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
    )
    return msg.content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Tennis ATP/WTA/Qualificazioni/Challenger ({HOUR_NOW} IT) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    raw_events, seen_ids = [], set()
    for d_target in [TODAY_STR, TOMORROW_STR]:
        y, m, d = d_target.split("-")
        sched = rapid_get(f"events/{d}/{m}/{y}")
        for ev in sched.get("events", []):
            eid = ev.get("id")
            if eid in seen_ids:
                continue
            status_type = ev.get("status", {}).get("type", "")
            if status_type != "notstarted":
                continue
            ts = ev.get("startTimestamp", 0)
            if ts:
                dt_rome = datetime.fromtimestamp(ts, tz=TZ_ROME)
                if dt_rome < NOW_ROME or dt_rome > NOW_ROME + timedelta(hours=26):
                    continue
            cat = ev.get("tournament", {}).get("category", {}).get("name", "").lower()
            tname = ev.get("tournament", {}).get("name", "").lower()
            if "united cup" in tname or "exhibition" in cat or "exhibition" in tname:
                continue
            if any(k in cat for k in ["atp", "wta", "challenger", "grand slam"]) or any(k in tname for k in ["australian open", "brisbane", "auckland", "hong kong", "canberra", "noumea", "qualifying"]):
                seen_ids.add(eid)
                raw_events.append(ev)

    if not raw_events:
        send_email(f"<p>Nessun match ATP, WTA, Qualificazioni o Challenger non ancora iniziato nelle prossime 26 ore ({TODAY_STR} {HOUR_NOW} IT).</p>")
        return

    elo_db = {**fetch_elo_map("atp_elo_ratings.html"), **fetch_elo_map("wta_elo_ratings.html")}
    hb_db = {**fetch_hb_map("atp_career_hold_break.html"), **fetch_hb_map("wta_career_hold_break.html")}

    blocks = []
    for idx, ev in enumerate(raw_events[:22]):
        t_name = ev.get("tournament", {}).get("name", "")
        cat = ev.get("tournament", {}).get("category", {}).get("name", "")
        surf = ev.get("tournament", {}).get("uniqueTournament", {}).get("groundType", "n.d.")
        rnd = ev.get("roundInfo", {}).get("name", "")
        is_qual = "QUALIFICAZIONI" if ("qual" in rnd.lower() or "qual" in t_name.lower()) else "TABELLONE PRINCIPALE"
        ts = ev.get("startTimestamp", 0)
        time_it = datetime.fromtimestamp(ts, tz=TZ_ROME).strftime("%d/%m %H:%M IT") if ts else "Orario n.d."

        p1 = ev.get("homeTeam", {}).get("name", "")
        p1_id = ev.get("homeTeam", {}).get("id")
        p2 = ev.get("awayTeam", {}).get("name", "")
        p2_id = ev.get("awayTeam", {}).get("id")

        p1_elo = elo_db.get(p1.lower(), "Elo n.d.")
        p2_elo = elo_db.get(p2.lower(), "Elo n.d.")
        p1_hb = hb_db.get(p1.lower(), "H+B n.d.")
        p2_hb = hb_db.get(p2.lower(), "H+B n.d.")

        p1_form = get_player_recent_matches(p1_id) if (idx < 12 and p1_id) else "Non scaricato (budget API)"
        p2_form = get_player_recent_matches(p2_id) if (idx < 12 and p2_id) else "Non scaricato (budget API)"
        news = get_player_news(p1, p2) if idx < 14 else []

        blocks.append(
            f"=== [{is_qual}] [{cat}] {t_name} ({surf}) - {rnd} | Ora: {time_it} | {p1} vs {p2} ===\n"
            f"{p1}: {p1_elo} | {p1_hb}\nUltime {p1}: {p1_form}\n"
            f"{p2}: {p2_elo} | {p2_hb}\nUltime {p2}: {p2_form}\n"
            f"News/Ritiri: {' // '.join(news) if news else 'Nessuna news recente'}\n"
        )

    html_out = analyze_with_claude("\n".join(blocks))
    footer = f"<hr><small>Chiamate RapidAPI usate: {API_CALLS}/50 | Match trovati nelle prossime 26h: {len(raw_events)}</small>"
    send_email(html_out + footer)

if __name__ == "__main__":
    main()
