"""Stock de boissons : quantités par emplacement, inventaires physiques, historique.

Règles :
- stock_min / stock_max sont des seuils ; le stock réel est la somme des quantités par emplacement.
- Un inventaire physique REMPLACE la quantité comptée (boisson × emplacement) ; il n'additionne jamais.
- Une boisson absente d'un inventaire n'est jamais remise à zéro.
- Aucune quantité n'est inventée ni répartie : une ligne sans emplacement, sans quantité lisible ou
  dont la boisson n'est pas reconnue avec certitude n'est pas enregistrée (elle est signalée).
- L'import se fait en deux temps : aperçu (rien n'est écrit) puis confirmation, en une seule
  transaction, protégée par une clé d'idempotence.
- Aucun bon de commande n'est créé ici.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import uuid
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..domain.erreurs import ErreurMetier, introuvable
from ..domain.normalisation import cle, lire_date, texte_court
from ..models import Boisson, Emplacement, InventaireStock, MouvementStock, StockBoisson
from .contexte import Acteur, journaliser, verifier_version

UNITES_STOCK = {
    "bouteille": "bouteille", "fut": "fût", "litre": "litre", "co2": "bonbonne CO₂",
    "canette": "canette", "piece": "pièce", "carton": "carton",
}
_SYNONYMES_UNITE = {
    "bouteille": ("bouteille", "bouteilles", "btl", "btls", "bt", "bts", "bout", "fl", "flacon", "flacons", "bottle", "bottles"),
    "fut": ("fut", "futs", "fût", "fûts", "keg", "kegs", "tonneau", "tonneaux"),
    "litre": ("l", "litre", "litres", "lt", "ltr", "ltrs", "liter", "liters"),
    "co2": ("co2", "bonbonne", "bonbonnes", "bonbonne co2", "bonbonnes co2", "bouteille co2", "bouteilles co2",
            "cylindre", "cylindres", "gaz"),
    "canette": ("canette", "canettes", "can", "cans", "cannette", "cannettes"),
    "piece": ("piece", "pieces", "pièce", "pièces", "pc", "pcs", "u", "unite", "unites", "unité", "unités"),
    "carton": ("carton", "cartons", "caisse", "caisses", "casier", "casiers", "bac", "bacs", "colis"),
}
_UNITE_PAR_MOT = {cle(m): code for code, mots in _SYNONYMES_UNITE.items() for m in mots}

# Autres façons d'écrire les emplacements d'origine (clés sans accents).
_ALIAS_EMPLACEMENTS = {
    "grand_bar": ("grand bar", "bar", "gb", "le bar", "bar principal"),
    "reserve_cota": ("reserve cota", "cota", "res cota", "reserve de cota"),
    "reserve_moins_4": ("reserve niveau -4", "niveau -4", "-4", "reserve -4", "cave -4", "moins 4", "niveau moins 4",
                        "reserve moins 4", "n-4", "niveau 4", "reserve niveau moins 4", "cave", "sous-sol -4"),
    "reserve_boissons": ("reserve boissons", "reserve boisson", "reserve des boissons", "reserve a boissons"),
    "frigo_salle": ("frigo salle", "frigo", "frigo de salle", "frigo en salle", "frigos salle", "frigo de la salle"),
}

QUANTITE_MAX = 1_000_000
SEUIL_PROBABLE = 0.88
SEUIL_CANDIDAT = 0.6


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: datetime) -> datetime:
    """SQLite rend des dates sans fuseau : on les considère en UTC pour pouvoir les comparer."""
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def nombre(x: Optional[float]) -> Optional[float | int]:
    """12.0 → 12 ; 12.5 → 12.5 ; None → None (lisible pour ChatGPT et le site)."""
    if x is None:
        return None
    x = round(float(x), 3)
    return int(x) if x == int(x) else x


def lire_quantite(valeur: Any, champ: str = "quantite") -> float:
    """Quantité comptée : nombre ≥ 0 (virgule acceptée). Jamais devinée : vide = erreur."""
    if isinstance(valeur, bool):
        valeur = None
    if isinstance(valeur, (int, float)):
        n = float(valeur)
    else:
        s = str(valeur if valeur is not None else "").strip().replace("\u00a0", "").replace(" ", "")
        if not s:
            raise ErreurMetier("champ_obligatoire", "Quantité manquante : indiquer le nombre compté.", champ=champ)
        if re.fullmatch(r"-?\d+(,\d{3})+", s) and "." not in s:
            s = s.replace(",", "")  # 1,200 écrit à l'anglaise
        s = s.replace(",", ".")
        try:
            n = float(s)
        except ValueError:
            raise ErreurMetier("valeur_non_permise", f"Quantité illisible : « {valeur} » (nombre attendu).", champ=champ)
    if math.isnan(n) or math.isinf(n):
        raise ErreurMetier("valeur_non_permise", "Quantité illisible (nombre attendu).", champ=champ)
    if n < 0:
        raise ErreurMetier("regle_metier", "Une quantité en stock ne peut pas être négative.", champ=champ)
    if n > QUANTITE_MAX:
        raise ErreurMetier("regle_metier", f"Quantité trop grande ({n:g}) : vérifier l'unité.", champ=champ)
    return round(n, 3)


def lire_unite(valeur: Any, champ: str = "unite_stock") -> Optional[str]:
    if valeur is None or str(valeur).strip() == "":
        return None
    code = _UNITE_PAR_MOT.get(cle(valeur)) or (cle(valeur) if cle(valeur) in UNITES_STOCK else None)
    if code is None:
        raise ErreurMetier("valeur_non_permise", f"Unité de stock inconnue : « {valeur} ».", champ=champ,
                           valeurs_permises=list(UNITES_STOCK))
    return code


# --------------------------------------------------------------- emplacements

def emplacements(session: Session, tous: bool = False) -> list[Emplacement]:
    stmt = select(Emplacement).order_by(Emplacement.ordre, Emplacement.nom)
    if not tous:
        stmt = stmt.where(Emplacement.actif.is_(True))
    return list(session.scalars(stmt))


def emplacement_dict(e: Emplacement) -> dict[str, Any]:
    return {"code": e.code, "nom": e.nom}


def _cle_lieu(valeur: Any) -> str:
    s = cle(valeur).replace("_", " ").replace("–", "-").replace("—", "-")
    s = re.sub(r"[^\w\s-]", " ", s)
    s = re.sub(r"\s*-\s*(\d)", r" -\1", s)  # « niveau-4 » → « niveau -4 »
    return re.sub(r"\s+", " ", s).strip()


def trouver_emplacement(session: Session, valeur: Any) -> Optional[Emplacement]:
    if valeur is None or str(valeur).strip() == "":
        return None
    k = _cle_lieu(valeur)
    liste = emplacements(session)
    for e in liste:
        if k in (_cle_lieu(e.code), _cle_lieu(e.nom)) or k in {_cle_lieu(a) for a in _ALIAS_EMPLACEMENTS.get(e.code, ())}:
            return e
    return None


def resoudre_emplacement(session: Session, valeur: Any, champ: str = "emplacement") -> Emplacement:
    if valeur is None or str(valeur).strip() == "":
        raise ErreurMetier("champ_obligatoire", "Emplacement manquant : préciser où le stock a été compté.", champ=champ,
                           valeurs_permises=[e.code for e in emplacements(session)])
    e = trouver_emplacement(session, valeur)
    if e is None:
        raise ErreurMetier("valeur_non_permise", f"Emplacement inconnu : « {valeur} ».", champ=champ,
                           valeurs_permises=[e.code for e in emplacements(session)])
    return e


# --------------------------------------------------------------- lecture du stock

def _stocks(session: Session, ids: Optional[Iterable[uuid.UUID]] = None) -> dict[uuid.UUID, dict[str, StockBoisson]]:
    stmt = select(StockBoisson)
    if ids is not None:
        stmt = stmt.where(StockBoisson.boisson_id.in_(list(ids)))
    sortie: dict[uuid.UUID, dict[str, StockBoisson]] = {}
    for s in session.scalars(stmt):
        sortie.setdefault(s.boisson_id, {})[s.emplacement_code] = s
    return sortie


def totaux(session: Session) -> dict[uuid.UUID, float]:
    """Stock total enregistré par boisson (seules les boissons déjà comptées apparaissent)."""
    sortie: dict[uuid.UUID, float] = {}
    for s in session.scalars(select(StockBoisson)):
        sortie[s.boisson_id] = sortie.get(s.boisson_id, 0.0) + float(s.quantite or 0)
    return sortie


def stock_dict(b: Boisson, lieux: list[Emplacement], stocks: dict[str, StockBoisson]) -> dict[str, Any]:
    quantites = {e.code: nombre(stocks[e.code].quantite) if e.code in stocks else None for e in lieux}
    total = round(sum(float(s.quantite or 0) for s in stocks.values()), 3)
    modifie = max((_utc(s.modifie_le) for s in stocks.values() if s.modifie_le), default=None)
    return {
        "id": str(b.id), "nom": b.nom, "categorie": b.categorie, "marque": b.marque, "format": b.format,
        "unite_stock": b.unite_stock or "bouteille", "unite_stock_libelle": UNITES_STOCK.get(b.unite_stock or "bouteille"),
        "unite": b.unite, "conditionnement": b.conditionnement, "colisage": b.colisage,
        "stock_min": b.stock_min, "stock_max": b.stock_max, "version": b.version, "actif": b.actif,
        "reassort": b.reassort, "alias": list(b.alias or []),
        "quantites": quantites, "total": nombre(total), "stock_connu": bool(stocks),
        "sous_le_minimum": bool(stocks) and bool(b.stock_min) and total < b.stock_min,
        "au_dessus_du_maximum": bool(stocks) and bool(b.stock_max) and total > b.stock_max,
        "dernier_inventaire_le": b.dernier_inventaire_le.isoformat() if b.dernier_inventaire_le else None,
        "modifie_le": modifie.isoformat() if modifie else None,
    }


def obtenir_boisson(session: Session, bid: Any) -> Boisson:
    try:
        b = session.get(Boisson, uuid.UUID(str(bid)))
    except (ValueError, TypeError):
        b = None
    if b is None:
        raise introuvable("Boisson")
    return b


def lister(session: Session, categorie: Optional[str] = None, emplacement: Optional[str] = None,
           q: Optional[str] = None, sous_le_minimum: bool = False, inactives: bool = False) -> dict[str, Any]:
    lieux = emplacements(session)
    stmt = select(Boisson).order_by(Boisson.categorie, Boisson.nom)
    if not inactives:
        stmt = stmt.where(Boisson.actif.is_(True))
    toutes = list(session.scalars(stmt))
    stocks = _stocks(session)
    categories = sorted({b.categorie for b in toutes if b.categorie}, key=cle)
    code = resoudre_emplacement(session, emplacement).code if emplacement else None
    liste = []
    for b in toutes:
        if categorie and cle(b.categorie) != cle(categorie):
            continue
        if q:
            texte = cle(" ".join(filter(None, [b.nom, b.categorie, b.marque, b.format, *(b.alias or [])])))
            if not all(m in texte for m in cle(q).split()):
                continue
        s = stocks.get(b.id, {})
        if code and code not in s:
            continue
        d = stock_dict(b, lieux, s)
        if sous_le_minimum and not d["sous_le_minimum"]:
            continue
        liste.append(d)
    dates = [d["modifie_le"] for d in liste if d["modifie_le"]]
    return {
        "emplacements": [emplacement_dict(e) for e in lieux], "categories": categories,
        "unites": UNITES_STOCK, "boissons": liste, "nombre": len(liste),
        "sous_le_minimum": sum(1 for d in liste if d["sous_le_minimum"]),
        "derniere_mise_a_jour": max(dates) if dates else None,
    }


def lire(session: Session, bid: Any, mouvements: int = 20) -> dict[str, Any]:
    b = obtenir_boisson(session, bid)
    d = stock_dict(b, emplacements(session), _stocks(session, [b.id]).get(b.id, {}))
    d["mouvements"] = historique(session, boisson_id=str(b.id), limite=mouvements)["mouvements"]
    return d


# --------------------------------------------------------------- modification ponctuelle

def _poser(session: Session, acteur: Acteur, b: Boisson, e: Emplacement, quantite: float, genre: str,
           motif: Optional[str], inventaire_id: Optional[uuid.UUID] = None) -> tuple[Optional[float], float]:
    ligne = session.get(StockBoisson, (b.id, e.code))
    avant = None if ligne is None else float(ligne.quantite or 0)
    if ligne is None:
        ligne = StockBoisson(boisson_id=b.id, emplacement_code=e.code, quantite=quantite, modifie_le=maintenant())
        session.add(ligne)
    else:
        ligne.quantite = quantite
        ligne.modifie_le = maintenant()
    session.add(MouvementStock(boisson_id=b.id, emplacement_code=e.code, avant=avant, apres=quantite, genre=genre,
                               motif=motif, inventaire_id=inventaire_id, utilisateur_email=acteur.email,
                               canal=acteur.canal))
    return avant, quantite


def modifier(session: Session, acteur: Acteur, bid: Any, emplacement: Any, quantite: Any,
             version: Optional[int] = None, motif: Optional[str] = None) -> dict[str, Any]:
    """Fixe la quantité d'une boisson à un emplacement (valeur absolue, jamais une addition)."""
    acteur.exiger("fiches")
    b = obtenir_boisson(session, bid)
    verifier_version(b, version, f"Le stock de « {b.nom} »")
    e = resoudre_emplacement(session, emplacement)
    q = lire_quantite(quantite)
    motif = texte_court(motif, "motif", 300)
    actuelle = session.get(StockBoisson, (b.id, e.code))
    if actuelle is not None and float(actuelle.quantite or 0) == q:
        return {"inchange": True, "stock": lire(session, b.id, mouvements=5)}
    avant, apres = _poser(session, acteur, b, e, q, "correction", motif)
    b.version += 1
    journaliser(session, acteur, "stock.modifier", "boisson", b.id,
                f"Stock {b.nom} – {e.nom} : {nombre(avant) if avant is not None else '—'} → {nombre(apres)}"
                + (f" ({motif})" if motif else ""),
                avant={"emplacement": e.code, "quantite": avant}, apres={"emplacement": e.code, "quantite": apres})
    session.commit()
    return {"inchange": False, "stock": lire(session, b.id, mouvements=5)}


# --------------------------------------------------------------- reconnaissance des noms

_RE_VOLUME = re.compile(r"(\d+(?:[.,]\d+)?)\s*(cl|ml|l|lt|ltr|litres?|liters?)\b")
_MOTS_VIDES = {"de", "du", "la", "le", "les", "des", "d", "l", "et", "the"}
_MOTS_UNITE = {cle(m) for mots in _SYNONYMES_UNITE.values() for m in mots if len(m) > 2} | {"vp", "vc", "pet", "verre"}


def _volume(m: re.Match) -> str:
    n = float(m.group(1).replace(",", "."))
    u = m.group(2)
    cl = n / 10 if u == "ml" else n if u == "cl" else n * 100
    return f"{cl:g}cl"


def cle_simple(nom: Any) -> str:
    """« Chimay Bleue 33 cl » ≈ « chimay bleue 0,33L » ≈ « CHIMAY-BLEUE 33CL »."""
    s = cle(nom).replace("'", " ").replace("’", " ")
    s = _RE_VOLUME.sub(_volume, s)
    s = re.sub(r"[^\w\s]", " ", s)
    mots = [m for m in s.split() if m not in _MOTS_VIDES]
    return " ".join(mots)


def cle_nue(nom: Any) -> str:
    """Sans volume ni unité : « Jupiler fût 20L » → « jupiler »."""
    mots = [m for m in cle_simple(nom).split() if not re.fullmatch(r"[\d.]+cl", m) and m not in _MOTS_UNITE]
    return " ".join(mots)


def _volumes(nom: Any) -> set[str]:
    return set(re.findall(r"[\d.]+cl", cle_simple(nom)))


def _ressemblance(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    direct = SequenceMatcher(None, a, b).ratio()
    tri = SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio()
    ta, tb = set(a.split()), set(b.split())
    inclus = 0.9 if ta and tb and (ta <= tb or tb <= ta) and min(len(ta), len(tb)) >= 1 and \
        len(" ".join(ta & tb)) >= 5 else 0.0
    return max(direct, tri, inclus * (0.9 + 0.1 * min(len(ta), len(tb)) / max(len(ta), len(tb))))


class Catalogue:
    """Index des boissons pour reconnaître les noms d'un inventaire."""

    def __init__(self, session: Session, inactives: bool = True):
        stmt = select(Boisson)
        if not inactives:
            stmt = stmt.where(Boisson.actif.is_(True))
        self.boissons = list(session.scalars(stmt.order_by(Boisson.nom)))
        self.exact: dict[str, set[uuid.UUID]] = {}
        self.simple: dict[str, set[uuid.UUID]] = {}
        self.nue: dict[str, set[uuid.UUID]] = {}
        self.par_id = {b.id: b for b in self.boissons}
        for b in self.boissons:
            for nom in self.noms(b):
                self.exact.setdefault(cle(nom), set()).add(b.id)
                self.simple.setdefault(cle_simple(nom), set()).add(b.id)
                self.nue.setdefault(cle_nue(nom), set()).add(b.id)

    @staticmethod
    def noms(b: Boisson) -> list[str]:
        noms = [b.nom, *(b.alias or [])]
        if b.marque and cle(b.marque) not in cle(b.nom):
            noms.append(f"{b.marque} {b.nom}")
        if b.format and cle(b.format) not in cle(b.nom):
            noms.append(f"{b.nom} {b.format}")
        return noms

    def candidats(self, nom: str, limite: int = 3) -> list[tuple[Boisson, float]]:
        k, nu, vols = cle_simple(nom), cle_nue(nom), _volumes(nom)
        notes = []
        for b in self.boissons:
            score = 0.0
            for n in self.noms(b):
                s = max(_ressemblance(k, cle_simple(n)), _ressemblance(nu, cle_nue(n)) if nu and cle_nue(n) else 0.0)
                if vols and _volumes(n) and not vols & _volumes(n):
                    s *= 0.8  # « 33 cl » face à « 25 cl » : jamais le même produit d'office
                score = max(score, s)
            if b.actif is False:
                score -= 0.05
            notes.append((b, round(score, 3)))
        notes.sort(key=lambda x: -x[1])
        return [x for x in notes[:limite] if x[1] >= SEUIL_CANDIDAT - 0.1]

    def reconnaitre(self, nom: str) -> dict[str, Any]:
        """statut : reconnu | probable | ambigu | inconnu ; boisson ; candidats ; methode."""
        for index, cle_fn, methode in ((self.exact, cle, "nom exact"), (self.simple, cle_simple, "variante d'écriture")):
            ids = index.get(cle_fn(nom), set())
            if len(ids) == 1:
                return {"statut": "reconnu", "boisson": self.par_id[next(iter(ids))], "methode": methode, "candidats": []}
            if len(ids) > 1:
                return {"statut": "ambigu", "boisson": None, "methode": methode,
                        "candidats": [(self.par_id[i], 1.0) for i in sorted(ids, key=lambda i: self.par_id[i].nom)]}
        candidats = self.candidats(nom)
        ids_nus = self.nue.get(cle_nue(nom), set()) if cle_nue(nom) else set()
        if ids_nus:
            vols = _volumes(nom)
            compatibles = [i for i in ids_nus if not vols or not _volumes(self.par_id[i].nom + " " + (self.par_id[i].format or ""))
                           or vols & _volumes(self.par_id[i].nom + " " + (self.par_id[i].format or ""))]
            if len(compatibles) == 1:
                b = self.par_id[compatibles[0]]
                autres = [(c, s) for c, s in candidats if c.id != b.id]
                return {"statut": "probable", "boisson": b, "methode": "même nom, format ou unité écrits autrement",
                        "candidats": [(b, max([s for c, s in candidats if c.id == b.id] or [0.9]))] + autres[:2]}
            if len(compatibles) > 1:
                return {"statut": "ambigu", "boisson": None, "methode": "plusieurs formats possibles",
                        "candidats": [(self.par_id[i], 0.9) for i in sorted(compatibles, key=lambda i: self.par_id[i].nom)]}
        if candidats and candidats[0][1] >= SEUIL_PROBABLE:
            second = candidats[1][1] if len(candidats) > 1 else 0.0
            if candidats[0][1] - second >= 0.06:
                return {"statut": "probable", "boisson": candidats[0][0], "methode": "orthographe proche",
                        "candidats": candidats}
            return {"statut": "ambigu", "boisson": None, "methode": "plusieurs noms proches", "candidats": candidats}
        utiles = [c for c in candidats if c[1] >= SEUIL_CANDIDAT]
        if utiles:
            return {"statut": "ambigu" if len(utiles) > 1 else "incertain", "boisson": None,
                    "methode": "ressemblance faible", "candidats": utiles}
        return {"statut": "inconnu", "boisson": None, "methode": None, "candidats": []}

    def doublons(self) -> list[list[str]]:
        """Références du catalogue qui s'écrivent pareil (à fusionner ou distinguer à la main)."""
        groupes = {}
        for b in self.boissons:
            if b.actif:
                groupes.setdefault(cle_simple(b.nom), []).append(b.nom)
        return [sorted(g) for g in groupes.values() if len(g) > 1]


def _resume_boisson(b: Boisson, score: Optional[float] = None) -> dict[str, Any]:
    d = {"id": str(b.id), "nom": b.nom, "categorie": b.categorie, "format": b.format, "marque": b.marque,
         "unite_stock": b.unite_stock or "bouteille", "version": b.version, "actif": b.actif}
    if score is not None:
        d["score"] = score
    return d


def rechercher(session: Session, q: Optional[str], limite: int = 10) -> list[dict[str, Any]]:
    """Recherche tolérante (accents, fautes, formats) avec le score de ressemblance."""
    limite = max(1, min(int(limite or 10), 50))
    if not q or not str(q).strip():
        return [_resume_boisson(b) for b in session.scalars(select(Boisson).order_by(Boisson.nom).limit(limite))]
    cat = Catalogue(session)
    r = cat.reconnaitre(str(q))
    sortie: list[dict[str, Any]] = []
    vus: set[uuid.UUID] = set()
    if r["boisson"] is not None:
        sortie.append({**_resume_boisson(r["boisson"], 1.0 if r["statut"] == "reconnu" else None),
                       "correspondance": r["statut"]})
        vus.add(r["boisson"].id)
    mots = cle(q).split()
    for b in cat.boissons:
        if b.id not in vus and all(m in cle(" ".join(cat.noms(b) + [b.categorie or ""])) for m in mots):
            sortie.append({**_resume_boisson(b, 1.0), "correspondance": "contient la recherche"})
            vus.add(b.id)
    for b, score in cat.candidats(str(q), limite):
        if b.id not in vus and score >= SEUIL_CANDIDAT:
            sortie.append({**_resume_boisson(b, score), "correspondance": "nom proche"})
            vus.add(b.id)
    return sortie[:limite]


# --------------------------------------------------------------- import d'inventaire

def _champ(ligne: dict[str, Any], *noms: str) -> Any:
    for n in noms:
        if n in ligne and ligne[n] not in (None, ""):
            return ligne[n]
    return None


def _deplier(lignes: list[Any]) -> list[dict[str, Any]]:
    """Accepte aussi {nom, quantites: {emplacement: quantité}} (une ligne par emplacement)."""
    if not isinstance(lignes, list):
        raise ErreurMetier("valeur_non_permise", "« lignes » doit être une liste d'objets.", champ="lignes")
    sortie = []
    for i, l in enumerate(lignes, start=1):
        if not isinstance(l, dict):
            sortie.append({"_ligne": i, "_erreur": "Ligne illisible (objet attendu)."})
            continue
        parts = l.get("quantites")
        if isinstance(parts, dict) and parts:
            for lieu, q in parts.items():
                sortie.append({**{k: v for k, v in l.items() if k != "quantites"}, "emplacement": lieu,
                               "quantite": q, "_ligne": i})
        else:
            sortie.append({**l, "_ligne": i})
    return sortie


def apercu(session: Session, lignes: list[Any], emplacement_defaut: Optional[str] = None) -> dict[str, Any]:
    """Analyse un inventaire SANS rien enregistrer.

    Chaque ligne : {nom | boisson_id, emplacement, quantite, unite?}. Retourne pour chaque ligne
    le statut (pret, probable, ambigu, incertain, inconnu, doublon, invalide), la boisson reconnue,
    les candidats, la quantité actuelle et l'écart ; puis les lignes prêtes à confirmer.
    """
    if not lignes:
        raise ErreurMetier("champ_obligatoire", "Inventaire vide : aucune ligne à analyser.", champ="lignes")
    if len(lignes) > 5000:
        raise ErreurMetier("regle_metier", "Inventaire trop long (5 000 lignes au maximum par import).", champ="lignes")
    lieu_defaut = resoudre_emplacement(session, emplacement_defaut, "emplacement_defaut") if emplacement_defaut else None
    cat = Catalogue(session)
    stocks = _stocks(session)
    resultats = []
    for l in _deplier(lignes):
        r: dict[str, Any] = {"ligne": l["_ligne"], "nom_lu": None, "emplacement_lu": None, "quantite_lue": None,
                             "statut": "invalide", "pret": False, "boisson": None, "candidats": [],
                             "emplacement": None, "emplacement_nom": None, "quantite": None,
                             "quantite_actuelle": None, "ecart": None, "problemes": []}
        resultats.append(r)
        if "_erreur" in l:
            r["problemes"].append(l["_erreur"])
            continue
        nom = _champ(l, "nom", "produit", "article", "designation", "désignation", "reference", "libelle", "boisson")
        r["nom_lu"] = str(nom).strip() if nom is not None else None
        r["emplacement_lu"] = _champ(l, "emplacement", "lieu", "zone", "localisation")
        r["quantite_lue"] = _champ(l, "quantite", "quantité", "qte", "qty", "stock", "compte")
        # Boisson
        reco: dict[str, Any]
        bid = l.get("boisson_id")
        if bid:
            try:
                b = obtenir_boisson(session, bid)
                reco = {"statut": "reconnu", "boisson": b, "methode": "identifiant", "candidats": []}
            except ErreurMetier:
                reco = {"statut": "inconnu", "boisson": None, "methode": None, "candidats": []}
                r["problemes"].append(f"Identifiant de boisson inconnu : {bid}.")
        elif r["nom_lu"]:
            reco = cat.reconnaitre(r["nom_lu"])
        else:
            reco = {"statut": "invalide", "boisson": None, "methode": None, "candidats": []}
            r["problemes"].append("Nom du produit manquant.")
        r["statut"] = reco["statut"]
        r["correspondance"] = reco["methode"]
        r["candidats"] = [_resume_boisson(b, s) for b, s in reco["candidats"]]
        b = reco["boisson"]
        if b is not None:
            r["boisson"] = _resume_boisson(b)
            if not b.actif:
                r["problemes"].append("Boisson désactivée dans l'outil.")
        if reco["statut"] == "probable":
            r["problemes"].append(f"Correspondance à confirmer : « {r['nom_lu']} » = « {b.nom} » ? "
                                  "À valider avant l'enregistrement.")
        elif reco["statut"] in ("ambigu", "incertain"):
            r["problemes"].append("Plusieurs boissons possibles : choisir la bonne parmi les candidats."
                                  if reco["statut"] == "ambigu" else
                                  "Ressemblance faible : choisir un candidat ou créer la boisson.")
        elif reco["statut"] == "inconnu" and r["nom_lu"] and not bid:
            r["problemes"].append("Boisson absente de l'outil : la créer ou corriger le nom.")
        # Emplacement
        lieu = None
        if r["emplacement_lu"] is not None:
            lieu = trouver_emplacement(session, r["emplacement_lu"])
            if lieu is None:
                r["problemes"].append(f"Emplacement inconnu : « {r['emplacement_lu']} ».")
        elif lieu_defaut is not None:
            lieu = lieu_defaut
        else:
            r["problemes"].append("Emplacement manquant : rien n'est réparti au hasard, préciser l'emplacement.")
        if lieu is not None:
            r["emplacement"], r["emplacement_nom"] = lieu.code, lieu.nom
        # Quantité et unité
        try:
            r["quantite"] = nombre(lire_quantite(r["quantite_lue"]))
        except ErreurMetier as e:
            r["problemes"].append(e.message)
        unite_lue = _champ(l, "unite", "unité", "unit")
        if unite_lue is not None:
            try:
                code_u = lire_unite(unite_lue, "unite")
                if b is not None and code_u != (b.unite_stock or "bouteille"):
                    r["problemes"].append(
                        f"Unité différente : compté en {UNITES_STOCK[code_u]}, stock suivi en "
                        f"{UNITES_STOCK.get(b.unite_stock or 'bouteille')}. Aucune conversion automatique.")
                    r["unite_differente"] = True
            except ErreurMetier as e:
                r["problemes"].append(e.message)
        if b is not None and lieu is not None:
            actuel = stocks.get(b.id, {}).get(lieu.code)
            r["quantite_actuelle"] = nombre(actuel.quantite) if actuel is not None else None
            if r["quantite"] is not None:
                r["ecart"] = nombre(float(r["quantite"]) - float(actuel.quantite or 0)) if actuel is not None else None
        r["pret"] = (r["statut"] == "reconnu" and b is not None and b.actif and lieu is not None
                     and r["quantite"] is not None and not r.get("unite_differente")
                     and not any(p.startswith(("Emplacement", "Unité", "Quantité")) for p in r["problemes"]))
        if r["statut"] == "reconnu" and not r["pret"]:
            r["statut"] = "invalide"
    # Doublons : même boisson comptée deux fois au même emplacement → jamais additionné d'office.
    groupes: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in resultats:
        if r["boisson"] and r["emplacement"]:
            groupes.setdefault((r["boisson"]["id"], r["emplacement"]), []).append(r)
    for (bid, _), g in groupes.items():
        if len(g) > 1:
            numeros = ", ".join(str(x["ligne"]) for x in g)
            for x in g:
                x["statut"], x["pret"] = "doublon", False
                x["problemes"].append(f"Comptée plusieurs fois au même emplacement (lignes {numeros}) : additionner ou "
                                      "garder une seule ligne selon la feuille d'inventaire, puis renvoyer.")
    pretes = [r for r in resultats if r["pret"]]
    comptees = {r["boisson"]["id"] for r in resultats if r["boisson"]}
    non_comptees = [b.nom for b in cat.boissons if b.actif and str(b.id) not in comptees]
    resume: dict[str, int] = {"lignes": len(resultats), "pretes": len(pretes)}
    for statut in ("probable", "ambigu", "incertain", "inconnu", "doublon", "invalide"):
        resume[statut] = sum(1 for r in resultats if r["statut"] == statut)
    return {
        "resume": resume,
        "lignes": resultats,
        "lignes_confirmables": [{"boisson_id": r["boisson"]["id"], "emplacement": r["emplacement"],
                                 "quantite": r["quantite"], "version": r["boisson"]["version"]} for r in pretes],
        # Correspondances probables : à faire valider par l'utilisateur, puis à ajouter aux lignes confirmées.
        "propositions_a_valider": [
            {"ligne": r["ligne"], "nom_lu": r["nom_lu"], "boisson_id": r["boisson"]["id"], "boisson": r["boisson"]["nom"],
             "emplacement": r["emplacement"], "quantite": r["quantite"], "version": r["boisson"]["version"]}
            for r in resultats if r["statut"] == "probable" and r["boisson"] and r["emplacement"]
            and r["quantite"] is not None and not r.get("unite_differente")],
        "references_non_comptees": {"nombre": len(non_comptees), "noms": non_comptees[:200],
                                    "note": "Ces boissons ne sont pas dans l'inventaire : leur stock ne sera pas modifié."},
        "doublons_catalogue": cat.doublons(),
        "emplacements": [emplacement_dict(e) for e in emplacements(session)],
        "rien_n_est_enregistre": True,
    }


def apercu_compact(r: dict[str, Any]) -> dict[str, Any]:
    """Version courte pour ChatGPT : détail complet des lignes à trancher, une ligne courte pour les autres."""
    pretes = [{"ligne": l["ligne"], "nom_lu": l["nom_lu"], "boisson": l["boisson"]["nom"],
               "boisson_id": l["boisson"]["id"], "emplacement": l["emplacement"], "quantite": l["quantite"],
               "version": l["boisson"]["version"], "quantite_actuelle": l["quantite_actuelle"]}
              for l in r["lignes"] if l["pret"]]
    a_trancher = []
    for l in r["lignes"]:
        if not l["pret"]:
            court = {k: v for k, v in l.items() if v not in (None, [], "") or k in ("boisson", "quantite")}
            court["candidats"] = [{"id": c["id"], "nom": c["nom"], "score": c.get("score"), "version": c["version"]}
                                  for c in l["candidats"]]
            if court.get("boisson"):
                court["boisson"] = {"id": l["boisson"]["id"], "nom": l["boisson"]["nom"], "version": l["boisson"]["version"]}
            a_trancher.append(court)
    garder = {k: v for k, v in r.items() if k not in ("lignes", "lignes_confirmables")}
    return {**garder, "lignes_a_trancher": a_trancher, "lignes_pretes": pretes,
            "note": "lignes_pretes contient boisson_id, emplacement, quantite et version : les passer telles quelles "
                    "(avec les propositions validées) à stock_importer_confirmer."}


def _empreinte(lignes: list[tuple[str, str, float]]) -> str:
    texte = json.dumps(sorted([list(x) for x in lignes]), separators=(",", ":"))
    return hashlib.sha256(texte.encode()).hexdigest()


def inventaire_dict(inv: InventaireStock) -> dict[str, Any]:
    return {"id": str(inv.id), "cle_idempotence": inv.cle_idempotence, "source": inv.source,
            "date_comptage": inv.date_comptage.isoformat() if inv.date_comptage else None,
            "nb_lignes": inv.nb_lignes, "utilisateur": inv.utilisateur_email, "canal": inv.canal,
            "cree_le": inv.cree_le.isoformat() if inv.cree_le else None,
            "resume": {k: v for k, v in (inv.rapport or {}).items() if k != "details"}}


def confirmer(session: Session, acteur: Acteur, lignes: list[Any], cle_idempotence: Any,
              date_comptage: Any = None, source: Any = None) -> dict[str, Any]:
    """Enregistre un inventaire physique : chaque ligne REMPLACE la quantité (boisson × emplacement).

    Tout ou rien : si une ligne est invalide, rien n'est enregistré et la liste des erreurs revient.
    Les boissons absentes ne changent pas. Rejouer la même clé renvoie le même résultat.
    """
    acteur.exiger("fiches")
    cle_i = texte_court(cle_idempotence, "cle_idempotence", 100, obligatoire=True)
    source = texte_court(source, "source", 200)
    jour = lire_date(date_comptage, "date_comptage") if date_comptage else None
    if not lignes:
        raise ErreurMetier("champ_obligatoire", "Aucune ligne à enregistrer.", champ="lignes")
    deja = session.scalars(select(InventaireStock).where(InventaireStock.cle_idempotence == cle_i)).first()
    cat: Optional[Catalogue] = None
    erreurs: list[dict[str, Any]] = []
    a_poser: list[tuple[int, Boisson, Emplacement, float]] = []
    for l in _deplier(lignes):
        n = l["_ligne"]
        try:
            if "_erreur" in l:
                raise ErreurMetier("valeur_non_permise", l["_erreur"])
            if l.get("boisson_id"):
                b = obtenir_boisson(session, l["boisson_id"])
            else:
                nom = _champ(l, "nom", "produit", "article", "designation", "boisson")
                if not nom:
                    raise ErreurMetier("champ_obligatoire", "boisson_id (ou nom exact) manquant.")
                cat = cat or Catalogue(session)
                reco = cat.reconnaitre(str(nom))
                if reco["statut"] != "reconnu":
                    raise ErreurMetier("regle_metier", f"« {nom} » n'est pas reconnu avec certitude ({reco['statut']}) : "
                                                       "passer par l'aperçu et renvoyer la ligne avec boisson_id.")
                b = reco["boisson"]
            if not b.actif:
                raise ErreurMetier("regle_metier", f"« {b.nom} » est désactivée : la réactiver d'abord.")
            if l.get("version") not in (None, "") and deja is None:  # rejeu : les versions ont déjà avancé
                verifier_version(b, int(l["version"]), f"« {b.nom} »")
            e = resoudre_emplacement(session, _champ(l, "emplacement", "lieu", "zone"))
            q = lire_quantite(_champ(l, "quantite", "quantité", "qte", "stock"))
            unite = _champ(l, "unite", "unité")
            if unite is not None and lire_unite(unite, "unite") != (b.unite_stock or "bouteille"):
                raise ErreurMetier("regle_metier", f"Unité différente pour « {b.nom} » : stock suivi en "
                                                   f"{UNITES_STOCK.get(b.unite_stock or 'bouteille')}. Convertir d'abord.")
            a_poser.append((n, b, e, q))
        except ErreurMetier as err:
            erreurs.append({"ligne": n, "code": err.code, "message": err.message,
                            **({"valeurs_permises": err.valeurs_permises} if err.valeurs_permises else {})})
    vus: dict[tuple[uuid.UUID, str], int] = {}
    for n, b, e, _ in a_poser:
        if (b.id, e.code) in vus:
            erreurs.append({"ligne": n, "code": "doublon_probable",
                            "message": f"« {b.nom} » à {e.nom} déjà comptée ligne {vus[(b.id, e.code)]} : "
                                       "une seule quantité par boisson et par emplacement (rien n'est additionné)."})
        vus.setdefault((b.id, e.code), n)
    empreinte = _empreinte([(str(b.id), e.code, q) for _, b, e, q in a_poser])
    if deja is not None:
        if deja.empreinte == empreinte and not erreurs:
            return {"deja_importe": True, "inventaire": inventaire_dict(deja), "rapport": deja.rapport}
        raise ErreurMetier("doublon_probable", "Cette clé d'idempotence a déjà servi pour un autre inventaire : "
                                               "utiliser une nouvelle clé.", champ="cle_idempotence",
                           details={"inventaire_id": str(deja.id)})
    if erreurs:
        raise ErreurMetier("regle_metier", f"Inventaire non enregistré : {len(erreurs)} ligne(s) à corriger. "
                                           "Rien n'a été modifié.", champ="lignes", details={"erreurs": erreurs[:200]})

    inv = InventaireStock(cle_idempotence=cle_i, empreinte=empreinte, source=source, date_comptage=jour,
                          nb_lignes=len(a_poser), rapport={}, utilisateur_email=acteur.email, canal=acteur.canal)
    session.add(inv)
    try:
        session.flush()
    except IntegrityError:  # même clé envoyée deux fois en même temps
        session.rollback()
        deja = session.scalars(select(InventaireStock).where(InventaireStock.cle_idempotence == cle_i)).one()
        return {"deja_importe": True, "inventaire": inventaire_dict(deja), "rapport": deja.rapport}
    details, modifiees, touchees = [], 0, {}
    quand = maintenant()
    for _, b, e, q in a_poser:
        avant, apres = _poser(session, acteur, b, e, q, "inventaire", source, inv.id)
        change = avant is None or avant != apres
        modifiees += change
        details.append({"boisson_id": str(b.id), "nom": b.nom, "emplacement": e.code, "emplacement_nom": e.nom,
                        "avant": nombre(avant), "apres": nombre(apres),
                        "ecart": nombre(apres - avant) if avant is not None else None, "modifie": change})
        touchees[b.id] = b
    for b in touchees.values():
        b.version += 1
        b.dernier_inventaire_le = quand
    rapport = {"lignes": len(a_poser), "modifiees": modifiees, "inchangees": len(a_poser) - modifiees,
               "boissons": len(touchees), "emplacements": sorted({e.code for _, _, e, _ in a_poser}),
               "details": details}
    inv.rapport = rapport
    journaliser(session, acteur, "stock.inventaire", "inventaire_stock", inv.id,
                f"Inventaire importé : {len(a_poser)} ligne(s), {modifiees} quantité(s) changée(s), "
                f"{len(touchees)} boisson(s)" + (f" – {source}" if source else ""),
                apres={k: v for k, v in rapport.items() if k != "details"})
    session.commit()
    lieux = emplacements(session)
    stocks = _stocks(session, touchees.keys())
    return {"deja_importe": False, "inventaire": inventaire_dict(inv), "rapport": rapport,
            "stocks_enregistres": [stock_dict(b, lieux, stocks.get(b.id, {})) for b in touchees.values()]}


# --------------------------------------------------------------- historique

def historique(session: Session, boisson_id: Any = None, emplacement: Any = None, inventaire_id: Any = None,
               limite: int = 50) -> dict[str, Any]:
    limite = max(1, min(int(limite or 50), 500))
    stmt = select(MouvementStock).options(selectinload(MouvementStock.boisson)).order_by(
        MouvementStock.cree_le.desc())
    if boisson_id:
        stmt = stmt.where(MouvementStock.boisson_id == obtenir_boisson(session, boisson_id).id)
    if emplacement:
        stmt = stmt.where(MouvementStock.emplacement_code == resoudre_emplacement(session, emplacement).code)
    if inventaire_id:
        try:
            stmt = stmt.where(MouvementStock.inventaire_id == uuid.UUID(str(inventaire_id)))
        except ValueError:
            raise introuvable("Inventaire")
    noms = {e.code: e.nom for e in emplacements(session, tous=True)}
    mouvements = [{
        "id": str(m.id), "boisson_id": str(m.boisson_id), "boisson": m.boisson.nom if m.boisson else None,
        "emplacement": m.emplacement_code, "emplacement_nom": noms.get(m.emplacement_code, m.emplacement_code),
        "avant": nombre(m.avant), "apres": nombre(m.apres),
        "ecart": nombre(float(m.apres) - float(m.avant)) if m.avant is not None else None,
        "genre": m.genre, "motif": m.motif, "inventaire_id": str(m.inventaire_id) if m.inventaire_id else None,
        "utilisateur": m.utilisateur_email, "canal": m.canal, "le": m.cree_le.isoformat() if m.cree_le else None,
    } for m in session.scalars(stmt.limit(limite))]
    return {"mouvements": mouvements, "inventaires": lister_inventaires(session, 20) if not boisson_id else []}


def lister_inventaires(session: Session, limite: int = 20) -> list[dict[str, Any]]:
    stmt = select(InventaireStock).order_by(InventaireStock.cree_le.desc()).limit(max(1, min(limite, 200)))
    return [inventaire_dict(i) for i in session.scalars(stmt)]


# --------------------------------------------------------------- fichiers (site)

_ENTETES_NOM = {"nom", "produit", "article", "designation", "reference", "libelle", "boisson", "description"}
_ENTETES_QTE = {"quantite", "qte", "qty", "stock", "compte", "nombre", "quantites"}
_ENTETES_LIEU = {"emplacement", "lieu", "zone", "localisation"}
_ENTETES_UNITE = {"unite", "unit", "conditionnement"}


def _entete(x: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", cle(x)).strip()


def lire_fichier(session: Session, nom_fichier: str, contenu: bytes) -> list[dict[str, Any]]:
    """Fichier d'inventaire (CSV, JSON, texte ou PDF) → lignes {nom, emplacement?, quantite, unite?}.

    CSV « long » (nom;emplacement;quantité) ou « large » (une colonne par emplacement).
    Texte / PDF : « nom … quantité [unité] » par ligne ; une ligne qui est un emplacement
    (« Grand bar », « Réserve Cota »…) s'applique aux lignes qui suivent.
    """
    extension = nom_fichier.lower().rsplit(".", 1)[-1] if "." in nom_fichier else ""
    if contenu.startswith(b"%PDF") or extension == "pdf":
        from pypdf import PdfReader

        try:
            texte = "\n".join(p.extract_text(extraction_mode="layout") or "" for p in PdfReader(io.BytesIO(contenu)).pages)
        except Exception:
            raise ErreurMetier("valeur_non_permise", "PDF illisible.")
        return _lire_texte(session, texte)
    texte = contenu.decode("utf-8-sig", errors="ignore")
    if extension == "json" or texte.lstrip().startswith(("[", "{")):
        try:
            donnees = json.loads(texte)
        except ValueError:
            raise ErreurMetier("valeur_non_permise", "JSON illisible.")
        if isinstance(donnees, dict):
            donnees = donnees.get("lignes") or donnees.get("inventaire") or []
        if not isinstance(donnees, list):
            raise ErreurMetier("valeur_non_permise", "JSON : une liste de lignes est attendue.")
        return donnees
    if extension in ("csv", "tsv") or (texte.count(";") + texte.count("\t") > texte.count("\n") // 2 and "\n" in texte):
        return _lire_csv(session, texte)
    return _lire_texte(session, texte)


def _lire_csv(session: Session, texte: str) -> list[dict[str, Any]]:
    try:
        dialecte = csv.Sniffer().sniff(texte[:4000], delimiters=";,\t")
    except csv.Error:
        dialecte = csv.excel
        dialecte.delimiter = ";"
    rangs = [r for r in csv.reader(io.StringIO(texte), dialecte) if any(c.strip() for c in r)]
    if not rangs:
        return []
    entetes = [_entete(c) for c in rangs[0]]
    i_nom = next((i for i, h in enumerate(entetes) if h in _ENTETES_NOM), None)
    if i_nom is None:
        raise ErreurMetier("valeur_non_permise", "CSV : colonne « nom » (ou produit, article) introuvable.")
    i_qte = next((i for i, h in enumerate(entetes) if h in _ENTETES_QTE), None)
    i_lieu = next((i for i, h in enumerate(entetes) if h in _ENTETES_LIEU), None)
    i_unite = next((i for i, h in enumerate(entetes) if h in _ENTETES_UNITE), None)
    lieux = {i: trouver_emplacement(session, rangs[0][i]) for i in range(len(entetes))
             if i not in (i_nom, i_qte, i_lieu, i_unite)}
    lieux = {i: e for i, e in lieux.items() if e is not None}
    sortie = []
    for r in rangs[1:]:
        cellule = lambda i: r[i].strip() if i is not None and i < len(r) else ""  # noqa: E731
        if not cellule(i_nom):
            continue
        base = {"nom": cellule(i_nom)}
        if cellule(i_unite):
            base["unite"] = cellule(i_unite)
        if lieux and i_qte is None:  # format large
            for i, e in lieux.items():
                if cellule(i):
                    sortie.append({**base, "emplacement": e.code, "quantite": cellule(i)})
        else:
            sortie.append({**base, "emplacement": cellule(i_lieu) or None, "quantite": cellule(i_qte)})
    return sortie


_RE_LIGNE = re.compile(r"^(?P<nom>.*\S)\s*[:;\-–]?\s+(?P<q>\d+(?:[.,]\d+)?)\s*(?P<u>[A-Za-zÀ-ÿ0-9₂ ]{0,20})$")


def _lire_texte(session: Session, texte: str) -> list[dict[str, Any]]:
    sortie: list[dict[str, Any]] = []
    lieu: Optional[str] = None
    for brut in texte.splitlines():
        ligne = re.sub(r"\s+", " ", brut).strip()
        if not ligne:
            continue
        e = trouver_emplacement(session, ligne.rstrip(" :"))
        if e is not None:
            lieu = e.code
            continue
        m = _RE_LIGNE.match(ligne)
        if not m:
            continue
        nom, u = m.group("nom").strip(" .:-"), m.group("u").strip()
        if u and cle(u) not in _UNITE_PAR_MOT:
            continue  # « Chimay 33 cl » : le nombre fait partie du nom, pas une quantité
        if _RE_VOLUME.fullmatch(cle(f"{m.group('q')} {u}".strip())):
            continue
        d = {"nom": nom, "quantite": m.group("q"), "emplacement": lieu}
        if u:
            d["unite"] = u
        sortie.append(d)
    return sortie


def csv_stock(donnees: dict[str, Any]) -> str:
    tampon = io.StringIO()
    w = csv.writer(tampon, delimiter=";")
    lieux = donnees["emplacements"]
    w.writerow(["Boisson", "Catégorie", "Marque", "Format", "Unité de stock", *[e["nom"] for e in lieux], "Total",
                "Stock min", "Stock max", "Sous le minimum", "Dernier inventaire", "Identifiant"])
    fmt = lambda x: "" if x is None else str(x).replace(".", ",")  # noqa: E731
    for b in donnees["boissons"]:
        w.writerow([b["nom"], b["categorie"] or "", b["marque"] or "", b["format"] or "", b["unite_stock_libelle"],
                    *[fmt(b["quantites"].get(e["code"])) for e in lieux], fmt(b["total"]) if b["stock_connu"] else "", b["stock_min"],
                    b["stock_max"], "oui" if b["sous_le_minimum"] else "", (b["dernier_inventaire_le"] or "")[:10],
                    b["id"]])
    return tampon.getvalue()


def date_du_jour() -> date:
    return date.today()
