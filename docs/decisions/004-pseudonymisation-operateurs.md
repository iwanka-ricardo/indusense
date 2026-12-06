# 004 — Pseudonymisation des opérateurs

- **Statut** : acceptée ; implémentée en SILVER (`silver/transformers/anonymizer.py`) ;
  qualification juridique à valider avec les responsables compétents
- **Date** : 2026-12-02
- **Référence** : document d'architecture §3.9, §4.10

## Contexte

`releves_incidents` contient deux identifiants directs d'opérateurs :
`operator_name` et `operator_badge` (marqués `pii: true` dans le contrat).
BRONZE doit les conserver tels quels (principe de conservation) ; SILVER et GOLD
ne doivent pas les exposer, tout en permettant des analyses par opérateur.

## Décision

1. **BRONZE : accès restreint** (implémenté, migration 0003) — aucun droit pour
   `PUBLIC` sur le schéma `bronze` ; lecture réservée au rôle
   `indusense_bronze_reader`, attribué explicitement. Les fichiers sources ne sont
   jamais versionnés. Les rapports ne publient aucune valeur des colonnes `pii`.
2. **SILVER : pseudonymisation `ANO`** par **HMAC-SHA-256 avec clé secrète**
   (`hmac_sha256_v1`, fonction `common/hashing.hmac_sha256`), clé fournie par
   `PSEUDONYMIZATION_KEY` (`.env`, jamais versionnée). Pseudonyme stable : jointures
   et comptages par opérateur restent possibles.
3. Le contrat impose la cohérence : toute colonne `pii: true` a une transformation
   `ANO`, et réciproquement (validation `make contracts`).

## Conséquences

- Il s'agit d'une **pseudonymisation, pas d'une anonymisation** : avec la clé, on
  peut recalculer le pseudonyme d'un opérateur connu. La clé doit être protégée
  comme un secret (accès limité, hors dépôt, sauvegardée).
- **Changer la clé change tous les pseudonymes** : la version (`_v1`) est
  enregistrée ; une rotation impose de recalculer SILVER et GOLD.
- Une clé vide est refusée par le code.

## Alternatives écartées

- **SHA-256 simple ou avec salt public** : un attaquant peut hacher la liste des
  badges ou des noms et retrouver les correspondances.
- **Suppression des colonnes** : rend impossibles les analyses par opérateur
  (charge, récurrence d'incidents).
- **Pseudonymiser dès BRONZE** : contraire à la conservation de la donnée source.

## Décision métier (2026-12-04)

Validé avec le métier ([005](005-regles-metier-silver.md), règle 9) : seul
`operator_badge` est conservé en SILVER, **pseudonymisé** ; `operator_name` est
**supprimé** (minimisation RGPD). L'alternative « suppression des colonnes »
s'applique donc au nom seulement.

Implémentation : `hmac_sha256_v1` = HMAC-SHA-256 hexadécimal du badge sans espaces
autour (casse conservée) ; badge absent -> pseudonyme absent. Après calcul, les
colonnes BRONZE personnelles sont retirées du frame de travail : les étapes
suivantes, la quarantaine et les rapports n'y ont plus accès. Jeu de référence :
10 badges -> 10 pseudonymes distincts.

Garantie : `tests/integration/test_bronze_to_silver.py` recherche des valeurs
sentinelles de nom et de badge, présentes en BRONZE, dans tout le texte des
tables `silver.*`, de `silver.quarantine`, de `meta.silver_runs` et des rapports
SILVER : aucune ne doit y figurer. Vérifié par mutation (badge recopié en clair :
le test échoue).

Reste ouvert, sans effet sur la règle : 5 badges sont chacun associés à 2 noms
différents (badge partagé, badge d'équipe ou erreur de saisie ?). À garder en tête
pour interpréter les analyses par opérateur.
