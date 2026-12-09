"""Commandes d'un seul poste associé au restaurant. Les lectures après sauvegarde sont rejouables."""
import os
import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.erreurs import ErreurMetier
from ..domain.normalisation import lire_heure
from ..domain.regles import verifier_couverts
from ..models import CommandeZenchef, Fiche, Utilisateur
from . import comptes, fiches
from .contexte import journaliser, verifier_version

ACTIVES = ("attente", "lecture", "choix", "sauvegarde", "a_verifier", "partiel", "relire", "relecture")


def refuser(message):
    raise ErreurMetier("regle_metier", message)


def disponible():
    return len(os.getenv("ALBERT_POSTE_ZENCHEF", "")) >= 32


def resume(c):
    return {"id": str(c.id), "etat": c.etat, "detail": c.detail, "choix": c.choix,
            "avant": c.avant, "changements": c.changements, "reservation": c.reservation,
            "expire": c.expire}


def actualiser(s, c):
    if c.expire <= time.time() and c.etat in ("attente", "lecture", "choix", "sauvegarde", "relire", "relecture"):
        c.etat = "a_verifier" if c.etat in ("sauvegarde", "relire", "relecture") else "expiree"
        c.detail = "Vérifier la réservation avant toute nouvelle écriture." if c.etat == "a_verifier" else "Demande expirée."
        s.flush()
    return c


def derniere(s, a, fiche_id):
    a.exiger("fiches")
    f = fiches.obtenir(s, fiche_id)
    c = s.scalar(select(CommandeZenchef).where(CommandeZenchef.fiche_id == f.id)
                 .order_by(CommandeZenchef.cree_le.desc()).limit(1).with_for_update())
    if c:
        actualiser(s, c)
        s.commit()
    return {"commande": resume(c) if c else None, "disponible": disponible()}


def demander(s, a, fiche_id, version, heure=None, couverts=None, verifier=False):
    a.exiger("fiches")
    if not disponible():
        refuser("Le poste Zenchef n’est pas associé.")
    f = fiches.obtenir(s, fiche_id)
    s.refresh(f, with_for_update=True)
    verifier_version(f, version, "La fiche")
    avant = {"nom": f.client.nom, "date": f.date.isoformat(), "heure": f.heure.strftime("%H:%M"),
             "couverts": f.couverts}
    d = {}
    if heure is not None:
        d["heure"] = lire_heure(heure).strftime("%H:%M")
    if couverts is not None:
        d["couverts"] = verifier_couverts(couverts)
    d = {k: v for k, v in d.items() if v != avant[k]}
    if (verifier and (heure is not None or couverts is not None)) or (not verifier and not d):
        refuser("Choisir une vérification seule ou une modification effective.")
    if d:
        fiches._verifier_modifiable(a, f)
        # Exercer aussi les règles de menu et de quantités avant d'envoyer au poste.
        point = s.begin_nested()
        try:
            fiches._appliquer(s, f, d, nouvelle=False, strict=a.est_chatgpt)
        finally:
            point.rollback()
    ancienne = s.scalar(select(CommandeZenchef).where(CommandeZenchef.fiche_id == f.id,
                        CommandeZenchef.etat.in_(ACTIVES)).with_for_update())
    if ancienne and actualiser(s, ancienne).etat in ACTIVES:
        if ancienne.version == version and ancienne.changements == d:
            return resume(ancienne)
        refuser("Une commande est déjà ouverte sur cette fiche.")
    c = CommandeZenchef(fiche_id=f.id, version=version, auteur_id=a.utilisateur_id, canal=a.canal,
                        avant=avant, changements=d, etat="attente", expire=int(time.time()) + 600)
    # Les anciens imports peuvent porter une clé synthétique SHA-1 tronquée.
    cle = f.cle_idempotence or ""
    if cle.startswith("zenchef:") and cle[7:].isdigit() and len(cle[7:]) != 16:
        c.reservation = cle[7:]
    if not c.reservation:
        # Réutiliser uniquement une correspondance effectivement relue par le poste.
        c.reservation = s.scalar(select(CommandeZenchef.reservation).where(
            CommandeZenchef.fiche_id == f.id, CommandeZenchef.etat.in_(("verifiee", "terminee")),
            CommandeZenchef.reservation.is_not(None)).order_by(CommandeZenchef.cree_le.desc()).limit(1))
    s.add(c)
    s.flush()
    journaliser(s, a, "zenchef.demander", "fiche", f.id, "Vérification" if verifier else "Modification Zenchef", avant, d)
    s.commit()
    return resume(c)


def obtenir(s, ident):
    try:
        ident = uuid.UUID(str(ident))
    except ValueError:
        refuser("Identifiant de commande invalide.")
    c = s.get(CommandeZenchef, ident, with_for_update=True)
    if c is None:
        raise ErreurMetier("introuvable", "Commande introuvable.")
    return actualiser(s, c)


def prendre(s: Session):
    c = s.scalar(select(CommandeZenchef).where(CommandeZenchef.etat.in_(("attente", "relire")),
                 CommandeZenchef.expire > time.time()).order_by(CommandeZenchef.cree_le)
                 .limit(1).with_for_update(skip_locked=True))
    if not c:
        return None
    c.etat = "relecture" if c.etat == "relire" else "lecture"
    s.commit()
    return resume(c)


def auteur(s, c):
    u = s.get(Utilisateur, c.auteur_id)
    if not u or not u.actif or (c.canal == "chatgpt" and u.role != "admin" and "chatgpt" not in u.droits):
        refuser("L’auteur de la commande n’est plus autorisé.")
    a = comptes.acteur_de(u, canal=c.canal)
    a.exiger("fiches")
    return a


def appliquer(s, c, version):
    # Le changement de statut et la modification de la fiche sont validés dans le même commit.
    try:
        f = s.get(Fiche, c.fiche_id, with_for_update=True)
        a = auteur(s, c)
        verifier_version(f, version, "La fiche")
        if (f.client.nom, f.date.isoformat(), f.heure.strftime("%H:%M"), f.couverts) != tuple(
                c.avant[k] for k in ("nom", "date", "heure", "couverts")):
            refuser("Les valeurs d’origine de la fiche ont changé.")
        c.etat, c.detail = "terminee", "Zenchef et Albert à jour."
        fiches.modifier(s, a, f.id, c.changements, version)
    except ErreurMetier as e:
        s.rollback()
        c = obtenir(s, c.id)
        c.etat, c.detail = "partiel", "Zenchef mis à jour — fiche Albert à vérifier. " + e.message[:160]
        s.commit()
    return resume(c)


def resultat(s, ident, action, reservation=None, valeurs=None, choix=None, detail=""):
    c = obtenir(s, ident)
    if c.etat in ("terminee", "partiel", "verifiee", "expiree", "bloquee", "choix", "sans_changement"):
        return resume(c)
    if action == "choix" and c.etat == "lecture" and choix and len(set(choix)) > 1:
        c.etat, c.choix = "choix", list(dict.fromkeys(choix))
    elif action == "bloquer" and c.etat in ("lecture", "sauvegarde", "a_verifier", "relecture"):
        c.etat = "a_verifier" if c.etat != "lecture" else "bloquee"
        c.detail = detail[:240]
    elif action == "avant" and c.etat == "lecture":
        if not reservation or (c.reservation and c.reservation != reservation) or valeurs != c.avant:
            refuser("La réservation ne correspond pas à la fiche.")
        a = auteur(s, c)
        f = s.get(Fiche, c.fiche_id, with_for_update=True)
        verifier_version(f, c.version, "La fiche")
        c.reservation = reservation
        if c.changements:
            fiches._verifier_modifiable(a, f)
            c.etat = "sauvegarde"
        else:
            c.etat, c.detail = "verifiee", "Correspondance vérifiée, aucune écriture."
    elif action == "apres" and c.etat in ("sauvegarde", "a_verifier", "relecture"):
        if c.etat == "relecture" and reservation == c.reservation and valeurs == c.avant:
            c.etat, c.detail = "sans_changement", "Relecture effectuée : les valeurs d’origine sont toujours présentes."
            s.commit()
            return resume(c)
        if not c.reservation or reservation != c.reservation or valeurs != {**c.avant, **c.changements}:
            refuser("La relecture ne confirme pas la modification.")
        return appliquer(s, c, c.version)
    else:
        refuser("Cette commande ne permet plus cette action.")
    s.commit()
    return resume(c)


def reprendre(s, a, ident, version, reservation=None):
    a.exiger("fiches")
    c = obtenir(s, ident)
    if c.etat == "partiel":
        return appliquer(s, c, version)
    if c.etat == "a_verifier" and c.expire <= time.time() and c.reservation:
        c.etat, c.expire = "relire", int(time.time()) + 600
        s.commit()
        return resume(c)
    if c.etat != "choix" or reservation not in c.choix:
        refuser("Sélection indisponible.")
    c.reservation, c.etat, c.choix = reservation, "attente", []
    s.commit()
    return resume(c)
