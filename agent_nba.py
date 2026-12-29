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
        for item in data.get("injuries", [])[:5]:
            ath = item.get("athlete", {}).get("displayName", "N/D")
            status = item.get("status", "")
            names.append(f"{ath} ({status})" if status else ath)
    except Exception:
        pass
    return names

def get_basket_news(team_name, kw):
    q = requests.utils.quote(f'"{team_name}" {kw}')
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl=en&gl=US&ceid=US:en"
    return [e.title for e in feedparser.parse(url).entries[:3]]

def get_el_recent_results(season_code):
    recent = {}
    try:
        xml_txt = requests.get(f"https://{EL_HOST}/v1/results?seasonCode={season_code}", headers=HEADERS, timeout=20).text
        root = ET.fromstring(xml_txt)
        for item in root.findall(".//item")[-35:]:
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
    return {k: " | ".join(v[-3:]) for k, v in recent.items()}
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
                    "league": "NBA",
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
    comps = [("E", "Eurolega", "EuroLeague injury OR out"), ("U", "EuroCup", "EuroCup injury OR out")]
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
                    "home": h_name, "home_rec": rec_map.get(h_name, "Ultime gare EL n.d."), "home_b2b": "Verifica date EL",
                    "home_info": get_basket_news(h_name, kw),
                    "away": a_name, "away_rec": rec_map.get(a_name, "Ultime gare EL n.d."), "away_b2b": "Verifica date EL",
                    "away_info": get_basket_news(a_name, kw),
                    "details": "Linea n.d.", "ou": "n.d.",
                })
        except Exception:
            pass
    return games

def analyze_basket(raw_text):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Analista quantitativo di basket (Eurolega, EuroCup e NBA). Analizza TUTTE le partite del {TODAY_STR} elencate sotto, SENZA TRALASCIARNE NESSUNA.\n"
        "Usa testi sintetici e diretti nelle celle affinche la tabella includa fino all'ultima gara NBA della notte.\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "1) Tabella completa di TUTTE le gare (Eurolega, EuroCup e NBA): Lega & Ora | Match | Linea & O/U | Forma/Fatica | Assenti/News | Rischio | Lettura Tecnica (Esito & O/U).\n"
        "   Colora la cella 'Rischio': BASSO (sfondo #d4edda, testo #155724), MEDIO (sfondo #fff3cd, testo #856404), ALTO (sfondo #f8d7da, testo #721c24).\n"
        "2) Sotto la tabella, evidenzia in 4-5 punti le gare migliori del giorno.\n\n" + raw_text
    )
    return client.messages.create(model="claude-sonnet-4-6", max_tokens=16000, messages=[{"role": "user", "content": prompt}]).content[0].text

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
            f"[{g['league']}] {g['away']} @ {g['home']} ({g['time_it']}) | Linea:{g['details']} O/U:{g['ou']} | "
            f"Casa:{g['home']} ({g['home_rec']}, B2B:{g['home_b2b']}, News:{'; '.join(g['home_info']) or 'no'}) | "
            f"Fuori:{g['away']} ({g['away_rec']}, B2B:{g['away_b2b']}, News:{'; '.join(g['away_info']) or 'no'})"
        )
    footer = f"<hr><small>Partite elaborate oggi: EU={len(eu_games)} | NBA={len(nba_games)}</small>"
    send_email(analyze_basket("\n".join(blocks)) + footer)

if __name__ == "__main__":
    main()
