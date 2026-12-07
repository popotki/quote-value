#!/usr/bin/env python3
"""Scarica le quote Serie A da OddsPapi e calcola il valore di Lottomatica
rispetto alla linea di Pinnacle (margine tolto). Solo libreria standard.

Uso:  ODDSPAPI_KEY=... python fetch_odds.py
Prova senza rete:  python fetch_odds.py --selftest
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://api.oddspapi.io/v4"
SPORT_ID = 10          # calcio
TOURNAMENT_ID = 23     # Serie A
SOFT = "lottomatica.it"
SHARP = "pinnacle"

# (marketId, [(outcomeId, etichetta mercato, etichetta esito), ...])
MARKETS = [
    (101, [(101, "1X2", "1"), (102, "1X2", "X"), (103, "1X2", "2")]),
    (1012, [(1012, "Over/Under 1.5", "Over 1.5"), (1013, "Over/Under 1.5", "Under 1.5")]),
    (1010, [(1010, "Over/Under 2.5", "Over 2.5"), (1011, "Over/Under 2.5", "Under 2.5")]),
    (1014, [(1014, "Over/Under 3.5", "Over 3.5"), (1015, "Over/Under 3.5", "Under 3.5")]),
    (104, [(104, "Gol/NoGol", "Gol"), (105, "Gol/NoGol", "NoGol")]),
]

MIN_EDGE = 0.02        # nel file salviamo da +2%: il filtro fine lo fa la pagina
KELLY_FRACTION = 0.25
MAX_STAKE = 0.02       # tetto 2% del budget
RESERVE = 10           # richieste lasciate di scorta nel mese


def log(msg):
    print(msg, file=sys.stderr)


def http_get(path, params, key, tries=3):
    q = dict(params)
    q["apiKey"] = key
    url = f"{BASE}{path}?{urllib.parse.urlencode(q)}"
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:500]
            if e.code == 429 and attempt < tries - 1:
                try:
                    wait = json.loads(body)["error"]["retryMs"] / 1000.0
                except Exception:
                    wait = 2.0
                log(f"429 su {path}, attendo {wait:.1f}s")
                time.sleep(max(wait, 1.0))
                continue
            raise SystemExit(f"Errore HTTP {e.code} su {path}: {body}")
    raise SystemExit(f"Troppi tentativi su {path}")


def find_key(obj, name):
    """Cerca ricorsivamente una chiave nel JSON (la struttura esatta non e' nota)."""
    if isinstance(obj, dict):
        if name in obj and isinstance(obj[name], (int, float)):
            return obj[name]
        for v in obj.values():
            r = find_key(v, name)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, name)
            if r is not None:
                return r
    return None


def as_list(resp):
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        for k in ("data", "fixtures", "results"):
            if isinstance(resp.get(k), list):
                return resp[k]
    return []


def price(book, market_id, outcome_id):
    try:
        o = book["markets"][str(market_id)]["outcomes"][str(outcome_id)]["players"]["0"]
        if o.get("active") is False:
            return None
        p = float(o["price"])
        return p if p > 1.0 else None
    except (KeyError, TypeError, ValueError):
        return None


def fair_probs(prices):
    inv = [1.0 / p for p in prices]
    tot = sum(inv)
    return [i / tot for i in inv], tot - 1.0


def risk_label(p):
    if p >= 0.60:
        return "basso"
    if p >= 0.35:
        return "medio"
    return "alto"


def stake_pct(p, odds):
    edge = p * odds - 1.0
    if edge <= 0:
        return 0.0
    kelly = edge / (odds - 1.0)
    return round(min(kelly * KELLY_FRACTION, MAX_STAKE) * 100, 2)


def analyse(fixture, soft_book, sharp_book):
    out = []
    for market_id, outcomes in MARKETS:
        sharp = [price(sharp_book, market_id, oid) for oid, _, _ in outcomes]
        soft = [price(soft_book, market_id, oid) for oid, _, _ in outcomes]
        if any(p is None for p in sharp) or any(p is None for p in soft):
            continue
        probs, margin = fair_probs(sharp)
        for (oid, mkt, label), p, sp, so in zip(outcomes, probs, sharp, soft):
            edge = p * so - 1.0
            if edge < MIN_EDGE:
                continue
            out.append({
                "fixtureId": fixture["id"],
                "partita": fixture["name"],
                "inizio": fixture["start"],
                "mercato": mkt,
                "esito": label,
                "quota": round(so, 2),
                "quotaPinnacle": round(sp, 2),
                "probReale": round(p, 4),
                "quotaEqua": round(1.0 / p, 2),
                "valore": round(edge, 4),
                "marginePinnacle": round(margin, 4),
                "rischio": risk_label(p),
                "puntataPct": stake_pct(p, so),
            })
    return out


def diagnostic(fixture, soft_book, sharp_book):
    """Riepilogo per verificare a occhio che le quote siano lette bene."""
    compared = 0
    for market_id, outcomes in MARKETS:
        ok = all(price(soft_book, market_id, o) and price(sharp_book, market_id, o) for o, _, _ in outcomes)
        compared += 1 if ok else 0
    trio = [101, 102, 103]
    return {
        "partita": fixture["name"],
        "inizio": fixture["start"],
        "mercatiConfrontati": compared,
        "lottomatica1X2": [price(soft_book, 101, o) for o in trio],
        "pinnacle1X2": [price(sharp_book, 101, o) for o in trio],
        "lottomaticaOver25": [price(soft_book, 1010, o) for o in (1010, 1011)],
        "pinnacleOver25": [price(sharp_book, 1010, o) for o in (1010, 1011)],
        "mercatiLottomatica": len((soft_book.get("markets") or {})),
        "mercatiPinnacle": len((sharp_book.get("markets") or {})),
    }


def fixture_info(f):
    fid = f.get("fixtureId") or f.get("id")
    home = f.get("participant1Name") or f.get("homeName") or "?"
    away = f.get("participant2Name") or f.get("awayName") or "?"
    return {"id": fid, "name": f"{home} - {away}", "start": f.get("startTime")}


def selftest():
    # Numeri d'esempio discussi: Pinnacle 2.00/3.50/4.00, Lottomatica 2.10/3.40/4.40
    # Over 1.5: Pinnacle 1.33/3.60 (equa ~1.33), Lottomatica 1.38
    def book(m):
        return {"markets": {str(mid): {"outcomes": {str(o): {"players": {"0": {"price": p, "active": True}}}
                                                      for o, p in outs.items()}} for mid, outs in m.items()}}
    sharp = book({101: {101: 2.00, 102: 3.50, 103: 4.00}, 1012: {1012: 1.33, 1013: 3.95}})
    soft = book({101: {101: 2.10, 102: 3.40, 103: 4.40}, 1012: {1012: 1.38, 1013: 3.60}})
    fx = {"id": 1, "name": "Inter - Verona", "start": "2026-12-12T19:45:00Z"}
    res = analyse(fx, soft, sharp)
    by = {(r["mercato"], r["esito"]): r for r in res}
    two = by[("1X2", "2")]
    assert abs(two["valore"] - 0.0621) < 0.001, two
    assert abs(two["probReale"] - 0.2414) < 0.001, two
    assert two["rischio"] == "alto"
    assert abs(two["marginePinnacle"] - 0.0357) < 0.001, two
    over = by[("Over/Under 1.5", "Over 1.5")]
    assert over["rischio"] == "basso" and over["valore"] > 0.02, over
    assert over["puntataPct"] <= MAX_STAKE * 100 + 1e-9
    # esito senza valore non deve comparire
    assert ("1X2", "X") not in by
    # chiavi mancanti: nessun errore
    assert analyse(fx, soft, {"markets": {}}) == []
    print("selftest OK:")
    for r in res:
        print(f"  {r['partita']} {r['mercato']} {r['esito']} @ {r['quota']} "
              f"valore {r['valore']*100:+.1f}% rischio {r['rischio']} puntata {r['puntataPct']}%")


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    key = os.environ.get("ODDSPAPI_KEY", "").strip()
    if not key:
        raise SystemExit("Manca il segreto ODDSPAPI_KEY")
    max_fixtures = int(os.environ.get("MAX_FIXTURES") or 10)
    days = int(os.environ.get("DAYS_AHEAD") or 5)

    acc = http_get("/account", {}, key)
    limit = find_key(acc, "request_limit")
    used = find_key(acc, "request_count")
    log(f"Quota prima: {used}/{limit}")
    if limit is not None and used is not None and limit - used < 3 + RESERVE:
        raise SystemExit(f"Quota quasi esaurita ({used}/{limit}): mi fermo senza chiamare l'API")

    now = datetime.now(timezone.utc)
    frm = now.strftime("%Y-%m-%d")
    to = (now + timedelta(days=days)).strftime("%Y-%m-%d")
    fixtures = as_list(http_get("/fixtures", {"sportId": SPORT_ID, "tournamentId": TOURNAMENT_ID,
                                              "from": frm, "to": to}, key))
    infos = [fixture_info(f) for f in fixtures if (f.get("fixtureId") or f.get("id"))]
    infos.sort(key=lambda x: x["start"] or "")
    log(f"Partite trovate: {len(infos)}")

    if limit is not None and used is not None:
        room = limit - used - 1 - RESERVE
        max_fixtures = max(0, min(max_fixtures, room))
    infos = infos[:max_fixtures]

    signals, checked, missing, controlli = [], 0, [], []
    for fx in infos:
        time.sleep(1.2)  # il limite di velocita' per endpoint conta anche le chiamate respinte
        resp = http_get("/odds", {"fixtureId": fx["id"]}, key)
        books = (resp.get("bookmakerOdds") if isinstance(resp, dict) else None) or {}
        if not books and isinstance(resp, dict) and isinstance(resp.get("data"), dict):
            books = resp["data"].get("bookmakerOdds") or {}
        soft, sharp = books.get(SOFT), books.get(SHARP)
        if not soft or not sharp:
            missing.append(fx["name"])
            continue
        checked += 1
        signals.extend(analyse(fx, soft, sharp))
        controlli.append(diagnostic(fx, soft, sharp))

    signals.sort(key=lambda s: s["valore"], reverse=True)
    acc2 = http_get("/account", {}, key)
    out = {
        "generatoIl": now.isoformat(timespec="seconds"),
        "partiteControllate": checked,
        "partiteSenzaQuote": missing,
        "quota": {"usate": find_key(acc2, "request_count"), "limite": find_key(acc2, "request_limit")},
        "controlli": controlli,
        "segnali": signals,
    }
    os.makedirs("docs", exist_ok=True)
    with open("docs/data.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    log(f"Scritti {len(signals)} segnali, quota ora {out['quota']}")


if __name__ == "__main__":
    main()
