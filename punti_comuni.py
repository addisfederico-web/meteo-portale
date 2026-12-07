"""Punto di riferimento e quota di ogni comune italiano, usati per estrarre le previsioni.

Per ogni comune il punto è, in ordine di preferenza:
  1. il nodo OpenStreetMap del centro abitato che porta il nome del comune (capoluogo comunale);
  2. il centro abitato principale del comune in OpenStreetMap (città, cittadina, paese, il più popolato);
  3. un punto interno al confine comunale Istat (baricentro, se cade dentro il confine).

La quota è quella della casa comunale (Tabella A del D.P.R. 412/1993); se manca, l'altitudine
del centro municipale Istat. Serve a correggere la temperatura del modello, che ha una sua
orografia a circa 2 km di risoluzione.

Fonti (URL sovrascrivibili con variabili d'ambiente):
  COMUNI_URL   elenco comuni Istat (CSV)
  CONFINI_URL  confini comunali Istat (GeoJSON)
  ALTIMETRIA_URL  altimetria comuni Istat (CSV)
  LOCALITA_URL centri abitati OpenStreetMap con codice Istat (CSV)
  QUOTE_URL    quota della casa comunale (CSV)
Le ultime due fonti possono richiedere un token (variabile DATI_TOKEN). Se una fonte non è
raggiungibile, i comuni già presenti in dati/punti_comuni.csv mantengono i valori attuali.
"""

import csv
import json
import io
import os
import re
import sys
import unicodedata
from collections import defaultdict

import requests
from shapely.geometry import shape

BASE_ISTAT = "https://raw.githubusercontent.com/addisfederico-web/istat-portale/main/dati"
COMUNI_URL = os.environ.get("COMUNI_URL", f"{BASE_ISTAT}/comuni/comuni_italiani.csv")
CONFINI_URL = os.environ.get("CONFINI_URL", f"{BASE_ISTAT}/confini/comuni.geojson")
PROVINCE_URL = os.environ.get("PROVINCE_URL", f"{BASE_ISTAT}/confini/province.geojson")
ALTIMETRIA_URL = os.environ.get(
    "ALTIMETRIA_URL", f"{BASE_ISTAT}/geografia/altimetria_comuni_comuni_31_12_2021.csv"
)
LOCALITA_URL = os.environ.get(
    "LOCALITA_URL",
    "https://raw.githubusercontent.com/addisfederico-web/osm-portale/main/dati/localita.csv",
)
QUOTE_URL = os.environ.get(
    "QUOTE_URL",
    "https://raw.githubusercontent.com/addisfederico-web/clima-portale/main/dati/zone_climatiche.csv",
)
USCITA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dati", "punti_comuni.csv")

CAMPI = [
    "codice_istat", "comune", "sigla_provincia", "lat", "lon",
    "altitudine", "origine_punto", "origine_altitudine",
]
RANGO = {"città": 0, "cittadina": 1, "paese": 2, "frazione": 3}


def leggi(fonte, token=False):
    """Testo di un file locale o remoto; None se non disponibile."""
    if os.path.exists(fonte):
        with open(fonte, encoding="utf-8") as f:
            return f.read()
    headers = {}
    if token and os.environ.get("DATI_TOKEN"):
        headers["Authorization"] = f"token {os.environ['DATI_TOKEN']}"
    try:
        r = requests.get(fonte, headers=headers, timeout=120)
        r.raise_for_status()
        r.encoding = "utf-8"
        return r.text
    except requests.RequestException as e:
        print(f"Fonte non disponibile: {fonte} ({e})")
        return None


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def nomi_comune(r):
    nomi = {norm(r["comune_completo"]), norm(r["comune"])}
    if r.get("comune_altra_lingua"):
        nomi.add(norm(r["comune_altra_lingua"]))
    for parte in re.split(r"[/]| - ", r["comune_completo"]):
        if parte.strip():
            nomi.add(norm(parte))
    nomi.discard("")
    return nomi


def punto_osm(r, localita):
    cand = [x for x in localita.get(r["codice_istat"], []) if x["tipo"] in RANGO]
    if not cand:
        return None
    nomi = nomi_comune(r)

    def chiave(x):
        pop = int(x["popolazione"]) if x["popolazione"].isdigit() else -1
        return (RANGO[x["tipo"]], -pop)

    uguali = [x for x in cand if norm(x["nome"]) in nomi]
    if not uguali:
        # es. "Aosta - Aoste": il nome OSM contiene quello del comune
        uguali = [x for x in cand if any(n and n in norm(x["nome"]) for n in nomi)]
    if uguali:
        x = sorted(uguali, key=chiave)[0]
        return float(x["lat"]), float(x["lon"]), "osm_capoluogo"
    principali = [x for x in cand if x["tipo"] != "frazione"]
    if principali:
        x = sorted(principali, key=chiave)[0]
        return float(x["lat"]), float(x["lon"]), "osm_centro_principale"
    return None


def main():
    esistenti = {}
    if os.path.exists(USCITA):
        with open(USCITA, encoding="utf-8") as f:
            esistenti = {r["codice_istat"]: r for r in csv.DictReader(f)}

    testo = leggi(CONFINI_URL)
    if testo is None:
        sys.exit("Confini comunali Istat non disponibili")
    confini, nomi_confini = {}, {}
    for f in json.loads(testo)["features"]:
        p = f["properties"]
        confini[p["PRO_COM_T"]] = shape(f["geometry"])
        nomi_confini[p["PRO_COM_T"]] = (p["COMUNE"], p.get("COMUNE_A") or "")

    # Sigla della provincia dai confini provinciali Istat (stessi codici dei confini comunali).
    sigla_prov = {}
    testo = leggi(PROVINCE_URL)
    if testo:
        for f in json.loads(testo)["features"]:
            sigla_prov[str(f["properties"]["COD_PROV"]).zfill(3)] = f["properties"]["SIGLA"]
    sigle = {cod: sigla_prov[cod[:3]] for cod in confini if cod[:3] in sigla_prov}
    if not sigle:
        testo = leggi(COMUNI_URL)
        if testo:
            for x in csv.DictReader(io.StringIO(testo)):
                sigle[x["codice_istat"]] = x["sigla_provincia"]

    # L'elenco dei comuni è quello dei confini Istat (codici aggiornati).
    comuni = []
    for cod in sorted(confini):
        nome, altra = nomi_confini[cod]
        completo = f"{nome}/{altra}" if altra and altra not in nome else nome
        comuni.append({
            "codice_istat": cod, "comune": nome, "comune_completo": completo,
            "comune_altra_lingua": altra, "sigla_provincia": sigle.get(cod, ""),
        })

    localita = defaultdict(list)
    testo = leggi(LOCALITA_URL, token=True)
    osm_ok = testo is not None
    if osm_ok:
        for x in csv.DictReader(io.StringIO(testo)):
            localita[x["codice_istat"]].append(x)

    # Le tabelle delle quote possono usare codici Istat non più in vigore (es. comuni sardi
    # prima del riordino delle province): per quei codici si cerca il comune per nome.
    def per_codice_o_nome(righe, campo_cod, campo_nome, campo_val):
        per_cod, per_nome = {}, defaultdict(list)
        for x in righe:
            cod, val = x.get(campo_cod, "").zfill(6), (x.get(campo_val) or "").strip()
            if not val:
                continue
            per_cod[cod] = val
            if cod not in confini:
                per_nome[norm(x.get(campo_nome, ""))].append(val)
        out = {}
        for r in comuni:
            cod = r["codice_istat"]
            if cod in per_cod:
                out[cod] = per_cod[cod]
            else:
                cand = per_nome.get(norm(r["comune"]), [])
                if len(cand) == 1:
                    out[cod] = cand[0]
        return out

    testo = leggi(QUOTE_URL, token=True)
    quote_ok = testo is not None
    quote = per_codice_o_nome(
        csv.DictReader(io.StringIO(testo)), "codice_istat", "comune", "altitudine_casa_comunale"
    ) if quote_ok else {}
    for r in comuni:
        if not r["sigla_provincia"]:
            r["sigla_provincia"] = esistenti.get(r["codice_istat"], {}).get("sigla_provincia", "")

    alt_istat = {}
    testo = leggi(ALTIMETRIA_URL)
    if testo:
        righe = testo.splitlines()[1:]  # la prima riga è un titolo
        alt_istat = per_codice_o_nome(csv.DictReader(righe), "PRO_COM", "COMUNE", "ALT CENTR MUN")

    uscita, conteggi = [], defaultdict(int)
    for r in comuni:
        cod = r["codice_istat"]
        vecchio = esistenti.get(cod)
        riga = {"codice_istat": cod, "comune": r["comune_completo"], "sigla_provincia": r["sigla_provincia"]}

        p = punto_osm(r, localita) if osm_ok else None
        if p is None and not osm_ok and vecchio:
            p = (float(vecchio["lat"]), float(vecchio["lon"]), vecchio["origine_punto"])
        if p is None and cod in confini:
            g = confini[cod]
            c = g.centroid if g.contains(g.centroid) else g.representative_point()
            p = (c.y, c.x, "confine_istat")
        if p is None:
            print(f"Nessun punto per {cod} {r['comune_completo']}")
            continue
        riga["lat"], riga["lon"], riga["origine_punto"] = round(p[0], 6), round(p[1], 6), p[2]

        if cod in quote:
            riga["altitudine"], riga["origine_altitudine"] = quote[cod], "casa_comunale"
        elif not quote_ok and vecchio and vecchio["altitudine"]:
            riga["altitudine"], riga["origine_altitudine"] = vecchio["altitudine"], vecchio["origine_altitudine"]
        elif cod in alt_istat:
            riga["altitudine"] = str(round(float(alt_istat[cod])))
            riga["origine_altitudine"] = "centro_municipale_istat"
        else:
            riga["altitudine"], riga["origine_altitudine"] = "", ""

        conteggi[riga["origine_punto"]] += 1
        conteggi["altitudine_" + (riga["origine_altitudine"] or "mancante")] += 1
        uscita.append(riga)

    if len(uscita) < 7000:
        sys.exit(f"Solo {len(uscita)} comuni: elenco sospetto, file non aggiornato")

    os.makedirs(os.path.dirname(USCITA), exist_ok=True)
    with open(USCITA, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPI)
        w.writeheader()
        w.writerows(uscita)
    print(f"{len(uscita)} comuni scritti in {USCITA}")
    for k, v in sorted(conteggi.items()):
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
