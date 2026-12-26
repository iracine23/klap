#!/usr/bin/env python3
"""Mise à jour continue de Klap : toute la France, jusqu'à la dernière date publiée par chaque cinéma.

- Va doucement (une requête à la fois) et ralentit quand AlloCiné répond « trop de requêtes ».
- Reprend où elle s'est arrêtée (etat.json) après une veille, une coupure ou un redémarrage.
- Ordre : Bretagne et Nantes, puis Paris et les grandes villes, puis le reste de la France.
Usage : python3 maj.py            (salles à rafraîchir, avec publications)
        python3 maj.py --liste    (refait d'abord la liste des cinémas)
        python3 maj.py --bilan    (couverture actuelle, sans rien télécharger)
"""
import collections, datetime, json, os, re, subprocess, sys, time, urllib.error, urllib.request
import build_cinemas as bc
import fetch_seances as fs

TIER0 = {"22", "29", "35", "56", "44"}
TIER1 = {"75", "92", "93", "94", "69", "13", "31", "59", "33", "34", "67", "06"}
NOMS = {0: "Bretagne et Nantes", 1: "Paris et grandes villes", 2: "reste de la France"}
HORIZON = 60                    # jours, au maximum ; en pratique on s'arrête à la dernière date publiée
AGE_MAX = {0: 20, 1: 24, 2: 72}  # heures avant de rafraîchir une salle
PUBLIER_TOUTES_LES = 100 * 60   # Cloudflare gratuit : 500 publications par mois
PACE = [2.0]                    # secondes entre deux requêtes AlloCiné
_last = [0.0]


def log(*a):
    print(datetime.datetime.now().strftime("%d/%m %Hh%M"), *a, flush=True)


def get(url):
    """Une requête AlloCiné, au rythme PACE. 429 : pause (Retry-After, sinon 5 à 30 min) et rythme ralenti."""
    fails, blocked = 0, 0
    while True:
        time.sleep(max(0, _last[0] + PACE[0] - time.time()))
        _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=fs.UA), timeout=30) as r:
                body = r.read().decode("utf-8")
            PACE[0] = max(2.0, PACE[0] * 0.999)
            return body
        except urllib.error.HTTPError as e:
            if e.code == 429:
                blocked += 1
                PACE[0] = min(8.0, PACE[0] * 1.3)
                ra = e.headers.get("Retry-After") or ""
                wait = int(ra) if ra.isdigit() else min(1800, 300 * blocked)
                log(f"AlloCiné demande de ralentir : pause {wait // 60} min, puis 1 requête toutes les {PACE[0]:.1f} s")
                time.sleep(wait)
                continue
            fails += 1
            if e.code == 404 or fails >= 4:
                raise
        except Exception:
            fails += 1
            if fails >= 6:
                raise
        time.sleep(10 * fails)


def load(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save(p, obj):
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(p + ".tmp", p)


def cp_of(addr):
    m = re.findall(r"\b(\d{5})\b", addr or "")
    return m[-1] if m else ""


def tier(c):
    p = (c.get("cp") or "")[:2]
    return 0 if p in TIER0 else 1 if (p in TIER1 or c["dep"] == "paris") else 2


# ---------------------------------------------------------------- liste des cinémas
def refaire_liste():
    bc.get_allocine = get
    ban_get = bc.get
    raw = load("salles.json", {})   # {département: [salles]} : reprise possible
    bc.get = get
    try:
        deps = raw.get("_deps") or bc.departments()
        raw["_deps"] = deps
        for did, kind in [(d[0], "departement") for d in deps] + [("paris", "ville")]:
            if did in raw:
                continue
            raw[did] = bc.theaters_of(bc.PARIS[0] if did == "paris" else did, kind)
            save("salles.json", raw)
            if len(raw) % 15 == 0:
                log(f"liste : {len(raw) - 1}/{len(deps) + 1} départements")
    finally:
        bc.get = ban_get
    known = {c["id"]: c for c in load("cinemas.json", [])}
    out, missing, seen = [], [], set()
    for did, ts in raw.items():
        if did == "_deps":
            continue
        for t in ts:
            if t["id"] in seen:
                continue
            seen.add(t["id"])
            k = known.get(t["id"])
            g = {x: k[x] for x in ("lat", "lng", "town", "cp")} if k else bc.geocode(t["address"])
            if not k:
                time.sleep(0.1)
            if not g:
                missing.append(f"{t['name']} ({t['address']})")
                continue
            out.append({"id": t["id"], "name": t["name"], "addr": t["address"], "town": g["town"],
                        "cp": cp_of(t["address"]) or g["cp"], "dep": did, "lat": g["lat"], "lng": g["lng"]})
    log(f"liste : {len(seen)} salles, {len(out)} placées, {len(missing)} sans position", missing[:5])
    if len(missing) > 0.03 * len(seen):
        raise SystemExit("Trop de salles sans position : liste non remplacée")
    save("cinemas.json", sorted(out, key=lambda c: (c["dep"], c["name"])))
    os.remove("salles.json")


# ---------------------------------------------------------------- séances
def jour(cid, d):
    out, page, total, nxt = [], 1, 1, None
    while page <= total:
        j = json.loads(get(f"https://www.allocine.fr/_/showtimes/theater-{cid}/d-{d}/p-{page}/"))
        nxt = nxt or j.get("nextDate")
        total = (j.get("pagination") or {}).get("totalPages") or 1
        for r in j.get("results") or []:
            m = r.get("movie")
            ss = []
            for lst in (r.get("showtimes") or {}).values():
                for s in lst:
                    fx = [x for x in (s.get("projection") or []) if x != "DIGITAL"]
                    fx += (s.get("experience") or []) + (s.get("sound") or [])
                    e = {"h": s["startsAt"][11:16], "v": "VO" if s.get("diffusionVersion") == "ORIGINAL" else "VF"}
                    if fx:
                        e["fx"] = fx
                    ss.append(e)
            if m and ss:
                out.append((str(m["internalId"]), m, sorted(ss, key=lambda x: x["h"])))
        page += 1
    return out, (str(nxt)[:10] if nxt else None)


def salle(cid):
    """Tous les jours publiés. Un jour vide indique la prochaine date (nextDate) : on y saute, sinon c'est fini."""
    d = datetime.date.today()
    fin = d + datetime.timedelta(HORIZON)
    sched, movies = {}, {}
    while d <= fin:
        rows, nxt = jour(cid, d.isoformat())
        if rows:
            sched[d.isoformat()] = {mid: ss for mid, _, ss in rows}
            for mid, m, _ in rows:
                movies.setdefault(mid, fs.movie_info(m))
            d += datetime.timedelta(1)
        elif nxt and nxt > d.isoformat():
            d = datetime.date.fromisoformat(nxt)
        else:
            break
    return sched, movies


def ecrire(recus):
    """Fusionne les salles reçues dans data/<dep>.json et retire les jours passés."""
    today = datetime.date.today().isoformat()
    now = datetime.datetime.now().isoformat(timespec="minutes")
    par_dep = collections.defaultdict(dict)
    for c, sched, movies in recus:
        par_dep[c["dep"]][c["id"]] = (sched, movies)
    for dep, salles in par_dep.items():
        p = f"data/{dep}.json"
        d = load(p, {"cinemas": {}, "movies": {}})
        for cid, (sched, movies) in salles.items():
            d["cinemas"][cid] = sched
            d["ok"] = sorted(set(d.get("ok", [])) | {cid})   # salles vérifiées, même sans séance
            d["movies"].update(movies)
        d["cinemas"] = {k: {j: v for j, v in s.items() if j >= today} for k, s in d["cinemas"].items()}
        d["cinemas"] = {k: s for k, s in d["cinemas"].items() if s}
        used = {m for s in d["cinemas"].values() for v in s.values() for m in v}
        d["movies"] = {k: v for k, v in d["movies"].items() if k in used}
        d["days"] = sorted({j for s in d["cinemas"].values() for j in s})
        d["updated"] = now
        save(p, d)


def publier():
    fs.build_index()
    for essai in range(3):
        r = subprocess.run(["bash", "publier.sh", "--publier-seulement"], capture_output=True, text=True)
        if r.returncode == 0:
            log(r.stdout.strip().splitlines()[-1])
            return True
        log("publication ratée :", (r.stderr or r.stdout).strip()[-200:])
        time.sleep(60)
    return False


def bilan():
    today = datetime.date.today().isoformat()
    etat, data = load("etat.json", {}), {}
    n = collections.defaultdict(lambda: [0, 0, 0, 0, ""])
    for c in load("cinemas.json", []):
        s = data.setdefault(c["dep"], load(f"data/{c['dep']}.json", {"cinemas": {}}))["cinemas"].get(c["id"], {})
        r = n[tier(c)]
        r[0] += 1
        r[1] += c["id"] in etat
        r[2] += any(d >= today for d in s)
        r[3] += sum(len(x) for d, v in s.items() if d >= today for x in v.values())
        r[4] = max([r[4]] + list(s))
    for t in sorted(n):
        print(f"{NOMS[t]} : {n[t][0]} salles, {n[t][1]} vérifiées, {n[t][2]} avec séances, {n[t][3]} séances, jusqu'au {n[t][4]}")


def main():
    if "--bilan" in sys.argv:
        return bilan()
    os.makedirs("data", exist_ok=True)
    if "--liste" in sys.argv or os.path.exists("salles.json"):
        refaire_liste()
    cinemas, etat = load("cinemas.json", []), load("etat.json", {})
    h = lambda c: (time.time() - etat.get(c["id"], 0)) / 3600
    todo = sorted((c for c in cinemas if h(c) > AGE_MAX[tier(c)]), key=lambda c: (tier(c), etat.get(c["id"], 0)))
    if not todo:
        return log("tout est à jour")
    log(f"{len(todo)} salles à mettre à jour sur {len(cinemas)}")
    recus, dernier_pub, rates, suite = [], time.time(), 0, 0

    def vider():
        ecrire(recus)
        for c, _, _ in recus:
            etat[c["id"]] = time.time()
        save("etat.json", etat)
        recus.clear()

    for i, c in enumerate(todo, 1):
        try:
            recus.append((c, *salle(c["id"])))
            suite = 0
        except Exception as e:
            rates += 1
            suite += 1
            log("salle ratée :", c["name"], repr(e)[:80])
            if suite >= 8:
                log("connexion perdue : je reprendrai plus tard")
                break
        fin_tier = i == len(todo) or tier(todo[i]) != tier(c)
        if len(recus) >= 20 or fin_tier:
            vider()
        if i % 100 == 0:
            log(f"{i}/{len(todo)} salles ({NOMS[tier(c)]})")
        if fin_tier or time.time() - dernier_pub > PUBLIER_TOUTES_LES:
            if fin_tier:
                log(f"{NOMS[tier(c)]} : terminé")
            if publier():
                dernier_pub = time.time()
    if recus:
        vider()
        publier()
    log(f"fini, {rates} salles ratées")


if __name__ == "__main__":
    main()
