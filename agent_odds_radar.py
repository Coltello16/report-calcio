import json
import os
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import anthropic

ODDS_API_KEY = os.environ["ODDS_API_KEY"].strip()
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"].strip()
GMAIL_USER = os.environ["GMAIL_USER"].strip()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()

TZ_ROME = timezone(timedelta(hours=1))
NOW_ROME = datetime.now(TZ_ROME)
TODAY_STR = NOW_ROME.strftime("%Y-%m-%d")
HOUR_NOW = NOW_ROME.strftime("%H:%M")
SNAPSHOT_FILE = f"odds_snap_{TODAY_STR}.json"

SPORTS_KEYS = {
    "soccer_italy_serie_a": "Serie A (Italia)",
    "soccer_epl": "Premier League (Inghilterra)",
    "soccer_spain_la_liga": "La Liga (Spagna)",
    "soccer_germany_bundesliga": "Bundesliga (Germania)",
}

ODDS_HOST = "api.the-odds-" + "api." + "com/v4/sports"
REMAINING_CREDITS = "n.d."

def fetch_all_odds():
    global REMAINING_CREDITS
    matches = []
    for skey, sname in SPORTS_KEYS.items():
        try:
            url = f"https://{ODDS_HOST}/{skey}/odds"
            params = {
                "apiKey": ODDS_API_KEY,
                "regions": "eu",
                "markets": "h2h,totals",
                "oddsFormat": "decimal",
            }
            r = requests.get(url, params=params, timeout=20)
            if "x-requests-remaining" in r.headers:
                REMAINING_CREDITS = r.headers["x-requests-remaining"]
            if r.status_code != 200:
                continue
            for ev in r.json():
                commence_utc = ev.get("commence_time", "")
                if not commence_utc:
                    continue
                dt_rome = datetime.fromisoformat(commence_utc.replace("Z", "+00:00")).astimezone(TZ_ROME)
                if dt_rome.strftime("%Y-%m-%d") != TODAY_STR:
                    continue
                if dt_rome < NOW_ROME - timedelta(minutes=10):
                    continue
                bks = ev.get("bookmakers", [])
                if not bks:
                    continue
                pinnacle = next((b for b in bks if b.get("key") == "pinnacle"), None)
                others = [b for b in bks if b.get("key") != "pinnacle"]
                ref_bk = pinnacle or bks[0]

                h2h_ref, tot_ref = {}, {}
                for m in ref_bk.get("markets", []):
                    if m["key"] == "h2h":
                        h2h_ref = {o["name"]: o["price"] for o in m.get("outcomes", [])}
                    elif m["key"] == "totals":
                        tot_ref = {f"{o['name']} {o.get('point','')}": o["price"] for o in m.get("outcomes", [])}

                best_soft = {}
                for b in others:
                    for m in b.get("markets", []):
                        if m["key"] == "h2h":
                            for o in m.get("outcomes", []):
                                cur = best_soft.get(o["name"], (0, ""))
                                if o["price"] > cur[0]:
                                    best_soft[o["name"]] = (o["price"], b["title"])

                matches.append({
                    "id": ev["id"],
                    "league": sname,
                    "time_it": dt_rome.strftime("%H:%M"),
                    "home": ev["home_team"],
                    "away": ev["away_team"],
                    "ref_name": ref_bk["title"],
                    "h2h_ref": h2h_ref,
                    "tot_ref": tot_ref,
                    "best_soft": best_soft,
                })
        except Exception:
            pass
    return matches
def load_previous_snapshot():
    if os.path.exists(SNAPSHOT_FILE):
        try:
            with open(SNAPSHOT_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_snapshot(matches):
    snap = {m["id"]: {"time": HOUR_NOW, "h2h": m["h2h_ref"], "tot": m["tot_ref"]} for m in matches}
    with open(SNAPSHOT_FILE, "w", encoding="utf-8") as f:
        json.dump(snap, f)

def build_radar_report(matches, prev_snap):
    alerts = []
    for m in matches:
        mid = m["id"]
        prev = prev_snap.get(mid, {})
        prev_h2h = prev.get("h2h", {})
        prev_time = prev.get("time", "")

        drops = []
        for outcome, cur_odd in m["h2h_ref"].items():
            old_odd = prev_h2h.get(outcome)
            if old_odd and old_odd > cur_odd:
                pct = ((old_odd - cur_odd) / old_odd) * 100
                if pct >= 5.0:
                    drops.append(f"{outcome}: {old_odd} -> {cur_odd} (-{pct:.1f}% dalle {prev_time})")

        discrepancies = []
        for outcome, sharp_odd in m["h2h_ref"].items():
            soft_odd, soft_bk = m["best_soft"].get(outcome, (0, ""))
            if soft_odd and sharp_odd and soft_odd > sharp_odd * 1.05:
                edge = ((soft_odd / sharp_odd) - 1) * 100
                discrepancies.append(f"{outcome}: Sharp({m['ref_name']}) @{sharp_odd} vs {soft_bk} @{soft_odd} (+{edge:.1f}% valore)")

        alerts.append(
            f"=== [{m['league']}] {m['home']} vs {m['away']} (Ore {m['time_it']} IT) ===\n"
            f"Quote {m['ref_name']} attuali ({HOUR_NOW}): {m['h2h_ref']} | Gol U/O: {m['tot_ref']}\n"
            f"Crolli quota rilevati: {', '.join(drops) if drops else 'Nessun crollo >=5% rispetto al controllo precedente'}\n"
            f"Discrepanze Sharp vs Bookmaker: {', '.join(discrepancies) if discrepancies else 'Quote allineate'}\n"
        )
    return "\n".join(alerts)

def analyze_radar_with_claude(raw_radar):
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = (
        f"Sei un analista quantitativo esperto di mercati delle quote (Dropping Odds e confronto Pinnacle Sharp vs Bookmaker). Ora attuale: {HOUR_NOW} IT ({TODAY_STR}).\n"
        "Analizza SOLO i dati numerici reali forniti sotto.\n"
        "Evidenzia in modo chiaro:\n"
        "1) Eventuali CROLLI DI QUOTA (Dropping Odds) reali rispetto al controllo precedente.\n"
        "2) Eventuali DISCREPANZE DI VALORE (+EV) dove un bookmaker offre una quota sensibilmente piu alta rispetto al riferimento Sharp (Pinnacle).\n"
        "3) Se tutte le quote sono piatte e allineate, scrivilo chiaramente ('NESSUN MOVIMENTO ANOMALO — MERCATO PIATTO').\n\n"
        "Restituisci HTML pulito per email (no markdown) con una tabella chiara: Ora & Lega | Partita | Quote Attuali | Movimento / Discrepanza Rilevata | Segnale Operativo.\n\n" + raw_radar
    )
    return client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
    ).content[0].text

def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Radar Quote & Dropping Odds ({HOUR_NOW} IT) - {TODAY_STR}"
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_USER
    msg.attach(MIMEText(html_body, "html"))
    smtp_host = "smtp." + "gmail." + "com"
    with smtplib.SMTP_SSL(smtp_host, 465) as s:
        s.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        s.sendmail(GMAIL_USER, GMAIL_USER, msg.as_string())

def main():
    matches = fetch_all_odds()
    if not matches:
        send_email(f"<p>Radar Quote ({HOUR_NOW} IT): nessuna partita attiva oggi ({TODAY_STR}) tra Serie A, Premier League, La Liga e Bundesliga.</p>")
        return
    prev_snap = load_previous_snapshot()
    if not prev_snap:
        save_snapshot(matches)
    radar_text = build_radar_report(matches, prev_snap)
    html_out = analyze_radar_with_claude(radar_text)
    footer = f"<hr><small>Controllo ore {HOUR_NOW} IT | Crediti The Odds API residui questo mese: {REMAINING_CREDITS}/500</small>"
    send_email(html_out + footer)

if __name__ == "__main__":
    main()
