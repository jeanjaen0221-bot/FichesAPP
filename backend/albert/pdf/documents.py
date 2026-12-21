"""PDF : fiche salle, fiche cuisine (+ page dessert), devis, bon pour facturation.

Tout texte venant d'un utilisateur passe par `echapper()` avant ReportLab : sans cela,
« Steak <saignant> » s'imprimait « Steak » dans l'ancienne version.
"""
from __future__ import annotations

import html
import io
import os
import re
import unicodedata
from datetime import date
from typing import Any, Iterable, Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image,
    KeepInFrame,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from ..domain.argent import format_euros
from ..domain.normalisation import ALLERGENES, LIBELLES_TYPES
from ..domain.regles import LIBELLES_UNITES

ICONES_ALLERGENES = os.path.join(os.path.dirname(__file__), "allergenes")

NOIR = colors.HexColor("#111827")
GRIS = colors.HexColor("#6b7280")
BORDURE = colors.HexColor("#e5e7eb")
FOND = colors.HexColor("#f9fafb")
ACCENT = colors.HexColor("#7c3aed")

# (fond, texte, bordure) — mêmes couleurs que les badges de l'ancienne fiche salle.
PALETTE_BOISSONS = {
    "bleu": ("#eff6ff", "#1d4ed8", "#bfdbfe"), "rouge": ("#fff1f2", "#be123c", "#fecdd3"),
    "cyan": ("#ecfeff", "#0e7490", "#a5f3fc"), "violet": ("#fdf4ff", "#6b21a8", "#e9d5ff"),
    "vert": ("#f0fdf4", "#047857", "#bbf7d0"), "ambre": ("#fffbeb", "#b45309", "#fde68a"),
    "indigo": ("#eef2ff", "#4338ca", "#c7d2fe"), "gris": ("#f9fafb", "#374151", "#e5e7eb"),
}

JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]


def echapper(texte: Any) -> str:
    return html.escape(str(texte if texte is not None else ""), quote=False)


def notes_html(texte: Optional[str]) -> str:
    """Balisage du site -> mini-HTML ReportLab : **gras**, _italique_, lignes « - »."""
    if not texte:
        return "-"
    s = echapper(texte)
    s = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w])_([^_\n]+)_(?![\w])", r"<i>\1</i>", s)
    lignes = [("• " + l[2:]) if l.startswith("- ") else l for l in s.split("\n")]
    return "<br/>".join(lignes)


# Fiche imprimée : le commentaire d'une ligne tient sur une ligne courte, sans les
# phrases de remplissage qui ne disent rien à la cuisine (« Préparation standard. »,
# « À valider par la cuisine. »). Le site garde le texte complet.
COMMENTAIRE_IMPRIME_MAX = 90
_REMPLISSAGE = re.compile(
    r"^((pr[ée]paration|dessert|plat|entr[ée]e|recette)\s+)?standard\.?$"
    r"|^(adaptation\s+|alternative\s+)?[àa]\s+(valider|d[ée]finir|confirmer)(\s+par\s+(la\s+)?(cuisine|chef))?\.?$",
    re.IGNORECASE,
)
# « Chef's choice » : le chef choisit plus tard et écrit les plats à la main sur la
# fiche imprimée ; la ligne garde une place pour l'écrire.
_CHOIX_DU_CHEF = re.compile(r"chef\W{0,2}s?\s+choice|choix\s+du\s+chef", re.IGNORECASE)
LIGNE_CHOIX_DU_CHEF = "Choix du chef : " + "_" * 58


def commentaire_imprime(commentaire: Optional[str]) -> str:
    phrases = re.split(r"(?<=[.!?])\s+", str(commentaire or "").strip())
    texte = " ".join(p for p in phrases if p and not _REMPLISSAGE.match(p.strip())).strip()
    if len(texte) > COMMENTAIRE_IMPRIME_MAX:
        texte = texte[: COMMENTAIRE_IMPRIME_MAX - 1].rstrip(" ,;:.") + "…"
    return texte


def est_choix_du_chef(libelle: Optional[str]) -> bool:
    return bool(_CHOIX_DU_CHEF.search(str(libelle or "").replace("’", "'")))


_SHARING = re.compile(r"sharing|partage", re.IGNORECASE)


def lignes_par_type(fiche: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Lignes de la fiche imprimée, par type.

    Sharing (formule « Sharing » ou ligne « Chef's choice ») : le chef compose une entrée, un plat
    et un dessert plus tard. Chaque type sans ligne reçoit donc une ligne « choix du chef » (autant
    que de couverts, ou que la ligne Chef's choice), avec la place pour écrire à la main.
    """
    par_type = {t: [l for l in fiche["lignes"] if l["type"] == t] for t in ("entree", "plat", "dessert", "supplement")}
    choix = next((l for l in fiche["lignes"] if est_choix_du_chef(l["libelle"])), None)
    formule = str(fiche.get("formule_repas") or "")
    sharing = choix is not None or (fiche.get("formule_sans_plats") and bool(_SHARING.search(formule)))
    if sharing:
        quantite = choix["quantite"] if choix else fiche["couverts"]
        libelle = choix["libelle"] if choix else f"{formule} — choix du chef"
        for t in ("entree", "plat", "dessert"):
            if not par_type[t]:
                par_type[t] = [{"type": t, "libelle": libelle, "quantite": quantite, "commentaire": None,
                                "choix_du_chef": True}]
    return par_type


def bloc_notes(texte: Optional[str], style: ParagraphStyle, bordure: str = "#c4b5fd") -> Paragraph:
    """Notes encadrées. Une cellule de tableau ne se coupe pas d'une page à l'autre : des
    notes plus hautes qu'une page faisaient échouer le PDF (LayoutError), et des notes
    finissant en bas de page envoyaient le seul bas du cadre sur une feuille vide. Un
    paragraphe encadré se coupe entre deux lignes et dessine son cadre sur chaque page."""
    cadre = ParagraphStyle(
        "notes_cadre", parent=style, borderWidth=0.6, borderColor=colors.HexColor(bordure),
        borderPadding=(6, 8, 6, 8), leftIndent=8, rightIndent=8, spaceBefore=6, spaceAfter=6,
    )
    return Paragraph(notes_html(texte), cadre)


def date_longue(d: date) -> str:
    return f"{JOURS[d.weekday()]} {d.day:02d}/{d.month:02d}/{d.year}"


def nom_fichier(*morceaux: Any) -> str:
    """Nom du PDF, en ASCII : il part dans l'en-tête Content-Disposition, que le serveur
    encode en latin-1 ; un client nommé « Dvořák » y faisait une erreur 500."""
    texte = "_".join(str(m) for m in morceaux if m)
    texte = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")
    texte = re.sub(r"[^A-Za-z0-9\-]+", "_", texte).strip("_")
    return (texte[:120] or "document") + ".pdf"


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "titre": ParagraphStyle("titre", parent=base["Title"], fontSize=17, leading=21, textColor=colors.white,
                                backColor=NOIR, borderPadding=(6, 8, 6, 8), alignment=0, spaceAfter=12),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontSize=12, leading=15, spaceBefore=8, spaceAfter=4,
                             textColor=NOIR),
        "texte": ParagraphStyle("texte", parent=base["Normal"], fontSize=10, leading=13),
        "petit": ParagraphStyle("petit", parent=base["Normal"], fontSize=8.5, leading=11, textColor=GRIS),
        "droite": ParagraphStyle("droite", parent=base["Normal"], fontSize=10, leading=13, alignment=TA_RIGHT),
        "gros": ParagraphStyle("gros", parent=base["Normal"], fontSize=13, leading=16, alignment=TA_RIGHT),
    }


def _table_infos(lignes: list[tuple[str, str]], st: dict[str, ParagraphStyle]) -> Table:
    data = [[Paragraph(echapper(k), st["petit"]), Paragraph(v, st["texte"])] for k, v in lignes]
    t = Table(data, colWidths=[4 * cm, None])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return t


ROUGE = colors.HexColor("#b91c1c")
# Couleur du bandeau de chaque rubrique de plats : on repère la rubrique d'un coup d'œil.
COULEURS_RUBRIQUES = {"entree": "#0f766e", "plat": "#1d4ed8", "dessert": "#a21caf", "supplement": "#4b5563"}


def _styles_fiche() -> dict[str, ParagraphStyle]:
    """Fiche imprimée : lue debout au passe ou en salle, donc grande et aérée."""
    base = getSampleStyleSheet()["Normal"]

    def style(nom: str, **kw: Any) -> ParagraphStyle:
        return ParagraphStyle(nom, parent=base, **kw)

    return {
        "client": style("client", fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=colors.white),
        "date": style("date", fontSize=13, leading=16, textColor=colors.white),
        "role": style("role", fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=colors.white, alignment=TA_RIGHT),
        "etiquette": style("etiquette", fontSize=8, leading=10, textColor=GRIS),
        "valeur": style("valeur", fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=NOIR),
        "valeur_grande": style("valeur_grande", fontName="Helvetica-Bold", fontSize=20, leading=23, textColor=NOIR),
        "rubrique": style("rubrique", fontName="Helvetica-Bold", fontSize=11.5, leading=14, textColor=colors.white),
        "rubrique_total": style("rubrique_total", fontName="Helvetica-Bold", fontSize=11, leading=14,
                                textColor=colors.white, alignment=TA_RIGHT),
        "quantite": style("quantite", fontName="Helvetica-Bold", fontSize=14, leading=16, alignment=1),
        "plat": style("plat", fontSize=11.5, leading=14),
        # Version épurée (cuisine) : mêmes tailles, en noir sur blanc.
        "client_epure": style("client_epure", fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=NOIR),
        "date_epure": style("date_epure", fontSize=13, leading=16, textColor=NOIR),
        "role_epure": style("role_epure", fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=NOIR,
                            alignment=TA_RIGHT),
        "rubrique_epure": style("rubrique_epure", fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=NOIR),
        "rubrique_total_epure": style("rubrique_total_epure", fontName="Helvetica-Bold", fontSize=11, leading=16,
                                      textColor=NOIR, alignment=TA_RIGHT),
        "titre_bloc": style("titre_bloc", fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=NOIR,
                            spaceBefore=6, spaceAfter=3),
        "notes": style("notes", fontSize=11, leading=14.5),
        "alerte": style("alerte", fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=ROUGE),
        "texte": style("texte_fiche", fontSize=11, leading=14),
    }


def _entete_fiche(fiche: dict[str, Any], st: dict[str, ParagraphStyle], role: str, epure: bool = False) -> Table:
    d = date.fromisoformat(fiche["date"])
    suffixe = "_epure" if epure else ""
    gauche = [Paragraph(echapper(fiche["client"]["nom"]), st["client" + suffixe]),
              Paragraph(date_longue(d), st["date" + suffixe])]
    t = Table([[gauche, Paragraph(role.upper(), st["role" + suffixe])]], colWidths=[None, 4 * cm])
    if epure:
        t.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, -1), 2, NOIR), ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        return t
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NOIR), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t


def _cases(infos: list[tuple[str, str, bool]], st: dict[str, ParagraphStyle], epure: bool = False) -> Table:
    """Les repères du service en cases : (étiquette, valeur, en grand)."""
    cellules = [[Paragraph(echapper(k).upper(), st["etiquette"]),
                 Paragraph(v, st["valeur_grande" if grand else "valeur"])] for k, v, grand in infos]
    t = Table([cellules], colWidths=[None] * len(cellules))
    if epure:
        t.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, -1), 0.8, NOIR), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (0, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        return t
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, BORDURE), ("INNERGRID", (0, 0), (-1, -1), 0.6, BORDURE),
        ("BACKGROUND", (0, 0), (-1, -1), FOND), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def _table_plats(t: str, titre: str, lignes: list[dict[str, Any]], couverts: Optional[int],
                 st: dict[str, ParagraphStyle], epure: bool = False) -> list:
    """Une rubrique (Entrées, Plats…) : bandeau de couleur (ou titre souligné, version épurée),
    quantités en gros à gauche."""
    couleur = colors.HexColor(COULEURS_RUBRIQUES.get(t, "#4b5563"))
    total = sum(int(l["quantite"]) for l in lignes)
    total_texte = f"{total} / {couverts}" if couverts and lignes else (str(total) if lignes else "")
    suffixe = "_epure" if epure else ""
    bandeau = Table([[Paragraph(echapper(titre), st["rubrique" + suffixe]),
                      Paragraph(total_texte, st["rubrique_total" + suffixe])]], colWidths=[None, 3 * cm])
    bandeau.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                 ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    data: list = [[bandeau, ""]]
    if not lignes:
        data.append([Paragraph("–", st["quantite"]), Paragraph("–", st["plat"])])
    for l in lignes:
        texte = echapper(l["libelle"])
        commentaire = commentaire_imprime(l.get("commentaire"))
        if commentaire:
            couleur_commentaire = "#374151" if epure else "#b45309"
            texte += f"<br/><font size=10 color='{couleur_commentaire}'><i>→ {echapper(commentaire)}</i></font>"
        if l.get("choix_du_chef") or est_choix_du_chef(l["libelle"]):
            texte += f"<br/><br/><font color='#9ca3af'>{LIGNE_CHOIX_DU_CHEF}</font><br/>"
        data.append([Paragraph(str(l["quantite"]), st["quantite"]), Paragraph(texte, st["plat"])])
    tableau = Table(data, colWidths=[1.8 * cm, None])
    if epure:
        tableau.setStyle(TableStyle([
            ("SPAN", (0, 0), (1, 0)), ("LINEBELOW", (0, 0), (-1, 0), 1.2, NOIR),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, BORDURE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, 0), 0), ("RIGHTPADDING", (0, 0), (-1, 0), 0),
        ]))
        return [KeepTogether([tableau]), Spacer(1, 10)]
    tableau.setStyle(TableStyle([
        ("SPAN", (0, 0), (1, 0)), ("BACKGROUND", (0, 0), (-1, 0), couleur),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, BORDURE), ("LINEAFTER", (0, 1), (0, -1), 0.4, BORDURE),
        ("BOX", (0, 0), (-1, -1), 0.6, couleur), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return [KeepTogether([tableau]), Spacer(1, 7)]


def _allergenes(cles: Iterable[str], st: dict[str, ParagraphStyle],
                libelles: Optional[dict[str, str]] = None, icones: Optional[dict[str, bytes]] = None) -> list:
    """`libelles` et `icones` : allergènes ajoutés dans Paramètres (libellé, icône PNG)."""
    cles = list(cles)
    if not cles:
        return [Paragraph("Aucun allergène signalé.", st["texte"])]
    libelles = {**ALLERGENES, **(libelles or {})}
    cellules = []
    for k in cles:
        fichier = os.path.join(ICONES_ALLERGENES, f"{k}.png")
        icone: Any = fichier if os.path.isfile(fichier) else None
        if icone is None and (icones or {}).get(k):
            icone = io.BytesIO(icones[k])
        libelle = Paragraph(f"<b>{echapper(libelles.get(k, k))}</b>", st["texte"])
        if icone is not None:
            cellules.append(Table([[Image(icone, width=18, height=18), libelle]], colWidths=[22, None]))
        else:
            cellules.append(libelle)
    lignes = [cellules[i:i + 4] for i in range(0, len(cellules), 4)]
    for ligne in lignes:
        ligne += [""] * (4 - len(ligne))
    t = Table(lignes, colWidths=[4.5 * cm] * 4)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return [t]


# --------------------------------------------------------------- fiches

def _alerte_allergenes(fiche: dict[str, Any], st: dict[str, ParagraphStyle], epure: bool = False) -> list:
    """Allergènes en haut de la fiche, dans un cadre rouge : on ne peut pas les manquer."""
    cles = list(fiche.get("allergenes") or [])
    if not cles:
        return [Paragraph("<font color='#6b7280'>Aucun allergène signalé.</font>", st["texte"]), Spacer(1, 8)]
    libelles = {**ALLERGENES, **(fiche.get("libelles_allergenes") or {})}
    titre = Paragraph("ALLERGÈNES : " + " · ".join(echapper(libelles.get(k, k)) for k in cles), st["alerte"])
    icones = fiche.get("icones_allergenes") or {}
    avec_icone = [k for k in cles if os.path.isfile(os.path.join(ICONES_ALLERGENES, f"{k}.png")) or icones.get(k)]
    contenu: list = [titre]
    if avec_icone:  # les pictogrammes, pour qui lit vite
        contenu += [Spacer(1, 3)] + _allergenes(avec_icone, st, fiche.get("libelles_allergenes"), icones)
    cadre = Table([[contenu]], colWidths=[None])
    cadre.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1 if epure else 1.6, ROUGE),
        ("BACKGROUND", (0, 0), (-1, -1), colors.white if epure else colors.HexColor("#fef2f2")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return [cadre, Spacer(1, 9)]


def _page_fiche(fiche: dict[str, Any], _st: dict[str, ParagraphStyle], cuisine: bool, role: str = "") -> list:
    st = _styles_fiche()
    role = role or ("Cuisine" if cuisine else "Salle")
    histoire: list = []
    if cuisine:
        histoire.append(Spacer(1, MARGE_PASSE))  # retirée et remise hors réduction par _histoire_fiche
    epure = cuisine  # la cuisine préfère une fiche épurée : noir sur blanc, traits fins
    histoire += [_entete_fiche(fiche, st, role, epure), Spacer(1, 8)]

    # Les repères du service, en grand : heure, couverts, espace, tables, formule.
    cases = [("Arrivée", echapper(fiche["heure"]), True), ("Couverts", str(fiche["couverts"]), True),
             ("Espace", echapper(fiche["espace"]), False)]
    if fiche.get("tables_salle"):
        cases.append(("Table(s)", echapper(", ".join(fiche["tables_salle"])), False))
    if fiche.get("formule_repas"):
        cases.append(("Formule repas", echapper(fiche["formule_repas"]), False))
    histoire += [_cases(cases, st, epure), Spacer(1, 8 if epure else 6)]

    if not cuisine:
        autres = []
        fond, texte, bord = PALETTE_BOISSONS.get(fiche.get("couleur_boissons") or "gris", PALETTE_BOISSONS["gris"])
        autres.append(("Boissons", f"<font color='{texte}'>{echapper(fiche.get('formule_boissons') or '-')}</font>", False))
        if fiche.get("privatisation"):
            autres.append(("Privatisation", echapper(fiche["privatisation"]), False))
        if fiche.get("contact_sur_place"):
            contact = echapper(fiche["contact_sur_place"])
            if fiche.get("telephone_sur_place"):
                contact += f"<br/><font size=11>{echapper(fiche['telephone_sur_place'])}</font>"
            autres.append(("Contact sur place", contact, False))
        tableau = _cases(autres, st)
        tableau.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), colors.HexColor(fond)),
                                     ("BOX", (0, 0), (0, 0), 1.2, colors.HexColor(bord))]))
        histoire += [tableau, Spacer(1, 9)]

    histoire += _alerte_allergenes(fiche, st, epure)

    par_type = lignes_par_type(fiche)
    if fiche.get("formule_sans_plats") and not any(par_type[t] for t in ("entree", "plat", "dessert")):
        histoire.append(Paragraph(f"<b>{echapper(fiche['formule_repas'])}</b> : pas de service à table "
                                  "(voir les suppléments).", st["texte"]))
        histoire.append(Spacer(1, 10))
    else:
        for t in ("entree", "plat", "dessert"):
            histoire += _table_plats(t, LIBELLES_TYPES[t].capitalize() + "s", par_type[t], fiche["couverts"], st, epure)
    if par_type["supplement"]:
        histoire += _table_plats("supplement", "Suppléments", par_type["supplement"], None, st, epure)

    notes = fiche.get("notes_cuisine") if cuisine else fiche.get("notes_salle")
    titre_notes = "Notes cuisine" if cuisine else "Notes salle"
    if notes or not cuisine:
        cadre = bloc_notes(notes, st["notes"], "#9ca3af" if epure else "#c4b5fd")
        histoire.append(KeepTogether([Paragraph(titre_notes, st["titre_bloc"]), cadre]))
    if not cuisine and fiche.get("notes_cuisine"):
        histoire.append(Paragraph("Notes cuisine", st["titre_bloc"]))
        histoire.append(Paragraph(notes_html(fiche["notes_cuisine"]), st["notes"]))
    return histoire


class _PiedFiche(Paragraph):
    """Marqueur invisible : indique au pied de page quelle fiche est imprimée."""

    def __init__(self, fiche: dict[str, Any]):
        super().__init__("", ParagraphStyle("vide", fontSize=1, leading=1))
        self.fiche = fiche

    def draw(self):  # pragma: no cover - rendu
        self.canv._fiche_courante = self.fiche  # type: ignore[attr-defined]


# Zone imprimable d'une page de fiche (A4, marges du document, marges internes du cadre ReportLab).
MARGES_FICHE = {"leftMargin": 1.4 * cm, "rightMargin": 1.4 * cm, "topMargin": 1.3 * cm, "bottomMargin": 1.5 * cm}
LARGEUR_FICHE = A4[0] - MARGES_FICHE["leftMargin"] - MARGES_FICHE["rightMargin"] - 12
HAUTEUR_FICHE = A4[1] - MARGES_FICHE["topMargin"] - MARGES_FICHE["bottomMargin"] - 12
MARGE_PASSE = 5 * cm  # marge haute de la fiche cuisine (affichage au passe)


def _une_seule_feuille(contenu: list, hauteur: float) -> KeepInFrame:
    """Chaque page de fiche tient sur UNE feuille : si le contenu est trop long (beaucoup de
    lignes, longues notes), il est réduit à l'échelle au lieu de déborder sur une autre feuille."""
    # La page ne se coupe plus : les « KeepTogether » (faits pour les sauts de page) n'ont plus
    # d'utilité, et ReportLab ne sait pas les dessiner dans un KeepInFrame.
    a_plat: list = []
    for f in contenu:
        a_plat += f._content if isinstance(f, KeepTogether) else [f]
    # Un seul bloc de largeur fixe : réduit d'un tenant, sans que les paragraphes s'élargissent.
    bloc = Table([[a_plat]], colWidths=[LARGEUR_FICHE])
    bloc.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                              ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                              ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return KeepInFrame(LARGEUR_FICHE, hauteur - 2, [bloc], mode="shrink", hAlign="CENTER", vAlign="TOP")


def _histoire_fiche(fiche: dict[str, Any], variante: str, st: dict[str, ParagraphStyle]) -> list:
    histoire: list = [_PiedFiche(fiche)]
    a_desserts = bool(lignes_par_type(fiche)["dessert"])
    pages: list[tuple[bool, str]] = []
    if variante in ("salle", "complete"):
        pages.append((False, "Salle"))
    if variante in ("cuisine", "complete"):
        pages.append((True, "Cuisine"))
        if a_desserts:
            pages.append((True, "Pâtisserie"))  # une page de plus pour la pâtisserie
    for i, (cuisine, role) in enumerate(pages):
        if i:
            histoire.append(PageBreak())
        contenu = _page_fiche(fiche, st, cuisine=cuisine, role=role)
        hauteur = HAUTEUR_FICHE - (2 if i == 0 else 0)  # le marqueur du pied de page prend 1 point
        if cuisine:  # la marge du passe reste fixe : seul le contenu se réduit
            contenu = contenu[1:]
            histoire.append(Spacer(1, MARGE_PASSE))
            hauteur -= MARGE_PASSE
        histoire.append(_une_seule_feuille(contenu, hauteur))
    return histoire


def pdf_fiches(liste: list[dict[str, Any]], variante: str = "complete") -> bytes:
    """Une ou plusieurs fiches. variante : salle, cuisine, ou complete
    (salle + cuisine + page dessert s'il y a des desserts)."""
    st = _styles()
    tampon = io.BytesIO()
    doc = _DocFiches(tampon, pagesize=A4, title="Fiches", **MARGES_FICHE)
    histoire: list = []
    for i, fiche in enumerate(liste):
        if i:
            histoire.append(PageBreak())
        histoire += _histoire_fiche(fiche, variante, st)
    if not histoire:
        histoire.append(Paragraph("Aucune fiche.", st["texte"]))
    doc.build(histoire)
    return tampon.getvalue()


class _DocFiches(SimpleDocTemplate):
    """Pied de page dessiné en fin de page, quand on sait quelle fiche y figure."""

    def afterPage(self):  # noqa: N802 - nom imposé par ReportLab
        canvas = self.canv
        fiche = getattr(canvas, "_fiche_courante", None)
        if fiche is None:
            return
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(GRIS)
        canvas.drawString(1.4 * cm, 0.8 * cm, f"{fiche['statut_libelle']} – version {fiche['version']}")
        if fiche.get("statut") in ("finale", "realisee"):
            canvas.setFillColor(colors.HexColor("#dc2626"))
            canvas.setFont("Helvetica-Bold", 11)
            canvas.drawRightString(A4[0] - 1.4 * cm, 0.8 * cm, "VERSION FINALE")
        canvas.restoreState()


def pdf_fiche(fiche: dict[str, Any], variante: str = "complete") -> bytes:
    return pdf_fiches([fiche], variante)


# --------------------------------------------------------------- devis et bons

def _entete_document(titre: str, reference: str, restaurant: dict[str, Any], client: dict[str, Any],
                     dates: list[tuple[str, str]], st: dict[str, ParagraphStyle]) -> list:
    resto = [f"<b>{echapper(restaurant.get('restaurant_nom'))}</b>"]
    for cle_param in ("restaurant_adresse", "restaurant_telephone", "restaurant_email"):
        if restaurant.get(cle_param):
            resto.append(echapper(restaurant[cle_param]))
    if restaurant.get("restaurant_tva"):
        resto.append("TVA " + echapper(restaurant["restaurant_tva"]))
    cli = [f"<b>{echapper(client.get('nom'))}</b>"]
    contact = " ".join(filter(None, [client.get("contact_prenom"), client.get("contact_nom")]))
    if contact:
        cli.append("À l'attention de " + echapper(contact))
    rue = " ".join(filter(None, [client.get("rue"), client.get("numero")]))
    if client.get("boite"):
        rue += f" bte {client['boite']}"
    if rue.strip():
        cli.append(echapper(rue))
    ville = " ".join(filter(None, [client.get("code_postal"), client.get("ville")]))
    if ville:
        cli.append(echapper(ville))
    if client.get("pays") and client.get("pays") != "Belgique":
        cli.append(echapper(client["pays"]))
    if client.get("tva"):
        cli.append("TVA " + echapper(client["tva"]))
    if client.get("reference_po"):
        cli.append("Votre référence : " + echapper(client["reference_po"]))
    entete = Table([[Paragraph("<br/>".join(resto), st["texte"]), Paragraph("<br/>".join(cli), st["texte"])]],
                   colWidths=[None, 8 * cm])
    entete.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    infos = " · ".join(f"{echapper(k)} : <b>{echapper(v)}</b>" for k, v in dates)
    return [entete, Spacer(1, 14), Paragraph(f"{echapper(titre)} {echapper(reference)}", st["titre"]),
            Paragraph(infos, st["texte"]), Spacer(1, 10)]


def _table_lignes(lignes: list[dict[str, Any]], st: dict[str, ParagraphStyle], avec_devis: bool = False) -> Table:
    entete = ["Désignation", "Qté", "Unité", "Prix unitaire", "Total"]
    if avec_devis:
        entete.insert(1, "Prévu")
    data = [[Paragraph(f"<b>{h}</b>", st["droite"] if h in ("Prix unitaire", "Total") else st["texte"]) for h in entete]]
    for l in lignes:
        ligne = [Paragraph(echapper(l["libelle"]), st["texte"]), str(l["quantite"]),
                 LIBELLES_UNITES.get(l["unite"], l["unite"]),
                 Paragraph(format_euros(l["prix_unitaire_centimes"]), st["droite"]),
                 Paragraph(format_euros(l["total_centimes"]), st["droite"])]
        if avec_devis:
            ligne.insert(1, str(l.get("quantite_devis") or "–"))
        data.append(ligne)
    largeurs = [None, 1.4 * cm, 2.4 * cm, 2.8 * cm, 2.8 * cm]
    if avec_devis:
        largeurs.insert(1, 1.4 * cm)
    t = Table(data, colWidths=largeurs, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), FOND), ("LINEBELOW", (0, 0), (-1, 0), 0.8, NOIR),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, BORDURE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 1), (-3, -1), "CENTER"), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return t


def _total(total_centimes: int, st: dict[str, ParagraphStyle]) -> Table:
    t = Table([[Paragraph("<b>Total TVA comprise</b>", st["gros"]),
                Paragraph(f"<b>{format_euros(total_centimes)}</b>", st["gros"])]], colWidths=[None, 4.5 * cm])
    t.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1, NOIR), ("TOPPADDING", (0, 0), (-1, -1), 8)]))
    return t


def _construire(histoire: list, brouillon: bool, titre_pdf: str) -> bytes:
    tampon = io.BytesIO()
    doc = SimpleDocTemplate(tampon, pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm,
                            topMargin=1.5 * cm, bottomMargin=1.8 * cm, title=titre_pdf)

    def decor(canvas, _doc):
        canvas.saveState()
        if brouillon:
            canvas.setFillColor(colors.HexColor("#f3f4f6"))
            canvas.setFont("Helvetica-Bold", 70)
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, "BROUILLON")
            canvas.rotate(-35)
            canvas.translate(-A4[0] / 2, -A4[1] / 2)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(GRIS)
        canvas.drawString(1.6 * cm, 0.9 * cm, "Prix TVA comprise.")
        canvas.drawRightString(A4[0] - 1.6 * cm, 0.9 * cm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    doc.build(histoire, onFirstPage=decor, onLaterPages=decor)
    return tampon.getvalue()


def pdf_devis(devis: dict[str, Any], client: dict[str, Any], evenement: dict[str, Any],
              restaurant: dict[str, Any], brouillon: bool) -> bytes:
    st = _styles()
    d = date.fromisoformat(evenement["date"])
    reference = f"{devis['numero']}" + (f" (version {devis['version']})" if devis["version"] > 1 else "")
    histoire = _entete_document("Devis", reference, restaurant, client, [
        ("Date", date.fromisoformat(devis["cree_le"][:10]).strftime("%d/%m/%Y")),
        ("Valable jusqu'au", date.fromisoformat(devis["date_validite"]).strftime("%d/%m/%Y")),
    ], st)
    evt = [("Événement", f"{date_longue(d)} à {evenement['heure']}"), ("Couverts", str(devis["couverts"])),
           ("Espace", echapper(evenement.get("espace") or "salle"))]
    histoire += [_table_infos(evt, st), Spacer(1, 10), _table_lignes(devis["lignes"], st), Spacer(1, 6),
                 _total(devis["total_centimes"], st), Spacer(1, 14)]
    if devis.get("remarques_client"):
        histoire += [Paragraph("Remarques", st["h2"]), Paragraph(notes_html(devis["remarques_client"]), st["texte"])]
    mentions = restaurant.get("mentions_devis")
    conditions = client.get("conditions_paiement") or restaurant.get("conditions_paiement_defaut")
    if conditions:
        histoire += [Spacer(1, 8), Paragraph(f"Conditions de paiement : {echapper(conditions)}", st["petit"])]
    if mentions:
        histoire += [Paragraph(echapper(mentions), st["petit"])]
    return _construire(histoire, brouillon, f"Devis {reference}")


def pdf_bon(bon: dict[str, Any], client: dict[str, Any], evenement: dict[str, Any],
            restaurant: dict[str, Any], brouillon: bool) -> bytes:
    st = _styles()
    d = date.fromisoformat(evenement["date"])
    histoire = _entete_document("Bon pour facturation", bon["numero"], restaurant, client, [
        ("Devis", bon["devis_reference"]), ("Événement", f"{date_longue(d)} à {evenement['heure']}"),
    ], st)
    histoire += [
        _table_infos([("Couverts prévus", str(bon["couverts_devis"])), ("Couverts réels", f"<b>{bon['couverts_reels']}</b>")], st),
        Spacer(1, 10), _table_lignes(bon["lignes"], st, avec_devis=True), Spacer(1, 6), _total(bon["total_centimes"], st),
        Spacer(1, 4),
        Paragraph(f"Total du devis : {format_euros(bon['total_devis_centimes'])} · Écart : "
                  f"<b>{format_euros(bon['ecart_centimes'])}</b>", st["droite"]),
    ]
    if bon.get("remarques_compta"):
        histoire += [Spacer(1, 10), Paragraph("Remarques pour la comptabilité", st["h2"]),
                     Paragraph(notes_html(bon["remarques_compta"]), st["texte"])]
    return _construire(histoire, brouillon, f"Bon {bon['numero']}")


# --------------------------------------------------------------- plaintes

def pdf_plainte(p: dict[str, Any]) -> bytes:
    st = _styles()
    d = date.fromisoformat(p["date"])
    histoire: list = [
        Paragraph(f"Rapport de plainte – {date_longue(d)}", st["titre"]),
        _table_infos([
            ("Heure", echapper(p.get("heure") or "Non précisé")), ("Lieu", echapper(p.get("lieu") or "Non précisé")),
            ("Client", echapper(p.get("client_nom") or "Non précisé")),
            ("Employé(s)", echapper(p.get("employes") or "Non précisé")),
            ("Gravité", f"<b>{echapper(p['gravite_libelle'])}</b>"), ("Statut", echapper(p["statut_libelle"])),
        ], st),
        Spacer(1, 8),
    ]
    for cle_texte, titre in (("recit_brut", "Récit"), ("contexte", "Contexte"), ("description", "Description de l'incident"),
                             ("reaction_personnel", "Réaction du personnel"), ("consequences", "Conséquences"),
                             ("mesures_prises", "Mesures prises"), ("observations", "Observations")):
        if p.get(cle_texte):
            histoire += [Paragraph(titre, st["h2"]), Paragraph(notes_html(p[cle_texte]), st["texte"])]
    tampon = io.BytesIO()
    SimpleDocTemplate(tampon, pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.5 * cm,
                      bottomMargin=1.5 * cm, title="Plainte").build(histoire)
    return tampon.getvalue()


# --------------------------------------------------------------- bons de commande fournisseur

def pdf_bon_commande(bon: dict[str, Any], restaurant: dict[str, Any]) -> bytes:
    st = _styles()
    fournisseur = {"nom": bon.get("fournisseur") or "Fournisseur à préciser"}
    histoire = _entete_document("Bon de commande", bon["numero"], restaurant, fournisseur,
                                [("Date", date.fromisoformat(bon["cree_le"][:10]).strftime("%d/%m/%Y"))], st)
    data = [[Paragraph(f"<b>{h}</b>", st["texte"]) for h in ("Référence", "Article", "Unité", "Quantité")]]
    for l in bon["lignes"]:
        data.append([echapper(l.get("reference") or ""), Paragraph(echapper(l["libelle"]), st["texte"]),
                     echapper(l.get("unite") or ""), str(l["quantite"])])
    t = Table(data, colWidths=[3 * cm, None, 3 * cm, 2.4 * cm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), FOND), ("LINEBELOW", (0, 0), (-1, 0), 0.8, NOIR),
                           ("LINEBELOW", (0, 1), (-1, -1), 0.25, BORDURE), ("ALIGN", (3, 1), (3, -1), "CENTER"),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    histoire.append(t)
    if bon.get("note"):
        histoire += [Spacer(1, 10), Paragraph("Remarques", st["h2"]), Paragraph(notes_html(bon["note"]), st["texte"])]
    tampon = io.BytesIO()
    SimpleDocTemplate(tampon, pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.5 * cm,
                      bottomMargin=1.5 * cm, title=f"Bon de commande {bon['numero']}").build(histoire)
    return tampon.getvalue()


def pdf_stock(donnees: dict[str, Any], restaurant: dict[str, Any], filtres: Optional[list[str]] = None) -> bytes:
    """État du stock de boissons, par emplacement (A4 paysage, noir et blanc lisible)."""
    from datetime import datetime

    from reportlab.lib.pagesizes import landscape

    st = _styles()
    petit = ParagraphStyle("cellule", parent=st["texte"], fontSize=8, leading=10)
    entete = ParagraphStyle("entete", parent=petit, fontName="Helvetica-Bold")
    lieux = donnees["emplacements"]
    titre = f"Stock boissons – {restaurant.get('restaurant_nom') or 'Restaurant Albert'}"
    sous = f"Édité le {datetime.now().strftime('%d/%m/%Y à %H:%M')} · {donnees['nombre']} référence(s)"
    if donnees.get("sous_le_minimum"):
        sous += f" · {donnees['sous_le_minimum']} sous le minimum"
    if filtres:
        sous += " · Filtre : " + ", ".join(filtres)
    histoire: list = [Paragraph(echapper(titre), st["titre"]), Paragraph(echapper(sous), st["petit"]), Spacer(1, 8)]

    def q(x: Any) -> str:
        return "" if x is None else str(x).replace(".", ",")

    data = [[Paragraph(h, entete) for h in ("Boisson", "Unité", *[echapper(e["nom"]) for e in lieux], "Total",
                                             "Min / max", "Inventaire")]]
    alertes = []
    for i, b in enumerate(donnees["boissons"], start=1):
        detail = " · ".join(x for x in (b.get("categorie"), b.get("marque"), b.get("format")) if x)
        nom = f"<b>{echapper(b['nom'])}</b>" + (f"<br/><font size=7 color='#6b7280'>{echapper(detail)}</font>" if detail else "")
        total = q(b["total"]) if b.get("stock_connu") else "—"
        data.append([Paragraph(nom, petit), (b["unite_stock_libelle"] or "").replace("₂", "2"),
                     *[q(b["quantites"].get(e["code"])) for e in lieux],
                     Paragraph(f"<b>{total}</b>" + (" !" if b["sous_le_minimum"] else ""), petit),
                     f"{b['stock_min']} / {b['stock_max']}", (b.get("dernier_inventaire_le") or "")[:10]])
        if b["sous_le_minimum"]:
            alertes.append(i)
    n = len(lieux)
    largeurs = [6.2 * cm, 2.0 * cm, *[(26.5 - 6.2 - 2.0 - 1.7 - 2.0 - 2.2) / max(n, 1) * cm] * n, 1.7 * cm, 2.0 * cm, 2.2 * cm]
    t = Table(data, colWidths=largeurs, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), FOND), ("LINEBELOW", (0, 0), (-1, 0), 0.8, NOIR),
             ("LINEBELOW", (0, 1), (-1, -1), 0.25, BORDURE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("ALIGN", (2, 1), (-1, -1), "CENTER"), ("FONTSIZE", (0, 1), (-1, -1), 8.5),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    for i in alertes:
        style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f3f4f6")))
    t.setStyle(TableStyle(style))
    histoire.append(t)
    if alertes:
        histoire += [Spacer(1, 6), Paragraph("« ! » : total sous le stock minimum.", st["petit"])]
    if not donnees["boissons"]:
        histoire.append(Paragraph("Aucune boisson pour ce filtre.", st["texte"]))
    tampon = io.BytesIO()
    SimpleDocTemplate(tampon, pagesize=landscape(A4), leftMargin=1.2 * cm, rightMargin=1.2 * cm, topMargin=1.2 * cm,
                      bottomMargin=1.2 * cm, title="Stock boissons").build(histoire)
    return tampon.getvalue()
