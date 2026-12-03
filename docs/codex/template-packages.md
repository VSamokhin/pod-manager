# Codex task: importable template packages (borders, frames and shape-changing effects)

> Paste this whole file into Codex. It is self-contained: the codebase, the package
> format, the rendering engine that reads it, the templates to author, print rules,
> tests and licence constraints.

## 0. Goal

`pod-manager` is a self-hosted web app for a print-on-demand (POD) business. Users
upload artworks and photos, apply **templates** (borders, frames, titles, sticker
contours) and export print-ready PNG / PDF / SVG.

Today a template is a flat dict of parameters that only `app/render.py` understands, so
every new look needs new Python code. Replace that with **template packages**:
self-contained, declarative files (JSON + SVG assets, no code) that the app imports and
renders. New borders, frames and effects are then added by dropping in a package, not by
changing the app.

The work has three parts, in this order:

- **Part A, the format:** the template package format v1 (§2–§4). This is the contract.
- **Part B, the engine:** importer, validator and renderer in the app that read packages (§5–§9).
- **Part C, the packages:** re-express today's renderer and its four templates as the bundled package `pod.classic.frame`, and author five new shape-changing packages (§10). After this no template is hard-coded in the app; the bundled ones are ordinary packages that can be updated or removed like uploaded ones (§6).

Packages must work on both kinds of input:

- *cut-out art* (PNG/WebP with transparency, SVG): shapes follow the alpha silhouette;
- *opaque photos* (JPEG etc.): shapes start from the image rectangle, or from an automatic background removal.

Work on branch `feature/template-packages`. Do not open a pull request.

## 1. The codebase (read these first)

| File | What it does now |
|---|---|
| `app/render.py` | `DEFAULT_PARAMS`, `normalize()`, `compose_svg(img, params, href, title) -> (svg, w, h)`, `with_physical_size()`, `export(svg, w, h, fmt, width_mm, dpi)`. Lengths are % of the image's shorter side (`u = min(W, H) / 100`). |
| `app/imaging.py` | Ingest, previews (`PREVIEW_SIZE = 1600` webp), `_alpha_mask()`, `contour_path()` (dilate, fill holes, trace), `embed_data_uri()`. |
| `app/outline.py` | Own MIT bitmap tracer: `trace(mask)` and `smooth_path(poly, fmt)`. Reuse it. |
| `app/routes/images.py` | `/images/{id}/apply`, `POST /api/preview`, `POST /images/{id}/export`, "save as new image". `_params_from_form()`. |
| `app/routes/admin.py` | `/admin/templates` list / edit / duplicate / delete. |
| `app/templates/_template_fields.html` | Hard-coded template form (Jinja macros `num()`, `color()`). |
| `app/static/app.js` | Vanilla JS, live preview via `fetch("/api/preview")`. No npm, no build step. |
| `app/auth.py` | `DEFAULT_TEMPLATES` ("Clean white border", "Rounded card with title", "Die-cut sticker", "Polaroid") and `seed()`. |
| `app/db.py` | `Template(id, name, description, params_json)`; `Image.template_id`. |
| `tests/`, `tests/test_licenses.py`, `THIRD_PARTY_NOTICES.md`, `CONTRIBUTING.md`, `pyproject.toml` | pytest, licence gate, ruff / mypy / bandit / codespell, branch coverage ≥ 90 %. |

Stack: Python 3.15, FastAPI, Jinja2, SQLAlchemy + SQLite, Pillow, CairoSVG (must render
everything the engine emits), NumPy. One Docker container, state in `./data`.

### 1.1 Files that don't exist yet: you create them

Everything in the table above exists today. Every other path in this document is **new** and
is part of your deliverable. None of these exist before you start:

| New path | Purpose | Section |
|---|---|---|
| `app/packages/` (`__init__.py`, `schema.py`, `expr.py`, `store.py`, `geometry.py`, `compose.py`, `svgsafe.py`) | the package engine | §5 |
| `packages/<id>/` (`template.json`, `preview.png`, `LICENSE`, optional `assets/*.svg`) | source folders of the bundled packages | §10 |
| `app/bundled_packages/*.podtpl` | built packages shipped in the Docker image (generated, committed) | §5, §6.2 |
| `scripts/build_packages.py` | zips `packages/<id>/` into `.podtpl` files, reproducibly | §5 |
| `scripts/render_previews.py` | renders each package's `preview.png` from a synthetic test image | §10 |
| `tests/legacy_render.py` | copy of today's `render.compose_svg` kept as the reference for the migration test | §6.3 |
| `tests/test_packages*.py` | new tests | §13 |
| `docs/template-packages.md` | the format documentation for package authors | §14 |
| `data/packages/<id>/<version>/` | runtime storage of installed packages (created by the app, not committed; `data/` is git-ignored) | §6.1 |

Inside a package, paths such as `template.json`, `preview.png` and `assets/x.svg` are relative
to the package folder. `scripts/` does not exist yet either: create it.

## 2. Package format v1

A package is a **zip file with the extension `.podtpl`**:

```
template.json        required: manifest (§2.1), parameters (§3), shapes and layers (§4)
preview.png          required: 600 × 600 max, shown in the template gallery
assets/*.svg         optional: vector decorations (ornaments, corners, patterns, textures)
LICENSE              required: licence of the package content (text)
README.md            optional
```

No other file types. No code of any kind: no Python, no JS, no `<script>` in SVG.

### 2.1 Manifest

```json
{
  "format": "pod-template/1",
  "id": "pod.shape.melting-drip",
  "name": "Melting drip",
  "version": "1.0.0",
  "author": "POD Manager",
  "license": "MIT",
  "description": "The lower edge melts into paint drips.",
  "category": "shape",
  "works_on": ["alpha", "opaque"],
  "tags": ["sticker", "shirt"],
  "print": { "cut": true, "default_bleed_mm": 2, "min_feature_mm": 2 },
  "params": [ ... ],
  "presets": [ { "name": "Melting drip, long", "values": { "drip_length_max": 45 } } ],
  "shapes": { ... },
  "layers": [ ... ]
}
```

- `id`: lowercase reverse-dotted slug, `^[a-z0-9]+(\.[a-z0-9-]+){1,4}$`, unique. Packages that ship with the app use `pod.*`.
- `version`: SemVer. Importing the same `id` with a higher version upgrades it, lower or equal is refused unless "replace" is ticked.
- `license`: SPDX id, one of `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `Apache-2.0`, `ISC`, `CC0-1.0`, `CC-BY-4.0`. Anything else is refused (the outputs are sold commercially).
- `category`: `border` | `frame` | `shape` | `sticker` | `text` | `effect`. Used for grouping in the UI.
- `works_on`: which inputs it supports; the apply page shows a hint when it is used on another kind.
- `print.cut`: whether the template produces a cut line by default.
- `presets`: named value sets offered on import as ready-made templates (see §6).

## 3. Parameters

`params` is a list. Each entry describes one user-adjustable value and how the UI shows it:

```json
{ "key": "drip_count", "type": "int", "default": 7, "min": 1, "max": 40,
  "label": "Number of drips", "group": "Drips", "help": "More drips = more melted look." }
```

| Field | Meaning |
|---|---|
| `key` | `^[a-z][a-z0-9_]{0,40}$`, unique in the package |
| `type` | `number`, `int`, `bool`, `color`, `choice`, `text`, `seed`, `font` |
| `default` | required, must be valid for the type and range |
| `min`, `max`, `step` | number / int / seed |
| `unit` | `%` (of the image's shorter side, the default for lengths), `mm`, `deg`, `ratio` |
| `options` | for `choice`: list of `{ "value": "...", "label": "..." }` |
| `max_length` | for `text`, ≤ 200 |
| `label`, `group`, `help` | UI text |
| `show_if` | `{ "key": "drip_color", "equals": "solid" }`, hides the control otherwise |

The engine also provides these **built-in values** to every package (read-only, not in `params`):
`W`, `H` (image px), `u` (1 % of shorter side, px), `title` (image title), `has_alpha` (bool),
`px_per_mm` (export only, else null).

The UI form is **generated from `params`**; `_template_fields.html` stops being hand-written
and is removed (see §6).

### 3.1 Values and expressions

Anywhere in `shapes` and `layers`, a value may be:

- a literal: `4`, `"#ffffff"`, `true`;
- a parameter reference: `"$drip_count"`;
- an expression: `{ "expr": "$sticker_offset + $rim_width * 0.5" }`.

Expressions are evaluated by a **tiny safe evaluator** written for this project: parse with
`ast.parse(mode="eval")`, allow only number literals, `$name` references (rewritten to names
before parsing), `+ - * / // % **`, unary minus, comparisons, `and` / `or` / `not`, the
conditional `a if c else b`, and the functions `min`, `max`, `abs`, `round`, `clamp(x, lo, hi)`.
Anything else is a validation error. `**` exponent is limited to |exp| ≤ 8. Never use `eval`.

Lengths are in the unit of their parameter. The engine converts `%` to px with `u` and `mm` with `px_per_mm`
(in previews `mm` lengths are converted with `px_per_mm = W / (W / 300 * 25.4)`, i.e. as at 300 dpi).

## 4. Shapes and layers

### 4.1 Shapes: a small geometry graph

`shapes` is a dict of named shapes. Each one is an operation on other shapes, evaluated in
dependency order (cycles are a validation error). Internally every shape is a **signed
distance field (SDF)** on a working-resolution mask (§7), so all operations produce closed,
non-self-intersecting outlines.

Sources (always available):

| Name | Shape |
|---|---|
| `silhouette` | the image's outline, selected by the engine param `shape_source` (§7.1) |
| `image_rect` | the image rectangle |
| `canvas` | the whole output canvas (after layout, for backgrounds) |

Operations (`op`):

| op | Fields | Result |
|---|---|---|
| `rect` | `x, y, w, h, radius` (relative to the image, %) | rounded rectangle |
| `ellipse` | `cx, cy, rx, ry` | ellipse |
| `offset` | `of, by` (negative shrinks) | grow / shrink |
| `round` | `of, radius` | opening + closing: no corner sharper than `radius` |
| `close` | `of, radius` | closing: bridges gaps, rounds concave corners |
| `merge_islands` | `of, max_radius` | closing with growing radius until one component (§7.4) |
| `fill_holes` | `of` | holes removed |
| `union` / `intersect` / `subtract` | `of: [a, b, …]` | boolean ops (min / max / max(a, −b) of SDFs) |
| `smooth_union` | `of: [a, b], k` | metaball melt, polynomial smooth-min with blend `k` |
| `blur` | `of, radius` | Gaussian blur of the mask + threshold: soft blob |
| `displace` | `of, amplitude, scale, octaves, seed, sides` | fBm noise added to the SDF (torn, wobble); `sides` = `all` / `top` / `bottom` / `top_bottom` / `left_right` |
| `drips` | `of, count, spread, width_min, width_max, length_min, length_max, bulb, drops, seed` | drip stems + drops hanging below the lower edge of `of` (§7.6); also exposes `<name>.anchors` for colour sampling |
| `satellites` | `of, count, radius_min, radius_max, distance_min, distance_max, seed` | small discs around `of` |
| `band` | `of, inner, outer` | ring between two offsets (for rims and halftone areas) |

Each shape may set `"sharp": true` to trace it with straight segments (torn edges) instead of smooth Béziers.

### 4.2 Layers: what gets drawn, back to front

`layers` is an ordered list. Every layer has a `type`, optional `id`, optional `when`
(an expression; the layer is skipped when false) and optional `opacity`.

| type | Fields | Draws |
|---|---|---|
| `fill` | `shape`, `paint` | the shape filled |
| `stroke` | `shape`, `width`, `paint`, `align` (`center` / `inside` / `outside`) | outline of the shape |
| `shadow` | `shape`, `dx`, `dy`, `blur`, `color` | blurred offset copy (SVG `feGaussianBlur`) |
| `image` | `clip` (shape name or null), `radius` | the source image, optionally clipped |
| `halftone` | `shape` (core), `band`, `pitch`, `angle`, `gamma`, `min_dot`, `spill`, `ink` (`image` or a paint) | dots shrinking towards the edge of `shape` (§7.7); with `ink: "image"` the dots clip the image |
| `asset` | `src` (`assets/x.svg`), `placement`, `size`, `color` | an SVG decoration, see below |
| `pattern` | `shape`, `src`, `tile`, `angle` | tiles an asset inside a shape (textures, confetti) |
| `text` | `text` (may contain `{title}`), `font`, `size`, `weight`, `color`, `align`, `anchor` | a title or caption |
| `cut` | `shape` | the cut line: `<path id="CutContour">`, see §8 |

`paint` is one of:

- a colour `"#rrggbb"` or `"$param"`;
- `{ "linear": { "angle": 135, "stops": [["#ffd23f", 0], ["#ff5e7e", 1]] } }`;
- `{ "radial": { "stops": [...] } }`;
- `{ "sample": "dominant" }` (most saturated of k = 4 k-means clusters of the image, NumPy only);
- `{ "sample": "edge", "at": "<drips shape>.anchors" }` (median colour just above each anchor; one colour per drip).

`asset.placement`:

- `corners`: four copies, rotated 0 / 90 / 180 / 270°, in the frame corners;
- `edges`: repeated along each edge, spaced `size` apart, stretched to fit exactly;
- `along`: repeated along the outline of a shape (`shape` field), oriented to the tangent (stitch marks, perforations, scallops);
- `anchor`: one copy at `x, y` (% of canvas), `size`, `rotate`;
- `nine_slice`: the asset is a frame drawn as 3 × 3 regions (`slice: [top, right, bottom, left]` in asset units) and stretched around the image.

`asset.color` recolours single-colour assets (`currentColor` in the SVG).

### 4.3 Layout

```json
"layout": {
  "padding": "$padding",
  "padding_bottom_extra": 0,
  "title_band": { "when": "$title_position == 'bottom'", "size": "$title_size * 1.6" },
  "background": { "paint": "$background", "when": "not $transparent", "radius": "$frame_radius" }
}
```

The canvas = bbox of all shapes used by visible layers + padding + title band (+ bleed at export).
The image keeps its native pixel size and position inside the canvas.

### 4.4 Example (abridged)

```json
{
  "format": "pod-template/1",
  "id": "pod.shape.melting-drip",
  "name": "Melting drip",
  "version": "1.0.0",
  "license": "MIT",
  "category": "shape",
  "works_on": ["alpha", "opaque"],
  "print": { "cut": true, "default_bleed_mm": 2, "min_feature_mm": 2 },
  "params": [
    { "key": "drip_count", "type": "int", "default": 7, "min": 1, "max": 40, "label": "Drips", "group": "Drips" },
    { "key": "drip_length_max", "type": "number", "default": 28, "min": 2, "max": 80, "label": "Longest drip", "group": "Drips" },
    { "key": "melt", "type": "number", "default": 2.5, "min": 0, "max": 10, "label": "Melt", "group": "Drips" },
    { "key": "drip_color", "type": "choice", "default": "sample", "options": [
      { "value": "sample", "label": "From the image" }, { "value": "solid", "label": "One colour" } ], "group": "Colour" },
    { "key": "solid_color", "type": "color", "default": "#e8336d", "show_if": { "key": "drip_color", "equals": "solid" }, "group": "Colour" },
    { "key": "border", "type": "number", "default": 3, "min": 0, "max": 20, "label": "Sticker border", "group": "Sticker" },
    { "key": "seed", "type": "seed", "default": 1, "label": "Variation" }
  ],
  "shapes": {
    "drops":  { "op": "drips", "of": "silhouette", "count": "$drip_count", "spread": 80,
                "width_min": 2, "width_max": 5, "length_min": 6, "length_max": "$drip_length_max",
                "bulb": 1.25, "drops": true, "seed": "$seed" },
    "melted": { "op": "smooth_union", "of": ["silhouette", "drops"], "k": "$melt" },
    "piece":  { "op": "round", "of": { "op": "offset", "of": "melted", "by": "$border" }, "radius": 1 }
  },
  "layers": [
    { "type": "shadow", "shape": "piece", "dx": 0.8, "dy": 1.2, "blur": 1.5, "color": "#000000", "opacity": 0.3 },
    { "type": "fill", "shape": "piece", "paint": "#ffffff", "when": "$border > 0" },
    { "type": "fill", "shape": "melted", "paint": { "sample": "edge", "at": "drops.anchors" },
      "when": "$drip_color == 'sample'" },
    { "type": "fill", "shape": "melted", "paint": "$solid_color", "when": "$drip_color == 'solid'" },
    { "type": "image", "clip": "melted" },
    { "type": "cut", "shape": "piece" }
  ]
}
```

Shapes may be nested inline, as in `piece` above. Switching paint by a choice uses `when`
on alternative layers. Keys starting with `_` are comments and ignored by the validator.

## 5. Engine: modules

```
app/packages/
  __init__.py
  schema.py      # manifest + params + shapes + layers validation (pure Python, clear error messages with JSON paths)
  expr.py        # safe expression evaluator (§3.1)
  store.py       # import / list / load / delete packages on disk, zip safety (§9)
  geometry.py    # SDF mask engine and every shape op (§7)
  compose.py     # layout + layers -> SVG string, shared by preview and export
  svgsafe.py     # SVG asset sanitiser (§9)
packages/<id>/           # source folders of the bundled packages (Part C), one per package
scripts/build_packages.py  # zips packages/<id>/ into app/bundled_packages/<id>-<version>.podtpl (reproducible: sorted entries, fixed timestamps)
app/bundled_packages/    # the built .podtpl files that ship in the Docker image (CI checks they match packages/)
```

Public API used by the routes:

```python
def load(package_id: str) -> Package                      # cached, validated
def list_packages() -> list[PackageInfo]
def import_zip(data: bytes, *, replace: bool) -> PackageInfo   # raises PackageError with a readable message
def resolve_values(pkg: Package, values: Mapping) -> dict     # defaults + coercion + range clamp
def compose(pkg, img, values, *, href, title, px_per_mm=None, layers="both", bleed_mm=0.0) -> ComposeResult
# ComposeResult(svg: str, width: float, height: float, warnings: list[str])
```

`render.export()` keeps its signature and works on the `ComposeResult` SVG.

## 6. Every template is a package (no hard-coded templates)

There is **one** way templates exist in the app: as installed packages. The packages that
come with the app (Part C) are ordinary `.podtpl` files bundled in the image; they are
installed, updated and removed through exactly the same code and UI as any uploaded package.
`DEFAULT_TEMPLATES` and the hand-written template form go away.

### 6.1 Storage and data model

- Installed packages: `data/packages/<id>/<version>/` (extracted and validated), with a table
  `template_packages(id TEXT PRIMARY KEY, version TEXT, name TEXT, source TEXT CHECK (source IN ('bundled','uploaded')), installed_at, manifest_sha256)`.
- `Template` (a saved, named template the user picks) becomes a **preset of a package**:
  add `package_id` (FK to `template_packages.id`, not null after migration) and keep
  `params_json` as the preset values. Values for params a newer package version no longer has
  are dropped; new params take their defaults.
- On install, every `presets` entry of the package becomes a `Template` row (name made unique
  with a suffix if needed).

### 6.2 Bundled packages: install, update, remove

On startup, for each file in `app/bundled_packages/`, using the same `import_zip()` as uploads:

- not installed and not removed by the user → install it with its presets;
- installed with a lower version → update it (same rules as an uploaded update, presets kept);
- installed with the same or higher version (e.g. the user uploaded a newer one) → leave it;
- removed by the user → don't reinstall. Removal is remembered in `app_meta`
  (`key TEXT PRIMARY KEY, value TEXT`; reuse the table if `app/db.py` already has one) under
  `removed_bundled_packages`. Admin › Templates offers "Restore bundled packages", which clears
  the list and installs them again.

### 6.3 Migration of today's templates

- The renderer that exists today (`render.compose_svg` and `DEFAULT_PARAMS`) is re-expressed as
  **one** bundled package, `pod.classic.frame`, whose `params` cover every legacy parameter
  (padding, extra bottom space, background / transparent, border, frame and image radius,
  outline none / rect / contour, outline width / gap / colour, cut line, title text / position /
  align / font / weight / size / colour) with the same names and defaults.
- The four current templates ("Clean white border", "Rounded card with title", "Die-cut sticker",
  "Polaroid") become the `presets` of that package.
- One-time startup migration (marker in `app_meta`): every existing `Template` row is assigned
  `package_id = "pod.classic.frame"` and keeps its `params_json` as preset values, so the user's
  own saved templates (including edited and duplicated ones) carry over without manual work.
- Output must stay pixel-equivalent: for every legacy test case and the four presets, the PNG
  rendered via the package differs from the PNG of the old renderer in < 1 % of pixels by more
  than 8/255. Copy the old renderer into a new test helper `tests/legacy_render.py` as the
  reference, and remove it from `app/`.
- Images already saved as renders are SVG files and are not affected.

## 7. Engine: geometry (implement in `geometry.py`)

### 7.1 Base mask

Work on the preview (≤ 1600 px), downscaled to `MASK_MAX = 1200` px on the long side
(`Resampling.BOX`, then threshold). Engine-level choice `shape_source`, shown for every
package that uses `silhouette`:

| Value | Behaviour |
|---|---|
| `auto` (default) | `alpha` if ≥ 0.5 % of pixels are transparent, else `rect` |
| `alpha` | alpha > 24 / 255 |
| `rect` | the image rectangle |
| `remove_bg` | background colour = median of a 2 % border ring; flood-fill from the border over pixels with CIE76 ΔE < 12 (sRGB → Lab in NumPy); foreground = the rest. Falls back to `rect` (with a warning) if the foreground is < 5 % or > 98 % of the area |

Then remove specks below 0.15 % of the area, fill holes, and pad the mask by the
maximum growth any shape in the package can reach (the evaluator computes an upper
bound from the op parameters) + 4 px.

### 7.2 SDF

`sdf(mask) = edt(~mask) − edt(mask)` (negative inside), exact Euclidean distance transform.
Every op works on SDFs and thresholds at 0 only when tracing: offset = `sdf − r`,
union = `min`, intersect = `max`, subtract = `max(a, −b)`, closing = grow then shrink,
opening = shrink then grow, smooth union `smin(a, b, k) = min(a, b) − h² k / 4`,
`h = max(k − |a − b|, 0) / k`. After a threshold, re-compute the SDF before the next distance-based op.

### 7.3 Noise

All randomness from `np.random.default_rng(seed)`, so preview == export and renders are
reproducible. `value_noise_2d` (random grid upsampled with `Resampling.BICUBIC`, normalised
to [−1, 1]) and `fbm_2d` (≤ 6 octaves, gain 0.5, lacunarity 2). `displace.sides` multiplies
the noise by a smooth weight (1 near the chosen sides, 0 elsewhere) so other edges stay straight.

### 7.4 merge_islands

Closing with radius `r = 0.5 × min gap`, increasing in 1 % steps up to `max_radius`, until
one connected component (`label`). If still split: keep the components and add the warning
"Pieces will be cut separately".

### 7.5 Tracing to SVG

`outline.trace()` + `outline.smooth_path()` for smooth shapes; new `outline.polygon_path()`
(`M … L … Z`, RDP tolerance 0.5 px) for `sharp` shapes. Coordinates in image px with 2 decimals.

### 7.6 drips

1. `bottom[x]` = lowest foreground row per column of `of`;
2. anchors where the lower outline's slope `|bottom[x+δ] − bottom[x−δ]| / 2δ < 0.6` (δ = 1 % of width), inside `spread` % of the silhouette width around its centre;
3. `count` anchors by seeded Poisson-disc sampling, minimum spacing `1.6 × width_max` (fewer if they don't fit: no error);
4. per drip: width `w ∈ [width_min, width_max]`, length `L = length_min + (length_max − length_min) × rng.random() ** 1.8` (more short drips); stem from `bottom[x] − w` to `bottom[x] + L`, width `0.75 w`, ending in a disc of radius `w / 2 × bulb`; with `drops`, 0–2 small discs below some drips;
5. the result is the union of all drips (combine with the body via `smooth_union` in the package).

### 7.7 halftone

1. `d` = SDF of `shape`; solid core = `d ≤ −band`;
2. square grid, pitch `pitch`, rotated by `angle`; keep points with `−band < d ≤ spill`;
3. radius `r = pitch × 0.575 × clamp(−d / band, 0, 1) ** gamma` (0.575 makes neighbouring dots overlap into the core); drop `r < min_dot`;
4. cap at `HALFTONE_MAX_DOTS = 25_000` by raising the pitch, with a warning;
5. `ink: "image"`: one `<clipPath>` = core path + `<circle>`s, applied to the `<image>`; otherwise a filled `<g>` of circles.

### 7.8 Performance and caching

- Cache the SDF of `silhouette` per `(image_id, stored_filename, shape_source)` and each shape per
  `(package id, version, its resolved op params)` with `functools.lru_cache` (as `imaging.contour_path` does).
- Budget: < 400 ms to compose any bundled package on a 1600 px preview on one core; halftone SVG ≤ 3 MB.
- No per-pixel Python loops; vectorise with NumPy.

### 7.9 Dependency for the distance transform

Use `scipy` (BSD-3-Clause; approved by the maintainer) for `ndimage.distance_transform_edt`,
`label`, `binary_fill_holes` and `gaussian_filter`. Pin the exact latest stable version in
`requirements.txt` like the other packages and add it to `THIRD_PARTY_NOTICES.md`.

## 8. Print production rules (engine)

The export knows `width_mm` and `dpi`; pass `px_per_mm` into `compose()` (first layout pass
to get the canvas width, then compose again).

1. **Bleed** (export field `bleed_mm`, default = `print.default_bleed_mm` when the package cuts, else 0): every `fill` layer whose shape touches the cut shape is extended by `bleed_mm` beyond the cut (offset of its shape); the cut line stays on the unextended shape; the canvas grows accordingly.
2. **Layers** (export field `layers`): `print` (no cut line), `cut` (only `CutContour`), `both` (default for SVG / PDF). PNG defaults to `print`.
3. **Cut line**: `<path id="CutContour" fill="none" stroke="#ff00ff" stroke-width="0.25pt equivalent">` (spot colour name expected by Roland VersaWorks, Mimaki RasterLink, Summa). One per cut component.
4. **Warnings** (never block the export; shown on the apply page and in `/api/preview` as the `X-Template-Warnings` JSON header), checked when `px_per_mm` is known:
   - concave / convex radius of the cut shape below 1 mm (blade),
   - any part of the cut shape narrower than `print.min_feature_mm`, gaps between cut parts below 1 mm,
   - image content closer than 1 mm to the cut line (safe area),
   - halftone dots smaller than 0.3 mm diameter,
   - more than one cut component.
5. Colour stays sRGB; DPI handling stays as today (default 300, embedded in PNG).

## 9. Import safety

Packages may come from anywhere (including Codex output and third parties), so treat them as untrusted:

- zip: max 10 MB compressed, 30 MB uncompressed, ≤ 200 entries; reject absolute paths, `..`, symlinks, duplicate names (zip-slip); only the files of §2;
- `template.json` ≤ 256 KB, JSON only, validated fully before anything is written; caps: ≤ 60 params, ≤ 40 shapes, ≤ 30 layers, expression length ≤ 200 chars, op counts (`drips.count` ≤ 40, `satellites.count` ≤ 24, halftone dot cap);
- SVG assets ≤ 1 MB each, parsed with `defusedxml` (already present via CairoSVG; declare it in `requirements.txt` and `THIRD_PARTY_NOTICES.md`, PSF-2.0), then re-serialised from an **allow-list**: elements `svg g path rect circle ellipse line polyline polygon defs linearGradient radialGradient stop clipPath mask use symbol title desc`; attributes for geometry, transforms, fill / stroke / opacity, gradient stops, `id`, `viewBox`; `href` only to local `#id`. Drop `script`, `foreignObject`, `style` elements, event attributes, external or `data:` references, `image`;
- `preview.png`: opened with Pillow, re-encoded, max 600 × 600;
- only admins can import or delete packages (`admin_user` dependency); imports are logged.

## 10. Part C: the packages to author

Each is a source folder `packages/<id>/` built into `app/bundled_packages/<id>-<version>.podtpl`
by `scripts/build_packages.py`, with `template.json`, `preview.png`
(rendered by the new script `scripts/render_previews.py`, which you write, from a synthetic test image, so it is
reproducible), `LICENSE` (MIT, copyright as in the repo `LICENSE`) and only original assets.

### 10.1 The classic frame (`pod.classic.frame`, `category: frame`)

Today's renderer as a package (§6.3): all legacy params, and the four current templates as its
presets ("Clean white border", "Rounded card with title", "Die-cut sticker", "Polaroid"). This
proves the format covers today's borders and frames; future border templates are written the same way.

### 10.2 New shape-changing packages

**1. `pod.sticker.die-cut-pro`: Die-cut sticker pro.** `silhouette → offset(border) → merge_islands → round(min_radius)`;
optional second rim (`band`), shadow, white or coloured base, `cut` on the outer shape.
Params: border (4 %), rim width (0) and colour, base colour, bridge (3 %), corner radius (1 mm), shadow on/off.
Presets: "White border", "Thick white + black rim", "Kiss-cut minimal".

**2. `pod.shape.melting-drip`: Melting drip.** `drips` below the silhouette, `smooth_union` with it (melt),
drip colour sampled per drip or solid, optional gloss highlight (`stroke` inside each drip at 25 % white),
optional sticker border and cut line. Must also look good on opaque photos (drips from the bottom edge,
colours sampled from the bottom rows). Presets: "Drip sticker", "Drip print (no cut)".

**3. `pod.shape.torn-paper`: Torn paper.** `displace` (amplitude 1.6 %, scale 3 %, 4 octaves, `sharp: true`)
of the image rectangle or of the sticker offset; a lighter fibre rim (second displaced shape 0.6 % larger, other seed,
`#f4f1ea`); shadow; image clipped by the torn shape for photos. `sides` param for "ripped strip" looks.
Presets: "Torn photo", "Torn sticker", "Ripped strip (top and bottom)".

**4. `pod.shape.liquid-blob`: Liquid blob.** `offset(8 %) → blur(6 %) → displace(wobble 3 %, scale 25 %, 2 octaves)`,
plus `satellites` merged by `smooth_union` (splash) or separate (dots). Mode `behind` (subject pops out over the blob,
default for cut-outs) or `clip` (photo becomes blob-shaped, default for photos), via `when` on `has_alpha`.
Fill: solid, gradient (two colours + angle) or `sample: dominant`. Presets: "Sunset splash", "Mono blob", "Photo blob".

**5. `pod.effect.halftone-dissolve`: Halftone dissolve.** `halftone` layer on the silhouette: solid core, dots
shrink to the outline (band 12 %, pitch 1.6 %, 45°, gamma 0.8), `ink: image` (dots reveal the image) or a solid ink,
optional spill outside the outline. No cut line by default (meant for apparel; DTF / screen print friendly, all dots opaque).
Presets: "Soft dissolve", "Coarse retro", "Spray spill".

## 11. UI

- **Admin › Templates**: gallery of installed packages (preview, name, version, category, licence,
  "bundled" or "uploaded" badge), "Import package" (file upload; also used to update: a higher
  version replaces the installed one, same or lower needs the `replace` checkbox), "Remove package"
  (lists the presets that use it and removes them with it after confirmation; images rendered with it
  are not touched), "Download package" (the installed `.podtpl`, so packages can be moved between
  installs), "Restore bundled packages", and per package its presets. Template edit page: form **generated
  from `params`** (groups as `<details>`, `show_if` handled in `app.js` with the `hidden` attribute;
  the form still submits without JS), live preview, "Shuffle" button for `seed` params.
- **Apply page**: template picker grouped by category, the generated form, warnings list,
  export fields `bleed_mm` and `layers`.
- Vanilla JS and existing CSS only.

## 12. Licences (hard constraints)

- The project is MIT. New dependencies: permissive (MIT, BSD, Apache-2.0, ISC, PSF) or unmodified LGPL; list each in `THIRD_PARTY_NOTICES.md`; `tests/test_licenses.py` must pass. Allowed additions: `scipy` (approved, see §7.9) and an explicit `defusedxml`. No OpenCV, scikit-image, shapely, jsonschema is fine only if you need it (MIT) but prefer hand-written validation.
- Write all algorithms from scratch (EDT, smooth-min, value noise, Poisson-disc, Catmull-Rom, RDP are textbook). Do not port code from GPL projects (potrace, Inkscape, GIMP, ImageMagick).
- Package assets: only original work, no fonts embedded in packages (fonts come from the system list `config.FONTS`).

## 13. Tests

Branch coverage stays ≥ 90 %. Synthetic masks and images only; bundled packages are the fixtures.

- **Schema**: every bundled package validates and `app/bundled_packages/` matches a fresh `scripts/build_packages.py` run; each rule in §2–§4 and §9 has a failing example with a readable error and JSON path (unknown op, cycle, bad colour, param out of range, unknown `$ref`, licence not allowed, bad id, too many layers).
- **Expressions**: arithmetic and conditionals work; `__import__`, attribute access, calls other than the allowed functions, subscripts, lambdas, huge exponents are rejected.
- **Zip safety**: zip-slip path, symlink, oversize entry, too many files, extra file types, non-UTF-8 JSON are rejected; nothing is written to `data/packages` on failure.
- **SVG sanitiser**: `<script>`, `onload=`, `<foreignObject>`, external `href`, `data:` URIs and `<style>` are removed; allowed geometry survives.
- **Geometry**: offset of a disc r = 100 by ±20 → area within 2 % of π(120)² / π(80)²; closing merges two discs 10 px apart with r = 8, not with r = 3; smooth union ≥ union; `displace` stays within amplitude (Hausdorff) and `sides=top` keeps the bottom straight (± 1 px); drips count, lengths within bounds, sampled colours come from the image; halftone radii decrease towards the edge and the dot cap triggers its warning; traced polygons closed and non-self-intersecting.
- **Determinism**: same values + seed → identical SVG; different seed → different shape; preview and export geometry match after scaling.
- **Rendering**: every bundled package × {transparent PNG, opaque JPEG, SVG input}: SVG parses, CairoSVG renders PNG and PDF; shapes that grow (sticker, drip, blob) put opaque pixels outside the image rectangle.
- **Migration**: existing `Template` rows (including edited copies) are moved to `pod.classic.frame` and render within the tolerance of §6.3 compared with `tests/legacy_render.py`; the migration runs once.
- **Bundled lifecycle**: fresh install installs all bundled packages; a higher bundled version updates an installed one and keeps presets; a removed bundled package is not reinstalled on restart; "Restore" brings it back; an uploaded newer version is not downgraded by the bundled one.
- **Print**: `layers=print` PNG has no `#ff00ff` pixels; `layers=cut` SVG has only `CutContour` paths; bleed grows the canvas by `2 × bleed_mm × px_per_mm` (± 1 px); blade-radius and min-feature warnings appear when expected.
- **App**: admin import → presets appear; non-admin import is 403; `/api/preview` works for every package and returns valid JSON in `X-Template-Warnings`; deleting a package used by presets is refused; remove → re-import works; download returns a `.podtpl` that imports cleanly elsewhere.
- **Performance** (`@pytest.mark.slow`, skipped by default): each bundled package composes in < 400 ms on a 1600 px preview.

## 14. Definition of done

- `pre-commit run --all-files` and `pytest` pass, branch coverage ≥ 90 %.
- No template is hard-coded in `app/` any more: `pod.classic.frame` (with the four current templates as presets) and the five new packages are bundled `.podtpl` files, installed on fresh and existing installs, and can be updated and removed in the UI like uploaded ones.
- Existing saved templates are migrated and render unchanged (within tolerance).
- A third-party `.podtpl` can be imported from the admin UI and used without restarting the app.
- `docs/template-packages.md` documents the format for package authors (the contract from §2–§4 with one full example per layer type); `README.md` links it; `THIRD_PARTY_NOTICES.md` updated.
- Conventional Commits on `feature/template-packages`, suggested order: (1) schema + expr, (2) store + sanitiser, (3) geometry core, (4) shape ops, (5) compose + print rules, (6) data model, bundled lifecycle + migration, (7) UI, (8) `pod.classic.frame`, (9) new packages + previews, (10) docs. No manual version bump, no PR.

## 15. After this task

Additional packages are authored later with the reusable prompt
`docs/codex/new-template-package.md`, which only adds a package folder and never touches `app/`.
Keep `docs/template-packages.md` complete enough that a package author needs nothing else.
