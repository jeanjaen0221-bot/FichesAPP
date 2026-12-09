"""API de la fiche (session Albert) et canal distinct du poste (secret limité à la file)."""
import os
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..domain.erreurs import ErreurMetier
from ..services import poste_zenchef as poste
from ..services.contexte import Acteur
from .deps import acteur_connecte, session_db

router = APIRouter(prefix="/api/zenchef")
Identifiant = Annotated[str, Field(min_length=1, max_length=120)]


class Demande(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    heure: str | None = None
    couverts: Annotated[int, Field(strict=True, ge=1, le=500)] | None = None
    verifier: bool = False


class Reprise(BaseModel):
    version: int
    reservation: Identifiant | None = None


class Rapport(BaseModel):
    action: Literal["avant", "apres", "bloquer", "choix"]
    reservation: Identifiant | None = None
    valeurs: dict | None = None
    choix: Annotated[list[Identifiant], Field(max_length=30)] | None = None
    detail: Annotated[str, Field(max_length=240)] = ""


def poste_associe(authorization: str = Header(default="")):
    secret = os.getenv("ALBERT_POSTE_ZENCHEF", "")
    if not poste.disponible() or not secrets.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise ErreurMetier("interdit", "Poste non associé.")


@router.get("/fiches/{fiche_id}")
def etat(fiche_id: str, a: Acteur = Depends(acteur_connecte), s: Session = Depends(session_db)):
    return poste.derniere(s, a, fiche_id)


@router.post("/fiches/{fiche_id}")
def demander(fiche_id: str, d: Demande, a: Acteur = Depends(acteur_connecte), s: Session = Depends(session_db)):
    return poste.demander(s, a, fiche_id, **d.model_dump())


@router.post("/commandes/{ident}/reprendre")
def reprendre(ident: str, d: Reprise, a: Acteur = Depends(acteur_connecte), s: Session = Depends(session_db)):
    return poste.reprendre(s, a, ident, **d.model_dump())


@router.post("/poste/prendre", dependencies=[Depends(poste_associe)])
def prendre(s: Session = Depends(session_db)):
    return {"commande": poste.prendre(s)}


@router.post("/poste/{ident}", dependencies=[Depends(poste_associe)])
def resultat(ident: str, d: Rapport, s: Session = Depends(session_db)):
    return poste.resultat(s, ident, **d.model_dump())
