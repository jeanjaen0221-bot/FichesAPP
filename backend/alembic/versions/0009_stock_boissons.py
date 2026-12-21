"""Stock de boissons persistant : quantités par emplacement, inventaires, historique.

Migration additive : aucune colonne ni table existante n'est supprimée ou modifiée.
Les nouvelles colonnes de « boisson » ont une valeur par défaut côté serveur.
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = depends_on = None

EMPLACEMENTS = [
    ("grand_bar", "Grand bar", 1),
    ("reserve_cota", "Réserve Cota", 2),
    ("reserve_moins_4", "Réserve niveau -4", 3),
    ("reserve_boissons", "Réserve boissons", 4),
    ("frigo_salle", "Frigo salle", 5),
]


def upgrade():
    with op.batch_alter_table("boisson") as t:
        t.add_column(sa.Column("marque", sa.String(100), nullable=True))
        t.add_column(sa.Column("format", sa.String(50), nullable=True))
        t.add_column(sa.Column("unite_stock", sa.String(20), nullable=False, server_default="bouteille"))
        t.add_column(sa.Column("conditionnement", sa.String(100), nullable=True))
        t.add_column(sa.Column("alias", sa.JSON(), nullable=True))
        t.add_column(sa.Column("dernier_inventaire_le", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("version", sa.Integer(), nullable=False, server_default="1"))

    # Remplir l'unité de stock d'après l'unité déjà saisie (fût, litre…) ; rien d'autre ne change.
    conn = op.get_bind()
    for bid, unite in conn.execute(sa.text("SELECT id, unite FROM boisson WHERE unite IS NOT NULL")).fetchall():
        u = (unite or "").strip().lower().replace("û", "u")
        genre = ("fut" if u.startswith("fut") or "keg" in u else "co2" if "co2" in u or "bonbonne" in u
                 else "litre" if u in ("l", "litre", "litres", "lt") else "canette" if u.startswith("canette")
                 else None)
        if genre:
            conn.execute(sa.text("UPDATE boisson SET unite_stock = :g WHERE id = :i"), {"g": genre, "i": bid})

    emplacement = op.create_table(
        "emplacement",
        sa.Column("code", sa.String(40), primary_key=True),
        sa.Column("nom", sa.String(100), nullable=False, unique=True),
        sa.Column("ordre", sa.Integer(), nullable=False),
        sa.Column("actif", sa.Boolean(), nullable=False))
    op.bulk_insert(emplacement, [{"code": c, "nom": n, "ordre": o, "actif": True} for c, n, o in EMPLACEMENTS])

    op.create_table(
        "stock_boisson",
        sa.Column("boisson_id", sa.Uuid(), sa.ForeignKey("boisson.id"), primary_key=True),
        sa.Column("emplacement_code", sa.String(40), sa.ForeignKey("emplacement.code"), primary_key=True),
        sa.Column("quantite", sa.Numeric(12, 3), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), nullable=False))

    op.create_table(
        "inventaire_stock",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("cle_idempotence", sa.String(100), nullable=False, unique=True),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.Column("source", sa.String(200), nullable=True),
        sa.Column("date_comptage", sa.Date(), nullable=True),
        sa.Column("nb_lignes", sa.Integer(), nullable=False),
        sa.Column("rapport", sa.JSON(), nullable=False),
        sa.Column("utilisateur_email", sa.String(320), nullable=False),
        sa.Column("canal", sa.String(20), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False))

    op.create_table(
        "mouvement_stock",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("boisson_id", sa.Uuid(), sa.ForeignKey("boisson.id"), nullable=False),
        sa.Column("emplacement_code", sa.String(40), sa.ForeignKey("emplacement.code"), nullable=False),
        sa.Column("avant", sa.Numeric(12, 3), nullable=True),
        sa.Column("apres", sa.Numeric(12, 3), nullable=False),
        sa.Column("genre", sa.String(20), nullable=False),
        sa.Column("motif", sa.String(300), nullable=True),
        sa.Column("inventaire_id", sa.Uuid(), sa.ForeignKey("inventaire_stock.id"), nullable=True),
        sa.Column("utilisateur_email", sa.String(320), nullable=False),
        sa.Column("canal", sa.String(20), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_mouvement_stock_boisson_id", "mouvement_stock", ["boisson_id"])
    op.create_index("ix_mouvement_stock_inventaire_id", "mouvement_stock", ["inventaire_id"])


def downgrade():
    op.drop_table("mouvement_stock")
    op.drop_table("inventaire_stock")
    op.drop_table("stock_boisson")
    op.drop_table("emplacement")
    with op.batch_alter_table("boisson") as t:
        for c in ("version", "dernier_inventaire_le", "alias", "conditionnement", "unite_stock", "format", "marque"):
            t.drop_column(c)
