# 005 — Règles métier SILVER

- **Statut** : acceptée (validée avec le métier), implémentée (SILVER v0.2.0) ;
  points ouverts en fin de document
- **Date** : 2026-12-04
- **Référence** : document d'architecture §4 ; décisions [001](001-idempotence-et-versions-de-fichiers.md),
  [002](002-politique-de-dedoublonnage.md), [003](003-strategie-d-imputation.md),
  [004](004-pseudonymisation-operateurs.md)

## Contexte

Les contrats BRONZE (`config/bronze/*.yml`, rubrique `open_questions`) et les
décisions 001 à 004 laissaient plusieurs règles à valider avec le métier.
Un profilage en lecture seule des tables BRONZE (comptages uniquement, aucune
valeur personnelle affichée) a servi de base à la discussion :

| Constat | Mesure |
|---|---|
| Grille horaire de `telemetry` complète | 15 machines × 8 952 h = 134 280 clés, aucun trou |
| Série continue aux changements d'heure | heures du 2025-10-26 et du 2026-03-29 présentes une seule fois par machine |
| Conflits de clé = réémissions | 1 340 groupes, toujours lignes consécutives, ≤ 3 lignes, écart max 0,063 °C / 0,088 bar / 0,1 tr/min, pièces identiques |
| Valeurs manquantes en séries | ~120 séries par capteur, de 4 à 15 h (médiane 7 à 8 h), jamais une heure isolée — minimum annoncé initialement à 2 h, corrigé |
| Capacité « max » dépassée | 27 % des heures (capacité horaire), 85 % des jours (capacité journalière), 113 % en moyenne |
| `related_incident_id` incohérent | 24 maintenances réactives sur 25 liées à un incident d'une **autre machine**, 40 à 2 464 h avant |
| Lien plausible reconstructible | les 25 maintenances réactives ont un incident sur **leur** machine dans les 48 h précédentes |
| Production pendant les maintenances | 49,3 pièces/h en moyenne, contre 49,5 hors filtre |
| Équipes cohérentes avec l'heure | matin 06-14 h, après-midi 14-22 h, nuit 22-06 h : 0 incohérence |
| Valeurs aux bornes | 24 mesures à 80 °C, 93 à 1 900 tr/min (écrêtage possible) |
| Opérateurs | 10 badges, 15 noms ; 5 badges portent chacun 2 noms |
| Gravité | valeurs observées 2 à 5 ; 15 incidents ont 2 types |

## Décisions validées

| # | Sujet | Règle SILVER |
|---|---|---|
| 1 | Fuseau horaire | **Tout est converti en UTC** (`TIMESTAMPTZ`). Hypothèses source retenues : `telemetry.timestamp` en UTC (série continue aux changements d'heure), `releves_incidents.date + time` en heure de Paris (`Europe/Paris`, équipes calées sur 6 h / 14 h / 22 h), `maintenance_at` déjà en UTC (`+00`). |
| 2 | Horodatage horaire | `measured_at` est le **début** de l'intervalle `[t, t + 1 h)` : moyennes et pièces produites portent sur l'heure qui suit `t`. |
| 3 | Lien maintenance ↔ incident | `related_incident_id` **conservé tel quel** + indicateur `incident_link_consistent` (même machine, incident antérieur à la maintenance). Nouvelle colonne `inferred_incident_id` : dernier incident **sur la même machine** dans les **48 h** précédant la maintenance. Le choix de la colonne utilisée se fait en GOLD. |
| 4 | Doublons de télémétrie | Pour une même clé `(machine_code, measured_at)` : **première ligne conservée** (plus petit `_row_number`, traçable à une ligne BRONZE) + indicateur `DUPLICATE_KEY` (colonne `_quality_flags`). **Quarantaine** du groupe si l'écart dépasse **0,5 °C** ou **1 bar** (ou si `pieces_produced` diffère). |
| 5 | Capacité machine | `max_hourly_capacity_pieces` et `max_daily_capacity` sont des capacités **nominales**, pas des maxima. Un dépassement n'est **pas** une valeur aberrante. Le taux d'utilisation est calculé en GOLD. |
| 6 | Maintenance et production | **Une maintenance arrête la machine** (confirmé). Les heures `[maintenance_at, maintenance_at + duration_hours)` sont marquées `in_maintenance`. Une production non nulle pendant ces heures est une incohérence : indicateur `production_during_maintenance`, sans suppression ni correction. |
| 7 | Imputation | Interpolation temporelle **par machine** des séries de **3 h au plus** (indicateur `IMPUTED` dans `_quality_flags`, méthode `linear_time_v1`). Au-delà : valeur laissée **NULL** + indicateur de panne capteur `SENSOR_GAP`. **Jamais** d'interpolation à travers une maintenance. |
| 8 | Bornes physiques | Les valeurs hors bornes ou aberrantes sont **signalées seulement, jamais supprimées** (indicateur de qualité) : elles peuvent annoncer une panne, ce que le projet cherche à prédire. |
| 9 | Opérateur | Seul le **badge pseudonymisé** (HMAC-SHA-256, [004](004-pseudonymisation-operateurs.md)) est conservé ; `operator_name` est **supprimé** de SILVER (minimisation RGPD). |
| 10 | Gravité | Échelle ordinale **1 à 5** (1 jamais observé dans le jeu actuel mais valide). |
| 11 | Incidents multi-types | Les **9 indicateurs `type_*`** sont conservés ; aucun type principal n'est choisi. |
| 12 | Nouvelle version de fichier | Un nouveau fichier **remplace entièrement** le précédent : SILVER lit la dernière version chargée avec succès de chaque source ([001](001-idempotence-et-versions-de-fichiers.md)). |
| 13 | Pression | Pression **relative**, documentée comme telle, **sans conversion** (1 bar d'écart ≈ 0,5 % de la mesure). |

## Principes communs

- **Signaler plutôt que supprimer** : seules les lignes en quarantaine sortent des
  tables SILVER (doublons de la règle 4, et lignes inutilisables : valeur non
  convertible, clé absente ou en double, clé étrangère inconnue), et elles restent
  consultables dans `silver.quarantine` avec la règle, sa version et le motif.
- **Traçabilité** : chaque ligne SILVER garde `_batch_id`, `_source_hash` et
  `_row_number` de la ligne BRONZE d'origine.
- **Ordre d'application** (implémenté, `silver/pipeline.py`) : renommage et unités
  → UTC et fusion date + heure (1) → pseudonymisation (9) → encodages et
  normalisation → dérivations (3, 6) → types définitifs → dédoublonnage (4) →
  validation et indicateurs (6, 10) → valeurs aberrantes (8) → imputation (7)
  → publication. La pseudonymisation est faite avant le dédoublonnage (prévu après
  dans la version initiale) : les étapes suivantes, dont la quarantaine, ne voient
  jamais le badge en clair ; le résultat du dédoublonnage n'en dépend pas.

## Conséquences

- Les questions correspondantes des contrats BRONZE (`open_questions`) sont tranchées.
  Les contrats ne sont pas modifiés pour autant : leur contenu (et donc leur
  empreinte) reste celui du chargement BRONZE v0.1.0.
- Les règles 3, 4, 6 et 7 produisent des colonnes et des indicateurs dans les tables
  SILVER, décrits dans le contrat SILVER v1 (`config/silver/`).
- Les seuils (48 h, 0,5 °C, 1 bar, 3 h) sont des paramètres de configuration,
  versionnés avec la règle : les modifier impose de recalculer SILVER.

## Constats après implémentation

- **Résultat sur le jeu de référence** : 137 001 lignes BRONZE lues, 135 655
  publiées, 1 346 en quarantaine (doublons de télémétrie uniquement, 0 conflit) ;
  deux exécutions successives donnent un contenu identique (même empreinte).

- **Valeurs atypiques (règle 8)** : 2 330 heures de télémétrie signalées `OUTLIER`
  (score robuste par machine, seuil 3,5), soit 1,7 %. Elles sont suivies d'un
  incident sur la même machine dans les 24 h dans **74,8 %** des cas, contre
  16,8 % pour l'ensemble des heures (température 81 %, pression 80 %, tension 73 %,
  rotation 67 %). Le signalement sans suppression est confirmé : ces valeurs
  sont le signal que GOLD exploitera. Les valeurs pile aux bornes observées
  (80 °C, 1 900 tr/min) sont presque toutes signalées (24/24, 92/93).

- **Imputation (règle 7)** : aucune série manquante ne dure moins de 4 h ; avec le
  seuil de 3 h, aucune valeur n'est comblée (2 812 valeurs `SENSOR_GAP`). Le seuil
  avait été validé sur un minimum annoncé à tort à 2 h : voir les points ouverts.

## Points restant ouverts

- **Seuil d'imputation** : à revoir avec le métier (chiffre initial inexact). Garder
  3 h (aucune imputation) ou relever le seuil (6 h : 41 à 50 séries par capteur
  comblées). Voir [003](003-strategie-d-imputation.md).

- **Seuil « critique » de gravité** (ex. gravité ≥ 4) : à fixer pour l'étiquette GOLD.
- **Plages physiques des capteurs** : non fournies ; en attendant, bornes observées
  et détection statistique par machine, en signalement seulement.
- **Badge partagé** (5 badges, 2 noms chacun) : badge d'équipe ou erreur de saisie ?
  Sans effet sur la règle 9, mais utile pour interpréter les analyses par opérateur.
- **Production pendant les maintenances** : à remonter au métier (horodatage ou
  durée des maintenances, ou télémétrie à revoir). Mesuré par la validation :
  402 heures en maintenance, dont **400 avec production > 0** (indicateur
  `production_during_maintenance`).
- **Lien maintenance ↔ incident** : sur 25 interventions réactives, le lien saisi
  est incohérent 24 fois ; le seul lien « cohérent » (même machine, incident
  antérieur) date de 55 jours avant l'intervention. Un incident reconstruit
  (48 h) est trouvé pour les 25, et ne coïncide jamais avec le lien saisi. À
  confirmer : faut-il un délai maximal dans la règle de cohérence ? Le lien
  reconstruit peut-il être retenu en GOLD ?
