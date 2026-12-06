# Changelog

Format : [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) ;
versions : [SemVer](https://semver.org/lang/fr/).

## [Unreleased]

## [0.2.0] - 2026-12-06 — SILVER : données nettoyées, tracées et pseudonymisées

### Ajouté

- Décision 005 : règles métier SILVER validées avec le métier (fuseau UTC,
  dédoublonnage, imputation, lien maintenance ↔ incident, pseudonymisation du
  badge et suppression du nom, gravité 1-5, capacités nominales).
- Contrat SILVER v1 (`config/silver/`, `contracts/silver.py`, JSON Schema
  `silver.v1.schema.json`) : 4 contrats de table et 6 documents de règles,
  validés entre eux et avec les contrats BRONZE (`make contracts`).
- Migration 0005 : tables `silver.*` générées depuis les contrats (types
  définitifs, NOT NULL, colonnes de traçabilité `_run_id`, `_batch_id`,
  `_source_hash`, `_row_number`, `_quality_flags`), `silver.quarantine` et
  `meta.silver_runs`.
- `silver/lineage.py` : version BRONZE lue par SILVER (dernier lot SUCCESS,
  lignes lues par `_source_hash`, contrôle du nombre de lignes), lecture des
  seules colonnes citées par les contrats (minimisation), lecture de toutes les
  tables dans un même instantané, empreinte de la configuration SILVER,
  enregistrement des exécutions dans `meta.silver_runs`.
- Transformations SILVER, interface commune (`silver/transformers/base.py`) :
  `SilverFrame` (colonnes BRONZE en lecture seule, colonnes SILVER construites,
  indicateurs de qualité, quarantaine), registre des méthodes de colonne
  versionnées (`silver/registry.py`), renommage, conversion d'unités (déclarée
  dans `units.yml`), types SILVER définitifs (valeur non convertible mise en
  quarantaine) et méthode `to_utc_v1` (heure locale ambiguë ou inexistante mise
  en quarantaine).
- Méthode MERGE `merge_local_datetime_v1` : `date + time` des incidents (heure de
  Paris) -> `incident_at` en UTC ; date ou heure illisible, heure ambiguë ou
  inexistante (changement d'heure) mises en quarantaine.
- Dédoublonnage (`Deduplicator`, `deduplication.yml`) : première ligne conservée
  avec l'indicateur `DUPLICATE_KEY`, lignes écartées tracées (`duplicate_removed`) ;
  groupe hors tolérance (0,5 °C, 1 bar, pièces) mis en quarantaine
  (`duplicate_conflict`). Télémétrie réelle : 1 340 groupes, 1 346 lignes
  écartées, 0 conflit, 134 280 lignes (grille complète).
- Pseudonymisation (`Anonymizer`, méthode ANO `hmac_sha256_v1`) : badge ->
  `operator_key` (HMAC-SHA-256, clé `PSEUDONYMIZATION_KEY` lue dans `.env`,
  arrêt si absente) ; colonnes BRONZE personnelles retirées du frame après calcul ;
  `operator_name` jamais lue.
- Encodages ENC `map_v1` (équipes, types de maintenance ; valeur inconnue
  conservée pour la validation) et `ordinal_v1` (rang de criticité) ;
  normalisation NORM `normalize_text_v1` (forme Unicode, espaces, casse, accents
  conservés, texte vide -> absent).
- Dérivations DERIVE (`silver/transformers/deriver.py`) : `in_maintenance`
  (heure chevauchant une intervention), `incident_link_consistent` (lien saisi :
  même machine, incident antérieur) et `inferred_incident_id` (dernier incident
  de la même machine dans les 48 h, interventions réactives) ; une table
  d'incidents vide ne fait pas échouer le calcul.
- Validation (`silver/validator.py`) : NOT NULL du contrat, règles de
  `quality_rules.yml` (RANGE, ALLOWED_VALUES, FOREIGN_KEY, TIME_WINDOW, condition
  `when`), indicateur `CAST_ERROR` ; ordre de calcul des tables déduit des
  dépendances (dépendance circulaire refusée).
- Valeurs atypiques (`OutlierDetector`, `outliers.yml`) : score robuste
  `robust_zscore_mad_v1` par machine (indicateur `OUTLIER`), bornes physiques
  (`OUT_OF_BOUNDS`), aucune suppression ni modification. Télémétrie réelle :
  2 330 heures signalées, suivies d'un incident dans les 24 h dans 74,8 % des cas
  (16,8 % en moyenne).
- Imputation (`Imputer`, `imputation.yml`) : interpolation linéaire dans le temps,
  par machine, des séries de 3 h au plus (`IMPUTED`) ; sinon valeur absente
  (`SENSOR_GAP`, motif : bord de série, série trop longue, maintenance, appui sur
  une valeur atypique). Télémétrie réelle : aucune série de moins de 4 h, donc
  aucune valeur comblée ; seuil à revoir avec le métier (ADR 003).
- Pipeline SILVER (`silver/pipeline.py`, `make silver`, commande `silver` du CLI) :
  recalcul complet de toutes les tables dans l'ordre des dépendances, tout ou
  rien (une erreur laisse `silver.*` inchangé, exécution FAILED avec le motif) ;
  clé de pseudonymisation absente : arrêt avant toute lecture.
- Publication idempotente (`silver/publisher.py`) : remplacement du contenu de
  chaque table en une transaction, sous verrou ; quarantaine historisée par
  exécution ; empreinte SHA-256 du contenu publié (hors `_run_id`) enregistrée
  dans `meta.silver_runs.details`. Données réelles : 135 655 lignes publiées,
  1 346 en quarantaine, empreintes identiques d'une exécution à l'autre.
- Validation : clé primaire présente plusieurs fois (table sans règle de
  dédoublonnage) -> tout le groupe en quarantaine (`primary_key_duplicate`) au lieu
  d'un échec de la publication.
- Rapport SILVER (`silver/reports.py`), écrit après chaque exécution (réussie ou
  non) dans `artifacts/silver/` : `silver_report.json` (exécution et versions ;
  par table : version BRONZE lue, volumes, quarantaine par règle, indicateurs,
  empreinte ; par colonne : contrat, valeurs manquantes, indicateurs ;
  statistiques des règles ; devenir des colonnes personnelles) et
  `silver_report.md` (synthèse lisible). Comptages seulement : aucune valeur de
  ligne ni motif de quarantaine.
- Test d'intégration BRONZE -> SILVER de bout en bout
  (`tests/integration/test_bronze_to_silver.py`) : deux passages donnent le même
  contenu SILVER (comparé en base et par empreinte) ; les noms et badges
  (sentinelles présentes en BRONZE) n'apparaissent ni dans `silver.*`, ni dans la
  quarantaine, ni dans `meta.silver_runs`, ni dans les rapports ; le badge est
  remplacé par son HMAC. Vérifié par mutation (badge recopié en clair : échec).
- **Tests** : 392 au total (unitaires sans base ; intégration sur base
  temporaire : BRONZE ×2, version lue par SILVER, publication, rejeu identique,
  échec sans effet, absence de données personnelles).
- **Documentation** : architecture SILVER, runbook SILVER (exécution, lecture
  des résultats, diagnostic, exécution interrompue), contrats SILVER v1.

### Modifié

- Décisions 001 à 004 : questions ouvertes tranchées, statuts mis à jour ;
  décision 005 : ordre d'application implémenté (pseudonymisation avant le
  dédoublonnage) et constats sur le jeu de référence.
- Tests d'intégration : base temporaire et sources générées partagées dans
  `tests/integration/conftest.py`, avec un jeu de valeurs valides pour SILVER
  (`silver_overrides`).

### Points ouverts (à valider avec le métier, décision 005)

- Seuil d'imputation : 3 h ne comble aucune valeur (séries de 4 à 15 h).
- Production pendant les maintenances : 400 heures sur 402.
- Lien maintenance ↔ incident saisi incohérent 24 fois sur 25 ; délai maximal ?
- Seuil « critique » de gravité (étiquette GOLD), plages physiques des capteurs,
  badges partagés.

## [0.1.0] - 2026-12-02 — BRONZE : ingestion des données brutes

### Ajouté

- **Infrastructure** : Docker Compose (PostgreSQL 15, pgAdmin, Prometheus,
  Alertmanager, Grafana), configuration unique `indusense.settings` (`.env`),
  Alembic seul outil d'évolution du schéma (schémas `meta`, `bronze`, `silver`, `gold`),
  `Makefile`.
- **Empreintes** : SHA-256 des fichiers (`_source_hash`) et des lignes (`_row_hash`,
  sérialisation `json-array-utf8-v1`), HMAC-SHA-256 pour la pseudonymisation.
- **Contrats YAML v2** pour `telemetry`, `releves_incidents`, `machine`,
  `maintenance` : validation de structure et de cohérence, JSON Schema,
  transformations SILVER déclarées, questions ouvertes.
- **Lecture** : readers CSV et SQL (INSERT analysés, jamais exécutés), contrôle de
  l'encodage déclaré, détection de dérive de schéma.
- **Profilage** : manquants, types inférés, min/max, doublons exacts et de clé
  naturelle, conflits de clé.
- **Chargement PostgreSQL idempotent** : tables `bronze.*` générées depuis les
  contrats, colonnes `<nom>_raw` + colonnes typées + `_cast_errors`,
  `PRIMARY KEY (_source_hash, _row_number)` + `ON CONFLICT DO NOTHING`,
  insertion atomique par source, registre des lots `meta.ingestion_batches`
  (versions du code et du contrat), droits d'accès restreints sur `bronze`.
  `_cast_errors` vaut NULL SQL pour une ligne sans erreur (migration 0004 :
  correction des lignes chargées avec le JSON `null`).
- **Pipeline** : `make bronze` (`--table` pour une exécution partielle).
- **Rapports** : `artifacts/ingestion/ingestion_report.json` et
  `data_dictionary.json`, sans aucune valeur des colonnes personnelles.
- **Tests** : 210 tests unitaires ; test d'intégration sur base temporaire
  (`make bronze` ×2, versions de fichier, erreurs de conversion, rollback).
- **Documentation** : architecture, contrats, runbook, décisions 001 à 004.

### Constats sur le jeu de référence (à traiter en SILVER)

- `telemetry` : 135 626 lignes, 2 847 cellules vides, 1 340 conflits de clé
  `(machine_id, timestamp)`, aucun doublon exact.
- `releves_incidents` : 1 245 lignes ; 5 badges associés à 2 noms.

[Unreleased]: https://github.com/iwanka-ricardo/indusense/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/iwanka-ricardo/indusense/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/iwanka-ricardo/indusense/releases/tag/v0.1.0
