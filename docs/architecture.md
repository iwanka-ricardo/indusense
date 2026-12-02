# Architecture — couche BRONZE

Référence : *INDUSENSE — Architecture et stratégie du pipeline de données* (§3, §6).
Ce document décrit ce qui est **implémenté** ; les choix structurants sont justifiés
dans les [décisions](decisions/).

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
| Schéma | migrations Alembic (0001 schémas, 0002 tables, 0003 droits, 0004 correction `_cast_errors`), table `meta.alembic_version` |
| Exécution | `run_id`, `batch_id` |
