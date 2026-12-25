"""baseline: the schema as it was when Alembic was introduced

Also adopts databases from before that, back to the first version. Those have some of these tables already, so each
one is only created if it is missing. What stays different in them, and is harmless:

- constraints have no names (see NAMING_CONVENTION in app/db.py)
- templates.package_id may be nullable; app.packages.lifecycle fills it in
- goods_types may still have print_width_mm and print_height_mm, which nothing reads any more

Revision: 29a1eeef9c1f
Follows:
"""

import sqlalchemy as sa
from alembic import op

revision = "29a1eeef9c1f"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_meta",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.String(length=255), nullable=False),
        sa.PrimaryKeyConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "drop_states",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("color", sa.String(length=16), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name=op.f("uq_drop_states_name")),
        if_not_exists=True,
    )
    op.create_table(
        "goods_types",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name=op.f("uq_goods_types_name")),
        if_not_exists=True,
    )
    op.create_table(
        "tags",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64, collation="NOCASE"), nullable=False),
        sa.Column("color", sa.String(length=16), nullable=False),
        sa.Column("auto_rule", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name=op.f("uq_tags_name")),
        if_not_exists=True,
    )
    op.create_table(
        "template_packages",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("manifest_sha256", sa.String(), nullable=False),
        sa.Column("installed_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("source IN ('bundled', 'uploaded')"),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
        if_not_exists=True,
    )
    op.create_table(
        "drops",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("state_id", sa.Integer(), nullable=True),
        sa.Column("planned_date", sa.String(length=10), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["state_id"], ["drop_states.id"], name=op.f("fk_drops_state_id_drop_states"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "templates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("package_id", sa.String(), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_id"], ["template_packages.id"], name=op.f("fk_templates_package_id_template_packages")
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name=op.f("uq_templates_name")),
        if_not_exists=True,
    )
    op.create_table(
        "images",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("mime", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("has_preview", sa.Boolean(), nullable=False),
        sa.Column("interesting", sa.Boolean(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("tags", sa.String(length=500), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("template_id", sa.Integer(), nullable=True),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["images.id"], name=op.f("fk_images_parent_id_images"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["template_id"], ["templates.id"], name=op.f("fk_images_template_id_templates"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"], ["users.id"], name=op.f("fk_images_uploaded_by_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "drop_images",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("drop_id", sa.Integer(), nullable=False),
        sa.Column("image_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["drop_id"], ["drops.id"], name=op.f("fk_drop_images_drop_id_drops"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["image_id"], ["images.id"], name=op.f("fk_drop_images_image_id_images"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("drop_id", "image_id", name=op.f("uq_drop_images_drop_id_image_id")),
        if_not_exists=True,
    )
    op.create_table(
        "image_tags",
        sa.Column("image_id", sa.Integer(), nullable=False),
        sa.Column("tag_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["image_id"], ["images.id"], name=op.f("fk_image_tags_image_id_images"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["tag_id"], ["tags.id"], name=op.f("fk_image_tags_tag_id_tags"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("image_id", "tag_id"),
        if_not_exists=True,
    )
    op.create_table(
        "drop_image_goods",
        sa.Column("drop_image_id", sa.Integer(), nullable=False),
        sa.Column("goods_type_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["drop_image_id"],
            ["drop_images.id"],
            name=op.f("fk_drop_image_goods_drop_image_id_drop_images"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["goods_type_id"],
            ["goods_types.id"],
            name=op.f("fk_drop_image_goods_goods_type_id_goods_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("drop_image_id", "goods_type_id"),
        if_not_exists=True,
    )
    op.create_table(
        "sample_photos",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("drop_image_id", sa.Integer(), nullable=False),
        sa.Column("goods_type_id", sa.Integer(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("mime", sa.String(length=100), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["drop_image_id"],
            ["drop_images.id"],
            name=op.f("fk_sample_photos_drop_image_id_drop_images"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["goods_type_id"],
            ["goods_types.id"],
            name=op.f("fk_sample_photos_goods_type_id_goods_types"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"], ["users.id"], name=op.f("fk_sample_photos_uploaded_by_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
        if_not_exists=True,
    )
    op.create_index(op.f("ix_sample_photos_drop_image_id"), "sample_photos", ["drop_image_id"], if_not_exists=True)

    op.create_table(
        "drop_image_print_areas",
        sa.Column("drop_image_id", sa.Integer(), nullable=False),
        sa.Column("goods_type_id", sa.Integer(), nullable=False),
        sa.Column("width_mm", sa.Double(), nullable=False),
        sa.Column("height_mm", sa.Double(), nullable=False),
        sa.ForeignKeyConstraint(
            ["drop_image_id", "goods_type_id"],
            ["drop_image_goods.drop_image_id", "drop_image_goods.goods_type_id"],
            name=op.f("fk_drop_image_print_areas_drop_image_id_goods_type_id_drop_image_goods"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["drop_image_id"],
            ["drop_images.id"],
            name=op.f("fk_drop_image_print_areas_drop_image_id_drop_images"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["goods_type_id"],
            ["goods_types.id"],
            name=op.f("fk_drop_image_print_areas_goods_type_id_goods_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("drop_image_id", "goods_type_id"),
        if_not_exists=True,
    )

    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("templates")}
    if "package_id" not in columns:  # from before template packages; SQLite can only add it as nullable
        op.execute("ALTER TABLE templates ADD COLUMN package_id TEXT REFERENCES template_packages(id)")
