"""Stock de boissons : quantités par emplacement, inventaires (aperçu, confirmation), historique, réassort."""
import pytest
from sqlalchemy import select

from albert.db import FabriqueSession
from albert.domain.erreurs import ErreurMetier
from albert.models import Audit, BonCommande, MouvementStock, StockBoisson
from albert.services import achats, stock


def _catalogue(session, acteur):
    b = {}
    for nom, extra in [
        ("Chimay Bleue 33cl", {"categorie": "bière", "stock_min": 24, "stock_max": 48, "colisage": 24}),
        ("Jupiler fût 20L", {"categorie": "bière", "unite_stock": "fut", "stock_min": 2, "stock_max": 6}),
        ("Jupiler 25cl", {"categorie": "bière", "stock_min": 24, "stock_max": 72}),
        ("Coca-Cola", {"categorie": "soft", "stock_min": 24, "stock_max": 96, "alias": ["Coca", "Coke"]}),
        ("Bonbonne CO2", {"categorie": "gaz", "unite_stock": "co2", "stock_min": 1, "stock_max": 3}),
        ("Cava Brut", {"categorie": "vin", "stock_min": 6, "stock_max": 24}),
        ("Spa Reine 50cl", {"categorie": "eau", "stock_min": 12, "stock_max": 48}),
    ]:
        b[nom] = achats.enregistrer_boisson(session, acteur, {"nom": nom, **extra})
    return b


def test_emplacements_et_unites(session):
    assert [e.code for e in stock.emplacements(session)] == [
        "grand_bar", "reserve_cota", "reserve_moins_4", "reserve_boissons", "frigo_salle"]
    for ecrit, code in [("Grand Bar", "grand_bar"), ("réserve -4", "reserve_moins_4"), ("Niveau-4", "reserve_moins_4"),
                        ("cota", "reserve_cota"), ("FRIGO", "frigo_salle"), ("reserve_boissons", "reserve_boissons")]:
        assert stock.trouver_emplacement(session, ecrit).code == code, ecrit
    assert stock.trouver_emplacement(session, "réserve") is None  # ambigu : jamais deviné
    assert stock.lire_unite("fûts") == "fut" and stock.lire_unite("btl") == "bouteille"
    assert stock.lire_unite("bonbonnes") == "co2" and stock.lire_unite("L") == "litre"
    assert stock.lire_quantite("12,5") == 12.5 and stock.lire_quantite(3) == 3
    for mauvais in ("", None, "-2", "beaucoup"):
        with pytest.raises(ErreurMetier):
            stock.lire_quantite(mauvais)


def test_apercu_reconnait_et_signale_sans_rien_ecrire(session, acteur_admin):
    b = _catalogue(session, acteur_admin)
    r = stock.apercu(session, [
        {"nom": "CHIMAY BLEUE 33 CL", "emplacement": "Grand bar", "quantite": 18},           # variante d'écriture
        {"nom": "Coke", "emplacement": "frigo salle", "quantite": "36"},                       # alias
        {"nom": "Chimai bleue 33cl", "emplacement": "Réserve Cota", "quantite": 48},           # faute : probable
        {"nom": "Jupiler", "emplacement": "Grand bar", "quantite": 3},                         # fût ou 25cl : ambigu
        {"nom": "Orval", "emplacement": "Grand bar", "quantite": 12},                          # inconnu
        {"nom": "Cava Brut", "quantite": 10},                                                  # emplacement manquant
        {"nom": "Spa Reine 50cl", "emplacement": "frigo", "quantite": 10},                    # doublon
        {"nom": "spa reine 50 cl", "emplacement": "Frigo salle", "quantite": 4},              # doublon
        {"nom": "Bonbonne CO2", "emplacement": "reserve -4", "quantite": 30, "unite": "litres"},  # unité différente
        {"nom": "Jupiler fût 20L", "quantites": {"reserve -4": 4, "grand bar": 1}},             # plusieurs lieux
    ])
    lignes = r["lignes"]
    statut = [(l["ligne"], l["statut"]) for l in lignes]
    assert statut == [(1, "reconnu"), (2, "reconnu"), (3, "probable"), (4, "ambigu"), (5, "inconnu"), (6, "invalide"),
                      (7, "doublon"), (8, "doublon"), (9, "invalide"), (10, "reconnu"), (10, "reconnu")]
    assert lignes[0]["pret"] and lignes[0]["boisson"]["nom"] == "Chimay Bleue 33cl"
    assert lignes[2]["boisson"]["id"] == str(b["Chimay Bleue 33cl"].id) and not lignes[2]["pret"]
    assert {c["nom"] for c in lignes[3]["candidats"]} == {"Jupiler fût 20L", "Jupiler 25cl"}
    assert "Emplacement manquant" in " ".join(lignes[5]["problemes"])
    assert "Aucune conversion" in " ".join(lignes[8]["problemes"])
    assert r["resume"]["pretes"] == 4 and len(r["lignes_confirmables"]) == 4
    assert "Cava Brut" not in r["references_non_comptees"]["noms"]
    assert session.scalars(select(StockBoisson)).first() is None  # rien d'écrit


def test_inventaire_remplace_sans_additionner_ni_remettre_a_zero(session, acteur_admin):
    b = _catalogue(session, acteur_admin)
    chimay, coca, cava = b["Chimay Bleue 33cl"], b["Coca-Cola"], b["Cava Brut"]
    premier = stock.confirmer(session, acteur_admin, [
        {"boisson_id": str(chimay.id), "emplacement": "grand_bar", "quantite": 10},
        {"boisson_id": str(chimay.id), "emplacement": "reserve_cota", "quantite": 30},
        {"boisson_id": str(cava.id), "emplacement": "reserve_moins_4", "quantite": 12},
    ], cle_idempotence="inv-1", date_comptage="2026-12-20", source="Inventaire décembre")
    assert premier["rapport"]["lignes"] == 3 and premier["rapport"]["modifiees"] == 3
    # Deuxième inventaire : uniquement le Grand bar pour la Chimay, plus le Coca.
    second = stock.confirmer(session, acteur_admin, [
        {"nom": "chimay bleue 33 cl", "emplacement": "Grand bar", "quantite": 7},
        {"nom": "Coca", "emplacement": "frigo_salle", "quantite": 0},
    ], cle_idempotence="inv-2")
    d = stock.lire(session, chimay.id)
    assert d["quantites"]["grand_bar"] == 7  # remplacé (pas 17)
    assert d["quantites"]["reserve_cota"] == 30  # non compté : inchangé
    assert d["total"] == 37 and d["dernier_inventaire_le"]
    assert stock.lire(session, cava.id)["total"] == 12  # absente du 2e inventaire : jamais remise à zéro
    assert stock.lire(session, coca.id)["quantites"]["frigo_salle"] == 0  # zéro explicite = compté
    assert stock.lire(session, coca.id)["sous_le_minimum"]
    detail = next(x for x in second["rapport"]["details"] if x["nom"] == "Chimay Bleue 33cl")
    assert (detail["avant"], detail["apres"], detail["ecart"]) == (10, 7, -3)
    assert {s["nom"] for s in second["stocks_enregistres"]} == {"Chimay Bleue 33cl", "Coca-Cola"}
    # Rejouer la même clé : même résultat, aucune double écriture.
    n = len(session.scalars(select(MouvementStock)).all())
    rejoue = stock.confirmer(session, acteur_admin, [
        {"nom": "chimay bleue 33 cl", "emplacement": "Grand bar", "quantite": 7},
        {"nom": "Coca", "emplacement": "frigo_salle", "quantite": 0},
    ], cle_idempotence="inv-2")
    assert rejoue["deja_importe"] and len(session.scalars(select(MouvementStock)).all()) == n
    with pytest.raises(ErreurMetier) as e:
        stock.confirmer(session, acteur_admin, [{"boisson_id": str(coca.id), "emplacement": "frigo_salle", "quantite": 5}],
                        cle_idempotence="inv-2")
    assert e.value.code == "doublon_probable"
    assert session.scalars(select(Audit).where(Audit.action == "stock.inventaire")).all()
    assert stock.historique(session, boisson_id=str(chimay.id))["mouvements"][0]["apres"] == 7


def test_inventaire_tout_ou_rien(session, acteur_admin):
    b = _catalogue(session, acteur_admin)
    chimay = b["Chimay Bleue 33cl"]
    with pytest.raises(ErreurMetier) as e:
        stock.confirmer(session, acteur_admin, [
            {"boisson_id": str(chimay.id), "emplacement": "grand_bar", "quantite": 10},
            {"nom": "Chimai bleue", "emplacement": "grand_bar", "quantite": 3},  # pas certain
            {"boisson_id": str(chimay.id), "emplacement": "reserve_cota"},       # quantité manquante
            {"boisson_id": str(chimay.id), "quantite": 4},                        # emplacement manquant
        ], cle_idempotence="inv-x")
    erreurs = e.value.details["erreurs"]
    assert [x["ligne"] for x in erreurs] == [2, 3, 4]
    session.rollback()
    assert session.scalars(select(StockBoisson)).first() is None
    with pytest.raises(ErreurMetier) as e:  # deux comptages au même endroit : jamais additionnés
        stock.confirmer(session, acteur_admin, [
            {"boisson_id": str(chimay.id), "emplacement": "grand_bar", "quantite": 10},
            {"boisson_id": str(chimay.id), "emplacement": "Grand bar", "quantite": 5}], cle_idempotence="inv-y")
    assert e.value.details["erreurs"][0]["code"] == "doublon_probable"
    with pytest.raises(ErreurMetier) as e:  # version périmée
        stock.confirmer(session, acteur_admin, [{"boisson_id": str(chimay.id), "emplacement": "grand_bar",
                                                 "quantite": 10, "version": chimay.version - 1}], cle_idempotence="inv-z")
    assert e.value.details["erreurs"][0]["code"] == "conflit_version"


def test_modifier_un_stock_avec_version_et_journal(session, acteur_admin):
    b = _catalogue(session, acteur_admin)
    fut = b["Jupiler fût 20L"]
    v = fut.version
    r = stock.modifier(session, acteur_admin, fut.id, "Réserve niveau -4", "3", version=v, motif="livraison")
    assert r["stock"]["quantites"]["reserve_moins_4"] == 3 and r["stock"]["unite_stock"] == "fut"
    with pytest.raises(ErreurMetier) as e:
        stock.modifier(session, acteur_admin, fut.id, "grand_bar", 1, version=v)
    assert e.value.code == "conflit_version"
    with pytest.raises(ErreurMetier) as e:
        stock.modifier(session, acteur_admin, fut.id, "cave à vin", 1)
    assert e.value.code == "valeur_non_permise" and "grand_bar" in e.value.valeurs_permises
    audit = session.scalars(select(Audit).where(Audit.action == "stock.modifier")).one()
    assert "3" in audit.resume and audit.apres["quantite"] == 3
    # Persistance : une autre connexion (un autre poste) relit la même valeur.
    autre = FabriqueSession()
    try:
        assert stock.lire(autre, fut.id)["quantites"]["reserve_moins_4"] == 3
    finally:
        autre.close()


def test_reassort_utilise_le_stock_enregistre_sans_commander(session, acteur_admin):
    b = _catalogue(session, acteur_admin)
    chimay, cava = b["Chimay Bleue 33cl"], b["Cava Brut"]
    stock.modifier(session, acteur_admin, chimay.id, "grand_bar", 10)
    stock.modifier(session, acteur_admin, chimay.id, "reserve_cota", 4)
    lignes = {l["nom"]: l for l in achats.reassort(session)}
    assert lignes["Chimay Bleue 33cl"]["reste"] == 14 and lignes["Chimay Bleue 33cl"]["reste_source"] == "stock"
    assert lignes["Chimay Bleue 33cl"]["a_commander"] == 48  # 34 manquants → 2 colis de 24
    assert lignes["Cava Brut"]["reste_source"] == "inconnu"
    # Une valeur saisie remplace ponctuellement le stock, sans rien écrire.
    lignes = {l["nom"]: l for l in achats.reassort(session, {str(cava.id): 20})}
    assert lignes["Cava Brut"]["reste"] == 20 and lignes["Cava Brut"]["reste_source"] == "saisi"
    assert stock.lire(session, cava.id)["stock_connu"] is False
    assert session.scalars(select(BonCommande)).first() is None


def test_recherche_tolerante(session, acteur_admin):
    _catalogue(session, acteur_admin)
    assert stock.rechercher(session, "chimay")[0]["nom"] == "Chimay Bleue 33cl"
    assert stock.rechercher(session, "coca cola")[0]["nom"] == "Coca-Cola"
    assert "Jupiler fût 20L" in [x["nom"] for x in stock.rechercher(session, "jupiller")]


def test_boisson_champs_stock_et_journal(session, acteur_admin):
    b = achats.enregistrer_boisson(session, acteur_admin, {"nom": "Duvel", "unite": "fût", "marque": "Duvel Moortgat",
                                                           "format": "fût 20 L", "alias": "Duvel fut; DUVEL"})
    assert b.unite_stock == "fut" and b.alias == ["Duvel fut"]
    achats.enregistrer_boisson(session, acteur_admin, {"stock_max": 4, "version": b.version}, b.id)
    with pytest.raises(ErreurMetier) as e:
        achats.enregistrer_boisson(session, acteur_admin, {"stock_max": 5, "version": 1}, b.id)
    assert e.value.code == "conflit_version"
    with pytest.raises(ErreurMetier):
        achats.enregistrer_boisson(session, acteur_admin, {"stock_reel": 5}, b.id)
    actions = [a.action for a in session.scalars(select(Audit).where(Audit.objet_type == "boisson"))]
    assert actions == ["boisson.creer", "boisson.modifier"]


def test_api_stock_et_permissions(http_admin, http_equipe, http_compta):
    b = http_admin.post("/api/achats/boissons", json={"nom": "Orval", "categorie": "bière", "stock_min": 12,
                                                      "stock_max": 48}).json()
    r = http_equipe.patch(f"/api/achats/stock/{b['id']}", json={"emplacement": "grand_bar", "quantite": 6,
                                                                 "version": b["version"]})
    assert r.status_code == 200 and r.json()["stock"]["total"] == 6
    assert http_equipe.patch(f"/api/achats/stock/{b['id']}", json={"emplacement": "grand_bar", "quantite": 2,
                                                                    "version": b["version"]}).status_code == 409
    # La compta lit, n'écrit pas.
    liste = http_compta.get("/api/achats/stock").json()
    assert liste["boissons"][0]["quantites"]["grand_bar"] == 6 and liste["sous_le_minimum"] == 1
    assert len(liste["emplacements"]) == 5
    assert http_compta.patch(f"/api/achats/stock/{b['id']}", json={"emplacement": "grand_bar", "quantite": 1}).status_code == 403
    assert http_compta.post("/api/achats/stock/import/confirmer", json={
        "lignes": [{"boisson_id": b["id"], "emplacement": "grand_bar", "quantite": 1}], "cle_idempotence": "c"}).status_code == 403
    # Import d'un fichier « large » (une colonne par emplacement), aperçu puis confirmation.
    fichier = "Produit;Grand bar;Réserve Cota;Frigo salle\nOrval;8;24;\nWestmalle;6;;\n".encode()
    lu = http_admin.post("/api/achats/stock/import/lire", files={"fichier": ("inv.csv", fichier, "text/csv")}).json()
    assert lu["lignes"] == [{"nom": "Orval", "emplacement": "grand_bar", "quantite": "8"},
                            {"nom": "Orval", "emplacement": "reserve_cota", "quantite": "24"},
                            {"nom": "Westmalle", "emplacement": "grand_bar", "quantite": "6"}]
    apercu = http_admin.post("/api/achats/stock/import/apercu", json={"lignes": lu["lignes"]}).json()
    assert apercu["resume"]["pretes"] == 2 and apercu["resume"]["inconnu"] == 1
    r = http_admin.post("/api/achats/stock/import/confirmer", json={"lignes": apercu["lignes_confirmables"],
                                                                     "cle_idempotence": "web-1", "source": "inv.csv"})
    assert r.status_code == 201 and r.json()["rapport"]["modifiees"] == 2
    assert http_admin.get(f"/api/achats/stock/{b['id']}").json()["total"] == 32
    hist = http_compta.get("/api/achats/stock/historique").json()
    assert hist["inventaires"][0]["source"] == "inv.csv" and len(hist["mouvements"]) == 3
    csv_ = http_compta.get("/api/achats/stock/export.csv")
    assert csv_.status_code == 200 and "Orval;bière" in csv_.text and "Grand bar" in csv_.text
    pdf = http_compta.get("/api/achats/stock/export.pdf", params={"categorie": "bière"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    reassort = http_admin.post("/api/achats/reassort", json={}).json()
    assert next(x for x in reassort if x["nom"] == "Orval")["reste"] == 32


def test_lecture_d_un_inventaire_texte(session):
    texte = ("Inventaire 20/12\nGRAND BAR\nChimay bleue 33cl 12 btl\nJupiler fût 3 fûts\nCoca 24\n"
             "Réserve niveau -4\nCava brut : 18\nChimay Bleue 33 cl\n")
    lignes = stock.lire_fichier(session, "inv.txt", texte.encode())
    assert lignes == [
        {"nom": "Chimay bleue 33cl", "quantite": "12", "emplacement": "grand_bar", "unite": "btl"},
        {"nom": "Jupiler fût", "quantite": "3", "emplacement": "grand_bar", "unite": "fûts"},
        {"nom": "Coca", "quantite": "24", "emplacement": "grand_bar"},
        {"nom": "Cava brut", "quantite": "18", "emplacement": "reserve_moins_4"},
    ]
