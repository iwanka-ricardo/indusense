# 002 — Politique de dédoublonnage

- **Statut** : acceptée — implémentée (BRONZE v0.1.0 ; règle SILVER validée avec le
  métier le 2026-12-04, [005](005-regles-metier-silver.md) règle 4, implémentée en v0.2.0)
- **Date** : 2026-12-02
- **Référence** : document d'architecture §3.4, §3.5, §4.6

## Contexte

Deux lignes au même `_row_hash` ne représentent pas forcément le même événement,
et deux lignes à la même clé naturelle peuvent porter des valeurs différentes.
Constat sur le jeu de référence (`ingestion_report.json`) :

| Table | Doublons exacts | Clés naturelles répétées | Conflits (même clé, contenus différents) |
|---|---|---|---|
| `telemetry` (clé `machine_id, timestamp`) | 0 | 2 686 lignes | **1 340 clés** |
| `releves_incidents`, `machine`, `maintenance` | 0 | 0 | 0 |

## Décision

**BRONZE détecte et compte, ne supprime rien** (implémenté) :
- `_row_hash` sur chaque ligne ; profil des doublons exacts et de clé naturelle,
  avec exemples de numéros de ligne, dans le rapport d'ingestion ;
- déclaration `DEL` dans `telemetry.yml`, sans méthode (`method: null`).

**SILVER décide** (proposition initiale, remplacée par la règle validée ci-dessous) :
1. Doublons exacts *au sein d'une version* : conservés par défaut ; suppression
   d'une occurrence uniquement si le métier confirme qu'il s'agit de copies techniques.
2. Conflits de clé (`telemetry`, 1 340 heures) : **quarantaine** des groupes en
   conflit tant que la règle n'est pas validée — ni première, ni dernière, ni
   moyenne choisie arbitrairement.
3. Toute ligne écartée est tracée : clé, `_row_hash`, lot BRONZE, règle, version
   de la règle, motif ; volumes avant / après dans le rapport de déduplication.

## Règle validée avec le métier (2026-12-04)

Le profilage montre des **réémissions** : les 1 340 groupes sont toujours des
lignes consécutives (≤ 3 lignes), avec des écarts inférieurs à 0,07 °C, 0,09 bar
et 0,1 tr/min et des pièces identiques ; aucun lien avec les changements d'heure
(grille horaire complète, sans trou).

Elle remplace le point 2 ci-dessus (quarantaine systématique) :

1. **Première ligne conservée** (plus petit `_row_number`, traçable à une seule
   ligne BRONZE) + indicateur `DUPLICATE_KEY` (colonne `_quality_flags`).
2. **Quarantaine** du groupe si l'écart dépasse **0,5 °C** ou **1 bar** (ou si
   `pieces_produced` diffère).
3. Doublons exacts : aucun dans le jeu actuel ; le point 1 reste valable.

Implémentation (`silver/transformers/deduplicator.py`) : les lignes écartées sont
tracées dans `silver.quarantine` (règle `duplicate_removed`, motif citant la ligne
conservée) ; un groupe hors tolérance y part entier (`duplicate_conflict`).
Résultat sur le jeu de référence : 1 346 lignes écartées, 0 conflit. Dans 23
groupes, la ligne conservée a une mesure absente que porte un doublon : la règle
« première ligne » ne la reprend pas (valeur conservée en quarantaine et en BRONZE,
trou éventuellement comblé par l'imputation).

## Conséquences

Le volume SILVER peut être inférieur au volume BRONZE ; l'écart est toujours
expliqué par le journal des lignes écartées. Les données d'origine restent
consultables en BRONZE.
