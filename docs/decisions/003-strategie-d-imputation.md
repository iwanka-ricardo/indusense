# 003 — Stratégie d'imputation

- **Statut** : proposée — mesure faite en BRONZE ; stratégie SILVER à valider avec le métier
- **Date** : 2026-12-02
- **Référence** : document d'architecture §4.7, §4.8, §5.4

## Contexte

Sur le jeu de référence, `telemetry` compte **2 847 cellules vides** :
`temperature_c` 894, `pressure_bar` 995, `rotation_mean_rpm` 958
(taux par colonne dans `data_dictionary.json`). La cause est inconnue : panne
capteur, machine arrêtée, mesure non collectée.

## Décision

**BRONZE** (implémenté) : une valeur vide reste vide (`_raw` conservé, colonne
typée NULL, pas d'erreur de conversion). Comptage dans les rapports ; déclaration
`IMP` dans `telemetry.yml` sans méthode retenue.

**SILVER** (proposé) :
1. Point de départ : **NULL conservé** + indicateur `was_missing` sur chaque mesure.
2. Méthodes à comparer, dans cet ordre, sur des critères mesurables :
   médiane par machine (et régime si connu) ; propagation de la dernière valeur
   (`ffill`) pour les absences courtes ; interpolation temporelle si justifiée.
3. Interdits : propager ou interpoler **à travers une maintenance, un arrêt ou un
   changement de régime** ; remplacer par 0 ; imputer un label.
4. Seuils (durée maximale d'un trou comblé) et groupes de référence validés par le métier.
5. Traçabilité de chaque valeur imputée : valeur d'origine, valeur estimée, méthode,
   paramètres, version de la règle (ex. `median_machine_v1`), date, motif.

**GOLD** : toute imputation apprise (KNN, itérative…) est ajustée sur le seul jeu
d'entraînement, après séparation temporelle, pour éviter les fuites.

## Questions à trancher avec le métier

- Les trous correspondent-ils à des arrêts machine ? (à croiser avec `maintenance`)
- Quelle durée d'absence peut être comblée sans fausser un signal de dégradation ?
- Une valeur absente est-elle en soi un signal (capteur défaillant) à garder en feature ?
