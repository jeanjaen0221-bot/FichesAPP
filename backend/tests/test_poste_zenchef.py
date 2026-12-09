import time
import uuid

import pytest

from albert.domain.erreurs import ErreurMetier
from albert.services import fiches, poste_zenchef as poste
from .conftest import nouveau_client


@pytest.fixture
def fiche(session, acteur_admin, monkeypatch):
    monkeypatch.setenv("ALBERT_POSTE_ZENCHEF", "a" * 40)
    client = nouveau_client(session, acteur_admin)
    return fiches.creer(session, acteur_admin, {"client_id": str(client.id), "date": "2030-06-05",
                        "heure": "12:00", "couverts": 12, "cle_idempotence": str(uuid.uuid4())})[0]


@pytest.mark.parametrize("modif", [{"couverts": 14}, {"heure": "12:30"}, {"heure": "12:30", "couverts": 14}])
def test_sauvegarde_et_rejeu(session, acteur_admin, fiche, modif):
    c = poste.demander(session, acteur_admin, fiche.id, fiche.version, **modif)
    assert poste.demander(session, acteur_admin, fiche.id, fiche.version, **modif)["id"] == c["id"]
    assert poste.prendre(session)["id"] == c["id"] and not poste.prendre(session)
    with pytest.raises(ErreurMetier):
        poste.resultat(session, c["id"], "avant", "101", {**c["avant"], "couverts": 16})
    poste.resultat(session, c["id"], "avant", "101", c["avant"])
    assert fiche.couverts == 12 and fiche.heure.hour == 12
    cible = {**c["avant"], **modif}
    for _ in range(2):
        assert poste.resultat(session, c["id"], "apres", "101", cible)["etat"] == "terminee"
    assert fiche.version == 2 and fiche.couverts == cible["couverts"]


def test_homonymes_et_lecture_seule(session, acteur_admin, fiche):
    c = poste.demander(session, acteur_admin, fiche.id, fiche.version, verifier=True)
    poste.prendre(session)
    poste.resultat(session, c["id"], "choix", choix=["101", "102"])
    with pytest.raises(ErreurMetier):
        poste.reprendre(session, acteur_admin, c["id"], 1, "103")
    poste.reprendre(session, acteur_admin, c["id"], 1, "102")
    assert poste.prendre(session)["reservation"] == "102"
    assert poste.resultat(session, c["id"], "avant", "102", c["avant"])["etat"] == "verifiee"
    assert fiche.version == 1


def test_conflit_et_reprise_albert_seul(session, acteur_admin, fiche):
    c = poste.demander(session, acteur_admin, fiche.id, fiche.version, couverts=15)
    poste.prendre(session)
    poste.resultat(session, c["id"], "avant", "301", c["avant"])
    fiches.modifier(session, acteur_admin, fiche.id, {"notes_salle": "Test"}, 1)
    assert poste.resultat(session, c["id"], "apres", "301", {**c["avant"], "couverts": 15})["etat"] == "partiel"
    assert poste.reprendre(session, acteur_admin, c["id"], 2)["etat"] == "terminee"
    assert fiche.couverts == 15 and fiche.notes_salle == "Test"


def test_relecture_apres_coupure(session, acteur_admin, fiche):
    c = poste.demander(session, acteur_admin, fiche.id, 1, heure="12:30")
    poste.prendre(session)
    poste.resultat(session, c["id"], "avant", "88", c["avant"])
    poste.obtenir(session, c["id"]).expire = int(time.time()) - 1
    session.commit()
    assert poste.derniere(session, acteur_admin, fiche.id)["commande"]["etat"] == "a_verifier"
    poste.reprendre(session, acteur_admin, c["id"], 1)
    assert poste.prendre(session)["etat"] == "relecture"
    assert poste.resultat(session, c["id"], "apres", "88", c["avant"])["etat"] == "sans_changement"
    assert fiche.version == 1


def test_routes_secret_et_droits(http_admin, fiche, monkeypatch):
    url = f"/api/zenchef/fiches/{fiche.id}"
    assert http_admin.post(url, json={"version": 1, "verifier": True}).status_code == 200
    assert http_admin.post("/api/zenchef/poste/prendre").status_code == 403
    r = http_admin.post("/api/zenchef/poste/prendre", headers={"Authorization": "Bearer " + "a" * 40})
    assert r.json()["commande"]["etat"] == "lecture"
    monkeypatch.delenv("ALBERT_POSTE_ZENCHEF")
    assert http_admin.post(url, json={"version": 1, "couverts": 14}).status_code == 422


def test_expiration_sans_ecriture_et_association(session, acteur_admin, fiche):
    c = poste.demander(session, acteur_admin, fiche.id, 1, verifier=True)
    poste.prendre(session)
    poste.resultat(session, c["id"], "avant", "123", c["avant"])
    c = poste.demander(session, acteur_admin, fiche.id, 1, heure="12:30")
    assert c["reservation"] == "123"
    poste.obtenir(session, c["id"]).expire = int(time.time()) - 1
    session.commit()
    assert poste.prendre(session) is None
    assert poste.derniere(session, acteur_admin, fiche.id)["commande"]["etat"] == "expiree"
    assert fiche.version == 1
