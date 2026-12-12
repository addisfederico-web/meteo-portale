# Previsioni meteo per comune: contenuto dei file

Ultima corsa del modello ICON-2I (Agenzia ItaliaMeteo). La corsa usata e l'intervallo coperto sono indicati in `stato.json`. Gli orari sono in ora italiana. I comuni sono identificati dal codice Istat a 6 cifre.

## previsioni_giornaliere.csv

Una riga per comune e giorno. Compaiono solo i giorni coperti dal modello per almeno 8 ore: con la corsa delle 12 il giorno in corso parte dal pomeriggio, e l'intervallo effettivo è indicato in `dalle` e `alle`.

| Colonna | Significato |
|---|---|
| `codice_istat`, `comune`, `sigla_provincia` | Comune |
| `data` | Giorno (AAAA-MM-GG) |
| `ore_previste`, `dalle`, `alle` | Ore del giorno coperte dalla previsione |
| `temperatura_min`, `temperatura_max` | °C, corrette per la quota del comune |
| `precipitazione_mm` | Pioggia e neve totali (mm di acqua) |
| `ore_pioggia` | Ore con almeno 0,1 mm |
| `neve_cm` | Neve fresca stimata (1 mm d'acqua ≈ 1 cm di neve) |
| `vento_medio_kmh`, `raffica_max_kmh` | Vento a 10 m |
| `direzione_vento` | Direzione prevalente di provenienza (N, NE, E, SE, S, SO, O, NO) |
| `nuvolosita_media` | % di cielo coperto |
| `umidita_media` | Umidità relativa % |
| `pressione_media_hpa` | Pressione al livello del mare |
| `codice_condizione`, `condizione` | Tempo prevalente: `sereno`, `poco_nuvoloso`, `nuvoloso`, `coperto`, `nebbia`, `pioggia_debole`, `pioggia`, `pioggia_forte`, `rovesci`, `neve`, `temporale` |
| `ore_sole` | Ore di sole stimate (criterio WMO: radiazione diretta normale ≥ 120 W/m²) |
| `radiazione_kwh_m2` | Energia solare totale ricevuta al suolo nella giornata (kWh/m²) |
| `nubi_basse_media`, `nubi_medie_media`, `nubi_alte_media` | % di cielo coperto per livello di nubi |
| `zero_termico_min_m` | Quota più bassa dello zero termico nella giornata (m) |
| `quota_neve_min_m` | Quota più bassa a cui può nevicare nella giornata (m) |
| `neve_al_suolo_max_cm` | Altezza massima del manto nevoso nel punto del modello (cm) |
| `temperatura_suolo_min`, `temperatura_suolo_max` | Temperatura della superficie del terreno (°C, corretta per la quota) |
| `cape_max` | Energia disponibile per i temporali (J/kg): sopra ~800 l'atmosfera è instabile |
| `indice_fulmini_max` | Indice di potenziale fulmini del modello (LPI, J/kg) |
| `rischio_temporali` | `alto` (temporale previsto o LPI ≥ 2), `medio` (LPI ≥ 0,5 o CAPE ≥ 800), `basso` |

## previsioni_orarie.csv.gz

Una riga per comune e ora, circa 72 ore. Il file è compresso con gzip.

| Colonna | Significato |
|---|---|
| `codice_istat` | Comune |
| `data_ora` | Ora locale con fuso (es. `2026-12-07T14:00+01:00`) |
| `temperatura` | °C, corretta per la quota |
| `umidita` | % |
| `precipitazione_mm`, `neve_cm` | Nell'ora precedente |
| `nuvolosita` | % |
| `vento_kmh`, `direzione_vento_gradi`, `direzione_vento` | Vento medio a 10 m e direzione di provenienza |
| `raffica_kmh` | Raffica massima nell'ora |
| `pressione_hpa` | Al livello del mare |
| `codice_ww` | Codice del tempo presente del modello (WMO 4677) |
| `condizione` | Stessi codici del file giornaliero |
| `nubi_basse`, `nubi_medie`, `nubi_alte` | % per livello di nubi |
| `zero_termico_m`, `quota_neve_m` | Quota dello zero termico e quota neve (m); vuota se il modello non la calcola |
| `neve_al_suolo_cm` | Altezza del manto nevoso (cm) |
| `radiazione_wm2`, `radiazione_diretta_wm2` | Radiazione solare globale e diretta al suolo, media dell'ora (W/m²) |
| `sole_minuti` | 60 se nell'ora c'è sole (criterio WMO), altrimenti 0 |
| `temperatura_suolo` | Temperatura della superficie del terreno (°C) |
| `cape` | Energia disponibile per i temporali (J/kg) |
| `indice_fulmini` | Indice di potenziale fulmini (LPI, J/kg) |

## previsioni_giornaliere_ecmwf.csv

Riepilogo giornaliero fino a 15 giorni dal modello ECMWF IFS (griglia di 0,25°, circa 25 km; temperatura corretta per la quota del comune). Compaiono solo i giorni coperti per almeno 18 ore. Colonne come il file ICON, più `giorno_previsione` (1 = oggi) e `ore_coperte`; mancano le ore di sole, che il modello non fornisce in modo diretto. `rischio_temporali` è stimato dall'instabilità (CAPE) e dalla pioggia.

## previsioni_ecmwf.csv.gz

Serie a intervalli di 3 ore (fino a +144 h) e di 6 ore (fino a +360 h). `data_ora` è la fine dell'intervallo; pioggia, neve, raffica e temperature minima/massima si riferiscono all'intervallo (`ore_intervallo`); le altre grandezze all'istante.

Fonte: adattato da "ECMWF IFS 15-day Forecast Data" di ECMWF, licenza CC BY 4.0, https://data.ecmwf.int/forecasts/

## punti_comuni.csv

Il punto usato per ogni comune: `lat`, `lon`, `altitudine` del comune, `quota_modello` del punto di griglia, `distanza_punto_griglia_km` e `correzione_temperatura` applicata in °C.

## stato.json

Corsa del modello (`corsa`, AAAAMMGGHH in UTC), momento dell'elaborazione, prima e ultima ora previste, numero di comuni per giorno ed eventuali avvisi.
