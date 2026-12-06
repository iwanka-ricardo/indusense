# 003 — Stratégie d'imputation

- **Statut** : acceptée — mesure faite en BRONZE ; stratégie SILVER validée avec le
  métier le 2026-12-04 ([005](005-regles-metier-silver.md), règles 6 et 7), implémentée
  en v0.2.0 ; **seuil à revoir** (voir le constat en fin de document)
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

**SILVER** (proposition initiale, précisée par la règle validée ci-dessous) :
1. Point de départ : **NULL conservé** + indicateur sur chaque mesure absente
   (devenu `SENSOR_GAP`).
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

## Règle validée avec le métier (2026-12-04)

Le profilage montre que les valeurs manquantes arrivent **en séries** (~120 par
capteur, de 4 à 15 h, médiane 7 à 8 h, jamais une heure isolée ; chiffre corrigé le 2026-12-04, voir plus bas) : ce sont des
pannes de capteur.
Une maintenance arrête la machine.

Elle précise le point 2 ci-dessus (méthode retenue) :

1. **Interpolation temporelle par machine** des séries de **3 h au plus**
   (méthode `linear_time_v1`, indicateur `IMPUTED` dans `_quality_flags`).
2. Séries plus longues : valeur laissée **NULL** + indicateur `SENSOR_GAP`
   (l'absence reste un signal utilisable en GOLD).
3. **Jamais** d'interpolation à travers une maintenance (heures `in_maintenance`).
4. L'imputation s'applique après la détection des valeurs aberrantes, pour ne pas
   interpoler à partir d'une valeur anormale.

## Constat après implémentation (2026-12-04)

Le profilage initial annonçait des séries « de 2 à 15 h » : le minimum était
faux (seule l'absence d'heure isolée avait été vérifiée). Mesure exacte, sur la
télémétrie dédoublonnée : **aucune série de moins de 4 h** (pression 4 à 12 h,
126 séries ; rotation 4 à 12 h, 123 ; température 4 à 15 h, 115 ; médiane 7 à
8 h). Avec le seuil validé de 3 h, l'imputation ne comble **aucune valeur** :
les 2 812 valeurs manquantes restent absentes avec l'indicateur `SENSOR_GAP`.

La règle est implémentée telle que validée. **Décision à revoir avec le métier**,
le seuil ayant été choisi sur un chiffre inexact : garder 3 h (aucune imputation
en SILVER, GOLD traite les absences), ou relever le seuil (6 h comblerait 41 à 50
séries par capteur).
