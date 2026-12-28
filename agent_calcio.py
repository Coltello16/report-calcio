import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

TODAY_API = datetime.now(timezone.utc).strftime("%Y%m%d")
TODAY_STR = datetime.now(timezone.utc).strftime("%Y-%m-%d")
HEADERS = {"User-Agent": "Mozilla/5.0"}

LEAGUES_ESPN = {
    "ita.1": {"name": "Serie A (Italia)", "hl": "it", "gl": "IT", "ceid": "IT:it", "kw": "calcio infortuni OR squalificati OR formazione"},
    "eng.1": {"name": "Premier League (Inghilterra)", "hl": "en-GB", "gl": "GB", "ceid": "GB:en", "kw": "football injury OR team news OR lineup"},
    "esp.1": {"name": "La Liga (Spagna)", "hl": "es", "gl": "ES", "ceid": "ES:es", "kw": "futbol lesionados OR bajas OR alineacion"},
    "ger.1": {"name": "Bundesliga (Germania)", "hl": "de", "gl": "DE", "ceid": "DE:de", "kw": "fussball verletzte OR ausfaelle OR aufstellung"},
    "fra.1": {"name": "Ligue 1 (Francia)", "hl": "fr", "gl": "FR", "ceid": "FR:fr", "kw": "football blesses OR absents OR composition"},
    "por.1": {"name": "Primeira Liga (Portogallo)", "hl": "pt-PT", "gl": "PT", "ceid": "PT:pt-150", "kw": "futebol lesoes OR baixas OR onze"},
}

def get_espn_matches():
    matches = []
    host = "si" + "te.api." + "espn." + "com"
    base = "https://" + host + "/apis/site/v2/sports/soccer"
    for code, cfg in LEAGUES_ESPN.items():
        try:
            url = f"{base}/{code}/scoreboard?dates={TODAY_API}"
            data = requests.get(url, headers=HEADERS, timeout=20).json()
            for ev in data.get("events", []):
                comp = ev.get("competitions", [{}])[0]
                competitors = comp.get("competitors", [])
                if len(competitors) < 2:
                    continue
                home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                odds_list = comp.get("odds", [])
                odds_txt = odds_list[0].get("details", "Quote n.d.") if odds_list else "Quote n.d."
                ov_un = odds_list[0].get("overUnder", "n.d.") if odds_list else "n.d."
                matches.append({
                    "league": cfg["name"],
                    "cfg": cfg,
                    "time": ev.get("date", "")[11:16] + " UTC",
                    "status": ev.get("status", {}).get("type", {}).get("description", ""),
                    "home": home["team"]["displayName"],
                    "home_rec": str([r.get("summary") for r in home.get("records", [])]),
                    "home_form": home.get("form", "n.d."),
                    "away": away["team"]["displayName"],
                    "away_rec": str([r.get("summary") for r in away.get("records", [])]),
                    "away_form": away.get("form", "n.d."),
                    "odds": f"Linea mercato: {odds_txt} | Linea Gol U/O: {ov_un}",
                })
        except Exception:
            pass
    return matches

def get_local_news(team_name, cfg):
    q = requests.utils.quote(f"{team_name} {cfg['kw']}")
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={cfg['hl']}&gl={cfg['gl']}&ceid={cfg['ceid']}"
    return [e.title for e in feedparser.parse(url).entries[:5]]
def analyze_with_claude(raw_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo professionista di calcio. Analizza le partite di oggi ({TODAY_STR}) SOLO dai dati reali forniti sotto.\n"
        "REGOLE DI PESO:\n"
        "- 45% Rendimento stagionale puro Casa vs Trasferta e forma recente.\n"
        "- 30% Controllo di Realta tramite le Linee/Quote di Mercato fornite (evita di sopravvalutare allarmismi della stampa).\n"
        "- 25% Assenti/infortuni reali e contesto della stampa locale tradotto in italiano.\n\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "1) Tabella principale con colonne: Orario & Lega | Partita | Linea Mercato & Gol | Rendimento Casa/Fuori | Criticita (0-100) | Lettura Esito, Gol (U/O), Corner & Cartellini.\n"
        "2) Scheda sintetica per ogni partita con numeri Casa/Fuori, impatto infortuni reali e sintesi della stampa locale.\n\n" + raw_data
    )
    return client.messages.create(model="claude-sonnet-4-6", max_tokens=4000, messages=[{"role": "user", "content": prompt}]).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Calcio Multi-Lega (Casa/Fuori + Quote + News) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    matches = get_espn_matches()
    if not matches:
        send_email(f"<p>Nessuna partita in programma oggi ({TODAY_STR}) nei 6 campionati selezionati.</p>")
        return
    blocks = []
    for m in matches:
        hn = get_local_news(m["home"], m["cfg"])
        an = get_local_news(m["away"], m["cfg"])
        blocks.append(
            f"=== {m['league']} | {m['home']} vs {m['away']} ({m['time']} - Stato: {m['status']}) ===\n"
            f"{m['odds']}\n"
            f"Record {m['home']} (Totale/Casa/Fuori): {m['home_rec']} | Forma: {m['home_form']}\n"
            f"Record {m['away']} (Totale/Casa/Fuori): {m['away_rec']} | Forma: {m['away_form']}\n"
            f"Stampa locale {m['home']}: {' // '.join(hn)}\n"
            f"Stampa locale {m['away']}: {' // '.join(an)}\n"
        )
    send_email(analyze_with_claude("\n".join(blocks)))

if __name__ == "__main__":
    main()
