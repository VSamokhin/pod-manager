# Codex task: shape-changing print templates

> Paste this whole file into Codex as the task. It is self-contained: it describes the
> codebase, the five templates to build, the algorithms, the parameters, print
> production rules, tests and constraints.

## 0. Your role and the goal

You are working in the `pod-manager` repository: a self-hosted web app for a
print-on-demand (POD) business. Users upload artworks and photos and apply
**templates** (borders, outlines, titles, sticker contours) before exporting
print-ready PNG / PDF / SVG files.

The current templates only add things *around* a rectangle or a simple traced
silhouette. Build a **shape engine** that changes the outline of the image itself
and five built-in templates on top of it:

1. **Die-cut Sticker Pro**: offset contour with blade-safe corners, merged islands, layered rims, drop shadow, separate cut path and bleed.
2. **Melting Drip**: the lower edge of the artwork melts into paint drips.
3. **Torn Paper**: the image (or its sticker base) gets a torn, deckled paper edge.
4. **Liquid Blob**: an organic blob behind (or around) the subject, with satellite splashes.
5. **Halftone Dissolve**: the image edge dissolves into halftone dots that follow its outline.

Every template must work on **both** kinds of input:

- *cut-out art* (PNG/WebP with transparency, SVG): the shape follows the alpha silhouette;
- *opaque photos* (JPEG etc.): the shape starts from the image rectangle (optionally
  rounded or inset) or from an automatic background removal, so a plain photo also
  gets a new outline.

Do the work on a branch named `feature/shape-templates`. Do not open a pull request.

## 1. The codebase you build on (read these first)

| File | What it does |
|---|---|
| `app/render.py` | `DEFAULT_PARAMS`, `NUMERIC` / `BOOLEAN` / `CHOICES`, `normalize()`, `compose_svg(img, params, href, title) -> (svg, w, h)`, `with_physical_size()`, `export(svg, w, h, fmt, width_mm, dpi)`. All lengths are **% of the image's shorter side** (`u = min(W, H) / 100`). |
| `app/imaging.py` | Ingest, previews (`PREVIEW_SIZE = 1600` webp in `config.PREVIEWS_DIR`), `_alpha_mask()`, `contour_path()` (dilate with PIL filters, fill holes, trace). `lru_cache` keyed by `(image_id, stored_filename, …)`. |
| `app/outline.py` | Own MIT bitmap tracer: `trace(mask) -> list[np.ndarray]` (crack edges, loops, RDP, densify) and `smooth_path(poly, fmt)` (closed Catmull-Rom → cubic Béziers). Reuse it. |
| `app/routes/images.py` | `/images/{id}/apply` page, `POST /api/preview` (SVG preview using the preview webp), `POST /images/{id}/export` (embeds the original as a data URI, calls `render.export`), "save as new image". `_params_from_form()` iterates `render.DEFAULT_PARAMS`. |
| `app/templates/_template_fields.html` | Jinja macros `num()` / `color()` and the template form (`<details>` groups). Shared by the apply page and the admin template editor. |
| `app/static/app.js` | Vanilla JS, live preview via `fetch("/api/preview")`. No npm, no build step, no frameworks. |
| `app/auth.py` | `DEFAULT_TEMPLATES` dict and `seed()`. Templates are only seeded when the table is empty. |
| `app/db.py` | `Template(name, description, params_json)`. |
| `tests/test_render.py`, `tests/test_app.py` | Existing tests; follow their style. |
| `tests/test_licenses.py`, `THIRD_PARTY_NOTICES.md` | Licence gate (see §9). |
| `CONTRIBUTING.md`, `.pre-commit-config.yaml`, `pyproject.toml` | ruff, mypy, bandit, codespell, branch coverage ≥ 90 %. |

Stack: Python 3.15, FastAPI, Jinja2 server-rendered pages, SQLAlchemy + SQLite,
Pillow, CairoSVG (renders SVG → PNG/PDF; it must render everything you emit),
NumPy. Docker image, one container.

**Backward compatibility is mandatory.** Existing saved templates (stored params JSON)
must render exactly as before. New behaviour only switches on through new params
whose defaults reproduce today's output (`shape_style = "none"`).

## 2. Architecture

Add one module and keep `render.py` the composer:

```
app/shapes.py        # NEW: mask pipeline, signed distance fields, noise, the five shape generators
app/outline.py       # extend: polygon_path() (straight segments, for torn edges), path_area helpers
app/imaging.py       # move/rename _alpha_mask into shapes or keep and call it; contour_path stays for old mode
app/render.py        # new params, normalize(), compose layers for shape_style, bleed + cut layers in export
app/auth.py          # five new DEFAULT_TEMPLATES + "add missing built-ins once" migration
app/templates/_template_fields.html, app/static/app.js   # "Shape" field group
tests/test_shapes.py # NEW
```

### 2.1 Data flow

```
preview webp (≤1600 px) ──► base mask (bool, working res) ──► signed distance field (SDF)
                                                                │
              style generator (sticker | drip | torn | blob | halftone)
                                                                │
                       ShapeResult (vector paths in IMAGE px coordinates)
                                                                │
           render.compose_svg() places layers ──► SVG ──► export (PNG / PDF / SVG, mm, dpi, bleed)
```

The mask is computed from the **preview** (fast, already on disk) and the result is
vector, so the same shape is valid at the full export resolution. Output paths are in
the source image's pixel coordinate system (like `contour_path()` today: divide by the
mask scale `k = mask_width / image_width`).

### 2.2 Public API of `app/shapes.py`

```python
@dataclass(frozen=True)
class ShapeResult:
    outer: str            # SVG path d of the final piece outline (cut shape), image px coords
    image_clip: str       # path d to clip the image with ("" = do not clip)
    fills: list[Layer]    # extra filled layers, back to front (blob, drips, rims, shadow …)
    overlays: list[Layer] # layers drawn above the image (gloss highlights, spill dots)
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 of everything, image px; may be < 0 or > W/H
    warnings: list[str]   # human-readable production warnings (see §7)

@dataclass(frozen=True)
class Layer:
    d: str                # path data (or "" when `circles` is used)
    fill: str             # "#rrggbb", "url(#id)" or "image" (= clip the image with this shape)
    opacity: float = 1.0
    circles: np.ndarray | None = None   # (n, 3) x, y, r for dot layers (halftone)
    blur: float = 0.0     # px; implemented with an SVG feGaussianBlur filter (CairoSVG supports it)

def build_shape(image_id: int, cache_key: str, width: int, height: int, params: Mapping) -> ShapeResult
```

`build_shape` is memoised (`functools.lru_cache(maxsize=64)` on a hashable, rounded
tuple of only the shape-relevant params, the same pattern as `imaging.contour_path`).
`cache_key` is `stored_filename`, so a changed source file invalidates it.

`render.compose_svg()` computes the canvas from `ShapeResult.bbox` (the shape can grow
beyond the image rectangle: drips, blobs, offsets), then adds `padding`, border and
title exactly as today.

## 3. Shared algorithms (implement once in `shapes.py`)

All of this runs on a boolean mask at a working resolution of
`SHAPE_MASK_MAX = 1200` px on the long side (constant, downscale the preview with
`Resampling.BOX` then threshold). Convert every %-of-shorter-side length to mask px:
`px = value * min(W, H) / 100 * k`.

### 3.1 Base mask (`shape_source`)

| Value | Behaviour |
|---|---|
| `auto` (default) | `alpha` if the preview has a meaningful alpha channel (≥ 0.5 % transparent pixels), else `rect`. |
| `alpha` | alpha > `shape_alpha_threshold` (default 24 of 255, like `_alpha_mask`). |
| `rect` | full rectangle, inset by `shape_rect_inset` %, corners rounded by `image_radius`. |
| `remove_bg` | simple, deterministic background removal for product shots on a plain backdrop: estimate the background colour as the median of a 2 % border ring; flood-fill from the border every pixel whose colour distance (CIE76 ΔE on Lab from Pillow `ImageCms`-free sRGB→Lab conversion in NumPy) is < `shape_bg_tolerance` (default 12); foreground = not flooded. Fall back to `rect` when the foreground is < 5 % or > 98 % of the area, and add a warning. |

Then clean the mask, in this order:

1. remove specks: connected components (implement with `scipy.ndimage.label`) smaller than `shape_min_island` % of the image area (default 0.15);
2. fill holes (`scipy.ndimage.binary_fill_holes`) unless the style needs holes (none of the five do for the outer cut);
3. pad by the maximum possible growth of the style (offset + noise amplitude + drip length + bleed margin) + 4 px, so nothing touches the border.

### 3.2 Signed distance field

`sdf(mask) = edt(~mask) - edt(mask)` with `scipy.ndimage.distance_transform_edt`
(exact Euclidean). Negative inside, positive outside, in mask px.
Every geometric operation is a threshold on an SDF, which guarantees closed,
non-self-intersecting outlines at any parameter value:

- **offset by r** (grow / shrink): `sdf <= r` (negative r shrinks);
- **morphological closing with radius c** (rounds concave corners, bridges gaps):
  `m1 = sdf <= c; m2 = sdf(m1) <= -c`; then use `m2` (grow c, shrink c);
- **opening with radius c** (rounds convex corners, removes thin spikes): shrink then grow;
- **smooth union** of two shapes A, B with blend radius k (metaball melt):
  polynomial smooth-min `smin(a, b, k) = min(a, b) - h² k / 4`, `h = max(k - |a - b|, 0) / k`, applied element-wise to the two SDFs.

Optionally (if `scipy` is refused, see §9) implement the exact EDT in NumPy with the
Felzenszwalb–Huttenlocher 1D lower-envelope algorithm applied per row then per column.

### 3.3 Noise (deterministic)

All randomness comes from `np.random.default_rng(shape_seed)` (integer param, default
`1`), so a template renders identically every time and preview == export.

- `value_noise_2d(shape, scale_px, rng)`: random grid at `ceil(size / scale_px) + 2`, upsample with Pillow `Resampling.BICUBIC`, normalise to [-1, 1];
- `fbm_2d(…, octaves, gain=0.5, lacunarity=2)`: sum of octaves, clamp octaves to ≤ 6;
- `periodic_noise_1d(n, freq, rng)`: sum of a few random-phase sines along a closed loop, for edge displacement that closes seamlessly.

### 3.4 Tracing and SVG path output

- smooth shapes: `outline.trace(mask, min_area, tolerance)` + `outline.smooth_path()` (as today);
- sharp shapes (torn edges): new `outline.polygon_path(poly, fmt)` that emits `M … L … Z` without smoothing, with RDP `tolerance` 0.5 px so the jaggies survive;
- emit coordinates with 2 decimals, in image px (`(p - pad) / k`);
- several islands → one `d` with several subpaths, `fill-rule="nonzero"`.

## 4. The five templates

Common params live in §6. Each style below lists its own params, its algorithm and
its SVG layering (back to front). The **piece outline** (`ShapeResult.outer`) is what
gets cut and what the cut line, shadow and bleed follow.

### 4.1 Die-cut Sticker Pro (`shape_style = "sticker"`)

A real-world die-cut sticker: white (or coloured) border that follows the art, corners
a cutting blade can follow, islands merged into one piece, optional second rim.

Algorithm:
1. base mask (§3.1) → SDF;
2. `piece = sdf <= sticker_offset` (border width, default 4 %);
3. merge islands into one piece: closing with radius `sticker_bridge` (default 3 %); if
   still > 1 component, increase the radius in steps of 1 % up to 12 %; if still split,
   keep components and add a warning "pieces will be cut separately";
4. blade-safe corners: opening + closing with radius `sticker_min_radius` (default 1 %,
   see §7 for the mm check) so no concave or convex corner is sharper than the blade allows;
5. optional second rim: `rim = sdf(piece) <= sticker_rim_width` (default 0 = off), its own colour;
6. optional drop shadow: the outer outline offset by (`shadow_dx`, `shadow_dy`), filled
   `shadow_color` at `shadow_opacity`, blurred by `shadow_blur`.

Layers: shadow → rim → piece (fill `sticker_color`, default white) → image (not clipped) → cut line.

### 4.2 Melting Drip (`shape_style = "drip"`)

The artwork looks like it melts: paint runs down from the lower edge and ends in
round drops. This is the "melts into the outline and changes its shape" effect.

Algorithm (mask px, y grows downward):
1. base mask → for every column x the lowest foreground row `bottom[x]` (or −1);
2. candidate anchors: columns where the outward normal of the lower silhouette points
   down, i.e. the local slope `|bottom[x+δ] - bottom[x-δ]| / 2δ < 0.6` (δ = 1 % of width);
3. pick `drip_count` anchors (default 7, 1–40) by seeded Poisson-disc sampling along x
   with minimum spacing `1.6 * drip_width_max`; respect `drip_spread` (0–100 % of the
   silhouette width centred on its centre);
4. per drip, with rng: width `w ∈ [drip_width_min, drip_width_max]` (default 2–5 %),
   length `L ∈ [drip_length_min, drip_length_max]` (default 6–28 %) with a skew towards
   short drips (`L = min + (max - min) * rng.random() ** 1.8`);
   draw into a separate drip mask: a vertical stem rectangle from `bottom[x] - w` to
   `bottom[x] + L` with width `w * 0.75`, and a circle of radius `w / 2 * drip_bulb`
   (default 1.25) at the bottom (teardrop end); add 0–2 tiny satellite drops below some
   drips when `drip_drops` is on;
5. **melt join**: `final = smooth_union(sdf(base), sdf(drips), k = drip_melt)` (default 2.5 %),
   then threshold at 0. This creates the fillet where the paint leaves the body;
6. `drip_color` mode:
   - `sample` (default): for each drip, the median RGB of the opaque image pixels in a
     `w × w` window just above its anchor (from the preview); each drip becomes its own
     layer with that colour, plus the shared melt fillet in the colour of the nearest drip,
   - `solid`: one colour `drip_solid_color`;
7. optional gloss: a thin highlight inside each stem (offset −0.3·w, 25 % white, 0.6 opacity)
   when `drip_gloss` is on;
8. optional sticker border around the final shape (`sticker_offset` > 0 reuses §4.1 steps 2 and 4).

Layers: shadow → sticker border (optional) → drips/fillet (filled) → image (clipped by
`final`, so pixels of the image that hang over the melt line stay inside) → gloss → cut line.

Opaque photos (`rect` source): drips hang from the bottom edge of the rectangle, the
colour is sampled from the bottom rows of the photo. This must look good too.

### 4.3 Torn Paper (`shape_style = "torn"`)

The image (photo or sticker base) looks torn out of paper: jagged irregular edge, a
lighter fibre band just outside it, slight shadow.

Algorithm:
1. base shape: `rect` / alpha / sticker offset (`torn_offset`, default 0 for photos, 3 % for cut-outs);
2. edge displacement in the SDF domain: `torn = sdf - torn_amplitude * fbm_2d(scale = torn_scale, octaves = torn_roughness)`,
   threshold at 0; defaults amplitude 1.6 %, scale 3 %, roughness 4 octaves. Displacing
   the SDF (not the polygon) can't produce self-intersections;
3. trace with `polygon_path` (sharp) for the torn edge;
4. fibre band: a second, slightly larger torn outline (`torn_fibre` px, default 0.6 %, a
   different seed offset) filled `torn_paper_color` (default `#f4f1ea`), showing as an
   uneven paper rim;
5. `torn_sides` (`all` | `top` | `bottom` | `top_bottom` | `left_right`): restrict the
   noise to the chosen sides by weighting the noise with a smooth mask of distance to the
   chosen edges (keeps the other edges straight; ideal for "ripped strip" designs).

Layers: shadow → fibre rim → paper (optional, `torn_paper_color`, for cut-outs) → image (clipped by the torn outline for photos) → cut line around the fibre rim.

### 4.4 Liquid Blob (`shape_style = "blob"`)

A smooth organic blob behind the subject, like a paint splash or a lava lamp shape;
the subject can pop out over its edge. For photos, the photo itself becomes blob-shaped.

Algorithm:
1. base mask → SDF; `core = sdf <= blob_grow` (default 8 %);
2. metaball smoothing: Gaussian-blur the core mask (sigma `blob_softness`, default 6 %)
   and threshold at 0.5 (removes all detail, merges everything into one soft body);
3. wobble: `sdf(core) - blob_wobble * fbm_2d(scale = 25 %, octaves = 2)` (default wobble 3 %);
4. satellites: `blob_satellites` (0–12, default 3) circles of radius 2–6 % placed at
   seeded positions just outside the body (distance 1–4 % from its edge), optionally
   merged with the body by `smooth_union` (`blob_connect` on = splash, off = separate dots);
5. `blob_mode`:
   - `behind` (default for cut-outs): blob is a filled layer, image on top, not clipped (pop-out);
   - `clip` (default for photos): the image is clipped by the blob outline;
6. fill: `blob_fill` = `solid` (`blob_color`) | `gradient` (linear, `blob_color` → `blob_color2`, `blob_angle` degrees, emitted as SVG `<linearGradient>` in `<defs>`) | `sampled` (dominant colour of the image: k-means with k = 4 on a 64 × 64 downscale, NumPy only, choose the most saturated cluster).

Layers: shadow → blob (+ satellites) → image (clipped in `clip` mode) → cut line around the blob ∪ image silhouette.

### 4.5 Halftone Dissolve (`shape_style = "halftone"`)

The image is solid in the middle and dissolves towards its outline into a halftone dot
pattern, dots shrinking to nothing at the edge. Retro, very popular for shirts and
works as a "fade" on screen print / DTF without semi-transparency (all dots are 100 % opaque).

Algorithm:
1. base mask → SDF (`d`, negative inside);
2. solid core: `core = d <= -halftone_band` (band default 12 % of the shorter side);
3. dot grid: square grid with pitch `halftone_pitch` (default 1.6 %), rotated by
   `halftone_angle` (default 45°); keep grid points with `-band < d(p) <= halftone_spill`
   (spill default 0: dots stay inside the silhouette; > 0 lets dots spray outside);
4. radius per dot: `t = clamp((-d(p)) / band, 0, 1)`, `r = pitch * 0.5 * 1.15 * t ** halftone_gamma`
   (gamma default 0.8; 1.15 makes neighbouring dots overlap and merge into the core);
   drop dots with `r < halftone_min_dot` (default 0.15 % → also checked in mm, §7);
5. cap the number of dots at `HALFTONE_MAX_DOTS = 25_000`; if exceeded, raise the pitch
   until it fits and add a warning;
6. `halftone_ink`: `image` (default: dots reveal the image, the clip path is core ∪ dots) or
   `solid` (dots in `halftone_color`, core still shows the image).

SVG: put core path + `<circle>` elements into one `<clipPath>` and clip the `<image>` with it
(CairoSVG renders the union of clip children). For `solid`, draw the circles as a filled `<g>`.

Layers: (optional sticker border around the dissolved shape) → image clipped by core ∪ dots → cut line.

## 5. Composition in `render.compose_svg`

- When `shape_style == "none"`, the current code path runs unchanged (byte-identical output for existing tests).
- Otherwise: call `shapes.build_shape(...)`, translate all layers by the image origin
  `(ix, iy)`; canvas size = shape bbox + padding + border + title band (+ bleed, §7).
  The old `outline_mode` is ignored when a shape style is active (document this in the UI).
- Write gradient and blur `<filter>` definitions into `<defs>` with unique ids
  (`shape-grad-0`, `shape-blur-0`, …).
- Escape nothing user-provided into raw SVG except validated colours and numbers.
- The cut line uses `id="CutContour"` on its `<path>`, stroke `cutline_color` (default
  `#ff00ff`), width 0.25 pt at export size (`0.25 / 72 * 25.4` mm converted to px), no fill.
  `CutContour` is the spot colour name RIP software (Roland VersaWorks, Mimaki RasterLink,
  Summa) expects.

## 6. Parameters

Add to `DEFAULT_PARAMS` with the existing conventions: lengths in % of the shorter side,
numeric values clamped in `normalize()`, choices validated against `CHOICES`, colours via
`_color()`. Add per-param ranges (the current blanket clamp to 0–200 is too loose for
these): introduce `RANGES: dict[str, tuple[float, float]]` and use it in `normalize()`
for every numeric param, keeping 0–200 for the old ones. Integer params (`shape_seed`,
counts) get `int()` coercion. Unknown keys are still dropped.

| Param | Type / range | Default | Used by |
|---|---|---|---|
| `shape_style` | none, sticker, drip, torn, blob, halftone | none | all |
| `shape_source` | auto, alpha, rect, remove_bg | auto | all |
| `shape_alpha_threshold` | 1–254 | 24 | all |
| `shape_rect_inset` | 0–20 | 0 | all |
| `shape_bg_tolerance` | 1–60 | 12 | all |
| `shape_min_island` | 0–5 | 0.15 | all |
| `shape_seed` | int 0–999999 | 1 | drip, torn, blob, halftone |
| `sticker_offset` | 0–30 | 4 | sticker (also optional for others) |
| `sticker_color` | colour | #ffffff | sticker |
| `sticker_bridge` | 0–12 | 3 | sticker |
| `sticker_min_radius` | 0–10 | 1 | sticker |
| `sticker_rim_width` | 0–10 | 0 | sticker |
| `sticker_rim_color` | colour | #111111 | sticker |
| `shadow_enabled` | bool | false | all |
| `shadow_dx`, `shadow_dy` | -10–10 | 0.8, 1.2 | all |
| `shadow_blur` | 0–10 | 1.5 | all |
| `shadow_color` | colour | #000000 | all |
| `shadow_opacity` | 0–1 | 0.35 | all |
| `drip_count` | int 1–40 | 7 | drip |
| `drip_spread` | 10–100 | 80 | drip |
| `drip_width_min`, `drip_width_max` | 0.5–15 | 2, 5 | drip |
| `drip_length_min`, `drip_length_max` | 1–80 | 6, 28 | drip |
| `drip_bulb` | 1–2 | 1.25 | drip |
| `drip_melt` | 0–10 | 2.5 | drip |
| `drip_drops` | bool | true | drip |
| `drip_color` | sample, solid | sample | drip |
| `drip_solid_color` | colour | #e8336d | drip |
| `drip_gloss` | bool | true | drip |
| `torn_offset` | 0–20 | 0 | torn |
| `torn_amplitude` | 0.1–8 | 1.6 | torn |
| `torn_scale` | 0.5–20 | 3 | torn |
| `torn_roughness` | int 1–6 | 4 | torn |
| `torn_fibre` | 0–5 | 0.6 | torn |
| `torn_paper_color` | colour | #f4f1ea | torn |
| `torn_sides` | all, top, bottom, top_bottom, left_right | all | torn |
| `blob_grow` | 0–40 | 8 | blob |
| `blob_softness` | 0–20 | 6 | blob |
| `blob_wobble` | 0–10 | 3 | blob |
| `blob_satellites` | int 0–12 | 3 | blob |
| `blob_connect` | bool | true | blob |
| `blob_mode` | auto, behind, clip | auto (behind for alpha, clip for rect) | blob |
| `blob_fill` | solid, gradient, sampled | gradient | blob |
| `blob_color`, `blob_color2` | colour | #ffd23f, #ff5e7e | blob |
| `blob_angle` | 0–360 | 135 | blob |
| `halftone_band` | 2–50 | 12 | halftone |
| `halftone_pitch` | 0.5–6 | 1.6 | halftone |
| `halftone_angle` | 0–90 | 45 | halftone |
| `halftone_gamma` | 0.3–3 | 0.8 | halftone |
| `halftone_min_dot` | 0–2 | 0.15 | halftone |
| `halftone_spill` | 0–20 | 0 | halftone |
| `halftone_ink` | image, solid | image | halftone |
| `halftone_color` | colour | #111111 | halftone |

`_params_from_form()` must keep working (it iterates `DEFAULT_PARAMS`; booleans come from checkboxes).

### 6.1 Built-in templates

Add five entries to `DEFAULT_TEMPLATES` in `app/auth.py` with tuned params:
"Die-cut sticker pro", "Melting drip", "Torn paper", "Liquid blob", "Halftone dissolve".
Every one has `background_transparent: true` and `cutline: true` except Halftone (cutline off: it is meant for apparel).

Seeding today only runs on an empty table, so existing installs would never get them.
Add an idempotent step in `seed()`: for each built-in whose name is listed in a
`BUILTIN_TEMPLATE_VERSION` marker that has not been applied yet, insert it when no
template with that name exists. Store the applied marker in a small key/value table
(`app_meta(key TEXT PRIMARY KEY, value TEXT)`; if a table with this name already exists
in `app/db.py` on `main`, reuse it). A template the user deleted is therefore not re-created.

## 7. Print production rules

The export knows the physical size (`width_mm`, `dpi`), the composer does not. Pass the
physical scale into composition: `compose_svg(…, px_per_mm: float | None = None)`.
In `export()`, compute `px_per_mm` from a first layout pass (`total_w / width_mm`), then
compose again with it. Previews pass `None` (all mm-based checks are skipped, bleed is not drawn).

1. **Bleed** (`bleed_mm`, export form field, default 2 mm for shapes with a cut line, 0 otherwise):
   extend every filled layer that touches the cut (sticker base, paper, blob, drips) by
   `bleed_mm` beyond the cut line (SDF offset of the piece, filled with the colour of the
   layer below the cut). The cut line stays on the unextended outline. The canvas grows by the bleed.
2. **Layers** (`layers` export field): `print` (no cut line, for the printer), `cut` (only
   `CutContour`, for the plotter), `both` (default for SVG/PDF). PNG defaults to `print`
   because a raster cut line would be printed.
3. **Minimum sizes**, checked only when `px_per_mm` is known, reported as
   `ShapeResult.warnings` and shown on the apply page under the export form (never block the export):
   - blade radius: `sticker_min_radius` ≥ 1.0 mm (vinyl cutter) else warning;
   - sticker border: `sticker_offset` ≥ 1.5 mm (≥ 3 mm recommended) else warning;
   - halftone: smallest kept dot diameter ≥ 0.3 mm (DTF/screen print can't hold smaller) else warning;
   - drips / satellites narrower than 2 mm or gaps narrower than 1 mm between cut parts: warning;
   - more than one cut component in a sticker: warning.
4. **Safe area**: none of the image content may come closer than 1 mm to the cut line;
   if `sticker_offset` in mm is smaller, warn.
5. **Resolution**: unchanged (`export()` already embeds DPI; default 300). The vector
   shapes stay vector in PDF/SVG.
6. **Colour**: sRGB in, sRGB out. No CMYK conversion in this task.
7. **PDF**: CairoSVG output; the cut line must survive as a separate vector path with the
   spot colour stroke. Add a test that the PDF contains a stroke path (check that the
   `cut`-only PDF is non-empty and that the `print`-only PNG has no magenta pixels).

## 8. UI

- In `_template_fields.html`, add a `<details>` group "Shape" **above** "Image corners & outline":
  a `shape_style` select (None / Die-cut sticker pro / Melting drip / Torn paper / Liquid blob / Halftone dissolve),
  `shape_source`, `shape_seed` with a "Shuffle" button, then one `<div class="fields" data-shape="drip">` (etc.) per style
  with its params via the existing `num()` / `color()` macros, plus a shared shadow block.
- In `app.js`: show only the block of the selected style (`hidden` attribute), and make
  "Shuffle" set a random seed and trigger the existing preview refresh. The page must still
  submit correctly with JS off (all fields present).
- Show `ShapeResult.warnings` on the apply page next to the export form. `/api/preview`
  returns them in an `X-Shape-Warnings` header (JSON list, ASCII-safe) that app.js renders.
- Export form: add `bleed_mm` (number) and `layers` (select).
- No new JS libraries, no CSS frameworks; reuse classes from `style.css`.

## 9. Dependencies and licences (hard constraints)

- The project is MIT. Allowed dependencies: permissive (MIT, BSD, Apache-2.0, ISC, PSF, MIT-CMU) or LGPL used unmodified as a separate package. **No GPL, AGPL, SSPL, EUPL, non-commercial, or code copied from such projects** (e.g. do not port potrace, Inkscape, GIMP or ImageMagick code).
- Add exactly one new runtime dependency: `scipy` (BSD-3-Clause) for `ndimage.distance_transform_edt`, `label`, `binary_fill_holes`. Pin the latest stable version in `requirements.txt` (exact `==` pin like the others), add it to the table in `THIRD_PARTY_NOTICES.md`, and run `tests/test_licenses.py`.
- No OpenCV, scikit-image, shapely or other geometry libraries.
- All algorithms in this spec are textbook (EDT, smooth-min, value noise, Poisson-disc, Catmull-Rom, RDP); write them from scratch. Put a module docstring in `shapes.py` naming the techniques, like `outline.py` does.
- No network access at runtime, no external fonts or assets.

## 10. Tests (`tests/test_shapes.py`, plus additions to `tests/test_render.py` / `tests/test_app.py`)

Coverage must stay ≥ 90 % branch coverage overall. Use synthetic NumPy / Pillow masks; no binary fixtures in git.

Geometry:
- SDF offset of a disc of radius 100 px by +20: traced area within 2 % of π·120²; by −20: within 2 % of π·80²;
- closing merges two discs 10 px apart with radius 8 into one component; radius 3 does not;
- holes are filled; specks under `shape_min_island` disappear;
- smooth union area ≥ union area and ≤ union area + fillet bound;
- every traced path is closed, has ≥ 3 points, and polygons don't self-intersect (O(n²) segment test on small cases).

Determinism:
- same params + seed ⇒ identical `ShapeResult`; different seed ⇒ different torn/drip/blob paths;
- preview and export of the same template produce the same shape coordinates (scaled).

Per style:
- sticker: outer ⊇ base mask grown by `sticker_offset` − 1 px; one component with bridge on;
- drip: number of drips == `drip_count` when enough anchors exist, fewer (no crash) when the
  silhouette is tiny; every drip length within [min, max] ± 1 px; `sample` colours are taken from the image (a red bottom row gives red drips);
- torn: Hausdorff distance between torn and base outline ≤ amplitude + fibre + 1 px; `torn_sides=top` leaves the bottom edge straight (± 1 px);
- blob: one component when `blob_connect` is on; `clip` mode emits a clipPath; gradient emits `<linearGradient>`;
- halftone: dot radii decrease monotonically with distance to the edge; dot count ≤ `HALFTONE_MAX_DOTS` and the warning appears when the cap kicks in.

Rendering:
- for every style × {transparent PNG, opaque JPEG}: `compose_svg` output parses with `xml.etree.ElementTree`, `cairosvg.svg2png` renders it, and the PNG has non-transparent pixels outside the original image rect where the style grows the shape (sticker, drip, blob);
- `shape_style="none"` output is byte-identical to the current output for the existing test params (regression);
- `export(... layers="print")` PNG contains no `#ff00ff` pixels; `layers="cut"` SVG contains only the `CutContour` path;
- bleed: canvas grows by `2 * bleed_mm * px_per_mm` (± 1 px);
- warnings: `sticker_min_radius` below 1 mm at the chosen size produces the blade warning.

Validation / security:
- `normalize()` clamps every new numeric param to its range, rejects unknown choices, ignores unknown keys, coerces ints;
- huge values (counts, pitch → tiny) can't make a request run longer than ~2 s on a 1600 px preview (add a `@pytest.mark.slow` timing test with a generous bound, skipped by default unless `-m slow`).

App:
- `/api/preview` with each built-in template returns 200 and an SVG; `X-Shape-Warnings` is valid JSON;
- the seed migration adds the five templates to a DB that already has the old ones, and does not re-add a deleted one on the next start.

## 11. Performance budget

- `build_shape` on a 1600 px preview: < 400 ms per style on one CPU core (measure in the slow test), thanks to the 1200 px working mask and the `lru_cache`.
- Halftone SVG ≤ 3 MB at the dot cap.
- No per-pixel Python loops; vectorise with NumPy (Poisson-disc over ≤ 40 anchors and the per-dot list are fine in Python).

## 12. Definition of done

- `pre-commit run --all-files` passes (ruff, ruff format, mypy, bandit, codespell, …).
- `pytest` passes with branch coverage ≥ 90 %.
- Old templates render unchanged; the five new templates appear on fresh and existing installs.
- Each style works on a transparent PNG, an SVG and an opaque JPEG, in preview and in PNG/PDF/SVG export.
- `README.md` gets a short "Shape templates" section; `THIRD_PARTY_NOTICES.md` lists scipy.
- Commits follow Conventional Commits (`feat(shapes): …`), on `feature/shape-templates`. Do not bump the version by hand (Release Drafter does it) and do not open a PR.

Suggested commit order: (1) `shapes.py` mask/SDF/noise core + tests, (2) sticker pro,
(3) drip, (4) torn, (5) blob, (6) halftone, (7) composition, bleed, layers and warnings in
`render.py`, (8) UI, (9) built-in templates + seed migration, (10) docs.
