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

## punti_comuni.csv

Il punto usato per ogni comune: `lat`, `lon`, `altitudine` del comune, `quota_modello` del punto di griglia, `distanza_punto_griglia_km` e `correzione_temperatura` applicata in °C.

## stato.json

Corsa del modello (`corsa`, AAAAMMGGHH in UTC), momento dell'elaborazione, prima e ultima ora previste, numero di comuni per giorno ed eventuali avvisi.
