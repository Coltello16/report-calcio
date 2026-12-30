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

HEADERS = {"User-Agent": "Mozilla/5.0"}
EL_HOST = "api-live." + "euroleague." + "net"

def get_basket_news(query_str, hl="en", gl="US", ceid="US:en", limit=5):
    q = requests.utils.quote(query_str)
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
    return [e.title for e in feedparser.parse(url).entries[:limit]]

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
                    "home_info": get_basket_news(f'"{h_name}" {kw}', limit=4),
                    "away": a_name,
                    "away_rec": rec_map.get(a_name, "Ultime gare EL n.d."),
                    "away_info": get_basket_news(f'"{a_name}" {kw}', limit=4),
                })
        except Exception:
            pass
    return games
def get_cba_acb_lba_digest():
    sections = []
    feeds = [
        ("CBA Cina (gare ore 12:35 IT)", "CBA China basketball schedule OR preview OR injury today", "en", "US", "US:en"),
        ("Liga ACB Spagna", "Liga Endesa ACB jornada previas lesionados hoy", "es", "ES", "ES:es"),
        ("LBA Serie A Italia", "LBA Serie A basket giornata infortuni oggi", "it", "IT", "IT:it"),
    ]
    for label, q, hl, gl, ceid in feeds:
        items = get_basket_news(q, hl=hl, gl=gl, ceid=ceid, limit=6)
        if items:
            sections.append(f"=== {label} ===\n" + "\n".join(f"- {t}" for t in items))
    return "\n\n".join(sections)

def analyze_basket(raw_text):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo senior di basket. Oggi e {TODAY_STR}.\n"
        "Analizza SOLO i dati reali forniti qui sotto (non inventare partite, punteggi o infortuni assenti).\n\n"
        "Restituisci HTML pulito per email (no markdown) diviso in due parti:\n"
        "1) TABELLA UFFICIALE EUROLEGA & EUROCUP (se ci sono gare oggi) con bordi leggeri e colonne:\n"
        "   Competizione & Ora | Match | Ultime 4 Gare & Forma | Assenti / News Chiave | Livello Rischio | Lettura Tecnica (Esito & Punti O/U).\n"
        "   Colora la cella 'Livello Rischio': BASSO (sfondo #d4edda, testo #155724), MEDIO (sfondo #fff3cd, testo #856404), ALTO (sfondo #f8d7da, testo #721c24).\n"
        "2) SEZIONE APPROFONDIMENTO CBA CINA (12:35 IT), LIGA ACB SPAGNA & LBA ITALIA:\n"
        "   Sintetizza in italiano le notizie reali raccolte oggi su gare in programma, assenze chiave e spunti tecnici.\n\n" + raw_text
    )
    return client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
    ).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Basket Euro-Cina (Eurolega, EuroCup, CBA, ACB, LBA) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    eu_games = get_euroleague_and_eurocup()
    digest = get_cba_acb_lba_digest()
    if not eu_games and not digest:
        send_email(f"<p>Nessuna partita o aggiornamento trovato per oggi ({TODAY_STR}).</p>")
        return

    blocks = []
    for g in eu_games:
        blocks.append(
            f"[{g['league']}] {g['home']} vs {g['away']} ({g['time_it']}) | "
            f"Casa {g['home']}: {g['home_rec']} (News: {'; '.join(g['home_info']) or 'nessuna'}) | "
            f"Trasferta {g['away']}: {g['away_rec']} (News: {'; '.join(g['away_info']) or 'nessuna'})"
        )
    if digest:
        blocks.append(digest)

    footer = f"<hr><small>Partite ufficiali Eurolega/EuroCup lette oggi: {len(eu_games)} | Feed stampa CBA/ACB/LBA attivi</small>"
    send_email(analyze_basket("\n".join(blocks)) + footer)

if __name__ == "__main__":
    main()
