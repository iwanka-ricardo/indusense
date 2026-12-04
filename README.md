# INDUSENSE — pipeline de données industrielles

Transformer des données industrielles brutes (télémétrie, incidents, référentiel
machines, maintenances) en données fiables pour l'analyse et la maintenance
prédictive, selon une architecture en trois couches :

> **BRONZE conserve et trace. SILVER transforme et justifie. GOLD prépare et exploite.**

| Couche | État | Rôle |
|---|---|---|
| BRONZE | ✅ livrée (v0.1.0) | Ingestion sans perte, empreintes, traçabilité, idempotence, rapports |
| SILVER | à venir | Exécution des transformations déclarées, qualité, dédoublonnage, imputation |
| GOLD | à venir | Features, fenêtres temporelles, labels, jeux d'entraînement |

## Démarrage rapide

Prérequis : Docker, [uv](https://docs.astral.sh/uv/), Python ≥ 3.15.

```bash
make env        # crée .env depuis .env.example (puis remplacer les mots de passe)
make up         # PostgreSQL, pgAdmin, Prometheus, Alertmanager, Grafana
make migrate    # crée les schémas meta, bronze, silver, gold et les tables BRONZE
# déposer les fichiers sources dans data/incoming/ (jamais versionnés)
make bronze     # ingestion BRONZE + rapports dans artifacts/ingestion/
make test       # tests unitaires et d'intégration (make test-unit : sans Docker)
```

`make help` liste toutes les commandes.

## Organisation

```text
config/bronze/          contrats YAML : une source = un contrat (pilotent tout le pipeline)
config/schema/          JSON Schema des contrats BRONZE (silver/gold/pipeline : réservés, vides)
src/indusense/
  common/               empreintes, sérialisation, types, métadonnées, base de données
  contracts/            modèle et validation des contrats
  ingestion/            readers CSV / SQL, encodage, profilage, validation des colonnes
  bronze/               construction des tables, conversion, chargement, pipeline, rapports
  silver/, gold/, api/  squelettes vides des étapes suivantes (make api n'est pas encore opérationnel)
  db/models/            modèles SQLAlchemy (source de vérité des migrations)
migrations/             migrations Alembic (seul outil d'évolution du schéma)
artifacts/ingestion/    rapport d'ingestion et dictionnaire de données (générés, non versionnés)
  identities/           cartes d'identité de l'exploration initiale (20/11, identites_fichiers.ipynb) :
                        trace historique, non maintenue (chemins datas/, types provisoires)
data/incoming/          fichiers sources reçus (exclus de Git : données personnelles)
docs/                   architecture, contrats, exploitation, décisions
```

## Documentation

- [Architecture BRONZE](docs/architecture.md) : parcours d'un fichier, tables, traçabilité, idempotence
- [Contrats de données](docs/data_contracts.md) : BRONZE (format v2) et SILVER (format v1), ajouter ou modifier une source
- [Runbook](docs/runbook.md) : exploiter, diagnostiquer, relancer
- Décisions : [001 idempotence et versions de fichiers](docs/decisions/001-idempotence-et-versions-de-fichiers.md),
  [002 dédoublonnage](docs/decisions/002-politique-de-dedoublonnage.md),
  [003 imputation](docs/decisions/003-strategie-d-imputation.md),
  [004 pseudonymisation](docs/decisions/004-pseudonymisation-operateurs.md),
  [005 règles métier SILVER](docs/decisions/005-regles-metier-silver.md)
- [CHANGELOG](CHANGELOG.md)

## Données personnelles

Les fichiers sources contiennent des identifiants d'opérateurs : ils ne sont jamais
versionnés (`data/` est exclu de Git). En base, le schéma `bronze` n'est lisible que
par le propriétaire des tables et le rôle `indusense_bronze_reader`. La
pseudonymisation est réalisée en SILVER ([décision 004](docs/decisions/004-pseudonymisation-operateurs.md)).
