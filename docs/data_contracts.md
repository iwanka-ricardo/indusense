# Contrats de données BRONZE (format v2)

Un contrat (`config/bronze/<table>.yml`) décrit une source : comment la lire,
où la charger, quelles colonnes elle contient et quelles transformations
devront être exécutées en SILVER. Il **génère** la table `bronze.<table>` et
**pilote** l'ingestion : le code ne contient aucun nom de colonne.

Modèle et règles : `src/indusense/contracts/bronze.py`. JSON Schema (autocomplétion
dans l'éditeur) : `config/schema/bronze.v2.schema.json`, régénéré par `make schemas`.

## Contrats actuels

| Contrat | Source | Table | Clé naturelle |
|---|---|---|---|
| `telemetry.yml` | `data/incoming/telemetry.csv` | `bronze.telemetry` | `machine_id, timestamp` |
| `releves_incidents.yml` | `data/incoming/releves_incidents.csv` | `bronze.releves_incidents` | `incident_id` |
| `machine.yml` | `data/incoming/machine.sql` (INSERT `machine`) | `bronze.machine` | `machine_code` |
| `maintenance.yml` | `data/incoming/machine.sql` (INSERT `maintenance`) | `bronze.maintenance` | `maintenance_id` |

## Structure

```yaml
# yaml-language-server: $schema=../schema/bronze.v2.schema.json
version: "2.0.0"            # version sémantique du contrat
kind: BRONZE
description: …               # devient le commentaire de la table

source:
  path: data/incoming/telemetry.csv   # relatif à la racine du projet
  format: CSV                          # CSV | SQL
  encoding: utf-8                      # vérifié, jamais deviné
  timezone: null                       # fuseau IANA des horodatages ; null = inconnu
  csv: {field_delimiter: ",", quote_char: '"', has_header: true}
  # sql: {table: machine, dialect: postgres}   (format SQL)

target:
  schema: bronze
  table: telemetry
  natural_key: [machine_id, timestamp]  # grain métier : doublons de clé détectés

columns:
  - source_name: temperature_c   # nom exact dans la source
    target_name: temperature_c   # défaut : source_name
    type: NUMBER                 # TEXT NUMBER DATE TIME TIMESTAMP TIMESTAMPTZ BOOLEAN IDENTIFIER
    silver_name: temperature_c   # nom harmonisé prévu en SILVER
    silver_type: DOUBLE PRECISION
    unit: CELSIUS
    nullable: true               # contrôlé et signalé, jamais imposé en BRONZE
    pii: false                   # donnée personnelle -> ANO obligatoire
    description: …

transformations:             # déclarées, exécutées en SILVER (status toujours "declared")
  - code: IMP                # MERGE NORM STD ENC ANO DEL IMP OUT
    columns: [temperature_c]
    method: null             # null = à définir avec le métier
    params: {}
    reason: …                # justification obligatoire

open_questions:              # décisions métier à obtenir avant SILVER
  - "…"
```

## Règles de validation

`make contracts` valide tous les contrats ; toutes les erreurs sont listées ensemble,
localisées par fichier et chemin.

**Structure** : clé inconnue refusée (faute de frappe), identifiants SQL en minuscules
(`^[a-z][a-z0-9_]*$`, le préfixe `_` est réservé aux colonnes techniques), encodage
et fuseau existants, options cohérentes avec le format.

**Cohérence** :
- noms source et cible uniques ; aucun conflit avec un miroir `<nom>_raw` ;
- la clé naturelle et les transformations ne référencent que des colonnes déclarées ;
- `MERGE` : au moins 2 colonnes et une colonne `target` nouvelle ;
- toute colonne `pii: true` a une transformation `ANO`, et réciproquement ;
- deux contrats ne chargent pas la même table ni ne décrivent la même source.

**À l'ingestion** : les colonnes reçues doivent correspondre exactement aux
`source_name` (comparaison à l'identique : casse, espaces, accents). Colonne absente,
non déclarée ou en double : la source est refusée. Ordre différent : avertissement
seulement (association par nom).

## Ajouter une source

1. Déposer le fichier dans `data/incoming/`.
2. Écrire `config/bronze/<table>.yml` (s'aider du profil : notebook `identites_fichiers.ipynb`).
3. `make contracts` jusqu'à ce que le contrat soit valide.
4. `make revision m="bronze <table>"` puis **relire** la migration générée.
5. `make migrate`, puis `make check-schema` (aucune opération en attente).
6. Ingérer la seule nouvelle source : `uv run python -m indusense.cli bronze --table <table>`.
7. Lire `artifacts/ingestion/data_dictionary.json` : types inférés ≠ déclarés,
   `nullable` violés, erreurs de conversion → corriger le contrat ou ouvrir une question.

## Modifier un contrat

| Changement | Version | Migration |
|---|---|---|
| question ouverte, justification d'une transformation | correctif `x.y.Z` | non |
| description, unité, `pii` (portés par les commentaires SQL) | correctif `x.y.Z` | oui : commentaires (`make revision`) |
| transformation déclarée, `silver_*` | mineure `x.Y.0` | non |
| colonne ajoutée / retirée / renommée, type changé | majeure `X.0.0` | oui, à relire (`ALTER`, données existantes) |

Toujours terminer par `make check-schema`. Chaque lot enregistre `contract_version`
et l'empreinte SHA-256 du fichier : on sait quelle règle exacte a été appliquée.
