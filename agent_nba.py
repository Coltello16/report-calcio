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
TODAY_ESPN = NOW_ROME.strftime("%Y%m%d")
TOMORROW_ESPN = (NOW_ROME + timedelta(days=1)).strftime("%Y%m%d")
YESTERDAY_ESPN = (NOW_ROME - timedelta(days=1)).strftime("%Y%m%d")
TODAY_STR = NOW_ROME.strftime("%Y-%m-%d")
TODAY_EL = NOW_ROME.strftime("%b %d, %Y").upper()

HEADERS = {"User-Agent": "Mozilla/5.0"}
ESPN_HOST = "si" + "te.api." + "espn." + "com"
ESPN_NBA = f"https://{ESPN_HOST}/apis/site/v2/sports/basketball/nba"
EL_HOST = "api-live." + "euroleague." + "net"

def get_nba_yesterday():
    played = set()
    try:
        data = requests.get(f"{ESPN_NBA}/scoreboard?dates={YESTERDAY_ESPN}", headers=HEADERS, timeout=20).json()
        for ev in data.get("events", []):
            for comp in ev.get("competitions", []):
                for c in comp.get("competitors", []):
                    tid = c.get("team", {}).get("id")
                    if tid:
                        played.add(str(tid))
    except Exception:
        pass
    return played

def get_nba_injuries(team_id):
    names = []
    try:
        data = requests.get(f"{ESPN_NBA}/teams/{team_id}/injuries", headers=HEADERS, timeout=15).json()
        for item in data.get("injuries", [])[:6]:
            ath = item.get("athlete", {}).get("displayName", "N/D")
            status = item.get("status", "")
            names.append(f"{ath} ({status})" if status else ath)
    except Exception:
        pass
    return names

def get_basket_news(team_name, kw, hl="en", gl="US", ceid="US:en"):
    q = requests.utils.quote(f'"{team_name}" {kw}')
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
    return [e.title for e in feedparser.parse(url).entries[:4]]
def get_all_nba_night_games():
    b2b = get_nba_yesterday()
    games, seen = [], set()
    for d_str in [TODAY_ESPN, TOMORROW_ESPN]:
        try:
            data = requests.get(f"{ESPN_NBA}/scoreboard?dates={d_str}", headers=HEADERS, timeout=20).json()
            for ev in data.get("events", []):
                eid = ev.get("id")
                if eid in seen:
                    continue
                ev_dt = datetime.fromisoformat(ev.get("date", "").replace("Z", "+00:00")).astimezone(TZ_ROME)
                if not (NOW_ROME.replace(hour=12, minute=0) <= ev_dt <= (NOW_ROME + timedelta(days=1)).replace(hour=8, minute=0)):
                    continue
                seen.add(eid)
                comp = ev.get("competitions", [{}])[0]
                competitors = comp.get("competitors", [])
                if len(competitors) < 2:
                    continue
                home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                hid, aid = str(home["team"]["id"]), str(away["team"]["id"])
                odds = comp.get("odds", [{}])
                games.append({
                    "league": "NBA (USA)",
                    "time_it": ev_dt.strftime("%H:%M") + " IT",
                    "home": home["team"]["displayName"],
                    "home_rec": ", ".join(r.get("summary", "") for r in home.get("records", [])) or "n.d.",
                    "home_b2b": "SI (B2B)" if hid in b2b else "NO",
                    "home_info": get_nba_injuries(hid),
                    "away": away["team"]["displayName"],
                    "away_rec": ", ".join(r.get("summary", "") for r in away.get("records", [])) or "n.d.",
                    "away_b2b": "SI (B2B)" if aid in b2b else "NO",
                    "away_info": get_nba_injuries(aid),
                    "details": odds[0].get("details", "n.d.") if odds else "n.d.",
                    "ou": odds[0].get("overUnder", "n.d.") if odds else "n.d.",
                })
        except Exception:
            pass
    return games

def get_euroleague_official_games():
    games = []
    comps = [("E", "Eurolega (Europa)", "EuroLeague injury OR out"), ("U", "EuroCup (Europa)", "EuroCup injury OR out")]
    for code, label, kw in comps:
        try:
            url = f"https://{EL_HOST}/v1/schedules?seasonCode={code}2026"
            xml_text = requests.get(url, headers=HEADERS, timeout=20).text
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item"):
                d_txt = (item.findtext("date") or "").strip().upper()
                if TODAY_EL not in d_txt:
                    continue
                h_name = (item.findtext("hometeam") or "").strip()
                a_name = (item.findtext("awayteam") or "").strip()
                t_txt = (item.findtext("startime") or "").strip()
                games.append({
                    "league": label,
                    "time_it": f"{t_txt} CET",
                    "home": h_name, "home_rec": "Ufficiale EL", "home_b2b": "Controllo coppa",
                    "home_info": get_basket_news(h_name, kw),
                    "away": a_name, "away_rec": "Ufficiale EL", "away_b2b": "Controllo coppa",
                    "away_info": get_basket_news(a_name, kw),
                    "details": "Linea n.d.", "ou": "n.d.",
                })
        except Exception:
            pass
    return games

def analyze_basket(raw_text):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo senior di basket (NBA, Eurolega ed EuroCup). Valuta le partite del {TODAY_STR} SOLO dai dati reali forniti.\n"
        "Usa Linea/O-U come riferimento base e valuta scostamenti reali da B2B, fatica coppe, fattore campo europeo e assenze chiave.\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "1) Tabella: Competizione & Ora | Match | Riferimento Linea & O/U | Fatica & Fattore Campo | Impatto Assenti Reali | Livello Rischio | Valutazione Tecnica.\n"
        "   Colora 'Livello Rischio': BASSO (#d4edda / #155724), MEDIO (#fff3cd / #856404), ALTO (#f8d7da / #721c24).\n"
        "2) Sotto la tabella, evidenzia le 2-3 gare con lo squilibrio tecnico piu interessante.\n\n" + raw_text
    )
    return client.messages.create(model="claude-sonnet-4-6", max_tokens=4000, messages=[{"role": "user", "content": prompt}]).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Basket Completo (Eurolega + EuroCup + NBA Notte) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    eu_games = get_euroleague_official_games()
    nba_games = get_all_nba_night_games()
    games = eu_games + nba_games
    if not games:
        send_email(f"<p>Nessuna partita trovata per {TODAY_STR}.</p>")
        return
    blocks = []
    for g in games:
        blocks.append(
            f"=== [{g['league']}] {g['away']} @ {g['home']} ({g['time_it']}) ===\n"
            f"Linea: {g['details']} | O/U: {g['ou']}\n"
            f"Casa: {g['home']} ({g['home_rec']}) | B2B: {g['home_b2b']} | Info: {' // '.join(g['home_info']) or 'nessuno'}\n"
            f"Trasferta: {g['away']} ({g['away_rec']}) | B2B: {g['away_b2b']} | Info: {' // '.join(g['away_info']) or 'nessuno'}\n"
        )
    footer = f"<hr><small>Partite lette oggi: EU={len(eu_games)} | NBA={len(nba_games)}</small>"
    send_email(analyze_basket("\n".join(blocks)) + footer)

if __name__ == "__main__":
    main()
