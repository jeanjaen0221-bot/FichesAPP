"""File de commandes du poste Zenchef."""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = depends_on = None


def upgrade():
    op.create_table("commande_zenchef",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("fiche_id", sa.Uuid(), sa.ForeignKey("fiche.id"), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), sa.ForeignKey("utilisateur.id"), nullable=False),
        sa.Column("canal", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("avant", sa.JSON(), nullable=False),
        sa.Column("changements", sa.JSON(), nullable=False),
        sa.Column("etat", sa.String(32), nullable=False),
        sa.Column("detail", sa.String(240), nullable=False),
        sa.Column("choix", sa.JSON(), nullable=False),
        sa.Column("reservation", sa.String(120)),
        sa.Column("expire", sa.Integer(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_commande_zenchef_fiche_id", "commande_zenchef", ["fiche_id"])


def downgrade():
    op.drop_table("commande_zenchef")
