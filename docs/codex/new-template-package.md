# Codex task: author a new POD Manager template package

> Reusable prompt. Fill in the "Brief" block, paste the whole file into Codex.
> Use it only **after** the one-time task in `docs/codex/template-packages.md` is merged.
> That task creates `docs/template-packages.md`, `packages/`, `app/bundled_packages/`,
> `scripts/build_packages.py` and `scripts/render_previews.py`, which this prompt relies on.

**First step:** check that these five paths exist. If any is missing, stop and report that
the template package engine isn't in the repository yet. Do not create them yourself.

## Brief (fill in)

- **Name:** <e.g. "Scalloped stamp edge">
- **Look:** <one or two sentences, what it should look like, reference ideas>
- **Goods:** <stickers / shirts / posters / mugs / cards …>
- **Works on:** <cut-out art, opaque photos, or both>
- **Cut line:** <yes / no>
- **Presets wanted:** <2–3 named variations>

## What to deliver

One new package source folder `packages/<id>/` in the `pod-manager` repository, built into
`app/bundled_packages/<id>-<version>.podtpl` with `scripts/build_packages.py`, on a branch
`feature/package-<short-name>`. Do not open a pull request. Do **not** change any Python, JS
or HTML in `app/`: a package is content only. If the look needs a shape op, layer type or
paint that the engine does not have, stop and describe the missing engine feature instead of
working around it.

The package folder contains:

- `template.json`: manifest, `params`, `presets`, `layout`, `shapes`, `layers`, exactly as
  defined in `docs/template-packages.md` (format `pod-template/1`). Read that document first,
  and look at the bundled packages in `packages/` as examples.
- `assets/*.svg` (optional): only original artwork drawn for this package; plain shapes and
  paths, single-colour artwork uses `currentColor`. No `<script>`, `<style>`, `<image>`,
  `<foreignObject>`, external or `data:` references (the importer strips them anyway).
- `preview.png`: rendered by `scripts/render_previews.py`, not drawn by hand.
- `LICENSE`: MIT, copyright line as in the repository's `LICENSE`.

## Rules

- `id` is `pod.<category>.<kebab-name>`, `version` starts at `1.0.0`; bump the minor version
  for visual changes and the major one if params are renamed or removed.
- Lengths in `%` of the image's shorter side unless the value is physical (bleed, minimum
  sizes: `mm`). Every param has a sensible `default`, `min`, `max`, a short `label`, a `group`,
  and `help` where the meaning isn't obvious. Use `show_if` to hide params that don't apply.
- Use `seed` params for anything random, so a design is reproducible.
- Cut-capable packages set `print.cut`, `print.default_bleed_mm` (normally 2) and
  `print.min_feature_mm`, and end with a `cut` layer on the outer shape. Keep cut shapes
  blade-friendly: `round` the outer shape with at least 1 mm.
- Must look good on a transparent PNG, an opaque JPEG and an SVG at default values, and at
  the extremes of every param range (no empty output, no crash, no shapes leaving the canvas).
- Stay within the importer's limits (≤ 60 params, ≤ 40 shapes, ≤ 30 layers, assets ≤ 1 MB).
- Licence: original work only. Do not trace, copy or imitate a specific copyrighted design,
  brand or font.

## Checks before you finish

- `python scripts/build_packages.py` and `pytest` pass (the suite validates and renders every
  bundled package on synthetic test images, in preview and in PNG / PDF / SVG export).
- `pre-commit run --all-files` passes.
- Report: the param list, the presets, and screenshots (`preview.png` plus one opaque-photo
  render) in the final message.
