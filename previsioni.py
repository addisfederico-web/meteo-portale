"""Previsioni meteo per ogni comune italiano dal modello ICON-2I (open data Agenzia ItaliaMeteo).

Ad ogni corsa del modello (00 e 12 UTC, circa 72 ore di previsione con passo orario):
  1. trova su MeteoHub la corsa più recente completa;
  2. scarica un file GRIB per ogni variabile;
  3. per ogni comune prende il punto di griglia (~2 km) più vicino al centro abitato,
     preferendo i punti di terraferma per i comuni costieri;
  4. corregge temperatura e punto di rugiada per la differenza di quota tra il modello e il comune;
  5. scrive le previsioni orarie e il riepilogo giornaliero (ora italiana).

Uso: python previsioni.py --uscita CARTELLA [--stato-precedente stato.json]
Se la corsa più recente è già stata elaborata (stessa corsa nello stato precedente) non fa nulla.
"""

import argparse
import csv
import gzip
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import requests
from scipy.spatial import cKDTree

import eccodes

BASE_URL = os.environ.get(
    "METEOHUB_URL", "https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS/"
)
ORE_MINIME = int(os.environ.get("ORE_MINIME", "66"))  # una corsa con meno ore è considerata incompleta
CORSE_DA_PROVARE = 4
PUNTI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dati", "punti_comuni.csv")
ROMA = ZoneInfo("Europe/Rome")
GRADIENTE = 0.0065  # °C per metro
MAX_DISLIVELLO = 1500  # oltre questa differenza di quota la correzione non viene estesa

# variabile -> livello preferito nel nome del file (se nella cartella ce n'è più di uno)
VARIABILI = {
    "T_2M": "heightAboveGround-2",
    "TD_2M": "heightAboveGround-2",
    "TOT_PREC": "surface",
    "SNOW_GSP": "surface",
    "SNOW_CON": "surface",
    "CLCT": "surface",
    "U_10M": "heightAboveGround-10",
    "V_10M": "heightAboveGround-10",
    "VMAX_10M": "heightAboveGround-10",
    "WW": "surface",
    "PMSL": "meanSea",
    # dati aggiuntivi (il file è uno solo per cartella)
    "HZEROCL": "",   # zero termico (m)
    "SNOWLMT": "",   # quota neve (m)
    "H_SNOW": "",    # altezza della neve al suolo (m)
    "ASWDIR_S": "",  # radiazione solare diretta al suolo (W/m²)
    "ASWDIFD_S": "", # radiazione solare diffusa al suolo (W/m²)
    "LPI": "",       # indice di potenziale fulmini (J/kg)
    "CAPE_ML": "",   # energia potenziale convettiva (J/kg)
    "CLCL": "",      # nubi basse (%)
    "CLCM": "",      # nubi medie (%)
    "CLCH": "",      # nubi alte (%)
    "T_G": "",       # temperatura della superficie del suolo (K)
}
COSTANTI = {"HSURF": "surface", "FR_LAND": "surface"}

CONDIZIONI = {
    "sereno": "Sereno",
    "poco_nuvoloso": "Poco nuvoloso",
    "nuvoloso": "Nuvoloso",
    "coperto": "Coperto",
    "nebbia": "Nebbia",
    "pioggia_debole": "Pioggia debole",
    "pioggia": "Pioggia",
    "pioggia_forte": "Pioggia forte",
    "rovesci": "Rovesci",
    "neve": "Neve",
    "temporale": "Temporale",
}
CAMPI_ARCHIVIO = [
    "codice_istat", "data", "temperatura_min", "temperatura_max", "precipitazione_mm", "ore_pioggia",
    "neve_cm", "ore_sole", "radiazione_kwh_m2", "nuvolosita_media", "umidita_media", "vento_medio_kmh",
    "raffica_max_kmh", "direzione_vento", "pressione_media_hpa", "zero_termico_min_m",
    "neve_al_suolo_max_cm", "codice_condizione",
]
SETTORI = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]

sessione = requests.Session()
sessione.headers["User-Agent"] = "meteo-portale (GitHub Actions)"


def get(url, **kw):
    for tentativo in range(5):
        try:
            r = sessione.get(url, timeout=kw.pop("timeout", 120), **kw)
            if r.status_code == 404:
                return r
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if tentativo == 4:
                raise
            print(f"  errore {e}, nuovo tentativo tra {10 * (tentativo + 1)} s")
            time.sleep(10 * (tentativo + 1))


def elenco(url):
    r = get(url)
    if r.status_code == 404:
        return []
    voci = re.findall(r'href="([^"?#]+)"', r.text)
    return [v for v in voci if not v.startswith(("/", "..", "http"))]


def file_grib(corsa, var, livello):
    voci = [v for v in elenco(f"{BASE_URL}{corsa}/{var}/") if v.endswith((".grib", ".grib2", ".grb"))]
    if not voci:
        return None
    scelti = [v for v in voci if livello in v] or voci
    return f"{BASE_URL}{corsa}/{var}/{scelti[0]}"


def scarica(url, destinazione):
    for tentativo in range(4):
        try:
            with sessione.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(destinazione, "wb") as f:
                    for blocco in r.iter_content(1 << 20):
                        f.write(blocco)
            return os.path.getsize(destinazione)
        except requests.RequestException as e:
            if tentativo == 3:
                raise
            print(f"  download interrotto ({e}), riprovo")
            time.sleep(20)


def messaggi(percorso):
    """Generatore di (chiavi, valori) per ogni messaggio GRIB del file."""
    with open(percorso, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                # i passi possono essere codificati in minuti o come testo ("1h"): li leggo sempre in ore intere
                eccodes.codes_set(gid, "stepUnits", "h")
                chiavi = {
                    k: eccodes.codes_get(gid, k)
                    for k in ("validityDate", "validityTime", "stepType", "numberOfPoints",
                              "gridType", "shortName")
                }
                chiavi["startStep"] = int(eccodes.codes_get_long(gid, "startStep"))
                chiavi["endStep"] = int(eccodes.codes_get_long(gid, "endStep"))
                valori = eccodes.codes_get_values(gid).astype(np.float64)
                if eccodes.codes_get(gid, "bitmapPresent"):
                    valori[valori == eccodes.codes_get(gid, "missingValue")] = np.nan
                yield gid, chiavi, valori
            finally:
                eccodes.codes_release(gid)


def validita(ch):
    d, t = str(ch["validityDate"]), int(ch["validityTime"])
    return datetime(int(d[:4]), int(d[4:6]), int(d[6:]), t // 100, t % 100, tzinfo=timezone.utc)


def leggi_griglia(percorso):
    with open(percorso, "rb") as f:
        gid = eccodes.codes_grib_new_from_file(f)
        try:
            tipo = eccodes.codes_get(gid, "gridType")
            if tipo == "unstructured_grid":
                sys.exit("Griglia non strutturata: servono le coordinate della griglia ICON, non gestito")
            lat = eccodes.codes_get_array(gid, "latitudes")
            lon = eccodes.codes_get_array(gid, "longitudes")
            ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        finally:
            eccodes.codes_release(gid)
    lon = np.where(lon > 180, lon - 360, lon)
    print(f"Griglia {tipo} {ni}x{nj}, lat {lat.min():.2f}..{lat.max():.2f}, lon {lon.min():.2f}..{lon.max():.2f}")
    return tipo, lat, lon


def xyz(lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    return np.column_stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)])


def punti_griglia(punti, lat, lon, terra, raggio_km=5):
    """Indice del punto di griglia per ogni comune: il più vicino, ma di terraferma se ce n'è uno
    entro raggio_km (evita che un comune costiero prenda un punto in mare)."""
    albero = cKDTree(xyz(lat, lon))
    plat = np.array([p["lat"] for p in punti])
    plon = np.array([p["lon"] for p in punti])
    dist, idx = albero.query(xyz(plat, plon), k=12)
    dist_km = dist * 6371.0
    scelti, distanze, in_mare = [], [], 0
    for i in range(len(punti)):
        j = 0
        if terra is not None and terra[idx[i, 0]] < 0.5:
            for k in range(1, idx.shape[1]):
                if dist_km[i, k] <= raggio_km and terra[idx[i, k]] >= 0.5:
                    j = k
                    break
            else:
                in_mare += 1
        scelti.append(idx[i, j])
        distanze.append(dist_km[i, j])
    distanze = np.array(distanze)
    print(f"Distanza dal punto di griglia: media {distanze.mean():.2f} km, massima {distanze.max():.2f} km; "
          f"{in_mare} comuni senza punto di terraferma vicino")
    lontani = [(punti[i]["codice_istat"], punti[i]["comune"]) for i in np.where(distanze > raggio_km)[0]]
    if lontani:
        print(f"{len(lontani)} comuni a più di {raggio_km} km dal punto di griglia: {lontani[:10]}")
    return np.array(scelti), distanze


def serie(percorso, indici, nome, avvisi):
    """Valori orari per i comuni: {istante: array}. Le variabili cumulate, mediate o massime
    dall'inizio della corsa vengono trasformate in valori dell'ora."""
    grezzi = {}
    passi = Counter()
    tipi = set()
    for _, ch, valori in messaggi(percorso):
        grezzi[validita(ch)] = (ch["startStep"], ch["endStep"], valori[indici])
        tipi.add(ch["stepType"])
        durata = ch["endStep"] - ch["startStep"]
        passi[f'{ch["stepType"]}:' + ("dall'inizio" if ch["startStep"] == 0 and durata > 1 else f"{durata}h")] += 1
    print(f"  {nome}: {len(grezzi)} istanti, tipi di passo {dict(passi)}")
    istanti = sorted(grezzi)
    out = {}
    tipo = tipi.pop() if len(tipi) == 1 else "instant"
    if tipo in ("accum", "avg"):
        precedente = None
        for t in istanti:
            s, e, v = grezzi[t]
            if e - s == 1:
                out[t] = v
            elif s == 0 and e > 0:
                if precedente is not None and precedente[0] == e - 1:
                    if tipo == "accum":
                        out[t] = v - precedente[1]
                    else:  # media dall'inizio: media dell'ultima ora
                        out[t] = v * e - precedente[1] * (e - 1)
                else:
                    avvisi.append(f"{nome}: manca il passo prima di +{e}h")
            elif e != 0:
                avvisi.append(f"{nome}: intervallo {s}-{e} non gestito")
            if s == 0:
                precedente = (e, v)
        for t in out:
            out[t] = np.clip(out[t], 0, None)
    elif tipo in ("max", "min"):
        precedente = None
        for t in istanti:
            s, e, v = grezzi[t]
            if e - s <= 1:
                out[t] = v
            elif s == 0:
                # massimo dall'inizio della corsa: l'ora ha avuto quel valore solo dove è aumentato
                if precedente is not None:
                    out[t] = np.where(v > precedente + 0.05, v, np.nan)
                precedente = v
        if any(e - s > 1 for s, e, _ in grezzi.values()):
            avvisi.append(f"{nome}: massimo dall'inizio della corsa, valore orario stimato")
    else:
        for t in istanti:
            out[t] = grezzi[t][2]
    return out


def condizione_oraria(ww, nuvole, pioggia, neve):
    if np.isnan(ww):
        ww = 0
    ww = int(round(ww))
    if 95 <= ww <= 99 or 17 == ww:
        return "temporale"
    if 71 <= ww <= 79 or ww in (85, 86) or (neve >= 0.2 and neve >= pioggia * 0.5):
        return "neve"
    if 80 <= ww <= 84:
        return "rovesci"
    if ww in (65, 67, 82) or pioggia >= 4:
        return "pioggia_forte"
    if 60 <= ww <= 69 or pioggia >= 0.5:
        return "pioggia"
    if 50 <= ww <= 59 or pioggia >= 0.1:
        return "pioggia_debole"
    if ww in (40, 41, 42, 43, 44, 45, 46, 47, 48, 49):
        return "nebbia"
    return condizione_nuvole(nuvole)


def condizione_nuvole(nuvole):
    if np.isnan(nuvole):
        return "nuvoloso"
    if nuvole < 20:
        return "sereno"
    if nuvole < 50:
        return "poco_nuvoloso"
    if nuvole < 85:
        return "nuvoloso"
    return "coperto"


def condizione_giornaliera(ore):
    """ore: lista di dict orari della giornata (ora locale)."""
    giorno = [o for o in ore if 7 <= o["ora_locale"] <= 21] or ore
    codici = Counter(o["condizione"] for o in giorno)
    pioggia = sum(o["precipitazione_mm"] for o in ore)
    neve = sum(o["neve_cm"] for o in ore)
    if codici["temporale"] >= 1:
        return "temporale"
    if neve >= 1 or codici["neve"] >= 2:
        return "neve"
    if pioggia >= 20:
        return "pioggia_forte"
    if pioggia >= 2:
        return "rovesci" if codici["rovesci"] > codici["pioggia"] + codici["pioggia_forte"] else "pioggia"
    if pioggia >= 0.3:
        return "pioggia_debole"
    if codici["nebbia"] >= 4:
        return "nebbia"
    return condizione_nuvole(float(np.nanmean([o["nuvolosita"] for o in giorno])))


def settore(u, v):
    if np.isnan(u) or np.isnan(v) or (abs(u) < 0.1 and abs(v) < 0.1):
        return ""
    gradi = (270 - math.degrees(math.atan2(v, u))) % 360
    return SETTORI[int((gradi + 22.5) // 45) % 8]


def elevazione_sole(t, lat, lon):
    """Altezza del sole sull'orizzonte (gradi) all'istante t (UTC) per array di lat/lon."""
    g = 2 * math.pi / 365 * (t.timetuple().tm_yday - 1 + (t.hour + t.minute / 60 - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    minuti = t.hour * 60 + t.minute + eqt + 4 * lon
    angolo_orario = np.radians(minuti / 4 - 180)
    la = np.radians(lat)
    sin_el = np.sin(la) * math.sin(decl) + np.cos(la) * math.cos(decl) * np.cos(angolo_orario)
    return np.degrees(np.arcsin(np.clip(sin_el, -1, 1)))


def nan_min(xs):
    a = np.array(xs, dtype=float)
    return float(np.nanmin(a)) if np.any(~np.isnan(a)) else float("nan")


def nan_max(xs):
    a = np.array(xs, dtype=float)
    return float(np.nanmax(a)) if np.any(~np.isnan(a)) else float("nan")


def nan_mean(xs):
    a = np.array(xs, dtype=float)
    return float(np.nanmean(a)) if np.any(~np.isnan(a)) else float("nan")


def rischio_temporali(ore):
    fulmini = nan_max([o["lpi"] for o in ore])
    cape = nan_max([o["cape"] for o in ore])
    if any(o["condizione"] == "temporale" for o in ore) or fulmini >= 2:
        return "alto"
    if fulmini >= 0.5 or cape >= 800:
        return "medio"
    return "basso"


def umidita(t, td):
    a, b = 17.625, 243.04
    return np.clip(100 * np.exp(a * td / (b + td) - a * t / (b + t)), 0, 100)


def r0(x):
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) or (
        isinstance(x, np.floating) and np.isnan(x)) else int(round(float(x)))


def r1(x):
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 1)


def corse_disponibili():
    corse = sorted({v.strip("/") for v in elenco(BASE_URL) if re.fullmatch(r"\d{10}/?", v)}, reverse=True)
    print(f"Corse su MeteoHub: {corse}")
    return corse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uscita", required=True)
    ap.add_argument("--stato-precedente")
    ap.add_argument("--forza", action="store_true", help="elabora anche se la corsa è già stata elaborata")
    args = ap.parse_args()

    precedente = None
    if args.stato_precedente and os.path.exists(args.stato_precedente):
        try:
            with open(args.stato_precedente, encoding="utf-8") as f:
                precedente = json.load(f).get("corsa")
        except (json.JSONDecodeError, OSError):
            precedente = None  # primo avvio: nessuno stato pubblicato
    print(f"Ultima corsa elaborata: {precedente}")

    with open(PUNTI, encoding="utf-8") as f:
        punti = list(csv.DictReader(f))
    for p in punti:
        p["lat"], p["lon"] = float(p["lat"]), float(p["lon"])
        p["alt"] = float(p["altitudine"]) if p["altitudine"] else None
    print(f"{len(punti)} comuni")

    lavoro = tempfile.mkdtemp(prefix="icon2i_")
    avvisi = []
    try:
        scelta = None
        for corsa in corse_disponibili()[:CORSE_DA_PROVARE]:
            if precedente and corsa <= precedente and not args.forza:
                print(f"Corsa {corsa} già elaborata: nessuna novità")
                break
            url = {v: file_grib(corsa, v, liv) for v, liv in {**VARIABILI, **COSTANTI}.items()}
            mancanti = [v for v, u in url.items() if u is None and v not in COSTANTI]
            if mancanti:
                print(f"Corsa {corsa} incompleta, mancano: {mancanti}")
                continue
            percorsi = {}
            for v, u in url.items():
                if u is None:
                    continue
                percorsi[v] = os.path.join(lavoro, f"{corsa}_{v}.grib")
                mb = scarica(u, percorsi[v]) / 1e6
                print(f"  scaricato {v}: {os.path.basename(u)} ({mb:.1f} MB)")
            ore = max(ch["endStep"] for _, ch, _ in messaggi(percorsi["T_2M"]))
            if ore < ORE_MINIME:
                print(f"Corsa {corsa} con sole {ore} ore di previsione (minimo {ORE_MINIME}): la salto")
                continue
            scelta = corsa
            break

        if scelta is None:
            print("Nessuna corsa nuova da elaborare")
            return False

        print(f"Elaboro la corsa {scelta}")
        tipo, lat, lon = leggi_griglia(percorsi["T_2M"])
        if tipo.startswith("rotated"):
            avvisi.append("griglia ruotata: direzione del vento riferita alla griglia del modello")

        costanti = {}
        for v in COSTANTI:
            if v in percorsi:
                for _, _, valori in messaggi(percorsi[v]):
                    costanti[v] = valori
                    break
            else:
                avvisi.append(f"{v} non disponibile nella corsa")
        indici, distanze = punti_griglia(punti, lat, lon, costanti.get("FR_LAND"))

        dati = {v: serie(percorsi[v], indici, v, avvisi) for v in VARIABILI}

        # correzione di quota (stessa differenza su temperatura e rugiada: l'umidità resta invariata)
        quota_mod = costanti["HSURF"][indici] if "HSURF" in costanti else np.full(len(punti), np.nan)
        quota_com = np.array([p["alt"] if p["alt"] is not None else np.nan for p in punti])
        dislivello = np.clip(np.nan_to_num(quota_mod - quota_com, nan=0.0), -MAX_DISLIVELLO, MAX_DISLIVELLO)
        correzione = GRADIENTE * dislivello
        print(f"Correzione di quota: media {correzione.mean():+.2f} °C, "
              f"da {correzione.min():+.2f} a {correzione.max():+.2f} °C")

        istanti = sorted(t for t in dati["T_2M"] if t > min(dati["T_2M"]))  # esclusa l'analisi (+0h)
        corsa_dt = datetime.strptime(scelta, "%Y%m%d%H").replace(tzinfo=timezone.utc)

        os.makedirs(args.uscita, exist_ok=True)
        campi_ora = ["codice_istat", "data_ora", "temperatura", "umidita", "precipitazione_mm", "neve_cm",
                     "nuvolosita", "vento_kmh", "direzione_vento_gradi", "direzione_vento", "raffica_kmh",
                     "pressione_hpa", "codice_ww", "condizione", "nubi_basse", "nubi_medie", "nubi_alte",
                     "zero_termico_m", "quota_neve_m", "neve_al_suolo_cm", "radiazione_wm2",
                     "radiazione_diretta_wm2", "sole_minuti", "temperatura_suolo", "cape", "indice_fulmini"]
        plat = np.array([p["lat"] for p in punti])
        plon = np.array([p["lon"] for p in punti])
        per_giorno = defaultdict(list)  # (indice comune, data) -> ore
        nan = np.full(len(punti), np.nan)
        with gzip.open(os.path.join(args.uscita, "previsioni_orarie.csv.gz"), "wt", encoding="utf-8",
                       newline="") as f:
            w = csv.writer(f)
            w.writerow(campi_ora)
            for t in istanti:
                g = {v: dati[v].get(t, nan) for v in VARIABILI}
                temp = g["T_2M"] - 273.15 + correzione
                rug = g["TD_2M"] - 273.15 + correzione
                um = umidita(temp, rug)
                vento = np.hypot(g["U_10M"], g["V_10M"]) * 3.6
                raffica = np.fmax(g["VMAX_10M"] * 3.6, vento)
                neve = np.nan_to_num(g["SNOW_GSP"], nan=0) + np.nan_to_num(g["SNOW_CON"], nan=0)  # mm acqua ≈ cm neve
                pioggia = np.nan_to_num(g["TOT_PREC"], nan=0)
                diretta = g["ASWDIR_S"]
                globale = diretta + g["ASWDIFD_S"]
                # soleggiamento (criterio WMO): sole se la radiazione diretta normale supera 120 W/m²;
                # la radiazione è la media dell'ora precedente, l'altezza del sole è presa a metà ora
                elev = elevazione_sole(t - timedelta(minutes=30), plat, plon)
                normale = np.where(elev > 3, diretta / np.sin(np.radians(np.maximum(elev, 3))), 0)
                sole = np.where(np.isnan(diretta), np.nan, np.where(normale >= 120, 60, 0))
                suolo = g["T_G"] - 273.15 + correzione
                neve_suolo = g["H_SNOW"] * 100
                locale = t.astimezone(ROMA)
                stamp = locale.isoformat(timespec="minutes")
                for i, p in enumerate(punti):
                    u, v = float(g["U_10M"][i]), float(g["V_10M"][i])
                    gradi = "" if np.isnan(u) else round((270 - math.degrees(math.atan2(v, u))) % 360)
                    cond = condizione_oraria(g["WW"][i], g["CLCT"][i], pioggia[i], neve[i])
                    riga = {
                        "temperatura": r1(temp[i]), "umidita": r1(um[i]), "precipitazione_mm": r1(pioggia[i]),
                        "neve_cm": r1(neve[i]), "nuvolosita": r1(g["CLCT"][i]), "vento_kmh": r1(vento[i]),
                        "raffica_kmh": r1(raffica[i]), "pressione_hpa": r1(g["PMSL"][i] / 100),
                    }
                    w.writerow([p["codice_istat"], stamp, riga["temperatura"], riga["umidita"],
                                riga["precipitazione_mm"], riga["neve_cm"], riga["nuvolosita"], riga["vento_kmh"],
                                gradi, settore(u, v), riga["raffica_kmh"], riga["pressione_hpa"],
                                "" if np.isnan(g["WW"][i]) else int(round(g["WW"][i])), cond,
                                r1(g["CLCL"][i]), r1(g["CLCM"][i]), r1(g["CLCH"][i]),
                                r0(g["HZEROCL"][i]), r0(g["SNOWLMT"][i]), r1(neve_suolo[i]),
                                r0(globale[i]), r0(diretta[i]), r0(sole[i]), r1(suolo[i]),
                                r0(g["CAPE_ML"][i]), r1(g["LPI"][i])])
                    per_giorno[(i, locale.date())].append({
                        "ora_locale": locale.hour, "temperatura": float(temp[i]), "umidita": float(um[i]),
                        "precipitazione_mm": float(pioggia[i]), "neve_cm": float(neve[i]),
                        "nuvolosita": float(g["CLCT"][i]), "vento": float(vento[i]),
                        "raffica": float(raffica[i]), "u": u, "v": v,
                        "pressione": float(g["PMSL"][i] / 100), "condizione": cond,
                        "nubi_basse": float(g["CLCL"][i]), "nubi_medie": float(g["CLCM"][i]),
                        "nubi_alte": float(g["CLCH"][i]), "zero_termico": float(g["HZEROCL"][i]),
                        "quota_neve": float(g["SNOWLMT"][i]), "neve_suolo": float(neve_suolo[i]),
                        "radiazione": float(globale[i]), "sole": float(sole[i]), "suolo": float(suolo[i]),
                        "cape": float(g["CAPE_ML"][i]), "lpi": float(g["LPI"][i]),
                    })

        campi_giorno = ["codice_istat", "comune", "sigla_provincia", "data", "ore_previste", "dalle", "alle",
                        "temperatura_min", "temperatura_max", "precipitazione_mm", "ore_pioggia", "neve_cm",
                        "vento_medio_kmh", "raffica_max_kmh", "direzione_vento", "nuvolosita_media",
                        "umidita_media", "pressione_media_hpa", "codice_condizione", "condizione",
                        "ore_sole", "radiazione_kwh_m2", "nubi_basse_media", "nubi_medie_media",
                        "nubi_alte_media", "zero_termico_min_m", "quota_neve_min_m", "neve_al_suolo_max_cm",
                        "temperatura_suolo_min", "temperatura_suolo_max", "cape_max", "indice_fulmini_max",
                        "rischio_temporali"]
        giorni = Counter()
        # Archivio: con la corsa delle 12 UTC il giorno seguente è coperto per intero (da +11 a +35 ore);
        # è la previsione a più breve termine disponibile per una giornata completa e viene conservata.
        giorno_archivio = (corsa_dt + timedelta(days=1)).date() if corsa_dt.hour == 12 else None
        righe_archivio = []
        with open(os.path.join(args.uscita, "previsioni_giornaliere.csv"), "w", encoding="utf-8",
                  newline="") as f:
            w = csv.DictWriter(f, fieldnames=campi_giorno)
            w.writeheader()
            for (i, data), ore in sorted(per_giorno.items(), key=lambda x: (punti[x[0][0]]["codice_istat"], x[0][1])):
                if len(ore) < 8:
                    continue  # frammento di giornata troppo corto per un riepilogo
                giorni[data.isoformat()] += 1
                cod = condizione_giornaliera(ore)
                media = lambda k: float(np.nanmean([o[k] for o in ore]))
                riga = {
                    "codice_istat": punti[i]["codice_istat"], "comune": punti[i]["comune"],
                    "sigla_provincia": punti[i]["sigla_provincia"], "data": data.isoformat(),
                    "ore_previste": len(ore), "dalle": f'{min(o["ora_locale"] for o in ore):02d}:00',
                    "alle": f'{max(o["ora_locale"] for o in ore):02d}:00',
                    "temperatura_min": r1(min(o["temperatura"] for o in ore)),
                    "temperatura_max": r1(max(o["temperatura"] for o in ore)),
                    "precipitazione_mm": r1(sum(o["precipitazione_mm"] for o in ore)),
                    "ore_pioggia": sum(1 for o in ore if o["precipitazione_mm"] >= 0.1),
                    "neve_cm": r1(sum(o["neve_cm"] for o in ore)),
                    "vento_medio_kmh": r1(media("vento")),
                    "raffica_max_kmh": r1(float(np.nanmax([o["raffica"] for o in ore]))),
                    "direzione_vento": settore(media("u"), media("v")),
                    "nuvolosita_media": r1(media("nuvolosita")), "umidita_media": r1(media("umidita")),
                    "pressione_media_hpa": r1(media("pressione")),
                    "codice_condizione": cod, "condizione": CONDIZIONI[cod],
                    "ore_sole": r1(sum(o["sole"] for o in ore if not math.isnan(o["sole"])) / 60),
                    "radiazione_kwh_m2": r1(sum(o["radiazione"] for o in ore if not math.isnan(o["radiazione"])) / 1000),
                    "nubi_basse_media": r1(nan_mean([o["nubi_basse"] for o in ore])),
                    "nubi_medie_media": r1(nan_mean([o["nubi_medie"] for o in ore])),
                    "nubi_alte_media": r1(nan_mean([o["nubi_alte"] for o in ore])),
                    "zero_termico_min_m": r0(nan_min([o["zero_termico"] for o in ore])),
                    "quota_neve_min_m": r0(nan_min([o["quota_neve"] for o in ore])),
                    "neve_al_suolo_max_cm": r1(nan_max([o["neve_suolo"] for o in ore])),
                    "temperatura_suolo_min": r1(nan_min([o["suolo"] for o in ore])),
                    "temperatura_suolo_max": r1(nan_max([o["suolo"] for o in ore])),
                    "cape_max": r0(nan_max([o["cape"] for o in ore])),
                    "indice_fulmini_max": r1(nan_max([o["lpi"] for o in ore])),
                    "rischio_temporali": rischio_temporali(ore),
                }
                w.writerow(riga)
                if data == giorno_archivio and len(ore) == 24:
                    righe_archivio.append({k: riga[k] for k in CAMPI_ARCHIVIO})

        if righe_archivio:
            with gzip.open(os.path.join(args.uscita, f"archivio_{giorno_archivio.isoformat()}.csv.gz"), "wt",
                           encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=CAMPI_ARCHIVIO)
                w.writeheader()
                w.writerows(righe_archivio)
            print(f"Archivio del {giorno_archivio}: {len(righe_archivio)} comuni")

        with open(os.path.join(args.uscita, "punti_comuni.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["codice_istat", "comune", "sigla_provincia", "lat", "lon", "altitudine",
                        "quota_modello", "distanza_punto_griglia_km", "correzione_temperatura"])
            for i, p in enumerate(punti):
                w.writerow([p["codice_istat"], p["comune"], p["sigla_provincia"], p["lat"], p["lon"],
                            p["altitudine"], r1(quota_mod[i]), round(float(distanze[i]), 2),
                            r1(correzione[i])])

        stato = {
            "corsa": scelta,
            "corsa_utc": corsa_dt.isoformat(),
            "modello": "ICON-2I",
            "fonte": "Agenzia ItaliaMeteo - MeteoHub (open data)",
            "elaborato_il": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "comuni": len(punti),
            "prima_ora": istanti[0].astimezone(ROMA).isoformat(timespec="minutes"),
            "ultima_ora": istanti[-1].astimezone(ROMA).isoformat(timespec="minutes"),
            "ore": len(istanti),
            "giorni": dict(sorted(giorni.items())),
            "archivio": giorno_archivio.isoformat() if righe_archivio else None,
            "avvisi": sorted(set(avvisi)),
        }
        with open(os.path.join(args.uscita, "stato.json"), "w", encoding="utf-8") as f:
            json.dump(stato, f, ensure_ascii=False, indent=2)
        print(json.dumps(stato, ensure_ascii=False, indent=2))
        return True
    finally:
        shutil.rmtree(lavoro, ignore_errors=True)


if __name__ == "__main__":
    nuovo = main()
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"aggiornato={'true' if nuovo else 'false'}\n")
