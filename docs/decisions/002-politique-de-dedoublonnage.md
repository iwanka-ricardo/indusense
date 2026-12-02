# 002 — Politique de dédoublonnage

- **Statut** : proposée — partie BRONZE implémentée ; règle SILVER à valider avec le métier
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

**SILVER décide** (proposé, à valider) :
1. Doublons exacts *au sein d'une version* : conservés par défaut ; suppression
   d'une occurrence uniquement si le métier confirme qu'il s'agit de copies techniques.
2. Conflits de clé (`telemetry`, 1 340 heures) : **quarantaine** des groupes en
   conflit tant que la règle n'est pas validée — ni première, ni dernière, ni
   moyenne choisie arbitrairement.
3. Toute ligne écartée est tracée : clé, `_row_hash`, lot BRONZE, règle, version
   de la règle, motif ; volumes avant / après dans le rapport de déduplication.

## Questions à trancher avec le métier

- Que représentent deux mesures horaires pour la même machine et la même heure :
  réémission, recalcul, deux capteurs, erreur d'horodatage (changement d'heure) ?
- Si une seule doit être gardée : la première reçue, la dernière, ou une agrégation ?
- Les heures en conflit coïncident-elles avec des maintenances ou incidents ?

## Conséquences

Le volume SILVER peut être inférieur au volume BRONZE ; l'écart est toujours
expliqué par le journal des lignes écartées. Les données d'origine restent
consultables en BRONZE.
