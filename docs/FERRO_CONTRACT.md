# A.T.E.L.I.E.R. Orb v3 — Living Ferrofluid

Feedback on v2 (`static/atelier_orb.js`): too many purple rings; wants **ferrofluid active within and on the shell**,
heavily detailed and beautiful, matching the site (Deep Plum night, ink, wisteria/lilac, silver highlights, restraint).

## Look
- Ferrofluid is the hero: glossy, near-black liquid metal with sharp Rosensweig spikes, tight specular highlights,
  fresnel rim, reflections of a dim plum/lilac studio environment (soft-box streaks), never flat purple.
- **Within**: a ferrofluid core (radius ≈ 0.33 of shell) with a spike crown driven by audio bands, plus 5–8 liquid blobs
  orbiting inside the shell that stretch and merge with the core (smooth-union tendrils) and with each other.
- **On the shell**: ~10–16 ferrofluid droplets clinging to the shell sphere (radius 1.0), crawling slowly along it; they
  sprout small spike crowns when listening/speaking and occasionally bead/merge. Thin liquid threads may connect a droplet
  to the nearest inner blob when energy is high.
- Holographic shell stays but quieter: circuit traces mostly lilac-silver (`226,214,246` front, `150,120,200` back),
  far fewer/dimmer rings (equatorial band 3 thin broken orbits at low alpha), smaller halo, spear subtle. Violet lives
  mostly in the glow and the ferrofluid reflections.
- States: rest (slow drift, gentle breathing spikes), listening (spikes follow mic bands, droplets lean outward),
  thinking (blobs orbit faster, tendrils stretch, shell turns), speaking (spikes + droplets pulse with the voice).
- Light theme (`ivory`): same ferrofluid (it's black liquid on cream), environment brighter/cream, traces darker violet,
  no additive glow.

## Module split
| File | Owner | API |
|---|---|---|
| `static/atelier_ferro.js` (new) | G | `window.AtelierFerro = { create() -> F }` |
| `static/atelier_orb.js` | H | unchanged `AtelierOrb.render(ctx, W, H, t, s)` |

`AtelierFerro.create()` returns `F = { ok: bool, canvas, render(pw, ph, t, p) }` (ok=false when WebGL2/WebGL unavailable or
shader compile fails — never throws). `render` draws into `F.canvas` (sized pw×ph device px; may render internally at
reduced resolution, e.g. ≤ 0.75 scale, with the canvas CSS-free since it is only used as a drawImage source) and returns
`F.canvas`. Transparent background (premultiplied alpha), alpha=1 on the liquid with antialiased edges.

`p = { cx, cy, Rs, rot, mode, energy, bands, ivory, quality }`
- `cx, cy, Rs`: device-px centre and shell radius (shell sphere radius 1 in object space ↔ Rs px).
- `rot`: 9 floats row-major M (view = M · object), the same matrix the 2D shell uses (`mat(...)` in atelier_orb.js); the
  camera is orthographic looking down −Z (view z toward viewer is +Z, screen y up = +Y), so the 2D layer must use the same
  projection with perspective 0.
- `mode` rest|listening|thinking|speaking, `energy` 0..1, `bands` 48 floats 0..1, `ivory` bool, `quality` 0.5..1 (render scale).
- Object-space content per "Look": core + spikes, inner blobs, shell droplets (on radius 1.0).
- `F.droplets(t, p)` → array of `{x,y,z,r}` object-space droplet centres for the current frame, so the 2D layer can draw
  faint circuit "pads"/halos under them.

## Integration (H)
In `atelier_orb.js`: create the ferro instance lazily once; per frame draw 2D back layer → `drawImage(F.render(...))` →
2D front layer (front traces over the liquid, but dimmed where they cross the core). When `F.ok` is false, keep a 2D
ferrofluid fallback (current core + 2D shell droplets). Load `atelier_ferro.js` from `static/orb.html` and from the
index.html dynamic loader, and add the `/atelier_ferro.js` route in `server.py`.
Perf target: ≥ 50 fps for a 250×250 CSS canvas at dpr 2 on an integrated GPU (quality auto-drops if frame time > 22 ms).

## v4 additions (all optional, backward compatible)
`p` gains:
- `pal {rim, sky, hor, strip, strip2, kick, core: [r,g,b] linear 0..~1.5, coreE: emissive core strength}` — environment/rim/core colours.
  Omitted → built-in plum (`dark`) or `ivory` palette identical to v3. `atelier_orb.js` passes the solarcore palette (cyan studio,
  amber kick light + glowing core).
- `mode` adds `sleep` (slow clock 0.3×, spikes and droplets settle flat).
- `swirl 0..1` — inner blobs migrate onto a tokamak torus (helical q≈2.5) circulating around the core (used for thinking).
- `heat 0..1` — rim, kick and core shift toward amber and the core glows (used for alert).
- `dim 0..1` — overall darkening (used for sleep).
All motion runs on an integrated clock (`F.clock`, Σ dt × smoothed speed) and speed/swirl/dim are smoothed per frame (dt clamped to
0.1 s), so mode changes never jump. `create()` returns `{ok, canvas, render, droplets, clock}`.

## v4 — orb (atelier_orb.js)
`AtelierOrb.render(ctx, W, H, t, s)` where `s` adds `theme: "plum"|"ivory"|"solarcore"` (else `ivory` bool) and
`fx: {tool 0..1, alert 0..1}`. Layers: solarcore sun glow → back shell → back half of thinking plasma torus (84 particles × 3
trail) → ferro → front plasma → front shell → listening band ring (r = 1.13 Rs) → tool data ring (ring + 3 arcs + 36 ticks,
cyan) → alert amber halo + two expanding shock rings. Mode weights `{think, listen, speak, sleep}` smoothed per call.
`AtelierOrb.themes` lists theme names. 2D fallback maps sleep → rest.
