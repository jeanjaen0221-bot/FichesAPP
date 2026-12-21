"""Connecteur ChatGPT (MCP) de bout en bout : enregistrement OAuth, connexion, outils, droits."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from albert.config import reglages
from albert.models import Audit, ConnexionChatGPT
from sqlalchemy import select

from .conftest import MOT_DE_PASSE

BASE = "http://localhost"
REDIRECTION = "https://chatgpt.com/connector_platform_oauth_redirect"


@pytest.fixture(scope="module")
def _client_mcp():
    # Le gestionnaire de sessions MCP ne démarre qu'une fois par processus : un seul client pour le module.
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from albert.db import Base, FabriqueSession
    from albert.main import app

    assert reglages.url_publique == BASE  # fixé dans conftest : l'émetteur OAuth doit être HTTPS ou localhost
    moteur = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(moteur)
    FabriqueSession.configure(bind=moteur)
    with TestClient(app, base_url=BASE) as client:
        yield client


@pytest.fixture()
def app_mcp(session, _client_mcp):
    return _client_mcp


def _pkce():
    verificateur = secrets.token_urlsafe(48)
    defi = base64.urlsafe_b64encode(hashlib.sha256(verificateur.encode()).digest()).rstrip(b"=").decode()
    return verificateur, defi


def connecter(http: TestClient, email: str, scopes: list[str], coches: list[str] | None = None) -> tuple[str, str]:
    client = http.post("/mcp/register", json={
        "redirect_uris": [REDIRECTION], "client_name": "ChatGPT", "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "scope": " ".join(scopes)}).json()
    verificateur, defi = _pkce()
    r = http.get("/mcp/authorize", params={
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECTION,
        "code_challenge": defi, "code_challenge_method": "S256", "state": "etat123", "scope": " ".join(scopes),
        "resource": f"{BASE}/mcp"}, follow_redirects=False)
    assert r.status_code == 302, r.text
    page = r.headers["location"]
    demande = parse_qs(urlsplit(page).query)["demande"][0]
    assert "Autoriser ChatGPT" in http.get(page).text
    r = http.post("/mcp/connexion", data={"demande": demande, "email": email, "mot_de_passe": MOT_DE_PASSE,
                                          "scope": coches if coches is not None else scopes},
                  follow_redirects=False)
    assert r.status_code == 302, r.text
    retour = parse_qs(urlsplit(r.headers["location"]).query)
    assert retour["state"] == ["etat123"]
    jetons = http.post("/mcp/token", data={
        "grant_type": "authorization_code", "code": retour["code"][0], "redirect_uri": REDIRECTION,
        "client_id": client["client_id"], "code_verifier": verificateur, "resource": f"{BASE}/mcp"}).json()
    assert "access_token" in jetons, jetons
    return jetons["access_token"], client["client_id"]


class Mcp:
    def __init__(self, http: TestClient, jeton: str):
        self.http, self.n = http, 0
        self.entetes = {"Authorization": f"Bearer {jeton}", "Accept": "application/json, text/event-stream"}
        r = self._envoyer("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                         "clientInfo": {"name": "test", "version": "1"}})
        assert r.status_code == 200, r.text
        if r.headers.get("mcp-session-id"):
            self.entetes["mcp-session-id"] = r.headers["mcp-session-id"]
        self.consignes = r.json()["result"].get("instructions", "")
        self.http.post("/mcp/", headers=self.entetes, json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _envoyer(self, methode: str, params: dict):
        self.n += 1
        return self.http.post("/mcp/", headers=self.entetes,
                              json={"jsonrpc": "2.0", "id": self.n, "method": methode, "params": params})

    def outils(self) -> list[str]:
        return [o["name"] for o in self._envoyer("tools/list", {}).json()["result"]["tools"]]

    def appeler(self, outil: str, **arguments) -> dict:
        r = self._envoyer("tools/call", {"name": outil, "arguments": arguments})
        assert r.status_code == 200, r.text
        resultat = r.json()["result"]
        if resultat.get("structuredContent") is not None:
            contenu = resultat["structuredContent"]
            return contenu.get("result", contenu)
        return json.loads(resultat["content"][0]["text"])


def test_sans_jeton_refuse(app_mcp):
    r = app_mcp.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401


def test_parcours_chatgpt(app_mcp, admin, session):
    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "fiches:ecrire", "devis:preparer"])
    mcp = Mcp(app_mcp, jeton)
    assert "TVA comprise" in mcp.consignes
    outils = mcp.outils()
    assert {"fiche_creer", "devis_preparer", "fiche_annuler", "pdf_lien"} <= set(outils)
    assert not any(n.startswith(("devis_valider", "devis_transmettre", "produit", "fiche_supprimer")) for n in outils)

    refs = mcp.appeler("references_lister")
    assert "Privatisation City" in [p["nom"] for p in refs["privatisations"]]

    client = mcp.appeler("client_creer", nom="Volta", type="entreprise", email="events@volta.be")["client"]
    doublon = mcp.appeler("client_creer", nom="VOLTA SRL", type="entreprise", telephone="02")
    assert doublon["ok"] is False and doublon["erreur"]["code"] == "doublon_probable"

    manque = mcp.appeler("fiche_creer", client_id=client["id"], date="2030-09-17", heure="", couverts=20,
                         cle_idempotence="essai-1")
    assert manque["erreur"]["code"] == "champ_obligatoire"

    fiche = mcp.appeler("fiche_creer", client_id=client["id"], date="17/09/2030", heure="19h30", couverts=20,
                        formule_repas="3 services", formule_boissons="avec alcool + cava",
                        privatisation="Privatisation City", allergenes=["lactose"], cle_idempotence="essai-2")["fiche"]
    assert fiche["statut"] == "brouillon" and fiche["allergenes"] == ["lait"]
    meme = mcp.appeler("fiche_creer", client_id=client["id"], date="2030-09-17", heure="19:30", couverts=20,
                       cle_idempotence="essai-2")["fiche"]
    assert meme["id"] == fiche["id"]

    devis = mcp.appeler("devis_preparer", fiche_id=fiche["id"])["devis"]
    assert devis["total_centimes"] == 192000 and devis["statut"] == "brouillon"
    assert devis["lien_pdf"].startswith(f"{BASE}/api/pdf/")
    pdf = app_mcp.get(devis["lien_pdf"].removeprefix(BASE))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # Ajouter un plat : les plats prévalent, la formule est retrouvée au devis.
    modif = mcp.appeler("fiche_ligne_ajouter", fiche_id=fiche["id"], version=fiche["version"], type="plat",
                        libelle="Steak", quantite=20)["fiche"]
    assert modif["formule_repas"] is None
    perime = mcp.appeler("fiche_ligne_ajouter", fiche_id=fiche["id"], version=fiche["version"], type="plat",
                         libelle="Poisson", quantite=2)
    assert perime["erreur"]["code"] == "conflit_version"

    annule = mcp.appeler("fiche_annuler", fiche_id=fiche["id"], motif="essai")
    assert annule["erreur"]["code"] == "confirmation_requise"
    jeton_conf = annule["erreur"]["details"]["jeton_confirmation"]
    assert mcp.appeler("fiche_annuler", fiche_id=fiche["id"], motif="essai",
                       jeton_confirmation=jeton_conf)["fiche"]["statut"] == "annulee"

    canaux = {a.canal for a in session.scalars(select(Audit).where(Audit.objet_type == "fiche"))}
    assert canaux == {"chatgpt"}


def test_droits_choisis_a_la_connexion(app_mcp, admin):
    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "fiches:ecrire", "devis:preparer"], coches=["lecture"])
    mcp = Mcp(app_mcp, jeton)
    refus = mcp.appeler("client_creer", nom="X", email="x@x.be")
    assert refus["ok"] is False and refus["erreur"]["code"] == "interdit"
    assert mcp.appeler("references_lister")["ok"] is True


def test_revocation_immediate(app_mcp, admin, session):
    jeton, _ = connecter(app_mcp, admin.email, ["lecture"])
    mcp = Mcp(app_mcp, jeton)
    connexion = session.scalars(select(ConnexionChatGPT)).one()
    connexion.revoquee = True
    session.commit()
    r = app_mcp.post("/mcp/", headers=mcp.entetes, json={"jsonrpc": "2.0", "id": 99, "method": "tools/list"})
    assert r.status_code == 401


def test_compte_sans_droit_chatgpt(app_mcp, session):
    from .conftest import _utilisateur

    _utilisateur(session, "serveur@albert.test", "equipe")
    with pytest.raises(AssertionError):
        connecter(app_mcp, "serveur@albert.test", ["lecture"])


def test_revocation_depuis_le_site(app_mcp, admin, session):
    jeton, _ = connecter(app_mcp, admin.email, ["lecture"])
    mcp = Mcp(app_mcp, jeton)
    from .conftest import _connecte

    site = _connecte(session, admin.email)
    infos = site.get("/api/chatgpt").json()
    assert infos["autorise"] and infos["url_connecteur"] == f"{BASE}/mcp"
    [connexion] = infos["connexions"]
    assert site.post(f"/api/chatgpt/connexions/{connexion['id']}/revoquer").status_code == 200
    r = app_mcp.post("/mcp/", headers=mcp.entetes, json={"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
    assert r.status_code == 401


def test_chatgpt_redige_une_plainte(app_mcp, admin):
    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "plaintes:preparer"])
    mcp = Mcp(app_mcp, jeton)
    r = mcp.appeler("plainte_preparer", recit="Un client s'est plaint d'un plat froid hier soir.", date="2030-04-04",
                    gravite="moyen")
    assert r["ok"] and r["plainte"]["statut"] == "brouillon" and r["plainte"]["heure"] is None


def test_statut_par_le_connecteur(app_mcp, admin):
    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "fiches:ecrire"])
    mcp = Mcp(app_mcp, jeton)
    assert "fiche_statut_changer" in mcp.outils()
    assert "Deux statuts à ne jamais confondre" in mcp.consignes
    client = mcp.appeler("client_creer", nom="Conseil UE", type="entreprise", email="ue@consilium.europa.eu")["client"]
    fiche = mcp.appeler("fiche_creer", client_id=client["id"], date="2030-11-09", heure="12:30", couverts=37,
                        cle_idempotence="ue-1")["fiche"]
    r = mcp.appeler("fiche_statut_changer", fiche_id=fiche["id"], version=fiche["version"], statut="confirmee",
                    preuve="Gmail : e-mail du 05/11")
    assert r["fiche"]["statut"] == "confirmee"
    r = mcp.appeler("fiche_modifier", fiche_id=fiche["id"], version=r["fiche"]["version"], changements={"status": "x"})
    assert r["ok"] is False and "inconnu" in r["erreur"]["message"]


def test_adresse_sans_barre_finale(app_mcp, admin):
    # ChatGPT appelle l'adresse déclarée, « /mcp », sans « / » final. La route du site la
    # prenait (405) : « Authentication succeeded, action discovery failed ».
    r = app_mcp.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                     headers={"Accept": "application/json, text/event-stream"}, follow_redirects=False)
    assert r.status_code == 401 and "resource_metadata" in r.headers.get("www-authenticate", "")
    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "fiches:ecrire"])
    entetes = {"Authorization": f"Bearer {jeton}", "Accept": "application/json, text/event-stream"}
    r = app_mcp.post("/mcp", headers=entetes, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "chatgpt", "version": "1"}}},
        follow_redirects=False)
    assert r.status_code == 200
    if r.headers.get("mcp-session-id"):
        entetes["mcp-session-id"] = r.headers["mcp-session-id"]
    r = app_mcp.post("/mcp", headers=entetes, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                     follow_redirects=False)
    assert r.status_code == 200 and "fiche_creer" in r.text


def test_chatgpt_met_a_jour_le_stock(app_mcp, admin, session):
    from albert.models import Audit, BonCommande

    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "stock:ecrire"])
    mcp = Mcp(app_mcp, jeton)
    outils = set(mcp.outils())
    assert {"stock_lister", "stock_lire", "stock_modifier", "stock_importer_apercu", "stock_importer_confirmer",
            "stock_historique", "boissons_rechercher", "boisson_creer", "boisson_modifier"} <= outils
    assert "jamais mises à zéro" in mcp.consignes or "ne les mets jamais à zéro" in mcp.consignes

    orval = mcp.appeler("boisson_creer", nom="Orval", categorie="bière", stock_min=12, stock_max=48,
                        alias=["Orval trappiste"])["boisson"]
    fut = mcp.appeler("boisson_creer", nom="Jupiler fût 20L", unite_stock="fut", stock_min=2, stock_max=6)["boisson"]
    assert fut["unite_stock"] == "fut" and "fournisseurs" not in fut
    assert mcp.appeler("boissons_rechercher", recherche="orvall")["boissons"][0]["id"] == orval["id"]

    apercu = mcp.appeler("stock_importer_apercu", lignes=[
        {"nom": "ORVAL", "emplacement": "Grand bar", "quantite": 9},
        {"nom": "Orval trappiste", "emplacement": "Réserve Cota", "quantite": 24},
        {"nom": "Jupiler fut", "emplacement": "réserve -4", "quantite": 3},
        {"nom": "Rochefort 10", "emplacement": "Grand bar", "quantite": 6},
    ])
    assert apercu["ok"] and apercu["rien_n_est_enregistre"]
    assert [l["ligne"] for l in apercu["lignes_pretes"]] == [1, 2]
    assert [l["statut"] for l in apercu["lignes_a_trancher"]] == ["probable", "inconnu"]
    assert apercu["propositions_a_valider"][0]["boisson_id"] == fut["id"]
    lignes = [{k: l[k] for k in ("boisson_id", "emplacement", "quantite", "version")} for l in apercu["lignes_pretes"]] + [{"boisson_id": fut["id"], "emplacement": "reserve_moins_4", "quantite": 3}]
    fait = mcp.appeler("stock_importer_confirmer", lignes=lignes, cle_idempotence="inv-chatgpt-1",
                       date_comptage="2026-12-20", source="Inventaire PDF")
    assert fait["ok"] and fait["rapport"]["lignes"] == 3 and fait["rapport"]["boissons"] == 2
    assert mcp.appeler("stock_importer_confirmer", lignes=lignes, cle_idempotence="inv-chatgpt-1")["deja_importe"]

    lu = mcp.appeler("stock_lire", boisson_id=orval["id"])["stock"]
    assert lu["total"] == 33 and lu["quantites"]["grand_bar"] == 9 and lu["stock_min"] == 12
    r = mcp.appeler("stock_modifier", boisson_id=orval["id"], emplacement="grand_bar", quantite=5, version=lu["version"])
    assert r["stock"]["total"] == 29
    perime = mcp.appeler("stock_modifier", boisson_id=orval["id"], emplacement="grand_bar", quantite=4, version=lu["version"])
    assert perime["erreur"]["code"] == "conflit_version"
    refus = mcp.appeler("boisson_modifier", boisson_id=orval["id"], version=r["stock"]["version"],
                        changements={"fournisseurs": []})
    assert refus["ok"] is False and "stock_max" in refus["erreur"]["valeurs_permises"]
    assert mcp.appeler("boisson_modifier", boisson_id=orval["id"], version=r["stock"]["version"],
                       changements={"stock_max": 60})["boisson"]["stock_max"] == 60
    hist = mcp.appeler("stock_historique", boisson_id=orval["id"])
    assert [m["apres"] for m in hist["mouvements"]][:1] == [5]
    assert mcp.appeler("stock_lister", sous_le_minimum=True)["nombre"] == 0
    assert session.query(BonCommande).count() == 0
    assert {a.canal for a in session.query(Audit).filter(Audit.action.like("stock.%"))} == {"chatgpt"}

    # Lecture seule : sans le droit « stock », aucune écriture.
    jeton_l, _ = connecter(app_mcp, admin.email, ["lecture"])
    lecteur = Mcp(app_mcp, jeton_l)
    assert lecteur.appeler("stock_lister")["ok"]
    refus = lecteur.appeler("stock_modifier", boisson_id=orval["id"], emplacement="grand_bar", quantite=1, version=99)
    assert refus["erreur"]["code"] == "interdit"


# --------------------------------------------------------------- droits d'une connexion existante (stock:ecrire)

ANCIENS_DROITS = ["lecture", "fiches:ecrire", "devis:preparer", "plaintes:preparer", "achats:preparer", "gmail:lire",
                  "offline_access"]


def _autoriser(http: TestClient, email: str, client: dict, demandes: list[str], coches: list[str]) -> tuple[dict, str]:
    """Une autorisation complète pour un client déjà enregistré ; renvoie (jetons, page de consentement)."""
    verificateur, defi = _pkce()
    r = http.get("/mcp/authorize", params={
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECTION,
        "code_challenge": defi, "code_challenge_method": "S256", "state": "s", "scope": " ".join(demandes),
        "resource": f"{BASE}/mcp"}, follow_redirects=False)
    assert r.status_code == 302, r.text
    assert "error=" not in r.headers["location"], r.headers["location"]
    page_url = r.headers["location"]
    page = http.get(page_url).text
    demande = parse_qs(urlsplit(page_url).query)["demande"][0]
    r = http.post("/mcp/connexion", data={"demande": demande, "email": email, "mot_de_passe": MOT_DE_PASSE,
                                          "scope": coches}, follow_redirects=False)
    assert r.status_code == 302, r.text
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    jetons = http.post("/mcp/token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECTION,
        "client_id": client["client_id"], "code_verifier": verificateur, "resource": f"{BASE}/mcp"}).json()
    assert "access_token" in jetons, jetons
    return jetons, page


def _ancien_client(http: TestClient) -> dict:
    # Client enregistré avant l'ajout de « stock:ecrire » : ChatGPT réutilise cet enregistrement.
    return http.post("/mcp/register", json={
        "redirect_uris": [REDIRECTION], "client_name": "ChatGPT", "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "scope": " ".join(ANCIENS_DROITS)}).json()


def _rafraichir(http: TestClient, client: dict, jetons: dict, scope: str | None = None) -> dict:
    data = {"grant_type": "refresh_token", "refresh_token": jetons["refresh_token"], "client_id": client["client_id"],
            "resource": f"{BASE}/mcp"}
    if scope:
        data["scope"] = scope
    return http.post("/mcp/token", data=data).json()


def test_metadonnees_declarent_stock_ecrire(app_mcp):
    ressource = app_mcp.get("/.well-known/oauth-protected-resource/mcp").json()
    serveur = app_mcp.get("/.well-known/oauth-authorization-server/mcp").json()
    assert "stock:ecrire" in ressource["scopes_supported"]
    assert "stock:ecrire" in serveur["scopes_supported"]


def test_ancien_client_peut_obtenir_stock_ecrire_avec_consentement(app_mcp, admin):
    client = _ancien_client(app_mcp)
    # 1) ChatGPT redemande ses anciens droits : le nouveau est proposé, NON coché.
    jetons, page = _autoriser(app_mcp, admin.email, client, ANCIENS_DROITS, ["lecture", "fiches:ecrire"])
    assert 'value="stock:ecrire"' in page
    assert 'value="stock:ecrire" checked' not in page and 'value="lecture" checked' in page
    assert "stock:ecrire" not in jetons["scope"]  # rien d'accordé sans consentement
    mcp = Mcp(app_mcp, jetons["access_token"])
    refus = mcp.appeler("boisson_creer", nom="Orval")
    assert refus["erreur"]["code"] == "interdit" and "FichesAPP" in refus["erreur"]["message"]
    assert refus["erreur"]["details"]["droit_requis"] == "stock:ecrire"
    # 2) Nouvelle autorisation en cochant le droit : il est accordé, transmis dans les jetons…
    jetons, _ = _autoriser(app_mcp, admin.email, client, ANCIENS_DROITS, ["lecture", "stock:ecrire"])
    assert set(jetons["scope"].split()) == {"lecture", "stock:ecrire", "offline_access"}
    assert Mcp(app_mcp, jetons["access_token"]).appeler("boisson_creer", nom="Orval")["ok"]
    # … et conservé au renouvellement.
    nouveaux = _rafraichir(app_mcp, client, jetons)
    assert set(nouveaux["scope"].split()) == {"lecture", "stock:ecrire", "offline_access"}
    assert Mcp(app_mcp, nouveaux["access_token"]).appeler("boisson_creer", nom="Chimay")["ok"]
    # 3) L'ancien client peut aussi demander explicitement le nouveau droit (plus d'« invalid_scope »).
    jetons, page = _autoriser(app_mcp, admin.email, client, ["lecture", "stock:ecrire"], ["lecture", "stock:ecrire"])
    assert 'value="stock:ecrire" checked' in page and "stock:ecrire" in jetons["scope"]


def test_renouvellement_restreint_sans_jamais_etendre(app_mcp, admin):
    client = _ancien_client(app_mcp)
    jetons, _ = _autoriser(app_mcp, admin.email, client, ANCIENS_DROITS, ["lecture", "fiches:ecrire"])
    restreint = _rafraichir(app_mcp, client, jetons, scope="lecture")
    assert restreint["scope"].split() == ["lecture"]
    mcp = Mcp(app_mcp, restreint["access_token"])
    assert mcp.appeler("client_creer", nom="X", email="x@x.be")["erreur"]["code"] == "interdit"
    # Demander au renouvellement un droit jamais accordé : refusé.
    r = _rafraichir(app_mcp, client, jetons, scope="lecture stock:ecrire")
    assert r.get("error") == "invalid_scope"
    # Le jeton restreint ne peut pas « remonter » ses droits en se renouvelant.
    assert _rafraichir(app_mcp, client, restreint, scope="lecture fiches:ecrire").get("error") == "invalid_scope"


def test_gestion_des_droits_depuis_le_site(app_mcp, admin, session):
    from albert.models import Audit, ConnexionChatGPT

    from .conftest import _connecte, _utilisateur

    client = _ancien_client(app_mcp)
    jetons, _ = _autoriser(app_mcp, admin.email, client, ANCIENS_DROITS, ["lecture", "fiches:ecrire"])
    site = _connecte(session, admin.email)
    [c] = site.get("/api/chatgpt").json()["connexions"]
    assert c["proprietaire"] and "stock:ecrire" in c["droits_disponibles"]
    url = f"/api/chatgpt/connexions/{c['id']}/droits"
    # Étendre : consentement explicite (mot de passe) du propriétaire.
    assert site.put(url, json={"droits": ["lecture", "fiches:ecrire", "stock:ecrire"]}).status_code == 403
    assert site.put(url, json={"droits": ["lecture", "fiches:ecrire", "stock:ecrire"],
                               "mot_de_passe": "faux"}).status_code == 403
    assert site.put(url, json={"droits": ["fiches:ecrire"], "mot_de_passe": MOT_DE_PASSE}).status_code == 422
    assert site.put(url, json={"droits": ["lecture", "inconnu"], "mot_de_passe": MOT_DE_PASSE}).status_code == 422
    r = site.put(url, json={"droits": ["lecture", "fiches:ecrire", "stock:ecrire"], "mot_de_passe": MOT_DE_PASSE})
    assert r.status_code == 200 and "stock:ecrire" in r.json()["droits"]
    # Effet immédiat sur le jeton déjà émis, et conservé au renouvellement.
    assert Mcp(app_mcp, jetons["access_token"]).appeler("boisson_creer", nom="Orval")["ok"]
    assert "stock:ecrire" in _rafraichir(app_mcp, client, jetons)["scope"].split()
    # Réduire : sans mot de passe, effet immédiat ; « offline_access » conservé.
    r = site.put(url, json={"droits": ["lecture"]})
    assert r.status_code == 200
    assert session.get(ConnexionChatGPT, __import__("uuid").UUID(c["id"])).scopes == ["lecture", "offline_access"]
    assert Mcp(app_mcp, jetons["access_token"]).appeler("boisson_creer", nom="Duvel")["erreur"]["code"] == "interdit"
    actions = [a.action for a in session.query(Audit).filter(Audit.objet_type == "connexion_chatgpt")]
    assert actions.count("chatgpt.droits") == 2
    # Un administrateur peut réduire la connexion d'un autre, jamais l'étendre ; les autres n'y ont pas accès.
    _utilisateur(session, "autre@albert.test", "admin")
    autre = _connecte(session, "autre@albert.test")
    assert autre.put(url, json={"droits": ["lecture", "stock:ecrire"], "mot_de_passe": MOT_DE_PASSE}).status_code == 403
    assert autre.put(url, json={"droits": ["lecture"]}).status_code == 200
    _utilisateur(session, "equipe2@albert.test", "equipe", ["chatgpt"])
    equipe = _connecte(session, "equipe2@albert.test")
    assert equipe.put(url, json={"droits": ["lecture"]}).status_code == 404
    # Une connexion coupée ne se modifie plus.
    site.post(f"/api/chatgpt/connexions/{c['id']}/revoquer")
    assert site.put(url, json={"droits": ["lecture", "stock:ecrire"], "mot_de_passe": MOT_DE_PASSE}).status_code == 422


@pytest.mark.parametrize("droits", [["lecture"], ["lecture", "achats:preparer", "fiches:ecrire"]])
def test_outils_stock_controles_d_acces(app_mcp, admin, droits):
    jeton, _ = connecter(app_mcp, admin.email, droits)
    mcp = Mcp(app_mcp, jeton)
    for outil, args in [("stock_lister", {}), ("boissons_rechercher", {"recherche": "x"}), ("stock_historique", {}),
                        ("stock_importer_apercu", {"lignes": [{"nom": "x", "emplacement": "grand_bar", "quantite": 1}]})]:
        assert mcp.appeler(outil, **args)["ok"], outil
    ecritures = [
        ("stock_modifier", {"boisson_id": "00000000-0000-0000-0000-000000000000", "emplacement": "grand_bar",
                            "quantite": 1, "version": 1}),
        ("stock_importer_confirmer", {"lignes": [{"nom": "x", "emplacement": "grand_bar", "quantite": 1}],
                                      "cle_idempotence": "k"}),
        ("boisson_creer", {"nom": "Orval"}),
        ("boisson_modifier", {"boisson_id": "00000000-0000-0000-0000-000000000000", "version": 1,
                              "changements": {"stock_max": 4}}),
    ]
    for outil, args in ecritures:
        r = mcp.appeler(outil, **args)
        assert r["ok"] is False and r["erreur"]["code"] == "interdit", outil


def test_compte_retire_coupe_les_outils_stock(app_mcp, admin, session):
    # Le droit OAuth ne suffit pas : le compte doit toujours pouvoir utiliser ChatGPT (admin ou équipe autorisée).
    from albert.models import Utilisateur

    jeton, _ = connecter(app_mcp, admin.email, ["lecture", "stock:ecrire"])
    mcp = Mcp(app_mcp, jeton)
    u = session.get(Utilisateur, admin.id)
    u.role = "compta"
    session.commit()
    r = app_mcp.post("/mcp/", headers=mcp.entetes, json={"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                                         "params": {"name": "boisson_creer", "arguments": {"nom": "X"}}})
    assert r.status_code == 401
