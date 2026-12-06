# Contrats de données

## BRONZE (format v2)

Un contrat (`config/bronze/<table>.yml`) décrit une source : comment la lire,
où la charger, quelles colonnes elle contient et quelles transformations
devront être exécutées en SILVER. Il **génère** la table `bronze.<table>` et
**pilote** l'ingestion : le code ne contient aucun nom de colonne.

Modèle et règles : `src/indusense/contracts/bronze.py`. JSON Schema (autocomplétion
dans l'éditeur) : `config/schema/bronze.v2.schema.json`, régénéré par `make schemas`.

### Contrats actuels

| Contrat | Source | Table | Clé naturelle |
|---|---|---|---|
| `telemetry.yml` | `data/incoming/telemetry.csv` | `bronze.telemetry` | `machine_id, timestamp` |
| `releves_incidents.yml` | `data/incoming/releves_incidents.csv` | `bronze.releves_incidents` | `incident_id` |
| `machine.yml` | `data/incoming/machine.sql` (INSERT `machine`) | `bronze.machine` | `machine_code` |
| `maintenance.yml` | `data/incoming/machine.sql` (INSERT `maintenance`) | `bronze.maintenance` | `maintenance_id` |

### Structure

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

### Règles de validation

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

### Ajouter une source

1. Déposer le fichier dans `data/incoming/`.
2. Écrire `config/bronze/<table>.yml` (s'aider du profil : notebook `identites_fichiers.ipynb`).
3. `make contracts` jusqu'à ce que le contrat soit valide.
4. `make revision m="bronze <table>"` puis **relire** la migration générée.
5. `make migrate`, puis `make check-schema` (aucune opération en attente).
6. Ingérer la seule nouvelle source : `uv run python -m indusense.cli bronze --table <table>`.
7. Lire `artifacts/ingestion/data_dictionary.json` : types inférés ≠ déclarés,
   `nullable` violés, erreurs de conversion → corriger le contrat ou ouvrir une question.

### Modifier un contrat

| Changement | Version | Migration |
|---|---|---|
| question ouverte, justification d'une transformation | correctif `x.y.Z` | non |
| description, unité, `pii` (portés par les commentaires SQL) | correctif `x.y.Z` | oui : commentaires (`make revision`) |
| transformation déclarée, `silver_*` | mineure `x.Y.0` | non |
| colonne ajoutée / retirée / renommée, type changé | majeure `X.0.0` | oui, à relire (`ALTER`, données existantes) |

Toujours terminer par `make check-schema`. Chaque lot enregistre `contract_version`
et l'empreinte SHA-256 du fichier : on sait quelle règle exacte a été appliquée.

## SILVER (format v1)

Le dossier `config/silver/` décrit les tables SILVER et les traitements qui les
produisent. Chaque document est identifié par son champ `kind`. Les règles métier
appliquées sont celles de la [décision 005](decisions/005-regles-metier-silver.md).

Modèle et règles : `src/indusense/contracts/silver.py`. JSON Schema :
`config/schema/silver.v1.schema.json`, régénéré par `make schemas`.
Validation : `make contracts`.

### Documents

| Fichier | `kind` | Rôle |
|---|---|---|
| `telemetry.yml`, `releves_incidents.yml`, `maintenance.yml`, `machine.yml` | `SILVER_TABLE` | schéma d'une table SILVER : colonnes, origine BRONZE, transformation, colonnes écartées |
| `units.yml` | `SILVER_UNITS` | catalogue des unités (aucune conversion en v1) |
| `anonymization.yml` | `SILVER_ANONYMIZATION` | sort de chaque donnée personnelle : pseudonymisée ou écartée |
| `deduplication.yml` | `SILVER_DEDUPLICATION` | clé, ligne conservée, tolérances, quarantaine |
| `imputation.yml` | `SILVER_IMPUTATION` | méthode, durée maximale comblée, barrière (maintenance) |
| `outliers.yml` | `SILVER_OUTLIERS` | détection statistique et bornes physiques, signalement seulement |
| `quality_rules.yml` | `SILVER_QUALITY_RULES` | contrôles (clés étrangères, plages, valeurs autorisées, créneaux horaires) |

### Colonne d'une table SILVER

```yaml
- name: measured_at            # nom SILVER
  type: TIMESTAMPTZ            # type SQL
  sources: [timestamp]         # colonne(s) BRONZE d'origine (vide : colonne calculée)
  transform:                   # absent : copie typée de l'unique source
    code: STD                  # STD, MERGE, NORM, ENC, ANO, DERIVE
    method: to_utc_v1          # méthode versionnée
    params: {}
    reason: Pourquoi cette transformation.
    decision: ADR 005 règles 1 et 2
  nullable: false
  unit: CELSIUS                # code du document units
  description: Début de l'heure de mesure, en UTC.
```

Les traitements qui portent sur des lignes (dédoublonnage, imputation, valeurs
aberrantes, règles de qualité) sont décrits dans les documents de règles.

### Règles de cohérence

Vérifiées au chargement, entre documents et avec les contrats BRONZE :

- chaque colonne BRONZE est **reprise** (`sources`) ou **écartée** (`dropped`, avec justification) ;
- une colonne BRONZE `pii: true` n'est jamais reprise en clair : transformation `ANO`
  ou `dropped`, et une règle dans `anonymization.yml` ;
- un horodatage BRONZE sans fuseau impose `source.timezone` ;
- un horodatage BRONZE sans fuseau n'est jamais copié tel quel en `TIMESTAMPTZ`
  (transformation `STD to_utc_v1` obligatoire) ;
- une colonne copiée garde l'unité de sa source BRONZE, ou déclare une conversion
  (`conversions` de `units.yml` : valeur × `factor` + `offset`) ;
- les unités, les tables et les colonnes citées par les règles existent ;
- les valeurs aberrantes sont toujours `FLAG`, jamais supprimées ;
- un seul document de chaque sorte de règles.

### Tables générées

Comme en BRONZE, chaque contrat de table génère la table `silver.<table>`
(`src/indusense/silver/schema_builder.py`) ; une modification de contrat se
traduit par `make revision`, une migration relue, puis `make migrate`.

| Colonne | Rôle |
|---|---|
| `_run_id` | exécution SILVER ayant produit la ligne (`meta.silver_runs`) |
| `_batch_id`, `_source_hash`, `_row_number` | ligne BRONZE d'origine (traçabilité) |
| `_quality_flags` | indicateurs de qualité ; NULL si aucun |
| colonnes du contrat | type définitif, `NOT NULL` appliqué, clé primaire du contrat |

Tables fixes : `meta.silver_runs` (une ligne par exécution : versions de la
configuration, version BRONZE lue, volumes) et `silver.quarantine` (lignes écartées).
Aucune clé étrangère entre tables SILVER : l'intégrité est contrôlée par
`quality_rules.yml`, qui met en quarantaine ou signale selon la règle.

### Indicateurs de qualité

Une ligne conservée malgré un problème porte un indicateur dans la colonne technique
`_quality_flags`, rangé par colonne (`_row` : la ligne entière) :

| Indicateur | Posé par |
|---|---|
| `DUPLICATE_KEY` | dédoublonnage : ligne conservée parmi plusieurs de même clé |
| `CAST_ERROR` | validation : valeur BRONZE non convertible, arrivée NULL |
| `IMPUTED`, `SENSOR_GAP` | imputation |
| `OUTLIER`, `OUT_OF_BOUNDS` | valeurs aberrantes |
| identifiant d'une règle `FLAG` (`production_during_maintenance`…) | règles de qualité |

Une ligne écartée est déplacée dans `silver.quarantine` avec la règle et le motif :
`type_conversion`, méthode de colonne (`to_utc_v1`, `merge_local_datetime_v1`),
`duplicate_removed`, `duplicate_conflict`, `not_null`, `primary_key_duplicate`
(clé encore présente plusieurs fois dans une table sans règle de dédoublonnage :
tout le groupe), ou identifiant d'une règle `QUARANTINE`. Ordre de validation :
NOT NULL, unicité de la clé primaire, puis règles dans l'ordre du fichier ; une
ligne n'est écartée qu'une fois.

### Ordre de calcul des tables

Une table est calculée après celles qu'elle lit (clés étrangères, paramètres
`*_table` des dérivations) : `machine`, `releves_incidents`, `maintenance`,
`telemetry`. Une dépendance circulaire est refusée par `make contracts`.

### Modifier un contrat SILVER

Toute modification d'un paramètre (seuil, méthode, correspondance) change le
résultat : nouvelle version du document, puis recalcul complet de SILVER
(`make silver`). L'empreinte de configuration (`config_hash`) enregistrée par
chaque exécution change dès qu'un octet d'un document change. Une
nouvelle logique de méthode impose un nouveau suffixe (`_v2`).
