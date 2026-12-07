"""Previsioni a 15 giorni per ogni comune italiano dal modello ECMWF IFS (open data, licenza CC-BY-4.0).

Completa le previsioni ICON-2I (3 giorni, ~2 km) con il modello globale ECMWF (15 giorni, 0,25°):
  - corse delle 00 e delle 12 UTC, passo di 3 ore fino a +144 h e di 6 ore fino a +360 h;
  - per ogni passo scarica solo i campi necessari (richieste HTTP parziali guidate dal file .index);
  - per ogni comune prende il punto di griglia di terraferma più vicino e corregge la temperatura
    per la differenza di quota tra il modello e il comune;
  - scrive la serie a passi di 3/6 ore e il riepilogo giornaliero (ora italiana).

Uso: python previsioni_ecmwf.py --uscita CARTELLA [--stato-precedente stato_ecmwf.json] [--forza]
"""

import argparse
import csv
import gzip
import json
import math
import os
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import requests

import eccodes
import previsioni as base

BASE_URL = os.environ.get("ECMWF_URL", "https://data.ecmwf.int/forecasts")
RISOLUZIONE = os.environ.get("ECMWF_RISOLUZIONE", "0p25")
PASSI = list(range(0, 145, 3)) + list(range(150, 361, 6))
ISTANTANEI = ["2t", "2d", "10u", "10v", "tcc", "lcc", "mcc", "hcc", "msl", "mucape", "sd"]
CUMULATI = ["tp", "sf", "ssrd"]       # cumulati dall'inizio della corsa
INTERVALLO = ["10fg", "mx2t3", "mn2t3"]  # massimo/minimo nell'intervallo precedente (non sempre presenti)
COSTANTI = ["z", "lsm"]               # solo al passo 0
PARAMETRI = ISTANTANEI + CUMULATI + INTERVALLO
ATTRIBUZIONE = ('Adattato da "ECMWF IFS 15-day Forecast Data" di ECMWF, licenza CC BY 4.0, '
                "https://data.ecmwf.int/forecasts/")

sessione = requests.Session()
sessione.headers["User-Agent"] = "meteo-portale (GitHub Actions)"


def url_passo(corsa, passo, est):
    d, h = corsa.strftime("%Y%m%d"), corsa.strftime("%H")
    return f"{BASE_URL}/{d}/{h}z/ifs/{RISOLUZIONE}/oper/{d}{h}0000-{passo}h-oper-fc.{est}"


def indice(corsa, passo):
    for tentativo in range(4):
        try:
            r = sessione.get(url_passo(corsa, passo, "index"), timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return [json.loads(riga) for riga in r.text.splitlines() if riga.strip()]
        except requests.RequestException as e:
            if tentativo == 3:
                raise
            time.sleep(10 * (tentativo + 1))


def corsa_completa(corsa):
    return indice(corsa, PASSI[-1]) is not None


def ultime_corse():
    ora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    ora = ora.replace(hour=12 if ora.hour >= 12 else 0)
    return [ora - timedelta(hours=12 * k) for k in range(4)]


def scarica_passo(corsa, passo, cartella, voluti):
    """Scarica dal file GRIB del passo solo i campi voluti (richieste con Range)."""
    voci = indice(corsa, passo)
    if voci is None:
        raise RuntimeError(f"indice mancante per +{passo}h")
    scelte = [v for v in voci if v.get("levtype") == "sfc" and v.get("param") in voluti]
    percorso = os.path.join(cartella, f"{passo:03d}.grib2")
    url = url_passo(corsa, passo, "grib2")
    with open(percorso, "wb") as f:
        for v in scelte:
            inizio, fine = int(v["_offset"]), int(v["_offset"]) + int(v["_length"]) - 1
            for tentativo in range(5):
                try:
                    r = sessione.get(url, headers={"Range": f"bytes={inizio}-{fine}"}, timeout=120)
                    r.raise_for_status()
                    if len(r.content) != fine - inizio + 1:
                        raise requests.RequestException("risposta incompleta")
                    f.write(r.content)
                    break
                except requests.RequestException:
                    if tentativo == 4:
                        raise
                    time.sleep(5 * (tentativo + 1))
    return passo, percorso, sorted({v["param"] for v in scelte})


def leggi_passo(percorso, indici):
    """{shortName: valori nei punti dei comuni}"""
    out = {}
    with open(percorso, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                nome = eccodes.codes_get(gid, "shortName")
                valori = eccodes.codes_get_values(gid).astype(np.float64)
                if eccodes.codes_get(gid, "bitmapPresent"):
                    valori[valori == eccodes.codes_get(gid, "missingValue")] = np.nan
                out[nome] = valori[indici] if indici is not None else valori
            finally:
                eccodes.codes_release(gid)
    return out


def griglia(percorso):
    with open(percorso, "rb") as f:
        gid = eccodes.codes_grib_new_from_file(f)
        try:
            lat = eccodes.codes_get_array(gid, "latitudes")
            lon = eccodes.codes_get_array(gid, "longitudes")
        finally:
            eccodes.codes_release(gid)
    return lat, np.where(lon > 180, lon - 360, lon)


def condizione_giorno(pioggia, neve, nuvole_giorno, cape, nebbia_bassa):
    if pioggia >= 1 and cape >= 800:
        return "temporale"
    if neve >= 1:
        return "neve"
    if pioggia >= 20:
        return "pioggia_forte"
    if pioggia >= 2:
        return "pioggia"
    if pioggia >= 0.3:
        return "pioggia_debole"
    if nebbia_bassa:
        return "nebbia"
    return base.condizione_nuvole(nuvole_giorno)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uscita", required=True)
    ap.add_argument("--stato-precedente")
    ap.add_argument("--forza", action="store_true")
    args = ap.parse_args()

    precedente = None
    if args.stato_precedente and os.path.exists(args.stato_precedente):
        try:
            with open(args.stato_precedente, encoding="utf-8") as f:
                precedente = json.load(f).get("corsa")
        except (json.JSONDecodeError, OSError):
            precedente = None  # primo avvio: nessuno stato pubblicato
    print(f"Ultima corsa ECMWF elaborata: {precedente}")

    scelta = None
    for corsa in ultime_corse():
        codice = corsa.strftime("%Y%m%d%H")
        if precedente and codice <= precedente and not args.forza:
            print(f"Corsa {codice} già elaborata: nessuna novità")
            break
        if corsa_completa(corsa):
            scelta = corsa
            break
        print(f"Corsa {codice} non ancora completa")
    if scelta is None:
        print("Nessuna corsa nuova da elaborare")
        return False
    codice = scelta.strftime("%Y%m%d%H")
    print(f"Elaboro la corsa ECMWF {codice} ({RISOLUZIONE})")

    with open(base.PUNTI, encoding="utf-8") as f:
        punti = list(csv.DictReader(f))
    for p in punti:
        p["lat"], p["lon"] = float(p["lat"]), float(p["lon"])
    alt = np.array([float(p["altitudine"]) if p["altitudine"] else np.nan for p in punti])
    plat = np.array([p["lat"] for p in punti])
    plon = np.array([p["lon"] for p in punti])

    lavoro = tempfile.mkdtemp(prefix="ecmwf_")
    avvisi = []
    try:
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=4) as ex:
            file_passi = {}
            for passo, percorso, trovati in ex.map(
                    lambda s: scarica_passo(scelta, s, lavoro, set(PARAMETRI) | (set(COSTANTI) if s == 0 else set())),
                    PASSI):
                file_passi[passo] = percorso
                mancanti = set(ISTANTANEI + CUMULATI) - set(trovati) - ({"sd"} if passo else set())
                if mancanti and passo:
                    avvisi.append(f"+{passo}h: mancano {sorted(mancanti)}")
        mb = sum(os.path.getsize(p) for p in file_passi.values()) / 1e6
        print(f"Scaricati {len(file_passi)} passi, {mb:.0f} MB in {time.time() - t0:.0f} s")

        lat, lon = griglia(file_passi[0])
        campi0 = leggi_passo(file_passi[0], None)
        if "lsm" not in campi0 or "z" not in campi0:
            avvisi.append("maschera terra-mare o orografia mancanti al passo 0")
        terra = campi0.get("lsm")
        indici, distanze = base.punti_griglia(punti, lat, lon, terra, raggio_km=25)
        quota_mod = campi0["z"][indici] / 9.80665 if "z" in campi0 else np.full(len(punti), np.nan)
        dislivello = np.clip(np.nan_to_num(quota_mod - alt, nan=0.0), -base.MAX_DISLIVELLO, base.MAX_DISLIVELLO)
        correzione = base.GRADIENTE * dislivello
        print(f"Correzione di quota: media {correzione.mean():+.2f} °C, "
              f"da {correzione.min():+.2f} a {correzione.max():+.2f} °C")

        serie = {}
        for passo in PASSI:
            serie[passo] = leggi_passo(file_passi[passo], indici)
    finally:
        shutil.rmtree(lavoro, ignore_errors=True)

    nan = np.full(len(punti), np.nan)
    g = lambda passo, nome: serie[passo].get(nome, nan)

    os.makedirs(args.uscita, exist_ok=True)
    per_giorno = defaultdict(list)  # (i, data locale) -> intervalli
    campi = ["codice_istat", "data_ora", "ore_intervallo", "temperatura", "temperatura_min", "temperatura_max",
             "umidita", "precipitazione_mm", "neve_cm", "nuvolosita", "nubi_basse", "nubi_medie", "nubi_alte",
             "vento_kmh", "direzione_vento", "raffica_kmh", "pressione_hpa", "radiazione_wm2", "cape",
             "neve_al_suolo_cm"]
    with gzip.open(os.path.join(args.uscita, "previsioni_ecmwf.csv.gz"), "wt", encoding="utf-8",
                   newline="") as f:
        w = csv.writer(f)
        w.writerow(campi)
        for k in range(1, len(PASSI)):
            passo, prima = PASSI[k], PASSI[k - 1]
            ore = passo - prima
            t = scelta + timedelta(hours=passo)
            meta = (t - timedelta(hours=ore / 2)).astimezone(base.ROMA)
            locale = t.astimezone(base.ROMA)
            temp = g(passo, "2t") - 273.15 + correzione
            rug = g(passo, "2d") - 273.15 + correzione
            um = base.umidita(temp, rug)
            tmax = g(passo, "mx2t3") - 273.15 + correzione
            tmin = g(passo, "mn2t3") - 273.15 + correzione
            if ore != 3:  # mx2t3/mn2t3 valgono solo per intervalli di 3 ore
                tmax, tmin = nan, nan
            pioggia = np.clip((g(passo, "tp") - g(prima, "tp")) * 1000, 0, None)
            neve = np.clip((g(passo, "sf") - g(prima, "sf")) * 1000, 0, None)  # mm d'acqua ≈ cm
            radiazione = np.clip((g(passo, "ssrd") - g(prima, "ssrd")) / (ore * 3600), 0, None)
            u, v = g(passo, "10u"), g(passo, "10v")
            vento = np.hypot(u, v) * 3.6
            raffica = np.fmax(g(passo, "10fg") * 3.6, vento)
            for i, p in enumerate(punti):
                w.writerow([p["codice_istat"], locale.isoformat(timespec="minutes"), ore, base.r1(temp[i]),
                            base.r1(tmin[i]), base.r1(tmax[i]), base.r1(um[i]), base.r1(pioggia[i]),
                            base.r1(neve[i]), base.r1(g(passo, "tcc")[i] * 100), base.r1(g(passo, "lcc")[i] * 100),
                            base.r1(g(passo, "mcc")[i] * 100), base.r1(g(passo, "hcc")[i] * 100),
                            base.r1(vento[i]), base.settore(float(u[i]), float(v[i])), base.r1(raffica[i]),
                            base.r1(g(passo, "msl")[i] / 100), base.r0(radiazione[i]),
                            base.r0(g(passo, "mucape")[i]), base.r1(g(passo, "sd")[i] * 1000)])
                per_giorno[(i, meta.date())].append({
                    "ore": ore, "ora": meta.hour, "temp": float(temp[i]), "tmin": float(tmin[i]),
                    "tmax": float(tmax[i]), "um": float(um[i]), "pioggia": float(pioggia[i]),
                    "neve": float(neve[i]), "nuvole": float(g(passo, "tcc")[i] * 100),
                    "nubi_basse": float(g(passo, "lcc")[i] * 100), "vento": float(vento[i]),
                    "raffica": float(raffica[i]), "u": float(u[i]), "v": float(v[i]),
                    "pressione": float(g(passo, "msl")[i] / 100), "rad": float(radiazione[i]) * ore,
                    "cape": float(g(passo, "mucape")[i]),
                })

    primo_giorno = scelta.astimezone(base.ROMA).date()
    campi_giorno = ["codice_istat", "comune", "sigla_provincia", "data", "giorno_previsione", "ore_coperte",
                    "temperatura_min", "temperatura_max", "precipitazione_mm", "neve_cm", "nuvolosita_media",
                    "nubi_basse_media", "umidita_media", "vento_medio_kmh", "raffica_max_kmh", "direzione_vento",
                    "pressione_media_hpa", "radiazione_kwh_m2", "cape_max", "codice_condizione", "condizione",
                    "rischio_temporali"]
    giorni = Counter()
    with open(os.path.join(args.uscita, "previsioni_giornaliere_ecmwf.csv"), "w", encoding="utf-8",
              newline="") as f:
        w = csv.DictWriter(f, fieldnames=campi_giorno)
        w.writeheader()
        for (i, data), iv in sorted(per_giorno.items(), key=lambda x: (punti[x[0][0]]["codice_istat"], x[0][1])):
            coperte = sum(x["ore"] for x in iv)
            if coperte < 18:
                continue  # giornata coperta solo in parte (prima o ultima)
            giorni[data.isoformat()] += 1
            temps = [x["temp"] for x in iv]
            tmin = base.nan_min([x["tmin"] for x in iv] + temps)
            tmax = base.nan_max([x["tmax"] for x in iv] + temps)
            pioggia = sum(x["pioggia"] for x in iv if not math.isnan(x["pioggia"]))
            neve = sum(x["neve"] for x in iv if not math.isnan(x["neve"]))
            diurni = [x for x in iv if 8 <= x["ora"] <= 18] or iv
            nuvole_g = base.nan_mean([x["nuvole"] for x in diurni])
            nebbia = base.nan_mean([x["nubi_basse"] for x in iv if x["ora"] < 11]) >= 90 and \
                base.nan_mean([x["um"] for x in iv if x["ora"] < 11]) >= 95
            cape = base.nan_max([x["cape"] for x in iv])
            cod = condizione_giorno(pioggia, neve, nuvole_g, cape, nebbia)
            rischio = "alto" if cod == "temporale" else ("medio" if cape >= 800 or (cape >= 300 and pioggia >= 1)
                                                        else "basso")
            u = base.nan_mean([x["u"] for x in iv])
            v = base.nan_mean([x["v"] for x in iv])
            w.writerow({
                "codice_istat": punti[i]["codice_istat"], "comune": punti[i]["comune"],
                "sigla_provincia": punti[i]["sigla_provincia"], "data": data.isoformat(),
                "giorno_previsione": (data - primo_giorno).days + 1, "ore_coperte": coperte,
                "temperatura_min": base.r1(tmin), "temperatura_max": base.r1(tmax),
                "precipitazione_mm": base.r1(pioggia), "neve_cm": base.r1(neve),
                "nuvolosita_media": base.r1(nuvole_g),
                "nubi_basse_media": base.r1(base.nan_mean([x["nubi_basse"] for x in iv])),
                "umidita_media": base.r1(base.nan_mean([x["um"] for x in iv])),
                "vento_medio_kmh": base.r1(base.nan_mean([x["vento"] for x in iv])),
                "raffica_max_kmh": base.r1(base.nan_max([x["raffica"] for x in iv])),
                "direzione_vento": base.settore(u, v),
                "pressione_media_hpa": base.r1(base.nan_mean([x["pressione"] for x in iv])),
                "radiazione_kwh_m2": base.r1(sum(x["rad"] for x in iv if not math.isnan(x["rad"])) / 1000),
                "cape_max": base.r0(cape), "codice_condizione": cod, "condizione": base.CONDIZIONI[cod],
                "rischio_temporali": rischio,
            })

    stato = {
        "corsa": codice,
        "corsa_utc": scelta.isoformat(),
        "modello": "ECMWF IFS",
        "risoluzione": RISOLUZIONE.replace("p", ","),
        "fonte": ATTRIBUZIONE,
        "elaborato_il": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "comuni": len(punti),
        "distanza_media_punto_griglia_km": round(float(np.mean(distanze)), 1),
        "giorni": dict(sorted(giorni.items())),
        "avvisi": sorted(set(avvisi))[:50],
    }
    with open(os.path.join(args.uscita, "stato_ecmwf.json"), "w", encoding="utf-8") as f:
        json.dump(stato, f, ensure_ascii=False, indent=2)
    print(json.dumps(stato, ensure_ascii=False, indent=2))
    return True


if __name__ == "__main__":
    nuovo = main()
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"aggiornato={'true' if nuovo else 'false'}\n")
