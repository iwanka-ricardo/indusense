-- Fixture de test : script SQL piégé (jamais exécuté, seulement analysé)
BEGIN;
CREATE TABLE IF NOT EXISTS equipement (code VARCHAR(16) PRIMARY KEY, libelle TEXT, valeur NUMERIC, actif BOOLEAN);
DROP TABLE IF EXISTS autre_table;
INSERT INTO autre_table (x) VALUES ('ne doit pas être lu');
INSERT INTO equipement (code, libelle, valeur, actif)
VALUES
('EQ-01', 'l''atelier, zone A', 2.24, TRUE),
('EQ-02', '', -3.5, FALSE),
('EQ-03', NULL, NULL, NULL);
INSERT INTO equipement (code, libelle, valeur, actif) VALUES ('EQ-04', 'défaut "capteur" ; ligne 2', 1e3, TRUE);
COMMIT;
