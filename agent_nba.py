import os
import smtplib
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

TZ_ROME = timezone(timedelta(hours=1))
NOW_ROME = datetime.now(TZ_ROME)
TODAY_STR = NOW_ROME.strftime("%Y-%m-%d")
TODAY_EL = NOW_ROME.strftime("%b %d, %Y").upper()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.sofascore." + "com/",
}
EL_HOST = "api-live." + "euroleague." + "net"
SOFA_API = "https://api.sofascore." + "com/api/v1/sport/basketball"

def get_basket_news(query_str, hl="en", gl="US", ceid="US:en"):
    q = requests.utils.quote(query_str)
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
    return [e.title for e in feedparser.parse(url).entries[:4]]

def get_el_recent_results(season_code):
    recent = {}
    try:
        xml_txt = requests.get(f"https://{EL_HOST}/v1/results?seasonCode={season_code}", headers=HEADERS, timeout=20).text
        root = ET.fromstring(xml_txt)
        for item in root.findall(".//item")[-40:]:
            h = (item.findtext("hometeam") or "").strip()
            a = (item.findtext("awayteam") or "").strip()
            hs = (item.findtext("homescore") or "").strip()
            as_ = (item.findtext("awayscore") or "").strip()
            dt = (item.findtext("date") or "").strip()
            res_str = f"{dt}: {h} {hs}-{as_} {a}"
            for t in (h, a):
                recent.setdefault(t, []).append(res_str)
    except Exception:
        pass
    return {k: " | ".join(v[-4:]) for k, v in recent.items()}

def get_euroleague_and_eurocup():
    games = []
    comps = [
        ("E", "Eurolega (Europa)", "EuroLeague injury OR out OR roster"),
        ("U", "EuroCup (Europa)", "EuroCup basketball injury OR out"),
    ]
    for code, label, kw in comps:
        rec_map = get_el_recent_results(f"{code}2026")
        try:
            url = f"https://{EL_HOST}/v1/schedules?seasonCode={code}2026"
            root = ET.fromstring(requests.get(url, headers=HEADERS, timeout=20).text)
            for item in root.findall(".//item"):
                d_txt = (item.findtext("date") or "").strip().upper()
                if TODAY_EL not in d_txt:
                    continue
                h_name = (item.findtext("hometeam") or "").strip()
                a_name = (item.findtext("awayteam") or "").strip()
                t_txt = (item.findtext("startime") or "").strip()
                games.append({
                    "league": label,
                    "time_it": f"{t_txt} IT",
                    "home": h_name,
                    "home_rec": rec_map.get(h_name, "Ultime gare EL n.d."),
                    "home_info": get_basket_news(f'"{h_name}" {kw}'),
                    "away": a_name,
                    "away_rec": rec_map.get(a_name, "Ultime gare EL n.d."),
                    "away_info": get_basket_news(f'"{a_name}" {kw}'),
                })
        except Exception:
            pass
    return games
SOFA_STATUS = "OK"

def get_sofascore_national_and_cba():
    global SOFA_STATUS
    games = []
    try:
        r = requests.get(f"{SOFA_API}/scheduled-events/{TODAY_STR}", headers=HEADERS, timeout=20)
        if r.status_code != 200:
            SOFA_STATUS = f"HTTP {r.status_code}"
            return []
        events = r.json().get("events", [])
        for ev in events:
            status_type = ev.get("status", {}).get("type", "")
            if status_type in ("canceled", "postponed"):
                continue
            tourn = ev.get("tournament", {})
            cat = tourn.get("category", {}).get("name", "").lower()
            tname = tourn.get("name", "").lower()
            label, kw, hl, gl, ceid = None, "", "en", "US", "US:en"

            if ("china" in cat and "cba" in tname) or tname == "cba":
                label, kw = "CBA (Cina)", "CBA basketball China injury OR foreign player"
            elif "spain" in cat and ("acb" in tname or "endesa" in tname):
                label, kw, hl, gl, ceid = "Liga ACB (Spagna)", "baloncesto lesionados OR bajas OR convocatoria", "es", "ES", "ES:es"
            elif "italy" in cat and ("serie a" in tname or "lega basket" in tname or "lba" in tname):
                label, kw, hl, gl, ceid = "LBA Serie A (Italia)", "basket infortuni OR assenti OR quintetto", "it", "IT", "IT:it"

            if not label:
                continue

            ts = ev.get("startTimestamp")
            time_it = datetime.fromtimestamp(ts, tz=TZ_ROME).strftime("%H:%M") + " IT" if ts else "n.d."
            h_name = ev.get("homeTeam", {}).get("name", "")
            a_name = ev.get("awayTeam", {}).get("name", "")
            games.append({
                "league": label,
                "time_it": time_it,
                "home": h_name,
                "home_rec": "Calendario SofaScore",
                "home_info": get_basket_news(f'"{h_name}" {kw}', hl, gl, ceid),
                "away": a_name,
                "away_rec": "Calendario SofaScore",
                "away_info": get_basket_news(f'"{a_name}" {kw}', hl, gl, ceid),
            })
    except Exception as e:
        SOFA_STATUS = str(e)
    return games

def analyze_basket(raw_text):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo senior di basket (Eurolega, EuroCup, Liga ACB Spagna, LBA Serie A e CBA Cina). Analizza TUTTE le partite del {TODAY_STR} SOLO dai dati reali forniti.\n\n"
        "CRITERI DI VALUTAZIONE:\n"
        "- Per Eurolega, EuroCup, Liga ACB e LBA: valuta forma recente, fattore campo e assenze/infortuni confermati (traducendo in italiano le news spagnole/inglesi).\n"
        "- Per CBA Cina (gare alle 12:35 italiane): valuta fattore campo, forma recente e disponibilita dei giocatori stranieri.\n"
        "- Non inventare statistiche, quote o infortuni non presenti nei dati.\n\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "1) Tabella completa di TUTTE le partite con bordi leggeri: Competizione & Ora | Match | Forma & Fattore Campo | Assenti / News Chiave | Livello Rischio | Lettura Tecnica (Esito & Punti O/U).\n"
        "   Colora la cella 'Livello Rischio': BASSO (sfondo #d4edda, testo #155724), MEDIO (sfondo #fff3cd, testo #856404), ALTO (sfondo #f8d7da, testo #721c24).\n"
        "2) Sotto la tabella, evidenzia in 4 punti le migliori opportunita tecniche della giornata.\n\n" + raw_text
    )
    return client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
    ).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Basket Completo (Eurolega, EuroCup, ACB, LBA, CBA) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    eu_games = get_euroleague_and_eurocup()
    nat_games = get_sofascore_national_and_cba()
    games = eu_games + nat_games
    if not games:
        send_email(f"<p>Nessuna partita trovata per oggi ({TODAY_STR}). Stato SofaScore: {SOFA_STATUS}</p>")
        return

    blocks = []
    for g in games:
        blocks.append(
            f"[{g['league']}] {g['home']} vs {g['away']} ({g['time_it']}) | "
            f"Casa {g['home']}: {g['home_rec']} (News: {'; '.join(g['home_info']) or 'nessuna'}) | "
            f"Trasferta {g['away']}: {g['away_rec']} (News: {'; '.join(g['away_info']) or 'nessuna'})"
        )

    footer = f"<hr><small>Partite lette oggi: Eurolega/EuroCup={len(eu_games)} | ACB/LBA/CBA={len(nat_games)} (SofaScore: {SOFA_STATUS})</small>"
    send_email(analyze_basket("\n".join(blocks)) + footer)

if __name__ == "__main__":
    main()
