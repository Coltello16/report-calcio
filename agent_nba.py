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

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
EL_HOST = "api-live." + "euroleague." + "net"
TSDB_API = "https://www.thesports" + "db." + "com/api/v1/json/3"

def get_basket_news(query_str, hl="en", gl="US", ceid="US:en"):
    q = requests.utils.quote(query_str)
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
    return [e.title for e in feedparser.parse(url).entries[:5]]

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
def get_national_and_cba_games():
    games, seen = [], set()
    leagues = {
        "4431": ("LBA Serie A (Italia)", "basket infortuni OR assenti OR quintetto", "it", "IT", "IT:it"),
        "4408": ("Liga ACB (Spagna)", "baloncesto lesionados OR bajas OR convocatoria", "es", "ES", "ES:es"),
        "4553": ("CBA (Cina)", "CBA basketball China injury OR foreign player", "en", "US", "US:en"),
    }
    # 1. Interroga sia tutti gli eventi del giorno sia i prossimi eventi per lega (evita il taglio della chiave free)
    urls = [f"{TSDB_API}/eventsday.php?d={TODAY_STR}&s=Basketball"] + [
        f"{TSDB_API}/eventsnextleague.php?id={lid}" for lid in leagues
    ]
    for u in urls:
        try:
            data = requests.get(u, headers=HEADERS, timeout=20).json()
            for ev in data.get("events") or []:
                lid = str(ev.get("idLeague", ""))
                l_name_raw = (ev.get("strLeague") or "").lower()
                if lid not in leagues:
                    if "chinese" in l_name_raw or "cba" in l_name_raw:
                        lid = "4553"
                    elif "acb" in l_name_raw or "endesa" in l_name_raw:
                        lid = "4408"
                    elif "lega basket" in l_name_raw or "serie a" in l_name_raw and "italy" in (ev.get("strCountry") or "").lower():
                        lid = "4431"
                    else:
                        continue
                if ev.get("dateEvent") != TODAY_STR:
                    continue
                eid = str(ev.get("idEvent") or f"{ev.get('strHomeTeam')}_{ev.get('strAwayTeam')}")
                if eid in seen:
                    continue
                seen.add(eid)
                label, kw, hl, gl, ceid = leagues[lid]
                h_name = ev.get("strHomeTeam", "")
                a_name = ev.get("strAwayTeam", "")
                t_txt = (ev.get("strTime") or "")[:5]
                games.append({
                    "league": label,
                    "time_it": f"{t_txt} UTC",
                    "home": h_name,
                    "home_rec": "Calendario ufficiale lega",
                    "home_info": get_basket_news(f'"{h_name}" {kw}', hl, gl, ceid),
                    "away": a_name,
                    "away_rec": "Calendario ufficiale lega",
                    "away_info": get_basket_news(f'"{a_name}" {kw}', hl, gl, ceid),
                })
        except Exception:
            pass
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
    nat_games = get_national_and_cba_games()
    cba_extra = ""
    cba_count = sum(1 for g in nat_games if "CBA" in g["league"])
    if cba_count < 3:
        headlines = get_basket_news(f"CBA China basketball games {TODAY_STR} OR today")
        if headlines:
            cba_extra = "\n=== RASSEGNA GIORNALIERA CBA CINA (INTEGRAZIONE) ===\n" + " // ".join(headlines)

    games = eu_games + nat_games
    if not games and not cba_extra:
        send_email(f"<p>Nessuna partita trovata per oggi ({TODAY_STR}) tra Eurolega, EuroCup, Liga ACB, LBA e CBA Cina.</p>")
        return

    blocks = []
    for g in games:
        blocks.append(
            f"[{g['league']}] {g['home']} vs {g['away']} ({g['time_it']}) | "
            f"Casa {g['home']}: {g['home_rec']} (News: {'; '.join(g['home_info']) or 'nessuna'}) | "
            f"Trasferta {g['away']}: {g['away_rec']} (News: {'; '.join(g['away_info']) or 'nessuna'})"
        )
    if cba_extra:
        blocks.append(cba_extra)

    footer = f"<hr><small>Partite lette oggi: Eurolega/EuroCup={len(eu_games)} | ACB/LBA/CBA={len(nat_games)}</small>"
    send_email(analyze_basket("\n".join(blocks)) + footer)

if __name__ == "__main__":
    main()

