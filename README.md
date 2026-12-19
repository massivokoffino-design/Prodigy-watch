# Prodigy Index

Månedlig rangering av juniorer (under 18, 1800+) etter hvordan ratingen deres står seg mot **alle spillere i historien ved samme alder** – samme idé som chess.com sin Prodigy Watch, bygget på FIDEs offisielle ratinglister.

Ingen eksterne Python-pakker trengs (kun standardbiblioteket, Python 3.10+).

## Kom i gang

```bash
python run.py sync     # laster ned alle FIDE-lister siden 2001 (første gang: en stund)
python run.py build    # regner ut alle måneder siden 2015 og lager site/index.html
python run.py update   # månedlig: henter ny liste + bygger siste måned
python tests/test_all.py
```

Åpne `site/index.html`, eller server mappen `site/` (månedsvelgeren trenger en webserver, f.eks. `python -m http.server -d site`).

## Automatisk hver måned (GitHub)

1. Lag et nytt repo på GitHub og last opp hele mappen.
2. Settings → Pages → Source: **GitHub Actions**.
3. Actions → «Update Prodigy Index» → **Run workflow** (første kjøring henter alt).

Etterpå kjører den av seg selv 1.–5. hver måned og publiserer siden på `https://<bruker>.github.io/<repo>/`.

## Hvordan prodigy rank regnes

For hver junior med rating R ved alder A: rank = 1 + antall *andre* spillere i historien som hadde en rating **høyere enn R** på en liste der de var **A år eller yngre**. Uavgjort deler plass. Jentelista sammenligner bare med tidligere kvinnelige spillere. Åpen liste viser rank 1–100, jentelista 1–50. Inaktive spillere (flagg `i`) vises ikke (`INCLUDE_INACTIVE` i `pipeline/build.py`).

Alder måles på den 1. i listemåneden. Ukjent fødselsdato ⇒ 1. januar (eldst mulig, gir aldri for god rank). Slike aldre vises med `~`.

## Datafiler du bør fylle på

| Fil | Innhold |
|---|---|
| `data/birthdays.csv` | `fide_id,name,birthdate,source` – eksakte fødselsdatoer. Viktigst for presisjon hos de yngste. Navn matches mot FIDE-navnet uavhengig av rekkefølge; fide_id er sikrest. Startet med ~45 omtrentlige datoer (±3 dager) avledet fra alderne i Prodigy Watch okt. 2026 – bør verifiseres. |
| `data/history_extra.csv` | `fide_id,name,sex,birthdate,list_date,rating` – rekorder fra før 2001 (FIDE-lister 1971–2000, f.eks. fra OlimpBase) og andre kjente rekorder. Ta med fide_id når spilleren har en, ellers telles de dobbelt. |
| `data/lists/` | Lagrede juniorrader fra hver FIDE-liste (genereres av `sync`). |

## Kjente begrensninger

- FIDE-lister finnes for nedlasting fra 2001. Før det mangler data til `history_extra.csv` er fylt (påvirker særlig rekorder som Judit Polgar, Kamsky, Leko).
- 2001–2012 kom listene bare hver 3. / 2. måned, så rekordalderen fra den perioden blir litt grovere.
- Filnavnene hos FIDE har endret seg flere ganger; `pipeline/fide.py` prøver flere mønstre og hopper over måneder som ikke finnes (lagres i `data/lists/_missing.txt`).
