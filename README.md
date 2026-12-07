# meteo-portale

Previsioni meteo per tutti i comuni italiani, aggiornate due volte al giorno: i primi 3 giorni dal modello ICON-2I dell'Agenzia ItaliaMeteo (griglia di 2 km, passo orario) e fino a 15 giorni dal modello ECMWF IFS (griglia di 0,25°, passo di 3-6 ore). Entrambi open data.

Per chi cerca casa o la visita: che tempo farà nei prossimi giorni nel comune, ora per ora e giorno per giorno. Oltre a temperatura, pioggia, neve, vento e nuvole: ore di sole e radiazione solare, zero termico e quota neve, neve al suolo, nubi per livello, temperatura del suolo e rischio temporali (instabilità e indice fulmini).

## Dove sono i dati

I file si trovano nel branch **`dati`**, che contiene sempre e solo l'ultima corsa del modello. Ogni aggiornamento sostituisce il precedente, così il repository non cresce. Indirizzi diretti:

| File | Indirizzo |
|---|---|
| Previsioni giornaliere | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/previsioni_giornaliere.csv` |
| Previsioni orarie (gzip) | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/previsioni_orarie.csv.gz` |
| Punti usati e correzioni | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/punti_comuni.csv` |
| Stato dell'ultima corsa | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/stato.json` |
| Previsioni giornaliere 15 giorni (ECMWF) | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/previsioni_giornaliere_ecmwf.csv` |
| Previsioni ECMWF a 3/6 ore (gzip) | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/previsioni_ecmwf.csv.gz` |
| Stato dell'ultima corsa ECMWF | `https://raw.githubusercontent.com/addisfederico-web/meteo-portale/dati/stato_ecmwf.json` |

Per il sito: i giorni coperti da ICON-2I (`previsioni_giornaliere.csv`) sono più precisi; dal quarto giorno in poi si usano quelli ECMWF (`previsioni_giornaliere_ecmwf.csv`, colonna `giorno_previsione`).

Il contenuto di ogni file è descritto in [README_DATI.md](README_DATI.md).

## Archivio giornaliero

Nella cartella `archivio/AAAA/AAAA-MM-GG.csv.gz` del branch principale resta un file per ogni giorno, con il riepilogo di tutti i comuni: temperature minima e massima, pioggia, neve, ore di sole, radiazione, nuvolosità, umidità, vento, pressione, zero termico, neve al suolo e condizione. Il file viene dalla corsa delle 12 UTC del giorno prima, che copre la giornata intera con la previsione più ravvicinata disponibile (da 11 a 35 ore). Non sono misure delle stazioni: è il dato del modello a breve termine. Lo storico serve a mostrare com'è stato il tempo nei mesi passati. L'archivio parte dall'8 dicembre 2026 e cresce di circa 150 KB al giorno.

## Come funziona

1. **Punto del comune** (`punti_comuni.py`, ogni mese): per ogni comune si prende il centro abitato che porta il suo nome in OpenStreetMap. Se non c'è, si usa il centro abitato principale del comune oppure, come ultima scelta, un punto interno al confine Istat. La quota è quella della casa comunale (Tabella A del D.P.R. 412/1993). Il risultato è in `dati/punti_comuni.csv`.
2. **Previsioni** (`previsioni.py`, dopo ogni corsa delle 00 e delle 12 UTC):
   - scarica da MeteoHub la corsa più recente completa di ICON-2I (griglia di circa 2 km, passo orario, circa 72 ore);
   - per ogni comune prende il punto di griglia più vicino. Per i comuni costieri preferisce un punto di terraferma entro 5 km, così la temperatura non è quella del mare;
   - corregge temperatura e punto di rugiada per la differenza tra la quota del modello e quella del comune (6,5 °C ogni 1.000 m). Questo conta molto nei comuni di montagna e di valle;
   - trasforma i valori cumulati o mediati dall'inizio della corsa (piogge, nevicate, radiazione) in valori orari;
   - stima le ore di sole dalla radiazione diretta e dall'altezza del sole (criterio WMO);
   - scrive le previsioni orarie e un riepilogo per giorno in ora italiana.

Se la corsa più recente è già stata elaborata, il workflow termina senza fare nulla.

## Workflow

| Workflow | Quando | Cosa fa |
|---|---|---|
| `previsioni.yml` | 02:35, 04:35, 14:35 e 16:35 UTC (03:35, 05:35, 15:35 e 17:35 con l’ora solare) | Elabora la nuova corsa e la pubblica sul branch `dati` |
| `previsioni_ecmwf.yml` | 08:10, 10:10, 20:10 e 22:10 UTC | Elabora la nuova corsa ECMWF (00 e 12 UTC) e la pubblica sul branch `dati` |
| `punti_comuni.yml` | il 3 di ogni mese | Ricalcola i punti dei comuni (fusioni, nuovi codici Istat) |

`punti_comuni.py` legge i centri abitati e le quote da repository privati. Per leggerli il workflow mensile usa il secret `DATI_TOKEN`, un token con accesso in lettura. Se il secret manca, i comuni già presenti mantengono il loro punto e solo i comuni nuovi ricevono un punto calcolato dal confine Istat.

## Fonti

- Previsioni: modello ICON-2I, Agenzia ItaliaMeteo / Arpae Emilia-Romagna, distribuito da MeteoHub (`meteohub.agenziaitaliameteo.it`) come open data
- Previsioni a 15 giorni: adattato da "ECMWF IFS 15-day Forecast Data" di ECMWF, licenza CC BY 4.0, https://data.ecmwf.int/forecasts/
- Confini comunali e provinciali: Istat
- Centri abitati: © contributori OpenStreetMap (ODbL)
- Quote delle case comunali: D.P.R. 412/1993, Tabella A
