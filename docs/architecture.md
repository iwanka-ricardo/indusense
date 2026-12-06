# Architecture — couches BRONZE et SILVER

Référence : *INDUSENSE — Architecture et stratégie du pipeline de données* (§3, §4, §6).
Ce document décrit ce qui est **implémenté** ; les choix structurants sont justifiés
dans les [décisions](decisions/). Partie SILVER : [plus bas](#couche-silver).

# Couche BRONZE

## Principes

BRONZE ne nettoie pas, ne supprime pas et ne corrige pas les données métier.
Une valeur surprenante, incorrecte ou manquante reste accessible.

- **Conservation** : chaque valeur source est gardée telle quelle (colonne `_raw`).
- **Traçabilité** : chaque ligne est reliée à son fichier, sa version (SHA-256) et son lot.
- **Idempotence** : rejouer l'ingestion ne crée aucun doublon technique.
- **Généricité** : aucun nom de colonne dans le code ; tout est piloté par les contrats YAML.
- **Explicabilité** : les transformations SILVER sont *déclarées* (avec leur justification), jamais exécutées ici.

## Parcours d'un fichier

```text
data/incoming/<fichier>
   │
   │  ingestion/encoding.py    encodage déclaré vérifié (position du 1er octet invalide)
   │  common/hashing.py        SHA-256 du fichier  ->  _source_hash
   │  ingestion/readers/       lecture CSV ou INSERT SQL (analysés, jamais exécutés)
   │  ingestion/validation.py  colonnes reçues = colonnes du contrat ?
   ▼
un seul passage sur les lignes
   │  ingestion/profiling.py   manquants, types inférés, doublons exacts et de clé
   │  bronze/caster.py         <col>_raw (texte) + <col> typée + _cast_errors
   │  bronze/loader.py         INSERT … ON CONFLICT DO NOTHING, par paquets, 1 transaction
   ▼
PostgreSQL : bronze.<table>  +  meta.ingestion_batches (1 lot par source et par exécution)
   │
   │  bronze/reports.py
   ▼
artifacts/ingestion/ingestion_report.json, data_dictionary.json
```

Orchestration : `bronze/pipeline.py` ; point d'entrée : `make bronze`
(`python -m indusense.cli bronze [--table NOM]`).

## Composants

| Module | Responsabilité | Dépend d'un domaine métier ? |
|---|---|---|
| `contracts/bronze.py` | Modèle du contrat v2, validation de structure et de cohérence | non |
| `ingestion/readers/` | `CsvReader`, `SqlReader`, registre format → reader | non |
| `ingestion/encoding.py` | Contrôle de l'encodage déclaré, BOM | non |
| `ingestion/validation.py` | Dérive de schéma (colonnes absentes, en trop, en double) | non |
| `ingestion/profiling.py` | Profil en un passage | non |
| `common/types.py` | Règles de conversion strictes, partagées profilage / chargement | non |
| `common/hashing.py`, `serialization.py` | SHA-256 fichier et ligne (`json-array-utf8-v1`), HMAC | non |
| `bronze/schema_builder.py` | Tables `bronze.*` construites depuis les contrats | non |
| `bronze/caster.py`, `loader.py` | Conversion sans perte, chargement idempotent, registre des lots | non |
| `bronze/pipeline.py`, `reports.py` | Orchestration, rapports | non |

Ajouter une source = écrire un contrat ([data_contracts.md](data_contracts.md)).
Ajouter un format = écrire un reader et l'enregistrer dans `ingestion/readers/registry.py`.

## Tables BRONZE

Construites par `schema_builder.py` à partir de chaque contrat, puis créées par
migration Alembic (les modèles sont la source de vérité, `make check-schema`
vérifie l'absence d'écart).

### Colonnes techniques (§3.4)

| Colonne | Type | Rôle |
|---|---|---|
| `_batch_id` | UUID, FK → `meta.ingestion_batches` | Lot d'ingestion |
| `_source_file` | TEXT | Chemin du fichier (relatif au projet) |
| `_source_hash` | CHAR(64) | SHA-256 des octets du fichier : identifie une **version** |
| `_row_number` | INTEGER | N° d'enregistrement dans la source (1 = premier, en-tête exclu) |
| `_row_hash` | CHAR(64) | SHA-256 des valeurs sources sérialisées : repère les contenus identiques |
| `_source_encoding` | TEXT | Encodage effectif de lecture |
| `_ingested_at` | TIMESTAMPTZ | Horodatage de l'ingestion |
| `_cast_errors` | JSONB | `{colonne: motif}` ; NULL SQL si aucune erreur (jamais le JSON `null`) |

Clé primaire : `(_source_hash, _row_number)`. Index : `_row_hash`, `_batch_id`.

### Colonnes sources (§3.3)

Pour chaque colonne du contrat :

- `<nom>_raw TEXT` : valeur d'origine, jamais modifiée (`''` et NULL restent distincts) ;
- `<nom>` typée selon le type déclaré (`NUMBER` → DOUBLE PRECISION, `DATE`, `TIME`,
  `TIMESTAMP`, `TIMESTAMPTZ`, `BOOLEAN`, `TEXT`/`IDENTIFIER` → TEXT).

Le type déclaré, l'unité, la description et la mention *donnée personnelle* sont
portés par les **commentaires SQL** des colonnes, pas répétés sur chaque ligne.
Toutes les colonnes sources sont nullables : `nullable: false` est contrôlé et
signalé dans le dictionnaire, jamais imposé (une ligne n'est jamais refusée).

### Conversion (§3.6)

| Situation | `_raw` | typée | `_cast_errors` |
|---|---|---|---|
| correcte | conservée | valeur convertie | — |
| vide (`''`, espaces, NULL) | conservée | NULL | — (pas une erreur) |
| incorrecte (`n/a`, `25,4`, `20250601`…) | conservée | NULL | `{colonne: motif}` |

Les formats acceptés sont stricts (`common/types.py`) : une valeur douteuse est
signalée, jamais devinée ni remplacée par zéro. Aucune conversion de fuseau horaire.

## Idempotence (§3.5)

`PRIMARY KEY (_source_hash, _row_number)` + `INSERT … ON CONFLICT DO NOTHING` :

| Cas | Effet |
|---|---|
| même fichier rejoué | même hash, mêmes numéros : 0 insertion (`rows_skipped` = lignes lues) |
| lignes identiques dans un fichier | numéros différents : toutes conservées, repérées par `_row_hash` |
| fichier modifié | nouveau hash : nouvelle version chargée entièrement, l'ancienne reste |

Politique de versions : [décision 001](decisions/001-idempotence-et-versions-de-fichiers.md).

## Lots et atomicité

`meta.ingestion_batches` : un lot par source et par exécution (`run_id` regroupe
les lots d'une exécution). Il conserve la source (fichier, SHA-256, taille,
encodage), les versions (contrat, empreinte du contrat, code + commit Git,
convention de sérialisation), les volumes (lus, insérés, déjà présents, erreurs
de conversion), le statut et des indicateurs de profilage agrégés (`details`,
sans aucune valeur source).

| Moment de l'échec | Lignes | Lot |
|---|---|---|
| avant chargement (fichier absent, encodage, colonnes) | aucune | aucun ; motif dans le rapport |
| pendant le chargement (ligne mal formée, base…) | rollback complet | `FAILED` + message |
| aucun | toutes insérées | `SUCCESS` |

Le lot est écrit dans des transactions séparées des lignes : la trace d'un échec
subsiste après le rollback. Une source en échec n'interrompt pas les autres ;
`make bronze` sort alors avec le code 1.

## Rapports (§3.10)

`artifacts/ingestion/` (non versionnés, régénérés à chaque exécution) :

- `ingestion_report.json` : par table, lot, empreinte, volumes, doublons potentiels
  (exacts et de clé naturelle, conflits), manquants, erreurs de conversion, statut,
  avertissements, transformations déclarées, questions ouvertes ;
- `data_dictionary.json` : par colonne, noms source / cible / `_raw`, types déclaré,
  inféré et SILVER, unité, description, taux de nulls, min/max, alertes qualité.

Chaque fichier garde la dernière entrée de chaque table : une exécution partielle
(`--table`) ne remplace que ses tables. Pour une colonne `pii: true`, aucune valeur
n'est publiée (ni min/max, ni exemple).

## Sécurité

- `data/` est exclu de Git ; le dépôt est public.
- Migration 0003 : aucun droit pour `PUBLIC` sur le schéma `bronze` ; lecture
  réservée au rôle `indusense_bronze_reader` (attribution explicite, voir le
  [runbook](runbook.md#donner-un-accès-en-lecture-à-bronze)).
- Pseudonymisation en SILVER : [décision 004](decisions/004-pseudonymisation-operateurs.md).

## Versionnement (§6.3)

| Élément | Où |
|---|---|
| Code | `code_version` du lot : version du paquet + commit Git (`-dirty` si non commité) |
| Contrat | `contract_version` (sémantique) + `contract_hash` (SHA-256 du fichier) |
| Hash de ligne | `serialization_scheme` (`json-array-utf8-v1`) |
| Schéma | migrations Alembic (0001 schémas, 0002 tables, 0003 droits, 0004 correction `_cast_errors`, 0005 tables SILVER), table `meta.alembic_version` |
| Exécution | `run_id`, `batch_id` |

# Couche SILVER

## Principes

SILVER transforme et justifie : chaque transformation est déclarée dans un contrat
(`config/silver/*.yml`), appliquée par une méthode versionnée et tracée.

- **Recalcul complet** : une exécution relit la dernière version BRONZE de chaque
  source et recalcule toutes les tables ([001](decisions/001-idempotence-et-versions-de-fichiers.md),
  [005](decisions/005-regles-metier-silver.md) règle 12).
- **Signaler plutôt que supprimer** : une ligne douteuse est conservée avec un
  indicateur (`_quality_flags`) ; seule une ligne inutilisable part en quarantaine,
  avec la règle et le motif.
- **Tout ou rien** : une erreur laisse les tables `silver.*` inchangées.
- **Idempotence** : mêmes versions BRONZE, même configuration et même code donnent
  le même contenu (empreinte SHA-256 enregistrée).
- **Minimisation** : seules les colonnes BRONZE citées par les contrats sont lues ;
  le nom de l'opérateur n'est jamais lu, le badge est pseudonymisé.
- **Généricité** : le code ne connaît aucune table ; tout vient des contrats.

## Parcours d'une exécution

```text
make silver  (python -m indusense.cli silver)
   │  anonymizer.pseudonymization_key  clé PSEUDONYMIZATION_KEY absente : arrêt immédiat
   │  lineage.start_run                meta.silver_runs : RUNNING (empreinte de config/silver/*.yml)
   │  lineage.read_sources             dernier lot SUCCESS de chaque source, lignes lues par
   │                                   _source_hash, un même instantané (REPEATABLE READ)
   ▼
pour chaque table, dans l'ordre des dépendances (machine, releves_incidents, maintenance, telemetry) :
   renommage → unités → STD (UTC) → MERGE (date + heure) → ANO (HMAC, colonnes personnelles retirées)
   → ENC → NORM → DERIVE (in_maintenance, liens incident) → types définitifs
   → dédoublonnage → validation → valeurs aberrantes → imputation
   ▼
publisher.publish     une transaction, sous verrou : DELETE + INSERT de chaque silver.<table>,
                      lignes écartées ajoutées à silver.quarantine
lineage.finish_run    SUCCESS (volumes, versions BRONZE lues, statistiques, empreintes) ou FAILED
reports.write_reports artifacts/silver/silver_report.json, silver_report.md
```

Orchestration : `silver/pipeline.py` (`transform` sans base de données, `run_silver`).

## Composants

| Module | Responsabilité |
|---|---|
| `contracts/silver.py` | Modèle du contrat v1, cohérence entre documents et avec BRONZE, ordre des tables |
| `silver/schema_builder.py` | Tables `silver.*` construites depuis les contrats |
| `silver/lineage.py` | Version BRONZE lue, lecture minimale, empreinte de configuration, `meta.silver_runs` |
| `silver/transformers/base.py`, `registry.py` | `SilverFrame` (BRONZE en lecture seule, colonnes SILVER, indicateurs, quarantaine), méthodes de colonne versionnées |
| `silver/transformers/*.py` | renommage, unités, types, UTC, fusion, pseudonymisation, encodages, normalisation, dérivations, dédoublonnage, valeurs aberrantes, imputation |
| `silver/validator.py` | NOT NULL, unicité de la clé primaire, règles de `quality_rules.yml`, `CAST_ERROR` |
| `silver/publisher.py` | Publication transactionnelle, quarantaine, empreinte du contenu |
| `silver/pipeline.py`, `reports.py` | Orchestration, rapport |

Ajouter une méthode de colonne = une fonction décorée `@column_method("nom_v1", CODE)`,
citée par un contrat.

## Tables SILVER

Générées depuis les contrats (migration 0005) : types définitifs, `NOT NULL` et clé
primaire appliqués. Colonnes techniques : `_run_id` (FK `meta.silver_runs`),
`_batch_id`, `_source_hash`, `_row_number` (ligne BRONZE d'origine), `_quality_flags`
(JSONB, NULL si aucun indicateur). Aucune clé étrangère entre tables SILVER :
l'intégrité est contrôlée par les règles de qualité. Détail des colonnes, indicateurs
et règles : [data_contracts.md](data_contracts.md#silver-format-v1).

| Table | Rôle |
|---|---|
| `silver.machine`, `silver.releves_incidents`, `silver.maintenance`, `silver.telemetry` | tables métier, contenu de la dernière exécution réussie |
| `silver.quarantine` | lignes écartées : exécution, règle, document et version, motif, ligne BRONZE, valeurs (pseudonymisées) ; historique de toutes les exécutions |
| `meta.silver_runs` | une ligne par exécution : statut, code, empreinte et versions de la configuration, versions BRONZE lues, volumes, statistiques par règle (`details`) |

## Quarantaine et indicateurs

| Étape | Ligne écartée (quarantaine) | Ligne signalée (indicateur) |
|---|---|---|
| types, UTC, fusion | valeur non convertible, heure locale ambiguë ou inexistante | — |
| dédoublonnage | doublons de la ligne conservée (`duplicate_removed`), groupe hors tolérance (`duplicate_conflict`) | `DUPLICATE_KEY` |
| validation | NOT NULL, clé primaire en double, règle `QUARANTINE` (clé étrangère, valeur autorisée, plage) | règle `FLAG`, `CAST_ERROR` |
| valeurs aberrantes | jamais | `OUTLIER`, `OUT_OF_BOUNDS` |
| imputation | jamais | `IMPUTED`, `SENSOR_GAP` |

## Publication et reproductibilité

| Élément | Où |
|---|---|
| Version BRONZE lue | `meta.silver_runs.sources` : lot, `_source_hash`, lignes, par table |
| Configuration | `config_hash` (SHA-256 de `config/silver/*.yml`) et `config_versions` |
| Code | `code_version` (paquet + commit Git, `-dirty` si non commité) |
| Méthodes | nom versionné (`to_utc_v1`, `hmac_sha256_v1`…) dans les contrats |
| Résultat | `details.tables.<table>.content_hash` : identique d'une exécution à l'autre si rien ne change |

Deux exécutions ne publient jamais en même temps (`pg_advisory_xact_lock`) ; un
lecteur voit l'état précédent jusqu'à la validation de la transaction.

## Sécurité

- Clé de pseudonymisation dans `.env` (jamais versionnée) ; la changer change tous
  les pseudonymes ([004](decisions/004-pseudonymisation-operateurs.md)).
- Les colonnes BRONZE personnelles sont retirées du frame de travail juste après la
  pseudonymisation : quarantaine, statistiques et rapports n'y ont pas accès.
- Le rapport ne contient que des comptages ; les motifs de quarantaine (qui citent
  des valeurs, pseudonymisées) restent en base.
