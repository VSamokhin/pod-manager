# Authoring POD Manager template packages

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
| `drips` | `of, count` (an int, a `$param` or an expression, at most 40), `spread, width_min, width_max, length_min, length_max, bulb, drops, seed` | drip stems + drops hanging below the lower edge of `of` (§7.6); also exposes `<name>.anchors` for colour sampling |
| `satellites` | `of, count` (at most 24; an expression may give 0), `radius_min, radius_max, distance_min, distance_max, seed` | small discs around `of` |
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
By default it also always holds the whole source image. Set `"fit": "shapes"` in `layout` to trim
the canvas to the shapes alone, for packages that crop the photo (such as photo with location).
The image keeps its native pixel size and position inside the canvas.

### Complete example

See [the melting drip manifest](../packages/pod.shape.melting-drip/template.json) for a complete package with two presets.

## Layer examples

Each object below is one entry in the manifest's ordered layers list. The examples assume a named shape `piece` and an original local SVG asset `assets/mark.svg`.

### Fill

```json
{
  "type": "fill",
  "shape": "piece",
  "paint": "#ffffff"
}
```

### Stroke

```json
{
  "type": "stroke",
  "shape": "piece",
  "width": 1,
  "align": "inside",
  "paint": "#182332"
}
```

### Image

```json
{
  "type": "image",
  "clip": "piece"
}
```

### Shadow

```json
{
  "type": "shadow",
  "shape": "piece",
  "dx": 1,
  "dy": 2,
  "blur": 1,
  "color": "#222222",
  "opacity": 0.3
}
```

### Halftone

```json
{
  "type": "halftone",
  "shape": "piece",
  "band": 12,
  "pitch": 2,
  "angle": 45,
  "gamma": 0.8,
  "min_dot": 0.2,
  "spill": 0,
  "ink": "image"
}
```

### Asset

```json
{
  "type": "asset",
  "src": "assets/mark.svg",
  "placement": "corners",
  "size": 6,
  "color": "#112233"
}
```

### Pattern

```json
{
  "type": "pattern",
  "shape": "piece",
  "src": "assets/mark.svg",
  "tile": 4,
  "angle": 20
}
```

### Text

```json
{
  "type": "text",
  "text": "{title}",
  "font": "DejaVu Serif",
  "size": 6,
  "weight": "normal",
  "color": "#222222",
  "align": "middle",
  "anchor": "overlay-bottom"
}
```

### Cut

```json
{
  "type": "cut",
  "shape": "piece"
}
```

## Build and install

Create a folder under `packages/` matching the manifest ID. Include the content licence.
Run `python scripts/render_previews.py` and `python scripts/build_packages.py` from the repository root.
The resulting archive in `app/bundled_packages/` can be uploaded under **Admin → Templates → Import package**.
New packages create one saved template per preset. Existing saved presets survive upgrades, and an upgrade adds only
presets that are new in that version (presets the user deleted stay deleted). A package cannot be removed while saved
templates the user created or changed still use it; its unchanged presets are removed with it.
PNG exports default to print artwork. PDF and SVG default to both print and cut layers.

The classic package uses `layout.content_margin` to reserve clearance around the source rectangle
and `trace: "classic"` on an offset silhouette to reproduce existing saved artwork.
