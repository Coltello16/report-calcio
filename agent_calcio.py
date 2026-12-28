import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import feedparser
import anthropic

FOOTBALL_API_KEY = os.environ["FOOTBALL_API_KEY"].strip()
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

# Campionati da monitorare (135 = Serie A, 39 = Premier League, 140 = La Liga, 78 = Bundesliga)
LEAGUES = [135]
SEASON = 2026
TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")

HEADERS_FOOTBALL = {"x-apisports-key": FOOTBALL_API_KEY}
BASE_URL = "https://api-sports.io"


def get_today_fixtures():
    fixtures = []
    for league_id in LEAGUES:
        res = requests.get(
            f"{BASE_URL}/fixtures",
            headers=HEADERS_FOOTBALL,
            params={"date": TODAY, "league": league_id, "season": SEASON},
            timeout=20,
        ).json()
        fixtures.extend(res.get("response", []))
    return fixtures


def get_injuries(fixture_id):
    res = requests.get(
        f"{BASE_URL}/injuries",
        headers=HEADERS_FOOTBALL,
        params={"fixture": fixture_id},
        timeout=20,
    ).json()
    injuries = []
    for item in res.get("response", []):
        player = item["player"]["name"]
        team = item["team"]["name"]
        reason = item["player"].get("reason", "Indisponibile")
        injuries.append(f"{team}: {player} ({reason})")
    return injuries


def get_team_recent_form(team_id):
    res = requests.get(
        f"{BASE_URL}/fixtures",
        headers=HEADERS_FOOTBALL,
        params={"team": team_id, "last": 5},
        timeout=20,
    ).json()
    summary = []
    for f in res.get("response", []):
        comp = f["league"]["name"]
        home = f["teams"]["home"]["name"]
        away = f["teams"]["away"]["name"]
        gh = f["goals"]["home"]
        ga = f["goals"]["away"]
        date = f["fixture"]["date"][:10]
        summary.append(f"{date} [{comp}] {home} {gh}-{ga} {away}")
    return summary


def get_local_news(team_name):
    query = requests.utils.quote(f"{team_name} calcio infortuni OR crisi OR formazione")
    url = f"https://google.com{query}&hl=it&gl=IT&ceid=IT:it"
    feed = feedparser.parse(url)
    headlines = [entry.title for entry in feed.entries[:5]]
    return headlines


def analyze_with_claude(raw_matches_data):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = f"""
Sei un analista sportivo esperto di dati calcistici, gestione rosa e stampa locale.
Analizza le partite di oggi ({TODAY}) basandoti ESCLUSIVAMENTE sui dati reali forniti qui sotto (non inventare infortuni o notizie assenti).

Calcola per ciascuna squadra un **Indice di Criticità (0-100, dove 100 = massima emergenza)** pesando:
- 30% Deficit rosa e infortuni/squalifiche
- 25% Fatica e impegni extra-campionato/coppe ravvicinati
- 20% Fattore campo e andamento recente casa/trasferta
- 15% Problemi interni/societari o spogliatoio
- 10% Clima e sentiment della stampa locale

Restituisci il risultato in **HTML pulito** (senza blocchi markdown ```html) con:
1. Una tabella riassuntiva con colonne: Partita | Criticità Casa (0-100) | Criticità Trasferta (0-100) | Fattore Chiave | Lettura Tecnica dello Sviluppo Gara.
2. Sotto la tabella, un breve elenco puntato con i dettagli più rilevanti su infortuni, stanchezza da coppe e clima stampa locale per ogni match.

DATI RACCOLTI OGGI:
{raw_matches_data}
"""
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2500,
        messages=[{"role": "user", "content": prompt}],
    )
    return message.content[0].text


def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Report Analisi Calcio & Criticità - {TODAY}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP_SSL("https://gmail.com", 465) as server:
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())


def main():
    fixtures = get_today_fixtures()
    if not fixtures:
        send_email(f"<p>Nessuna partita in programma oggi ({TODAY}) nei campionati selezionati.</p>")
        return

    report_input = []
    for f in fixtures:
        fid = f["fixture"]["id"]
        home = f["teams"]["home"]["name"]
        home_id = f["teams"]["home"]["id"]
        away = f["teams"]["away"]["name"]
        away_id = f["teams"]["away"]["id"]
        league = f["league"]["name"]

        injuries = get_injuries(fid)
        home_form = get_team_recent_form(home_id)
        away_form = get_team_recent_form(away_id)
        home_news = get_local_news(home)
        away_news = get_local_news(away)

        block = f"""
=== {league}: {home} vs {away} ===
Infortuni/Indisponibili: {', '.join(injuries) if injuries else 'Nessuno segnalato'}
Ultime 5 gare {home} (incluse coppe): {' | '.join(home_form)}
Ultime 5 gare {away} (incluse coppe): {' | '.join(away_form)}
Stampa locale {home}: {' // '.join(home_news)}
Stampa locale {away}: {' // '.join(away_news)}
"""
        report_input.append(block)

    analysis_html = analyze_with_claude("\n".join(report_input))
    send_email(analysis_html)


if __name__ == "__main__":
    main()
  
