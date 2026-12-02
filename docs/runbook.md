# Runbook — exploitation de la couche BRONZE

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
puis `make bronze`. Le nouveau contenu a un nouveau hash : il est chargé entièrement
**à côté** de l'ancien, qui reste en BRONZE. Le choix de la version à utiliser se fait
en SILVER ([décision 001](decisions/001-idempotence-et-versions-de-fichiers.md)).

## Donner un accès en lecture à BRONZE

Le schéma `bronze` contient des données personnelles : aucun droit pour `PUBLIC`.

```sql
GRANT indusense_bronze_reader TO <utilisateur>;    -- donner l'accès
REVOKE indusense_bronze_reader FROM <utilisateur>; -- le retirer
```

## Tests

```bash
make test-unit   # sans Docker, ~1 s
make test        # + intégration : crée une base temporaire indusense_test_xxxx,
                 #   la migre, ingère deux fois, puis la supprime (nécessite make up)
```

Le test d'intégration génère ses fichiers sources à partir des contrats : il
n'utilise aucune donnée réelle. S'il est interrompu brutalement, une base
`indusense_test_*` peut rester : `DROP DATABASE "<nom>" WITH (FORCE);`.

## Évolution du schéma

Toujours par Alembic, jamais à la main : modifier le contrat ou le modèle,
`make revision m="…"`, relire la migration, `make migrate`, `make check-schema`.
Attention : le `downgrade` de la migration 0002 supprime les tables BRONZE et leurs données.
Une correction de données (ex. 0004 : `_cast_errors` JSON `null` -> NULL SQL) s'écrit à la main :
l'autogénération ne la détecte pas. Elle ne modifie jamais les valeurs sources (`*_raw`).
