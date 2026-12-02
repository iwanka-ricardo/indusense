"""Échecs détectés avant tout chargement : aucune base n'est sollicitée (engine=None)."""

import uuid

import pytest

from indusense.bronze.pipeline import ingest_source, run_bronze
from indusense.db.models.meta import BatchStatus


def ingest(contract, project_dir):
    return ingest_source(None, "config/essai.yml", contract, None, uuid.uuid4(), project_dir, "test")


def ecrire(project_dir, contenu: bytes):
    path = project_dir / "data" / "essai.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contenu)


def test_fichier_introuvable(tmp_path, contract):
    run = ingest(contract, tmp_path)
    assert run.status is BatchStatus.FAILED
    assert run.error == "fichier introuvable : data/essai.csv"
    assert run.batch_id is None  # aucun lot créé


def test_encodage_non_conforme(tmp_path, contract):
    ecrire(tmp_path, "code,Température,jour,operateur\nM-01,25,2026-01-10,Gérard\n".encode("cp1252"))
    run = ingest(contract, tmp_path)
    assert run.status is BatchStatus.FAILED
    assert "n'est pas en utf-8" in run.error
    assert run.source_hash is not None  # empreinte calculée avant le contrôle


def test_colonnes_non_conformes(tmp_path, contract):
    ecrire(tmp_path, "code,Temperature,jour,operateur\nM-01,25,2026-01-10,X\n".encode())
    run = ingest(contract, tmp_path)
    assert run.status is BatchStatus.FAILED
    assert "colonnes attendues absentes : ['Température']" in run.error
    assert "colonnes non déclarées dans le contrat : ['Temperature']" in run.error


def test_table_inconnue(contract):
    with pytest.raises(ValueError, match="tables inconnues : \\['absente'\\]"):
        run_bronze(None, {"essai": (contract, None)}, {}, ".", only=["absente"])
