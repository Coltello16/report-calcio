import os
import smtplib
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
YESTERDAY_ESPN = (NOW_ROME - timedelta(days=1)).strftime("%Y%m%d")
TODAY_STR = NOW_ROME.strftime("%Y-%m-%d")

HEADERS = {"User-Agent": "Mozilla/5.0"}
ESPN_HOST = "si" + "te.api." + "espn." + "com"
ESPN_BASKET = f"https://{ESPN_HOST}/apis/site/v2/sports/basketball"

LEAGUES_BASKET = {
    "nba": {"name": "NBA (USA)", "hl": "en", "gl": "US", "ceid": "US:en", "kw": "NBA injury report OR lineup"},
    "euroleague": {"name": "Eurolega (Europa)", "hl": "en", "gl": "US", "ceid": "US:en", "kw": "EuroLeague injury OR roster OR out"},
    "eurocup": {"name": "EuroCup (Europa)", "hl": "en", "gl": "US", "ceid": "US:en", "kw": "EuroCup basketball injury OR roster"},
    "ita.1": {"name": "LBA Serie A (Italia)", "hl": "it", "gl": "IT", "ceid": "IT:it", "kw": "basket infortuni OR assenti OR quintetto"},
}

def get_yesterday_teams(league_slug):
    played = set()
    try:
        data = requests.get(f"{ESPN_BASKET}/{league_slug}/scoreboard?dates={YESTERDAY_ESPN}", headers=HEADERS, timeout=20).json()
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
        data = requests.get(f"{ESPN_BASKET}/nba/teams/{team_id}/injuries", headers=HEADERS, timeout=15).json()
        for item in data.get("injuries", [])[:6]:
            ath = item.get("athlete", {}).get("displayName", "N/D")
            status = item.get("status", "")
            names.append(f"{ath} ({status})" if status else ath)
    except Exception:
        pass
    return names

def get_basket_news(team_name, cfg):
    q = requests.utils.quote(f'"{team_name}" {cfg["kw"]}')
    url = "https://news." + "google." + f"com/rss/search?q={q}&hl={cfg['hl']}&gl={cfg['gl']}&ceid={cfg['ceid']}"
    return [e.title for e in feedparser.parse(url).entries[:4]]
def get_all_basket_games():
    all_games = []
    for slug, cfg in LEAGUES_BASKET.items():
        b2b_teams = get_yesterday_teams(slug)
        try:
            data = requests.get(f"{ESPN_BASKET}/{slug}/scoreboard?dates={TODAY_ESPN}", headers=HEADERS, timeout=20).json()
            for ev in data.get("events", []):
                comp = ev.get("competitions", [{}])[0]
                competitors = comp.get("competitors", [])
                if len(competitors) < 2:
                    continue
                home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                hid = str(home["team"]["id"])
                aid = str(away["team"]["id"])
                h_name = home["team"]["displayName"]
                a_name = away["team"]["displayName"]
                odds = comp.get("odds", [{}])
                details = odds[0].get("details", "n.d.") if odds else "n.d."
                ou = odds[0].get("overUnder", "n.d.") if odds else "n.d."
                h_inj = get_nba_injuries(hid) if slug == "nba" else get_basket_news(h_name, cfg)
                a_inj = get_nba_injuries(aid) if slug == "nba" else get_basket_news(a_name, cfg)
                all_games.append({
                    "league": cfg["name"],
                    "time_utc": ev.get("date", "")[11:16],
                    "home": h_name,
                    "home_rec": ", ".join(r.get("summary", "") for r in home.get("records", [])) or "n.d.",
                    "home_b2b": "SI (Giocato ieri)" if hid in b2b_teams else "NO",
                    "home_info": h_inj,
                    "away": a_name,
                    "away_rec": ", ".join(r.get("summary", "") for r in away.get("records", [])) or "n.d.",
                    "away_b2b": "SI (Giocato ieri)" if aid in b2b_teams else "NO",
                    "away_info": a_inj,
                    "details": details,
                    "ou": ou,
                })
        except Exception:
            pass
    return all_games

def analyze_basket(raw_text):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo senior di basket (NBA, Eurolega, EuroCup e LBA Serie A). Valuta le partite del {TODAY_STR} SOLO dai dati reali forniti.\n\n"
        "METODOLOGIA RIGOROSA (SENZA DOPPIO CONTEGGIO):\n"
        "1. Usa la Linea/Handicap e il Totale Punti come RIFERIMENTO BASE del mercato (non sommarli come percentuale separata).\n"
        "2. Cerca lo scostamento reale rispetto a quella linea valutando:\n"
        "   - Per NBA: impatto reale del Back-to-Back (calo difensivo e rotazioni nella 2a notte), peso qualitativo degli assenti (distinguendo stelle/playmaker/centri dalle riserve) e ritmo di gioco.\n"
        "   - Per Eurolega, EuroCup e LBA: fattore campo (trasferte ostiche), rotazioni corte e fatica accumulata tra coppa infrasettimanale e campionato.\n"
        "3. Non inventare quote, infortuni o percentuali certe.\n\n"
        "Restituisci HTML pulito per email (no markdown) con:\n"
        "1) Tabella principale con bordi leggeri e queste 7 colonne:\n"
        "   Competizione & Ora UTC | Match | Riferimento Linea & O/U | Fatica & Fattore Campo | Impatto Assenti Reali | Livello Rischio | Valutazione Tecnica (Esito/Handicap & Over/Under Punti).\n"
        "   Nella colonna 'Livello Rischio', classifica ogni lettura in BASSO, MEDIO o ALTO e colora la cella o il testo in HTML in modo ben visibile:\n"
        "   - BASSO: sfondo verde chiaro (#d4edda) con testo verde scuro (#155724) in grassetto\n"
        "   - MEDIO: sfondo giallo/arancio chiaro (#fff3cd) con testo ambra scuro (#856404) in grassetto\n"
        "   - ALTO: sfondo rosso chiaro (#f8d7da) con testo rosso scuro (#721c24) in grassetto\n"
        "2) Sotto la tabella, evidenzia SOLO le 2-3 partite del giorno in cui fatica o assenze pesanti creano lo squilibrio tecnico piu interessante rispetto alle linee, piu una sintesi sugli infortuni chiave.\n\n" + raw_text
    )
    return client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    ).content[0].text



def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Basket Multi-Lega (NBA, Eurolega, EuroCup, LBA) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    games = get_all_basket_games()
    if not games:
        send_email(f"<p>Nessuna partita trovata per {TODAY_STR} tra NBA, Eurolega, EuroCup e LBA Serie A.</p>")
        return
    blocks = []
    for g in games:
        blocks.append(
            f"=== [{g['league']}] {g['away']} @ {g['home']} ({g['time_utc']} UTC) ===\n"
            f"Linea: {g['details']} | Totale Punti O/U: {g['ou']}\n"
            f"Casa: {g['home']} | Record: {g['home_rec']} | Fatica B2B: {g['home_b2b']} | Info/Assenti: {' // '.join(g['home_info']) or 'nessuno'}\n"
            f"Trasferta: {g['away']} | Record: {g['away_rec']} | Fatica B2B: {g['away_b2b']} | Info/Assenti: {' // '.join(g['away_info']) or 'nessuno'}\n"
        )
    send_email(analyze_basket("\n".join(blocks)))

if __name__ == "__main__":
    main()
