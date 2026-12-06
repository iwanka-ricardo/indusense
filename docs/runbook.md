# Runbook — exploitation des couches BRONZE et SILVER

## Démarrer l'environnement

```bash
make env       # première fois : crée .env, puis remplacer les "change-me"
make up        # db (127.0.0.1:5432), pgAdmin (:8080), Prometheus (:9090), Alertmanager (:9093), Grafana (:3000)
make ps        # tous les services "Up", db "healthy"
make migrate   # applique les migrations (sans effet si déjà à jour)
make check-schema   # "No new upgrade operations detected."
```

## Ingérer

```bash
make bronze                                              # toutes les sources
uv run python -m indusense.cli bronze --table telemetry  # une ou plusieurs tables (--table répétable)
uv run python -m indusense.cli -v bronze                 # journalisation détaillée
```

Sortie attendue :

```text
table                      statut       lues  insérées  ignorées  err. cast
bronze.machine             SUCCESS        15        15         0          0
…
Rapport écrit : artifacts/ingestion/ingestion_report.json
Rapport écrit : artifacts/ingestion/data_dictionary.json
```

- **insérées** : nouvelles lignes ; **ignorées** : déjà présentes (même fichier, même numéro).
- Rejouer est sans risque : la seconde exécution affiche 0 insérée (idempotence).
- Code de sortie 0 si toutes les sources sont `SUCCESS`, 1 sinon (utilisable en CI ou cron).
- Le message `code non commité` signale que `code_version` finira par `-dirty` :
  le résultat ne sera pas reproductible à l'identique.

## Lire les résultats

Rapports : `artifacts/ingestion/ingestion_report.json` (par table) et
`data_dictionary.json` (par colonne). Points à examiner :
`potential_duplicates.natural_key.conflicts`, `missing_values`, `cast_errors`,
et dans le dictionnaire `quality_warnings` (nullable violé, type inféré différent).

Historique des lots :

```sql
SELECT started_at, target_table, status, rows_read, rows_inserted, rows_skipped,
       cast_error_rows, left(source_hash, 12) AS version, code_version, error_message
FROM meta.ingestion_batches
ORDER BY started_at DESC
LIMIT 20;
```

Versions chargées par table (une version = un `_source_hash`) :

```sql
SELECT _source_file, _source_hash, min(_ingested_at) AS chargee_le, count(*) AS lignes
FROM bronze.telemetry
GROUP BY 1, 2 ORDER BY 3;
```

Valeurs non convertibles :

```sql
SELECT _row_number, _cast_errors, temperature_c_raw
FROM bronze.telemetry
WHERE _cast_errors IS NOT NULL;
```

## Diagnostiquer un échec

| Message | Cause | Action |
|---|---|---|
| `fichier introuvable : data/incoming/…` | fichier non déposé ou mal nommé | déposer le fichier au chemin `source.path` du contrat |
| `le fichier n'est pas en utf-8 : octet N … décodable en ['cp1252']` | encodage réel ≠ déclaré | confirmer avec le fournisseur, corriger `source.encoding` (nouvelle version du contrat) |
| `colonnes attendues absentes` / `non déclarées` | dérive de schéma de la source | faire corriger la source **ou** faire évoluer le contrat ([data_contracts.md](data_contracts.md#modifier-un-contrat)) |
| `SourceReadError: … a N champs au lieu de M` ou `CSV mal formé` | ligne CSV mal formée | rollback effectué, lot `FAILED` : corriger le fichier (nouvelle version) |
| `OperationalError … connection refused` | base arrêtée | `make up`, `make ps` |
| `relation "bronze.x" does not exist` | migrations non appliquées | `make migrate` |

Aucune action de nettoyage n'est nécessaire après un échec : soit rien n'a été
chargé, soit le chargement a été annulé. Relancer `make bronze` après correction.

## Recevoir une nouvelle version d'un fichier

Remplacer le fichier dans `data/incoming/` (archiver l'ancien dans `data/archive/`),
puis `make bronze` et `make silver`. Le nouveau contenu a un nouveau hash : il est
chargé entièrement **à côté** de l'ancien, qui reste en BRONZE. SILVER lit la
dernière version chargée avec succès de chaque source et recalcule toutes les tables
([décision 001](decisions/001-idempotence-et-versions-de-fichiers.md)).

## Donner un accès en lecture à BRONZE

Le schéma `bronze` contient des données personnelles : aucun droit pour `PUBLIC`.

```sql
GRANT indusense_bronze_reader TO <utilisateur>;    -- donner l'accès
REVOKE indusense_bronze_reader FROM <utilisateur>; -- le retirer
```

## Calculer SILVER

Prérequis : `PSEUDONYMIZATION_KEY` renseignée dans `.env` (générée une fois, jamais
versionnée, sauvegardée : la changer change tous les pseudonymes), et un `make bronze`
réussi pour chaque source.

```bash
make silver                              # recalcul complet et publication
uv run python -m indusense.cli -v silver # journalisation détaillée
```

Sortie attendue :

```text
Exécution SILVER <run_id> : SUCCESS
table                          lues  publiées  quarant.  empreinte
silver.machine                   15        15         0  e975cd5151a4
silver.releves_incidents       1245      1245         0  c198c0500bd4
silver.maintenance              115       115         0  54112e2919e4
silver.telemetry             135626    134280      1346  afccb5653b0a
Rapport écrit : artifacts/silver/silver_report.json
Rapport écrit : artifacts/silver/silver_report.md
```

- Rejouer est sans risque : les tables sont remplacées, pas complétées. Sans
  changement (BRONZE, configuration, code), les **empreintes sont identiques**.
- Code de sortie 0 si l'exécution est `SUCCESS`, 1 sinon.
- Durée : de l'ordre de 20 s sur le jeu de référence (environ 450 Mo de mémoire). Sur
  une machine dont la mémoire est saturée (swap plein), elle peut atteindre plusieurs
  dizaines de minutes : libérer de la mémoire (fermer des applications, ou
  `docker compose stop grafana prometheus alertmanager admin`).

## Lire les résultats SILVER

Synthèse : `artifacts/silver/silver_report.md` ; détail (versions BRONZE lues,
volumes et indicateurs par colonne, statistiques par règle) : `silver_report.json`.

Historique des exécutions :

```sql
SELECT started_at, status, rows_read, rows_written, rows_quarantined,
       left(config_hash, 12) AS config, code_version, error_message
FROM meta.silver_runs
ORDER BY started_at DESC
LIMIT 10;
```

Lignes écartées par la dernière exécution réussie (les motifs citent des valeurs
pseudonymisées, jamais un nom ni un badge) :

```sql
SELECT target_table, rule, count(*)
FROM silver.quarantine
WHERE run_id = (SELECT run_id FROM meta.silver_runs WHERE status = 'SUCCESS'
                ORDER BY started_at DESC LIMIT 1)
GROUP BY 1, 2 ORDER BY 1, 2;
```

Lignes signalées par un indicateur :

```sql
SELECT measured_at, machine_code, _quality_flags
FROM silver.telemetry
WHERE _quality_flags ? 'temperature_c'           -- indicateur sur une colonne
   OR _quality_flags -> '_row' ? 'DUPLICATE_KEY'  -- indicateur sur la ligne
LIMIT 20;
```

Retrouver la ligne BRONZE d'origine d'une ligne SILVER : `_source_hash` et
`_row_number` (clé primaire de la table BRONZE).

## Diagnostiquer un échec SILVER

Une exécution en échec ne modifie pas les tables `silver.*` ; le motif est dans
`meta.silver_runs.error_message` et dans le rapport.

| Message | Cause | Action |
|---|---|---|
| `PSEUDONYMIZATION_KEY absente ou vide` | clé non renseignée dans `.env` | la renseigner (voir `.env.example`) ; reprendre **la même clé** qu'avant |
| `SourceVersionError: aucun lot SUCCESS pour bronze.x` | source jamais chargée avec succès | `make bronze`, corriger l'échec BRONZE |
| `SourceVersionError: … lignes pour la version …, N attendues` | lignes BRONZE de la version incomplètes | ne doit pas arriver (BRONZE ne supprime rien) : examiner `bronze.x` et `meta.ingestion_batches` |
| `ConfigError` au démarrage | contrat SILVER invalide | `make contracts`, corriger le document cité |
| `KeyError: 'méthode … non implémentée'` | méthode citée par un contrat et non enregistrée | corriger le nom (`_v1`…) ou ajouter la méthode |
| `OperationalError … connection refused` | base arrêtée | `make up`, `make ps` |
| `relation "silver.x" does not exist` | migrations non appliquées | `make migrate` |

**Exécution interrompue** (processus arrêté, machine redémarrée) : rien n'est publié,
mais la ligne reste `RUNNING` dans `meta.silver_runs` (le processus n'a pas pu
l'enregistrer). Après avoir vérifié qu'aucun `make silver` ne tourne, la clore :

```sql
UPDATE meta.silver_runs
SET status = 'FAILED', finished_at = now(), error_message = 'interrompue, aucune publication'
WHERE status = 'RUNNING' AND run_id = '<run_id>';
```

## Tests

```bash
make test-unit   # sans Docker, quelques secondes
make test        # + intégration : crée une base temporaire indusense_test_xxxx,
                 #   la migre, exécute BRONZE et SILVER deux fois, puis la supprime
                 #   (nécessite make up)
```

Les tests d'intégration génèrent leurs fichiers sources à partir des contrats : ils
n'utilisent aucune donnée réelle. `test_bronze_to_silver.py` vérifie aussi qu'aucun
nom ni badge n'apparaît dans `silver.*`, la quarantaine, `meta.silver_runs` et les
rapports. S'il est interrompu brutalement, une base
`indusense_test_*` peut rester : `DROP DATABASE "<nom>" WITH (FORCE);`.

## Évolution du schéma

Toujours par Alembic, jamais à la main : modifier le contrat ou le modèle,
`make revision m="…"`, relire la migration, `make migrate`, `make check-schema`.
Attention : le `downgrade` de la migration 0002 supprime les tables BRONZE et leurs données,
celui de la migration 0005 les tables SILVER (recalculables par `make silver`).
Une correction de données (ex. 0004 : `_cast_errors` JSON `null` -> NULL SQL) s'écrit à la main :
l'autogénération ne la détecte pas. Elle ne modifie jamais les valeurs sources (`*_raw`).
