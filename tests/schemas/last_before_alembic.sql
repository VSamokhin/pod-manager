-- The same database after every later version up to v0.15.0 upgraded it, just before Alembic: like production.
CREATE TABLE users (
	id INTEGER NOT NULL,
	username VARCHAR(64) NOT NULL,
	password_hash VARCHAR(128) NOT NULL,
	role VARCHAR(16) NOT NULL,
	is_active BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (username)
);
CREATE TABLE drop_states (
	id INTEGER NOT NULL,
	name VARCHAR(64) NOT NULL,
	color VARCHAR(16) NOT NULL,
	sort_order INTEGER NOT NULL,
	is_default BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
);
CREATE TABLE goods_types (
	id INTEGER NOT NULL,
	name VARCHAR(100) NOT NULL,
	description TEXT NOT NULL,
	print_width_mm DOUBLE,
	print_height_mm DOUBLE,
	active BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
);
CREATE TABLE templates (
	id INTEGER NOT NULL,
	name VARCHAR(100) NOT NULL,
	description TEXT NOT NULL,
	params_json TEXT NOT NULL,
	created_at DATETIME NOT NULL, package_id TEXT REFERENCES template_packages(id),
	PRIMARY KEY (id),
	UNIQUE (name)
);
CREATE TABLE images (
	id INTEGER NOT NULL,
	title VARCHAR(255) NOT NULL,
	original_filename VARCHAR(255) NOT NULL,
	stored_filename VARCHAR(255) NOT NULL,
	mime VARCHAR(100) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	width INTEGER,
	height INTEGER,
	size_bytes INTEGER NOT NULL,
	has_preview BOOLEAN NOT NULL,
	interesting BOOLEAN NOT NULL,
	outcome VARCHAR(16) NOT NULL,
	tags VARCHAR(500) NOT NULL,
	notes TEXT NOT NULL,
	parent_id INTEGER,
	template_id INTEGER,
	uploaded_by_id INTEGER,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(parent_id) REFERENCES images (id) ON DELETE SET NULL,
	FOREIGN KEY(template_id) REFERENCES templates (id) ON DELETE SET NULL,
	FOREIGN KEY(uploaded_by_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE TABLE drops (
	id INTEGER NOT NULL,
	name VARCHAR(200) NOT NULL,
	description TEXT NOT NULL,
	state_id INTEGER,
	planned_date VARCHAR(10) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(state_id) REFERENCES drop_states (id) ON DELETE SET NULL
);
CREATE TABLE drop_images (
	id INTEGER NOT NULL,
	drop_id INTEGER NOT NULL,
	image_id INTEGER NOT NULL,
	position INTEGER NOT NULL,
	notes TEXT NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (drop_id, image_id),
	FOREIGN KEY(drop_id) REFERENCES drops (id) ON DELETE CASCADE,
	FOREIGN KEY(image_id) REFERENCES images (id) ON DELETE CASCADE
);
CREATE TABLE drop_image_goods (
	drop_image_id INTEGER NOT NULL,
	goods_type_id INTEGER NOT NULL,
	PRIMARY KEY (drop_image_id, goods_type_id),
	FOREIGN KEY(drop_image_id) REFERENCES drop_images (id) ON DELETE CASCADE,
	FOREIGN KEY(goods_type_id) REFERENCES goods_types (id) ON DELETE CASCADE
);
CREATE TABLE tags (
	id INTEGER NOT NULL,
	name VARCHAR(64) COLLATE "NOCASE" NOT NULL,
	color VARCHAR(16) NOT NULL,
	auto_rule VARCHAR(32),
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
);
CREATE TABLE drop_image_print_areas (
	drop_image_id INTEGER NOT NULL,
	goods_type_id INTEGER NOT NULL,
	width_mm DOUBLE NOT NULL,
	height_mm DOUBLE NOT NULL,
	PRIMARY KEY (drop_image_id, goods_type_id),
	FOREIGN KEY(drop_image_id, goods_type_id) REFERENCES drop_image_goods (drop_image_id, goods_type_id) ON DELETE CASCADE,
	FOREIGN KEY(drop_image_id) REFERENCES drop_images (id) ON DELETE CASCADE,
	FOREIGN KEY(goods_type_id) REFERENCES goods_types (id) ON DELETE CASCADE
);
CREATE TABLE sample_photos (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
	drop_image_id INTEGER NOT NULL,
	goods_type_id INTEGER,
	original_filename VARCHAR(255) NOT NULL,
	stored_filename VARCHAR(255) NOT NULL,
	mime VARCHAR(100) NOT NULL,
	uploaded_by_id INTEGER,
	created_at DATETIME NOT NULL,
	FOREIGN KEY(drop_image_id) REFERENCES drop_images (id) ON DELETE CASCADE,
	FOREIGN KEY(goods_type_id) REFERENCES goods_types (id) ON DELETE SET NULL,
	FOREIGN KEY(uploaded_by_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX ix_sample_photos_drop_image_id ON sample_photos (drop_image_id);
CREATE TABLE template_packages (
	id VARCHAR NOT NULL,
	name VARCHAR NOT NULL,
	version VARCHAR NOT NULL,
	source VARCHAR NOT NULL,
	manifest_sha256 VARCHAR NOT NULL,
	installed_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CHECK (source IN ('bundled', 'uploaded'))
);
CREATE TABLE app_meta (
	"key" VARCHAR(64) NOT NULL,
	value VARCHAR(255) NOT NULL,
	PRIMARY KEY ("key")
);
CREATE TABLE image_tags (
	image_id INTEGER NOT NULL,
	tag_id INTEGER NOT NULL,
	PRIMARY KEY (image_id, tag_id),
	FOREIGN KEY(image_id) REFERENCES images (id) ON DELETE CASCADE,
	FOREIGN KEY(tag_id) REFERENCES tags (id) ON DELETE CASCADE
);
