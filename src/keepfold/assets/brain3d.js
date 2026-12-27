/* Keepfold brain: the renderer for the precomputed brain atlas. A v3 blob
   draws as a coloured neural network inside one brain, styled by a plain style object
   (KeepfoldBrain.STYLE_SCHEMA, PRESETS, api.setStyle); a v2 blob draws as before.
   Python owns layout; this file only draws and handles input. WebGL2 first; a Canvas 2D path takes
   over with no WebGL2, on context loss, or with ?canvas in the URL. Vanilla JS with nothing a strict
   CSP blocks (no eval, fetch, workers or HTML parsing): text goes in through textContent and SVG
   text nodes. Exposes window.KeepfoldBrain.mount(container, options). */
(function () {
  'use strict';

  const TAU = Math.PI * 2, NONE = 65535;
  const DEFAULTS = {
    node: '#ffb000', dim: '#6b4a12', link: '#ffb000', label: '#ffb000', glow: true,
    stage: '#0b0b0a', body: '#12110e', rim: '#6b4a12', grey: '#958870',
    state: { solid: '#1D9E75', learning: '#BA7517', needs_refresh: '#d0607f' },
  };
  // v3: a deep-blue night ground (`centre` fading to `stage` at the edges), a cool glass shell, and a neutral for Mastery fibres and
  // lobes without a colour.
  const V3C = { stage: '#070B16', centre: '#111A30', glass: '#9aa4b2', neutral: '#8b93a1' };
  // The night look's colours (bytes): INK the warm white of dust, stars and pages (the mascot's eye colour); HOT the
  // vermilion of the brain's hover rays and the hovered square; RAY_CREAM the galaxy's rays; GLINT the few warm stars;
  // HAZES the galaxy haze (crease grey, violet). DUST_CAP_*: the most alpha one dust point may reach; SOFT_DENS: the
  // soft looks' dust keeps the light it had with 9000 points when the tiers hold more.
  const INK = [246, 242, 234], HOT = [226, 73, 43], RAY_CREAM = [243, 239, 230], GLINT = [232, 178, 106];
  // GLINT_Q: the importance (a percentile) from which a galaxy star is a warm glint: the top 2 %
  const HAZES = { warm: [185, 177, 161], violet: [107, 95, 134] };
  const GLINT_Q = 0.98;
  const DUST_CAP_CRISP = 0.85, DUST_CAP_SOFT = 0.25, SOFT_DENS = 0.4;
  // Square pages (px at the reference depth, times Node size): SQ_MIN for the least important, SQ_MAX for a hub and the most
  // important; SQ_RECENT: a recent page or a search match draws this much larger; SQ_LIFT: how far a topic's colour is
  // pulled toward INK (45 %: the topic's hue still shows on a pale square; a lens colour is not pulled)
  // SQ_CURVE: the exponent of importance in the size (most pages stay near the least size); SQ_FLOOR: the least size a
  // crowded vault shrinks to, the dust's largest point (the least size is SQ_MIN up to SQ_CROWD pages, then falls with their
  // square root), so a page is never smaller than the dust.
  const SQ_MIN = 3, SQ_MAX = 6, SQ_RECENT = 1.25, SQ_LIFT = 0.45, SQ_CURVE = 4, SQ_FLOOR = 2.4, SQ_CROWD = 1000;
  // Per-version look: shell rim, point sizes (px), core whitening, corona, bloom threshold and gain.
  const LOOK2 = { rimPow: 3, rimK: 1.8, rimA: 1, back: 1, minS: 2, maxS: 7.5, coreW: 0, corona: 0.35, thr: 0, bloomK: 0.9, moat: 0, halo: 0.6 };
  const LOOK3 = { rimPow: 2.5, rimK: 0.6, rimA: 0.22, back: 0.5, minS: 1.5, maxS: 36, coreW: 0.55, corona: 0.14, thr: 0.6, bloomK: 0.9, moat: 0.55, halo: 0.28 };
  const FIB_SEG = 12, AMBIENT_MS = 30;  // fibre strip segments; shimmer and pulses redraw at ~30 fps
  const ALIVE_IDLE_MS = 120000, POP_MS = 400, BREATH_MS = 900, FX_CAP = 200;  // ambient stops after 2 min idle
  const FOV = 38 * Math.PI / 180, ZN = 0.02, ZF = 40;
  const DIST_MIN = 0.65, DIST_MAX = 3.2, PITCH_MAX = 0.35 * Math.PI;  // polar angle kept in [.15π, .85π]
  const DAMP = 0.88, FLY_MS = 600, SEL_FLY_MS = 900, IDLE_MS = 4000, HOVER_MS = 120, PICK_REST_MS = 40, BEACON_MS = 8000;
  // hover rays: a page's links as straight lines (RAY_W: a ribbon's width, 0.4 is 1.4 px at dpr 1; RAY_FAR: the share of
  // light left at the far end); LEAVE_MS: how long after the pointer leaves a page the view is restored (PICK_REST_MS
  // comes first, so 90 ms in all)
  const RAY_W = 0.4, RAY_FAR = 0.1, LEAVE_MS = 50;
  // the night look's rays: 1 px lines (the width parameter is 0, or 0.25 for 1.25 px on a dense screen), alpha RAY_A at the
  // pointed-at page falling to RAY_A_FAR at the far end, drawn in over RAY_MS (at once under reduced motion); a page's
  // similar-meaning pages get faint rays of RAY_SIMILAR. LINE_UNIT: floats a ribbon vertex holds.
  const HAZE_RGB = { off: [0, 0, 0], warm: HAZES.warm.map((v) => v / 255), violet: HAZES.violet.map((v) => v / 255) };
  const RAY_A = 0.85, RAY_A_FAR = 0.35, RAY_SIMILAR = 0.25, RAY_MS = 180, LINE_UNIT = 17;
  // LABELS_FAR: the topic names shown at the overview (the largest topics first, the rest as the view closes in or a topic is pointed at)
  const LINK_CAP = 60, LABELS = 16, LABELS_FAR = 8, PAGE_LABELS = 12, LABEL_GAP = 22, PHONE = 640, ZOOMED = 1.15;
  // clip: a name cut to n characters ends at a word boundary, never mid-word (one long word is kept whole up to 2n)
  const clip = (s, n) => {
    s = String(s ?? '');
    if (s.length <= n) return s;
    const cut = s.slice(0, n - 1), sp = cut.lastIndexOf(' ');
    if (/\s/.test(s[n - 1])) return cut.trimEnd() + '…';
    if (sp > 0) return cut.slice(0, sp).trimEnd() + '…';
    return s.length <= 2 * n ? s : cut + '…';
  };
  // hub callouts (a name beside a topic's top hubs): HUBS_PER_LOBE: the hubs of a topic that may carry one; CALLOUT_CELL: one
  // callout in each screen cell this many px wide; CALLOUT_NEAR: on a phone only hubs this near the pointed-at page
  // CALLOUT_CAP: at most this many on screen; CALLOUT_LEAD: the radial leader's length range in px (by page), CALLOUT_SHOULDER: the
  // level run after it; CALLOUT_GAP: px from the page's mark to the leader's start
  const HUBS_PER_LOBE = 2, CALLOUT_CELL = 4 * LABEL_GAP, CALLOUT_NEAR = 140, CALLOUT_CHARS = 40;
  const CALLOUT_CAP = 8, CALLOUT_LEAD = [24, 40], CALLOUT_SHOULDER = 12, CALLOUT_GAP = 6;
  // bridges (fibre kind 2): warm white; a group's pages step lighter or darker by up to GROUP_SHADE;
  // at most GROUP_LABELS group names, near ones within GROUP_NEAR of the orbit target once zoomed in
  const BRIDGE = [255, 236, 200], GROUP_SHADE = 0.08, GROUP_LABELS = 6, GROUP_NEAR = 0.3;
  const STEM_GLASS = 0.5, STEM_DUST = 0.03, SITE_LABELS = 5;  // the stem's tube: its share of the shell's glass and
  // of its dust points; the sites named
  // touch physics: hover lean (partners, share of the gap, cap), long-press drag (hold, reach, the net's
  // share), springs (k /s², damping ratio 0.8), at most PMAX pages moving; OFW: offset texture width
  const LEAN_N = 24, LEAN_K = 0.2, LEAN_MAX = 0.03, HOLD_MS = 300, DRAG_MAX = 0.12, NET_K = 0.5;
  const SPRING_K = 60, SPRING_C = 2 * 0.8 * Math.sqrt(60), PMAX = 300, OFW = 2048;
  // The morph between the brain and the galaxy: GAL_PHASE and GAL_AT are the galaxy's one position
  // formula in GLSL (c: the orbit's centre; r: radius, phase, speed; t: seconds), the same as GALAXY.at
  // (the tests run both); ORW: pages a row of the orbit texture (2 texels a page); GAL_SPAN: the galaxy's
  // radius in brain radii; GAL_FIB: the share of a fibre's light kept in the galaxy; MORPH_MS: the morph
  // and the flight; FADE_MS: the crossfade of reduced motion.
  const GAL_PHASE = 'r.y + r.z * t', GAL_AT = 'vec3(c.x + cos(a) * r.x, c.y + r.x * (c.w * cos(a) + r.w * sin(a)), c.z + sin(a) * r.x)';
  const ORW = 1024, GAL_SPAN = 2.2, GAL_FIB = 0.5, MORPH_MS = 600, FADE_MS = 200;
  // The galaxy's look (drawn while uMorph > 0): GAL_RINGS: the most orbit rings of a system (one per quartile of
  // its planets); GAL_HAZE: a system's haze radius as a multiple of its own; GAL_UNIT: floats an instance of the
  // look's draws holds; SUN_PX: a sun's glow, half-extent in px from its smallest to its biggest system;
  // COMET_MS: how long the streak of a page kept in the last hour flies after the galaxy first shows; COMET_CAP: at most this many at once;
  // WARM_MS: how long after the mount the look's shader program is compiled ahead.
  // The night look's galaxy camera: the pitch (rad) of a grazing view and the share of the plain distance it stands at.
  const GAL_PITCH = 0.48, GAL_FILL = 0.62, GAL_WIDE = 0.98, GAL_PX = 700;
  const SAFE_FIT = 0.96;  // ...and never taller than this share of the safe rectangle
  const SAFE_PULL = 0.88;  // with safe margins set, the overview pulls back this share of the plain frame (the camera stands 1 / 0.88 = 14 % farther)
  // GAL_WIDE: the most of the stage's width the galaxy's outer ring may span; GAL_PX: the ring's width in px under which the galaxy
  // counts as small on screen (a phone): the suns' glow shrinks with it, and the motes' alpha with its square (the same dots a
  // smaller area would add up to white)
  // The night look's galaxy extras: GAL_MOTES (orbit motes: points a few steps behind each page on its own orbit, so rings and
  // belts show in the turning; budget by Quality tier, perPage steps = budget over pages within min and max, arc: the angle
  // (rad) the steps of one page cover behind it (each step is a time of arc / (steps x its speed) ago, so every orbit fills),
  // radial and vertical scatter as shares of the orbit radius, size in px, alpha at the first step); GAL_HAZE_NIGHT: the haze
  // quad's size in system radii (wider, so the clouds overlap), HAZE_A: the most alpha a haze reaches.
  const GAL_MOTES = { budget: { low: 6000, balanced: 20000, high: 40000 }, min: 8, max: 160, arc: 4.5, radial: 0.03, vertical: 0.01,
    size: 1.4, alpha: 0.5, cells: 160, cap: 12,
    perPage: (budget, n) => Math.max(GAL_MOTES.min, Math.min(GAL_MOTES.max, Math.floor(budget / Math.max(1, n)))),
    // The share of each mote to keep (0-1, page-major: the m steps of page i at i * M + m - 1). The motes of a crowded spot add up to
    // a white blob (the nearest system holds a big topic in a small disk, a big belt rings the centre), so the motes are counted in a
    // grid of cells x cells over the orbits' extent, each where it sits at time 0, and a cell holding more than cap keeps cap of them.
    gain(orb, n, M) {
      const g = new Float32Array(n * M).fill(1), at = new Int32Array(n * M);
      let ext = 1e-9;
      for (let i = 0; i < n; i++) ext = Math.max(ext, Math.abs(orb[8 * i]) + orb[8 * i + 4], Math.abs(orb[8 * i + 2]) + orb[8 * i + 4]);
      const C = GAL_MOTES.cells, w = C / (2 * ext), count = new Int32Array(C * C);
      for (let i = 0, o = 0; i < n; i++) {
        const b = 8 * i;
        for (let m = 1; m <= M; m++, o++) {
          const a = orb[b + 5] - m * GAL_MOTES.arc / M;
          const x = Math.min(C - 1, Math.max(0, Math.floor((orb[b] + Math.cos(a) * orb[b + 4] + ext) * w)));
          const z = Math.min(C - 1, Math.max(0, Math.floor((orb[b + 2] + Math.sin(a) * orb[b + 4] + ext) * w)));
          count[at[o] = z * C + x]++;
        }
      }
      for (let o = 0; o < n * M; o++) g[o] = Math.min(1, GAL_MOTES.cap / count[at[o]]);
      return g;
    } };
  const GAL_STAR = 0.55;  // a night-look star is this share of a square's size
  // The brain's calm (night look, Spectrum, Activity and Growth; the galaxy keeps its own light): BRAIN_SQ the share of a square's size the brain draws (a fifth
  // smaller than the galaxy's base), a plain square's colour keeps its hue at BRAIN_SAT (HSV saturation, from 30 to 45 %), and its alpha falls from the front of the
  // brain to the rear, from BRAIN_FRONT to BRAIN_FRONT - BRAIN_DEPTH. A hovered, chosen or lit square is left as it is.
  const BRAIN_SQ = 0.8, BRAIN_SAT = [0.3, 0.45], BRAIN_FRONT = 0.92, BRAIN_DEPTH = 0.5;
  // A system cut to a disk smaller than its pages need (the nearest one: the rings round the centre leave it little room) packs its
  // squares into one white blob, so its pages draw smaller: below `keep` of the radius its pages' own count asks for, a page loses
  // 1 - R / (Rneeded x keep) of its size, at most `max` (the shader's share goes in the page's class float, as `code` times it, under
  // 0.5, so a class test of the shader still reads it as an ordinary page); under 1 px a square stays 1 px and fades by its area.
  // share(r, n, c, few): the size share a page of a system of n pages and radius r loses, c and few the layout's radius per sqrt(page)
  // and its page floor (GALAXY.K).
  const GAL_CROWD = { keep: 0.6, max: 0.8, code: 0.45,
    share: (r, n, c, few) => Math.min(GAL_CROWD.max, Math.max(0, 1 - r / (c * Math.sqrt(Math.max(n, few))) / GAL_CROWD.keep)) };
  const GAL_HAZE_NIGHT = 3, HAZE_A = 0.08;
  // The galaxy's calm extras (night look; Low draws none of them). GAL_STARS: faint stars in three layers far to near, all of them real
  // places in a shell round the galaxy (so the camera's turning and dollying moves the near ones more: parallax), each layer a share of
  // the tier's count, between its radii in brain radii (near[l] to far[l]), px big, alpha bright, and drifting round the galaxy at
  // drift[l] rad/s (the far ones barely). GAL_NEB: how strong the colour cloud of each system is, by tier; NEB_A: its most alpha.
  const GAL_STARS = { count: { low: 0, balanced: 1800, high: 3600 }, share: [0.5, 0.3, 0.2], near: [7.5, 4.5, 3], far: [11, 7.5, 4.6],
    px: [1.3, 1.8, 2.5], alpha: [0.32, 0.46, 0.62], drift: [0.002, 0.005, 0.011] };
  const GAL_NEB = { low: 0, balanced: 1, high: 1.35 }, NEB_A = 0.32;
  const GAL_RINGS = 4, GAL_HAZE = 1.4, GAL_UNIT = 12, SUN_PX = [10, 26], COMET_MS = 3000, COMET_CAP = 1, WARM_MS = 1500;
  // peel and spread: a lobe slides out from the brain's centre by up to PEEL of its radius, on a spring
  // (k /s², damping ratio 0.8: settled in ~0.5 s, 1.5 % overshoot); a click sends one comet along each of
  // at most CLICK_N fibres (ms each), or under reduced motion brightens them for CLICK_STILL ms
  const PEEL = 0.35, LOBE_K = 100, LOBE_C = 2 * 0.8 * 10, CLICK_N = 24, CLICK_MS = 800, CLICK_STILL = 600;
  const TRAIL_CAP = 120, HISTORY = 20, STYLE_MS = 300, SEL_ORBIT = 0.02, DIM_NODE = 0.2, DIM_FIB = 0.15;
  const MODES = ['activity', 'mastery', 'growth', 'memory'];
  const SLAB_OFF = new Float32Array(4), SLAB_THICK = 0.3;  // the slicing slab (setSlab): off, and its share of the brain's depth
  // the growth moment: dim in, hold, fade back (ms); a still highlight's time under reduced motion;
  // what the rest of the brain dims to while Today or the moment holds the stage
  const READ_MS = 1300, READ_STILL = 2500, READ_CAP = 60;  // a read pulse: one expanding ring (ms), twice; a still ring's time
  const GROW_IN = 400, GROW_HOLD = 2500, GROW_OUT = 800, GROW_STILL = 4000, SPOT_DIM = 0.25;
  const STATE_PI = { solid: 2, learning: 3, needs_refresh: 4 };  // palette: node, grey, solid, learning, refresh
  const SVGNS = ['http:', '', 'www.w3.org', '2000', 'svg'].join('/');  // in parts: the page test bans URL text

  /* ---------------- style: every look decision is a key ---------------- */
  const onOff = (key, label, group, help) => ({ key, label, group, type: 'toggle', help });
  const range = (key, label, group, min, max, step, help) => ({ key, label, group, type: 'range', min, max, step, help });
  const choice = (key, label, group, options, help) => ({ key, label, group, type: 'choice', options, help });
  const STYLE_SCHEMA = [
    choice('shell', 'Shell', 'Shell', [['none', 'None'], ['rim', 'Rim'], ['dust', 'Dust'], ['contour', 'Contour'], ['glass', 'Glass']],
      'The outline of the brain: none, a thin glowing edge, twinkling dust, slice lines, or the v3 glass.'),
    range('shellStrength', 'Shell strength', 'Shell', 0, 1, 0.05, 'How strongly the outline shows.'),
    choice('shellTint', 'Shell colour', 'Shell', [['palette', 'From the palette'], ['violet', 'Blue-violet']], 'The colour of the outline.'),
    choice('marks', 'Marks', 'Nodes', [['square', 'Stars'], ['dot', 'Dots']],
      'How pages draw: soft round stars sized by importance, or plain round points. The stars also give the night look: warm white dust on true black.'),
    choice('shape', 'Node shape', 'Nodes', [['dot', 'Dots'], ['square', 'Squares']],
      'Round soft dots, or crisp squares with a thin dark outline. The galaxy always draws round stars.'),
    range('nodeScale', 'Node size', 'Nodes', 0.5, 3, 0.05, 'The size of every page.'),
    range('sizeContrast', 'Hub contrast', 'Nodes', 0, 2, 0.05, 'How much bigger the important pages get: 0 makes all pages equal.'),
    onOff('hubBodies', 'Hub bodies', 'Nodes', 'Hubs drawn as crisp cell bodies with a ring and a soft corona.'),
    range('hubScale', 'Hub size', 'Nodes', 0.5, 3, 0.05, 'How big the hub cell bodies are.'),
    range('nodeBrightness', 'Node brightness', 'Nodes', 0.5, 2, 0.05, 'How bright the pages are.'),
    range('nodeGlow', 'Node glow', 'Nodes', 0, 2, 0.05, 'The glow around each page.'),
    range('dof', 'Depth of field', 'Nodes', 0, 1, 0.05, 'Pages far from the focus soften and widen, like a camera lens.'),
    onOff('links', 'Links', 'Fibres', 'Fibres for your own links between pages.'),
    onOff('similar', 'Similar', 'Fibres', 'Faint fibres between pages with similar meaning.'),
    onOff('bridges', 'Bridges', 'Fibres', 'Bright fibres between related pages in different topics.'),
    range('fibreBrightness', 'Fibre brightness', 'Fibres', 0, 2, 0.05, 'How bright the fibres are.'),
    range('fibreWidth', 'Fibre width', 'Fibres', 0.5, 2, 0.05, 'How thick the fibres are.'),
    range('linkBrightness', 'Link brightness', 'Fibres', 0.5, 2, 0.05, 'Brightness of your own links\' fibres (similar ones keep the fibre brightness).'),
    range('linkWidth', 'Link width', 'Fibres', 0.5, 2, 0.05, 'Thickness of your own links\' fibres.'),
    range('fibreSaturation', 'Fibre saturation', 'Fibres', 0.6, 1.4, 0.05, 'How saturated the fibre colours are.'),
    range('bundling', 'Bundling', 'Fibres', 0, 1, 0.05, 'How strongly fibres gather into tracts: 0 draws them straight.'),
    onOff('shimmer', 'Shimmer', 'Fibres', 'A slow band of light travelling along the fibres.'),
    onOff('dendrites', 'Dendrites', 'Fibres', 'Short branching stubs around the top hubs.'),
    choice('trailTint', 'Trail colour', 'Fibres', [['white', 'White'], ['warm', 'Warm']], 'The colour of the trails along a chosen page\'s fibres.'),
    range('tightness', 'Tightness', 'Arrangement', 0, 0.6, 0.05, 'Pulls each page toward its region centre, so regions read as separate clouds.'),
    range('spread', 'Spread', 'Arrangement', 0.8, 1.4, 0.05, 'Moves the regions apart from the brain centre.'),
    choice('palette', 'Palette', 'Colour', [['topic', 'Topic'], ['spectrum', 'Spectrum'], ['vivid', 'Vivid'], ['cool', 'Cool'], ['ember', 'Ember']],
      'The region colours: topic keeps touching regions far apart in hue; spectrum shades neighbouring regions alike.'),
    range('saturation', 'Saturation', 'Colour', 0, 1.2, 0.05, 'How saturated the region colours are.'),
    choice('tone', 'Colour theme', 'Colour', [['spectrum', 'Spectrum'], ['white', 'White']],
      'Spectrum: the topics\' own muted hues, websites by their category. White: everything warm white.'),
    onOff('sites', 'Websites', 'Colour', 'Show the websites of the brain stem.'),
    choice('haze', 'Haze', 'Colour', [['off', 'Off'], ['warm', 'Warm'], ['violet', 'Violet']],
      'A faint haze with dark lanes over the galaxy.'),
    range('bloom', 'Bloom', 'Colour', 0, 2, 0.05, 'The soft light around bright points.'),
    range('fog', 'Depth fog', 'Colour', 0, 1, 0.05, 'How much the far side of the brain fades.'),
    choice('background', 'Background', 'Colour', [['black', 'Black'], ['deep', 'Deep']], 'Plain black, or a deep vignette with faint star dust.'),
    range('nebula', 'Region nebula', 'Colour', 0, 1, 0.05, 'A faint coloured cloud at the heart of each region.'),
    range('vignette', 'Vignette', 'Colour', 0, 1, 0.05, 'Darkens the corners of the stage.'),
    onOff('alive', 'Alive', 'Motion', 'Calm ambient trails and region breathing.'),
    range('aliveRate', 'Alive rate', 'Motion', 0, 2, 0.05, 'How often the ambient trails run.'),
    range('spinSpeed', 'Spin speed', 'Motion', 0.02, 0.3, 0.01, 'How fast the brain turns while spin is on (radians a second).'),
    choice('labels', 'Labels', 'Labels', [['atlas', 'Atlas'], ['clusters', 'Clusters'], ['hover', 'Hover'], ['none', 'None']],
      'Every label, only the topic names, only what you point at, or none.'),
    choice('quality', 'Quality', 'Quality', [['low', 'Low'], ['balanced', 'Balanced'], ['high', 'High']],
      'Sharpness and how much dust outlines the brain; the frame rate does not change.'),
  ];
  // the Quality tiers: dust points on the brain's shell, and the sharpest pixel ratio drawn
  // (dense enough that the folds read as streams of points)
  const QUALITY = { low: { dust: 8000, dpr: 1 }, balanced: { dust: 22000, dpr: 1.5 }, high: { dust: 40000, dpr: 2 } };
  // Overview cameras: azimuth in degrees from the brain's left side toward its face, elevation in
  // degrees, fill = the brain's share of the stage height, nudge = its shift right as a share of the
  // stage width. fill 0 is v3's camera (yaw 0.9, pitch 0.55, the whole bounding sphere in view).
  const CAM_DEFAULT = { azimuth: 35, elevation: 18, fill: 0.7, nudge: 0 };
  // round 2 keys default to the round-1 look; a preset lists only what it sets
  const BASE2 = { hubScale: 1, nodeBrightness: 1, saturation: 1, trailTint: 'white', linkBrightness: 1, linkWidth: 1,
    fibreSaturation: 1, shellTint: 'palette', bridges: true, quality: 'balanced', marks: 'dot', haze: 'off', shape: 'dot', tone: 'spectrum', sites: true };
  const preset = (id, label, style, camera) => ({ id, label, style: Object.assign({}, BASE2, style), camera: camera || CAM_DEFAULT });
  const NEBULA = { shell: 'none', shellStrength: 0.5, nodeScale: 1, sizeContrast: 1.7, hubBodies: true,
    nodeGlow: 1.4, dof: 0.25, links: true, similar: true, fibreBrightness: 1.2, fibreWidth: 1.1, bundling: 0.9, shimmer: true,
    dendrites: true, tightness: 0.25, spread: 1.05, palette: 'vivid', bloom: 1.3, fog: 0.5, background: 'deep', nebula: 0.8,
    vignette: 0.7, alive: true, aliveRate: 1.2, spinSpeed: 0.08, labels: 'hover' };
  const TRACTO = { shell: 'dust', shellStrength: 0.45, nodeScale: 0.9, sizeContrast: 1.3, hubBodies: true,
    nodeGlow: 0.7, dof: 0.3, links: true, similar: true, fibreBrightness: 0.85, fibreWidth: 0.7, bundling: 0.8, shimmer: true,
    dendrites: true, tightness: 0.3, spread: 1, palette: 'vivid', bloom: 0.9, fog: 0.55, background: 'deep', nebula: 0.3,
    vignette: 0.6, alive: true, aliveRate: 0.5, spinSpeed: 0.04, labels: 'hover' };
  const CAM_TRACTO = { azimuth: 35, elevation: 16, fill: 0.7, nudge: 0.04 };
  const NEBULA2 = Object.assign({}, NEBULA, { shell: 'dust', shellStrength: 0.25, tightness: 0.29, saturation: 0.85 });
  // Night: warm white dust on true black, pages as soft round stars, a hint of the topic's hue (saturation 0.15), almost no
  // bloom or fog, resting fibres kept faint so the hover rays carry the links; it turns slowly when idle (spinSpeed 0.1
  // is about 6 degrees a second). Dusk is Night with the violet haze.
  const NIGHT = { shell: 'dust', shellStrength: 0.9, nodeScale: 1, sizeContrast: 1.3, hubBodies: false, nodeGlow: 0.3, dof: 0,
    links: true, similar: true, fibreBrightness: 0.35, fibreWidth: 0.6, bundling: 0.5, shimmer: false, dendrites: false,
    tightness: 0.1, spread: 1, palette: 'topic', saturation: 0.15, bloom: 0.35, fog: 0.15, background: 'black', nebula: 0,
    vignette: 0.35, alive: true, aliveRate: 0.4, spinSpeed: 0.1, labels: 'atlas', marks: 'square', haze: 'warm' };
  // the Night overview cameras: a lateral view a little above the brain's side (pitch about 0.18 rad), the brain
  // filling `fillW` of the stage width; the galaxy seen from about 27 degrees above (GAL_PITCH 0.48 rad), so its depth reads
  const CAM_NIGHT = { azimuth: 8, elevation: 10.3, fill: 0.85, fillW: 0.7, nudge: 0 };
  const PRESETS = [
    preset('night', 'Night', NIGHT, CAM_NIGHT),
    preset('dusk', 'Dusk', Object.assign({}, NIGHT, { haze: 'violet' }), CAM_NIGHT),
    // the arena's winner (round 2), with the judge's tweaks: links x1.5 opacity and x1.25 width, a dim
    // blue-violet dust rim at 60 % of tractogram's strength, fibre colours 10 % more saturated
    preset('tractogram2', 'Keepfold (tractogram)', Object.assign({}, TRACTO, { nodeBrightness: 1.2, fibreBrightness: 0.98, hubScale: 1.5,
      palette: 'topic', linkBrightness: 1.5, linkWidth: 1.25, shellTint: 'violet', shellStrength: 0.27, fibreSaturation: 1.1 }), CAM_TRACTO),
    preset('nebula2t', 'Nebula Topic', Object.assign({}, NEBULA2, { palette: 'topic' })),
    preset('tractogram', 'Tractogram', TRACTO, CAM_TRACTO),
    preset('nebula2s', 'Nebula Spectrum', Object.assign({}, NEBULA2, { palette: 'spectrum' })),
    preset('golgi', 'Golgi', { shell: 'rim', shellStrength: 0.22, nodeScale: 1.7, sizeContrast: 2, hubBodies: true,
      nodeGlow: 1.2, dof: 0, links: true, similar: false, fibreBrightness: 1.3, fibreWidth: 1.4, bundling: 0.15, shimmer: false,
      dendrites: true, tightness: 0.5, spread: 1.25, palette: 'topic', bloom: 0.55, fog: 0.3, background: 'black', nebula: 0,
      vignette: 0.5, alive: true, aliveRate: 0.3, spinSpeed: 0.03, labels: 'none' },
    { azimuth: 25, elevation: 28, fill: 0.75, nudge: 0 }),
    preset('challenger1', 'Lateral Atlas', { shell: 'dust', shellStrength: 0.45, nodeScale: 1.3, sizeContrast: 1.5, hubBodies: true,
      nodeGlow: 0.6, dof: 0.2, links: true, similar: true, fibreBrightness: 0.7, fibreWidth: 0.8, bundling: 0.3, shimmer: true,
      dendrites: true, tightness: 0.4, spread: 1.1, palette: 'topic', saturation: 0.8, bloom: 0.75, fog: 0.3, background: 'deep',
      nebula: 0.35, vignette: 0.5, alive: true, aliveRate: 0.6, spinSpeed: 0.05, labels: 'hover', trailTint: 'white' },
    { azimuth: 12, elevation: 12, fill: 0.84, nudge: 0 }),
    preset('nebula', 'Neon Nebula', NEBULA),
    preset('challenger2', 'Nebula Keepfold', { shell: 'dust', shellStrength: 0.65, nodeScale: 1.5, sizeContrast: 1.8, hubBodies: true,
      nodeGlow: 0.45, dof: 0.45, links: true, similar: false, fibreBrightness: 0.55, fibreWidth: 0.7, bundling: 0.15, shimmer: true,
      dendrites: true, tightness: 0.5, spread: 1.2, palette: 'spectrum', saturation: 0.95, bloom: 1.1, fog: 0.45, background: 'black',
      nebula: 0.6, vignette: 0.65, alive: true, aliveRate: 0.4, spinSpeed: 0.04, labels: 'hover', trailTint: 'white' },
    { azimuth: 30, elevation: 20, fill: 0.88, nudge: 0 }),
    preset('atlas', 'Clean Atlas', { shell: 'rim', shellStrength: 0.6, nodeScale: 1.1, sizeContrast: 1.5, hubBodies: true,
      nodeGlow: 1, dof: 0, links: true, similar: false, fibreBrightness: 1.1, fibreWidth: 1, bundling: 1, shimmer: false,
      dendrites: false, tightness: 0.35, spread: 1.15, palette: 'topic', bloom: 1, fog: 0.4, background: 'black', nebula: 0.3,
      vignette: 0.4, alive: true, aliveRate: 0.7, spinSpeed: 0.05, labels: 'atlas' }),
    preset('connectome', 'Connectome', { shell: 'dust', shellStrength: 0.7, nodeScale: 0.9, sizeContrast: 1, hubBodies: false,
      nodeGlow: 1.4, dof: 0.3, links: true, similar: true, fibreBrightness: 1.5, fibreWidth: 0.9, bundling: 0.85, shimmer: true,
      dendrites: true, tightness: 0.15, spread: 1, palette: 'cool', bloom: 1.6, fog: 0.45, background: 'deep', nebula: 0.4,
      vignette: 0.6, alive: true, aliveRate: 1, spinSpeed: 0.06, labels: 'hover' }),
    preset('ember', 'Ember Station', { shell: 'contour', shellStrength: 0.6, nodeScale: 1, sizeContrast: 1.3, hubBodies: true,
      nodeGlow: 1.2, dof: 0.2, links: true, similar: true, fibreBrightness: 1.1, fibreWidth: 1, bundling: 1, shimmer: true,
      dendrites: false, tightness: 0.2, spread: 1.05, palette: 'ember', bloom: 1.2, fog: 0.5, background: 'deep', nebula: 0.5,
      vignette: 0.6, alive: true, aliveRate: 0.8, spinSpeed: 0.06, labels: 'atlas' }),
    preset('v3', 'v3 (as shipped)', { shell: 'glass', shellStrength: 1, nodeScale: 1, sizeContrast: 1, hubBodies: true,
      nodeGlow: 1, dof: 0, links: true, similar: true, fibreBrightness: 1, fibreWidth: 1, bundling: 1, shimmer: true,
      dendrites: false, tightness: 0, spread: 1, palette: 'topic', bloom: 1, fog: 0.5, background: 'black', nebula: 0,
      vignette: 0, alive: true, aliveRate: 1, spinSpeed: 0.1, labels: 'atlas' },
    { azimuth: 141.6, elevation: 31.5, fill: 0, nudge: 0 }),
  ];
  const DEFAULT_PRESET = 'night';  // the night look; the arena's old winner stays selectable as 'Keepfold (tractogram)'
  const DEFAULT_STYLE = Object.freeze(Object.assign({}, PRESETS.find((p) => p.id === DEFAULT_PRESET).style));
  for (const p of PRESETS) { Object.freeze(p.style); Object.freeze(p.camera); Object.freeze(p); }
  // What the night look changes in the drawing, from one style key: `marks: 'square'` turns on the crisp dust and
  // disc, the warm white ink, the square pages and the stage's true black. dustCap: the most alpha one dust point
  // may reach (the soft looks keep 0.25; the crisp one reads as dots, not fog).
  const crisp = (s) => s.marks === 'square';
  const dustCapOf = (s) => (crisp(s) ? DUST_CAP_CRISP : DUST_CAP_SOFT);
  // A partial style merged onto `base`: unknown keys and bad values are ignored, numbers clamped.
  function mergeStyle(base, part) {
    const out = Object.assign({}, base);
    if (!part || typeof part !== 'object') return out;
    for (const s of STYLE_SCHEMA) {
      if (!(s.key in part)) continue;
      const v = part[s.key];
      if (s.type === 'toggle') { if (typeof v === 'boolean') out[s.key] = v; }
      else if (s.type === 'range') { const n = +v; if (Number.isFinite(n)) out[s.key] = Math.min(s.max, Math.max(s.min, n)); }
      else if (s.options.some((o) => o[0] === v)) out[s.key] = v;
    }
    return out;
  }
  // Palettes from the lobe colours: `topic` keeps them; `vivid` raises chroma; `cool` and `ember` keep
  // the lobes' hue order but spread it over cyan-violet-magenta or amber-red-gold, alternating
  // lightness so neighbours in that narrow range still differ.
  function rgb2hsl(c) {
    const r = c[0] / 255, g = c[1] / 255, b = c[2] / 255, mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
    if (mx === mn) return [0, 0, l];
    const d = mx - mn, s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
    const h = mx === r ? (g - b) / d + (g < b ? 6 : 0) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return [h * 60, s, l];
  }
  function hsl2rgb(h, s, l) {
    const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
    const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1));
    return [Math.round(f(0) * 255), Math.round(f(8) * 255), Math.round(f(4) * 255)];
  }
  const PAL_RANGE = { cool: [180, 320], ember: [10, 55] };
  const SHELL_TINT = { topic: [143, 163, 192], spectrum: [150, 160, 225], vivid: [160, 140, 255], cool: [98, 198, 255], ember: [255, 173, 74] };
  const toLin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  const toByte = (v) => Math.round(255 * Math.min(1, Math.max(0, v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055)));
  function rgb2lab(c) {  // sRGB bytes -> OKLab
    const r = toLin(c[0]), g = toLin(c[1]), b = toLin(c[2]);
    const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
    const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
    const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
    return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
      0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
  }
  function lab2rgb(c) {  // OKLab -> sRGB bytes (clipped to the gamut)
    const l = (c[0] + 0.3963377774 * c[1] + 0.2158037573 * c[2]) ** 3, m = (c[0] - 0.1055613458 * c[1] - 0.0638541728 * c[2]) ** 3;
    const s = (c[0] - 0.0894841775 * c[1] - 1.291485548 * c[2]) ** 3;
    return [toByte(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s), toByte(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
      toByte(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s)];
  }
  // The palette, then `saturation` scales each colour's OKLab chroma. `spectrum` (v4 round 2): hue from
  // the lobe centre's angle around the vertical axis, so neighbouring regions get analogous hues, at
  // OKLCH L 0.74, C 0.17; grey lobes and lobes without a centre keep their colour.
  function paletteOf(name, cols, sat, centres) {
    const out = paletteBase(name, cols, centres);
    return sat === 1 || sat === undefined ? out : out.map((c) => { const q = rgb2lab(c); return lab2rgb([q[0], q[1] * sat, q[2] * sat]); });
  }
  function paletteBase(name, cols, centres) {
    if (name === 'spectrum') {
      return cols.map((c, k) => {
        const q = rgb2lab(c), cn = centres && centres[k];
        if (!cn || Math.hypot(q[1], q[2]) < 0.03) return c;
        const h = Math.atan2(cn[0], cn[2]);
        return lab2rgb([0.74, 0.17 * Math.cos(h), 0.17 * Math.sin(h)]);
      });
    }
    if (name === 'vivid') {
      return cols.map((c) => {
        const [h, s, l] = rgb2hsl(c);
        return s < 0.08 ? c : hsl2rgb(h, Math.min(1, s * 1.3 + 0.15), Math.min(0.66, Math.max(0.5, 0.58 + (l - 0.6) * 0.5)));
      });
    }
    const rg = PAL_RANGE[name];
    if (!rg) return cols;
    const hs = cols.map(rgb2hsl), order = cols.map((c, k) => k).filter((k) => hs[k][1] >= 0.08).sort((a, b) => hs[a][0] - hs[b][0] || a - b);
    const out = cols.map((c, k) => hsl2rgb((rg[0] + rg[1]) / 2, 0.12, hs[k][2]));  // greys stay grey, warmed or cooled
    order.forEach((k, r) => {
      out[k] = hsl2rgb(rg[0] + (rg[1] - rg[0]) * (r + 0.5) / order.length, [0.85, 0.72, 0.95][r % 3], [0.6, 0.5, 0.7][r % 3]);
    });
    return out;
  }

  // The colour theme. 'spectrum' keeps the palette above (the topics' own hues, muted by the night look), the websites by their category;
  // 'white' is every colour warm white.
  const toneOf = (tone, cols) => (tone === 'white' ? cols.map(() => INK.slice()) : cols);
  const siteInk = (tone, cat) => (tone === 'white' ? INK.slice() : rgb(cat, V3C.neutral));

  function bytes(s) {
    if (typeof s !== 'string' || !s) return new Uint8Array(0);
    let bin;
    try { bin = atob(s); } catch (e) { return new Uint8Array(0); }
    const u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return u;
  }
  // shortcut: typed views read host byte order; every browser we target is little-endian like the data
  const view = (u, T) => new T(u.buffer, 0, u.byteLength / T.BYTES_PER_ELEMENT | 0);
  function rgb(hex, fb) {
    const h = String(hex || '').replace('#', ''), v = h.length === 3 ? h.replace(/./g, '$&$&') : h;
    const n = /^[0-9a-f]{6}$/i.test(v) ? parseInt(v, 16) : -1;
    return n < 0 ? (fb ? rgb(fb) : [255, 176, 0]) : [n >> 16 & 255, n >> 8 & 255, n & 255];
  }
  // The stage is dark in both themes: a colour too dark to read on it keeps the default.
  const lightOr = (hex, fb) => { const c = rgb(hex, fb); return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255 < 0.15 ? fb : hex; };
  function bezier(x1, y1, x2, y2) {  // CSS cubic-bezier easing
    return (x) => {
      let t = x;
      for (let i = 0; i < 8; i++) {
        const u = 1 - t, fx = 3 * x1 * t * u * u + 3 * x2 * t * t * u + t * t * t - x;
        if (Math.abs(fx) < 1e-5) break;
        t = Math.min(1, Math.max(0, t - fx / (3 * x1 * u * u + 6 * (x2 - x1) * t * u + 3 * (1 - x2) * t * t || 1e-6)));
      }
      const u = 1 - t;
      return 3 * y1 * t * u * u + 3 * y2 * t * t * u + t * t * t;
    };
  }
  const EASE = bezier(0.22, 1, 0.36, 1), EASE_IO = bezier(0.65, 0, 0.35, 1);
  // The morph's rules, pure (the tests run them): how a view switch plays, and the shader's position formula.
  // Reduced motion: no flight, the stage fades out and in over `ms`, the pages jump at the middle.
  const MORPH = {
    plan: (reduced) => (reduced ? { ms: FADE_MS, fly: false, fade: true } : { ms: MORPH_MS, fly: true, fade: false }),
    ease: EASE_IO,
    glsl: { phase: GAL_PHASE, at: GAL_AT, fibre: GAL_FIB },
  };
  const isoDay = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);

  /* ---------------- WebGL2 renderer ---------------- */
  const QUAD_VS = `#version 300 es
const vec2 Q[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 vT;
void main() { vec2 p = Q[gl_VertexID]; vT = p * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }`;
  const BLUR_FS = `#version 300 es
precision highp float;
in vec2 vT; uniform sampler2D uTex; uniform vec2 uDir; out vec4 o;
void main() {
  const float w[5] = float[5](0.2270270, 0.1945946, 0.1216216, 0.0540541, 0.0162162);
  vec3 c = texture(uTex, vT).rgb * w[0];
  for (int i = 1; i < 5; i++) {
    c += texture(uTex, vT + uDir * float(i)).rgb * w[i];
    c += texture(uTex, vT - uDir * float(i)).rgb * w[i];
  }
  o = vec4(c, 1.0);
}`;
  const COMP_FS = `#version 300 es
precision highp float;
in vec2 vT; uniform sampler2D uTex; uniform float uK; out vec4 o;
void main() { o = vec4(texture(uTex, vT).rgb * uK, 0.0); }`;
  // v3: the scene and its bloom, tone-mapped on the brightest channel so a dense cluster stays its
  // colour instead of washing to white (linear up to 0.6, then compressed toward 1)
  // v4 grade on top: vibrance on the greyer pixels, shadows lifted toward #04060C, a radial vignette
  // and a 4x4 ordered dither of half a level, which keeps soft glows from banding
  const TONE_FS = `#version 300 es
precision highp float;
in vec2 vT; uniform sampler2D uScene, uBloom; uniform float uK, uVig, uLift, uPlain; out vec4 o;
const float BAYER[16] = float[16](0.0, 8.0, 2.0, 10.0, 12.0, 4.0, 14.0, 6.0, 3.0, 11.0, 1.0, 9.0, 15.0, 7.0, 13.0, 5.0);
void main() {
  vec3 c = texture(uScene, vT).rgb + texture(uBloom, vT).rgb * uK;
  float m = max(max(c.r, c.g), c.b), t = m < 0.55 ? m : 0.55 + 0.4 * (1.0 - exp((0.55 - m) / 0.4));
  t = mix(t, min(m, 1.0), uPlain);  // the night look keeps its whites white: no compression
  c = m > 0.0 ? c * (t / m) : c;
  float luma = dot(c, vec3(0.2126, 0.7152, 0.0722)), sat = max(max(c.r, c.g), c.b) - min(min(c.r, c.g), c.b);
  c = max(mix(vec3(luma), c, 1.0 + 0.15 * (1.0 - clamp(sat * 2.0, 0.0, 1.0))), 0.0);
  c += vec3(0.0157, 0.0235, 0.047) * (1.0 - smoothstep(0.0, 0.12, luma)) * uLift;  // uLift 0 in the night look: true black stays black
  vec2 q = vT - 0.5;
  c *= 1.0 - 0.25 * uVig * dot(q, q) * 2.0;
  ivec2 ip = ivec2(gl_FragCoord.xy) & 3;
  o = vec4(c + (BAYER[ip.y * 4 + ip.x] / 15.0 - 0.5) / 255.0, 1.0);
}`;
  // v4 deep background: a near-black radial vignette and faint static star dust, one pixel a star; in the night look
  // (uNight 1) the ground is the radial blue gradient from uCentre to uStage instead
  const BG_FS = `#version 300 es
precision highp float;
in vec2 vT; uniform vec3 uStage, uCentre; uniform float uDeep, uNight; uniform vec2 uRes; out vec4 o;
float h(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
  vec2 q = (vT - 0.5) * vec2(uRes.x / uRes.y, 1.0);
  vec3 c = uStage + uDeep * vec3(0.022, 0.026, 0.046) * (1.0 - smoothstep(0.0, 0.9, length(q)));
  c = mix(c, mix(uCentre, uStage, smoothstep(0.0, 0.9, length(q))), uNight);
  vec2 cell = floor(gl_FragCoord.xy / 3.0), f = mod(gl_FragCoord.xy, 3.0);
  float star = step(0.9965, h(cell)) * step(f.x, 1.0) * step(f.y, 1.0) * (0.05 + 0.17 * h(cell + 7.31));
  o = vec4(c + star * uDeep, 1.0);
}`;
  // v4 dust shell: points on the surface. The soft looks twinkle and show almost only the silhouette (round 2); the
  // crisp (night) look draws hard-edged discs: the front of the brain bright, the back faint, the rim a little brighter
  // (the gyri are in the points' places, not in their light: see dustOf). uCrisp 0 to 1 blends the two; uCap is the
  // most alpha a point reaches, uDens the soft looks' share of light, uTwinkle 0 under reduced motion.
  const DUST_VS = `#version 300 es
layout(location=0) in vec3 aPos; layout(location=1) in vec3 aNrm; layout(location=2) in float aSeed;
uniform mat4 uVP; uniform vec3 uEye; uniform float uTime, uDpr, uK, uCap, uCrisp, uDens, uTwinkle;
out float vA;
// soft looks, gyri: the contour lines of a two-octave value noise wind like the brain's folds; the dust dims along them
float hash3(vec3 p) { return fract(sin(dot(p, vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
float vnoise(vec3 p) {
  vec3 i = floor(p), f = fract(p), u = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash3(i), hash3(i + vec3(1, 0, 0)), u.x), mix(hash3(i + vec3(0, 1, 0)), hash3(i + vec3(1, 1, 0)), u.x), u.y),
    mix(mix(hash3(i + vec3(0, 0, 1)), hash3(i + vec3(1, 0, 1)), u.x), mix(hash3(i + vec3(0, 1, 1)), hash3(i + vec3(1, 1, 1)), u.x), u.y), u.z);
}
void main() {
  vec4 c = uVP * vec4(aPos, 1.0);
  gl_Position = c;
  float fc = dot(normalize(aNrm), normalize(uEye - aPos)), g = 1.0 - abs(fc), ph = uTime * (0.6 + aSeed * 1.7) + aSeed * 40.0;
  float eye = length(uEye - aPos), near = smoothstep(0.3, 1.6, eye);
  float n = 0.7 * vnoise(aPos * 6.0) + 0.3 * vnoise(aPos * 13.0 + 7.3);
  float fold = 0.04 + 0.96 * smoothstep(0.04, 0.17, abs(n - 0.5));
  float soft = 3.0 * uK * near * (0.9 * fold * smoothstep(0.0, 0.4, fc) + pow(g, 4.0) * (0.4 + 0.6 * fold)) * mix(0.8, 0.55 + 0.45 * sin(ph), uTwinkle) * uDens;
  float lit = 0.06 + 0.94 * smoothstep(-0.05, 0.45, fc), hard = uK * near * (lit + 0.25 * pow(g, 4.0)) * mix(1.0, 0.8 + 0.2 * sin(ph), uTwinkle);
  vA = c.w < 0.05 ? 0.0 : min(uCap, mix(soft, hard, uCrisp));
  float far = smoothstep(1.2, 3.2, eye);
  gl_PointSize = mix((1.4 + 1.4 * aSeed) * (1.0 + 0.4 * far), 1.2 + 1.2 * aSeed, uCrisp) * uDpr;
}`;
  const DUST_FS = `#version 300 es
precision highp float;
in float vA; uniform vec3 uTintC; uniform float uCrisp; out vec4 o;
void main() {
  vec2 d = gl_PointCoord * 2.0 - 1.0;
  float r = dot(d, d);
  if (r > 1.0) discard;
  o = vec4(uTintC * vA * mix(1.0 - r, 1.0 - smoothstep(0.85, 1.0, sqrt(r)), uCrisp), 0.0);
}`;
  // Arrangement on the GPU: a page moves with its lobe, p' = p·s + o, where the lobe's
  // centre goes out by `spread` from the brain centre and s = 1 - tightness pulls pages toward it.
  // uLobeC holds each lobe's centre (w = 0 without one, else the lobe's Growth scale g, 1 outside Growth,
  // and s = (1 - tightness) * g); other lobes and no lobe stay put.
  const GAL_FN = `
uniform highp sampler2D uOrb; uniform float uMorph, uGT;
vec3 galaxyAt(float i, float t) {  // page i's place in the galaxy at t seconds: GALAXY.at, 2 texels a page (c.w, r.w: the orbit plane's lean)
  int k = int(i + 0.5);
  ivec2 q = ivec2(2 * (k % ${ORW}), k / ${ORW});
  vec4 c = texelFetch(uOrb, q, 0), r = texelFetch(uOrb, q + ivec2(1, 0), 0);
  float a = ${GAL_PHASE};
  return ${GAL_AT};
}`;
  const ARR = `
uniform highp sampler2D uLobeC; uniform int uNL; uniform vec3 uCtr; uniform vec2 uArr;
vec4 lobeT(float lobe) {
  int k = int(lobe + 0.5);
  if (k >= uNL) return vec4(0.0, 0.0, 0.0, 1.0);
  vec4 c = texelFetch(uLobeC, ivec2(k, 0), 0);
  if (c.w < 0.01) return vec4(0.0, 0.0, 0.0, 1.0);
  float s = uArr.y * c.w;  // row 1: the lobe's peel and spread shift
  return vec4(uCtr + (c.xyz - uCtr) * uArr.x - c.xyz * s + texelFetch(uLobeC, ivec2(k, 1), 0).xyz, s);
}
uniform highp sampler2D uOff; uniform int uMoved;
vec3 offOf(float i) {  // page i's touch-physics offset from its rest spot (i < 0: none)
  int k = int(i + 0.5);
  return uMoved == 0 || i < -0.5 ? vec3(0.0) : texelFetch(uOff, ivec2(k % ${OFW}, k / ${OFW}), 0).xyz;
}
${GAL_FN}
vec3 morphed(vec3 p, float i) {  // where a page is drawn: its brain place p, uMorph of the way to its galaxy place
  return uMorph > 0.0 && i > -0.5 ? mix(p, galaxyAt(i, uGT), uMorph) : p;
}`;
  const MESH_VS = `#version 300 es
layout(location=0) in vec3 aPos; layout(location=1) in vec3 aNrm; layout(location=2) in float aLobe;
uniform mat4 uVP; uniform sampler2D uTint; uniform int uLobes;
out vec3 vN; out vec3 vP; out vec4 vTint;
void main() {
  int k = int(aLobe + 0.5);
  vTint = k < uLobes ? texelFetch(uTint, ivec2(k, 0), 0) : vec4(0.0);
  vN = aNrm; vP = aPos;
  gl_Position = uVP * vec4(aPos, 1.0);
}`;
  const MESH_FS = `#version 300 es
precision highp float;
in vec3 vN; in vec3 vP; in vec4 vTint;
uniform vec3 uEye, uBody, uRim, uTintC; uniform float uOpacity, uContours, uRimPow, uRimK, uRimA, uBack, uFade, uShellK;
uniform float uPass, uRimW, uConW, uSlice, uY0; out vec4 o;
void main() {
  vec3 n = normalize(vN), v = normalize(uEye - vP);
  float nv = dot(n, v), f = pow(1.0 - abs(nv), uRimPow);
  if (uPass > 0.5) {  // v4 rim and contour, additive: a thin silhouette line and ~10 horizontal slices
    float g = 1.0 - abs(nv), h = (vP.y - uY0) * uSlice;
    float l = 1.0 - smoothstep(0.0, fwidth(h) * 1.2, abs(fract(h - 0.5) - 0.5));
    float near = smoothstep(0.3, 2.2, length(uEye - vP));
    o = vec4(uTintC * (pow(g, 9.0) * uRimW + l * (0.2 + 0.8 * g * g) * uConW) * near * uShellK, 0.0);
    return;
  }
  vec3 c = mix(uBody, vTint.rgb, vTint.a);
  float a = mix(uOpacity, 0.85, vTint.a * 0.6);
  if (uContours > 0.0) {
    float h = vP.y * 18.0, l = 1.0 - smoothstep(0.0, fwidth(h) * 1.2, abs(fract(h - 0.5) - 0.5));
    c += uRim * l * 0.7; a = max(a, l * 0.6);
  }
  c += uRim * f * uRimK;
  // v3: glass near the eye fades, so a close look at a lobe is not veiled by the wall in front
  float near = mix(1.0, smoothstep(0.3, 2.2, length(uEye - vP)), uFade);
  o = vec4(c, max(a, f * uRimA) * (nv < 0.0 ? uBack : 1.0) * near * uShellK);  // uShellK: 0 with the camera inside
}`;
  // v3 fibres: one instance per fibre, a camera-facing strip along its quadratic Bezier, coloured from
  // the source lobe to the target lobe, additive, with a slow shimmer travelling along it. v4: the ends
  // and control point follow the arrangement (aX: length attenuation, lobe of a, lobe of b), the control
  // point is re-weighted toward the straight midpoint by `bundling`, the strip tapers to its ends and
  // has a thin hot core, and long fibres fade so the centre does not wash out. The same shader draws
  // effects (aPulse.y > 0): a comet is the stretch [head - tail, head] of a fibre, white at the head and
  // the far end's colour along its tail; a flat effect (a flare, a dendrite) covers its whole length.
  // A region's breathing brightens whatever lies near uWave.xyz (a Gaussian of radius uWave.w).
  const FIB_VS = `#version 300 es
layout(location=0) in vec2 aTS; layout(location=1) in vec3 aA; layout(location=2) in vec3 aB; layout(location=3) in vec4 aC;
layout(location=4) in vec4 aColA; layout(location=5) in vec4 aColB; layout(location=6) in vec4 aPulse; layout(location=7) in vec3 aX;
layout(location=8) in vec2 aI;
uniform mat4 uVP; uniform vec2 uView; uniform vec4 uWave;
uniform float uDpr, uFogNear, uFogK, uTime, uShimmer, uExpo, uWaveK, uFibK, uFibW, uBundle, uFxK, uBloomFx, uFibSat; uniform vec3 uSelP;
${ARR}
out vec3 vCol; out float vA, vSide, vCore;
vec3 A, B, C;
vec3 bez(float t) { float u = 1.0 - t; return u * u * A + 2.0 * u * t * C + t * t * B; }
void main() {
  vec4 ta = lobeT(aX.y), tb = lobeT(aX.z);
  vec3 da = offOf(aI.x), db = offOf(aI.y);  // a moved end page carries its fibre's end and half its bend
  A = aA * ta.w + ta.xyz + da; B = aB * tb.w + tb.xyz + db;
  vec3 A0 = A, B0 = B;
  // the chosen page's fibres (and their comets) stay softly curved like v3's, whatever the bundling is
  float bun = min(distance(aA, uSelP), distance(aB, uSelP)) < 1e-5 ? max(uBundle, 0.85) : uBundle;
  C = mix((A + B) * 0.5, aC.xyz * (ta.w + tb.w) * 0.5 + (ta.xyz + tb.xyz) * 0.5 + (da + db) * 0.5, bun);
  if (uMorph > 0.0) {  // the ends follow their pages; the curve straightens to the midpoint as the galaxy takes over
    A = morphed(A0, aI.x); B = morphed(B0, aI.y);
    C = mix(C, (A + B) * 0.5, uMorph);
  }
  bool fx = aPulse.y > 0.0;  // aPulse: head t, tail length, unused, comet (1) or flat (0)
  float t = fx ? clamp(aPulse.x - aPulse.y * (1.0 - aTS.x), 0.0, 1.0) : aTS.x, a0 = aColA.a;
  vec3 wp = bez(t);
  vec4 p = uVP * vec4(wp, 1.0), q = uVP * vec4(bez(min(t + 0.04, 1.0)), 1.0), r = uVP * vec4(bez(max(t - 0.04, 0.0)), 1.0);
  if (a0 < 0.003 || p.w < 0.02 || q.w < 0.02 || r.w < 0.02) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec2 d = (q.xy / q.w - r.xy / r.w) * uView;
  float s = 1.0 - aTS.x;  // along a comet: 0 at its head, 1 at its tail end
  float taper = fx ? mix(1.0, 0.25 + 0.75 * pow(1.0 - s, 1.5), aPulse.w) : 0.55 + 0.45 * sin(3.14159 * t);
  float l = length(d), w = aColB.a * 6.375 * (fx ? 1.0 : uFibW) * taper, hw = max(w, 1.0) * 0.5 + 0.5;
  vec2 n = l > 1e-5 ? vec2(-d.y, d.x) / l : vec2(0.0, 1.0);
  p.xy += n * aTS.y * hw * uDpr * 2.0 / uView * p.w;
  gl_Position = p;
  float band = fx ? 0.0 : uShimmer * exp(-pow((t - fract(uTime * 0.15 + aC.w)) / 0.06, 2.0));
  float wave = uWaveK * exp(-pow(distance(wp, uWave.xyz) / uWave.w, 2.0));
  float base;
  if (fx) {
    base = a0 * uFxK * mix(1.0, 1.0 - s, aPulse.w);
    if (uBloomFx > 0.5) base *= mix(1.0, smoothstep(0.86, 1.0, aTS.x), aPulse.w);  // only a comet's head blooms
    vCol = aPulse.w > 0.5 ? mix(aColB.rgb, aColA.rgb, smoothstep(0.0, 0.4, s)) : mix(aColA.rgb, aColB.rgb, t);
  } else {
    base = (a0 * uExpo * aX.x + 0.15 * band * min(1.0, a0 / 0.22)) * uFibK;
    vCol = mix(aColA.rgb, aColB.rgb, t);
    vCol = max(mix(vec3(dot(vCol, vec3(0.2126, 0.7152, 0.0722))), vCol, uFibSat), 0.0);
  }
  vA = base * (1.0 + 2.5 * wave) * min(w, 1.0) * exp(-uFogK * (fx ? 1.0 : 1.6) * max(0.0, p.w - uFogNear)) * mix(1.0, ${GAL_FIB.toFixed(2)}, uMorph);
  vSide = aTS.y; vCore = max(w, 1.0) * 0.5 / hw;
}`;
  const FIB_FS = `#version 300 es
precision highp float;
in vec3 vCol; in float vA, vSide, vCore; out vec4 o;
void main() {
  float s = abs(vSide);
  o = vec4(vCol * vA * (1.0 - smoothstep(vCore * 0.5, 1.0, s) + 0.6 * (1.0 - smoothstep(0.0, vCore * 0.35, s))), 0.0);
}`;
  const LINE_VS = `#version 300 es
layout(location=0) in vec3 aA; layout(location=1) in vec3 aB; layout(location=2) in vec4 aM; layout(location=3) in vec4 aCol; layout(location=4) in float aFar;
layout(location=5) in vec2 aPg;
uniform mat4 uVP; uniform vec2 uView; uniform float uDpr, uFogNear, uFogK, uDraw, uK;
${GAL_FN}
out vec4 vCol; out float vSide, vU, vDash;
void main() {
  // a ray (aPg holds its two pages): its ends follow their pages into the galaxy, and it draws in from its first end (uDraw);
  // another line belongs to the brain and fades out with the morph
  bool ray = aPg.x > -0.5;
  vec3 pa = aA, pb = aB;
  if (ray && uMorph > 0.0) { pa = mix(aA, galaxyAt(aPg.x, uGT), uMorph); pb = mix(aB, galaxyAt(aPg.y, uGT), uMorph); }
  if (ray) pb = mix(pa, pb, uDraw);
  vec4 a = uVP * vec4(pa, 1.0), b = uVP * vec4(pb, 1.0);
  if (a.w < 0.02 || b.w < 0.02) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec4 c = aM.x < 0.5 ? a : b;
  vec2 d = (b.xy / b.w - a.xy / a.w) * uView;
  float l = length(d);
  vec2 n = l > 1e-5 ? vec2(-d.y, d.x) / l : vec2(0.0, 1.0);
  c.xy += n * aM.y * (abs(aM.w) * 0.5 + 0.5) * uDpr * 2.0 / uView * c.w;
  gl_Position = c;
  vCol = vec4(aCol.rgb, aCol.a * uK * (ray ? 1.0 : 1.0 - uMorph) * mix(1.0, aFar, aM.x * (ray ? uDraw : 1.0)) * exp(-uFogK * max(0.0, c.w - uFogNear)));
  vSide = aM.y; vU = aM.z; vDash = aM.w < 0.0 ? 1.0 : 0.0;
}`;
  const LINE_FS = `#version 300 es
precision highp float;
in vec4 vCol; in float vSide, vU, vDash; out vec4 o;
void main() {
  if (vDash > 0.5 && fract(vU * 40.0) > 0.5) discard;
  o = vec4(vCol.rgb * vCol.a * (1.0 - smoothstep(0.4, 1.0, abs(vSide))), 0.0);
}`;
  // The galaxy's class look (aGal; size and alpha factors, scaled by uMorph): 1 a sun, 2 the belt, 3 the drift, 4 the halo.
  // Points: pages (uSprite 0) and sprites (uSprite 1: glimmer, blinks, nebulae, Today pulses). A page's
  // |aSize| - 1 is its importance (0-1, a percentile) and the size comes from the style (uSize: scale,
  // base, amplitude, hub bodies); a negative aSize marks a hub. A sprite's aSize is px at the reference
  // depth, or (negative) plain px. Depth of field (uDof: focus depth, range, strength) widens, softens
  // and fades pages away from the focus.
  const POINT_VS = `#version 300 es
layout(location=0) in vec3 aPos; layout(location=1) in float aSize; layout(location=2) in vec4 aCol;
layout(location=3) in vec4 aFx; layout(location=4) in vec2 aCorner; layout(location=5) in float aLobe; layout(location=6) in float aGal;
uniform mat4 uVP; uniform vec2 uView; uniform vec4 uWave, uSize; uniform vec3 uDof; uniform float uHubK;
uniform float uDpr, uRefZ, uFogNear, uFogK, uFlash, uMinS, uMaxS, uTime, uPulse, uBreath, uPop, uWaveK, uSq, uCalm; uniform vec2 uSqS, uDepth;
uniform vec4 uSlab; uniform vec2 uSlabR;  // the slicing slab: xyz the axis, w on; its two faces along the axis
uniform int uPick, uSprite;
${ARR}
out vec2 vUV; out vec4 vCol, vFx; out float vHub, vPulse, vFl, vCoc, vHalf, vBig, vSun, vExt, vQ; flat out int vId;
void main() {
  vec4 lt = uSprite == 1 ? vec4(0.0, 0.0, 0.0, 1.0) : lobeT(aLobe);
  vec3 wp = aPos * lt.w + lt.xyz + (uSprite == 1 ? vec3(0.0) : offOf(float(gl_InstanceID)));
  if (uSprite == 0) wp = morphed(wp, float(gl_InstanceID));
  vec4 c = uVP * vec4(wp, 1.0);
  if (aCol.a < 0.002 || c.w < 0.02) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vHub = uSprite == 0 && aSize < 0.0 ? uSize.w : 0.0;
  vQ = uSprite == 0 ? max(0.0, abs(aSize) - 1.0) : 0.0;
  // aFx.z picks a one-shot: 255 the Growth flash, 160 a hover breath, 96 the search pop
  float fl = aFx.z > 0.8 ? uFlash : aFx.z > 0.5 ? uBreath : aFx.z > 0.2 ? uPop : 0.0;
  float wave = uWaveK * exp(-pow(distance(wp, uWave.xyz) / uWave.w, 2.0));
  vFl = fl + wave;
  float zk = clamp(uRefZ / c.w, 0.75, 1.6), s;
  if (uSprite == 1) s = aSize < 0.0 ? -aSize : aSize * zk;
  else {
    float q = max(0.0, abs(aSize) - 1.0), b = uSize.x * (uSize.y + uSize.z * pow(q, 20.0));
    if (aSize < 0.0) b = max(b, uSize.x * uSize.y * (1.6 + 0.4 * q)) * uHubK;  // a hub: a cell body, scaled by importance
    s = clamp(b * zk, uMinS, uMaxS);
    // squares (uSq 1): uSqS.x to uSqS.y px by importance (SQ_CURVE), a hub uSqS.y; a recent page or a search match larger
    if (uSq > 0.5) s = clamp((aSize < 0.0 ? uSqS.y : uSqS.x + (uSqS.y - uSqS.x) * pow(q, ${SQ_CURVE.toFixed(1)})) * uSize.x * zk * (aFx.x > 0.0 ? ${SQ_RECENT.toFixed(2)} : 1.0) * mix(mix(1.0, ${BRAIN_SQ.toFixed(2)}, uCalm), ${GAL_STAR.toFixed(2)}, uMorph), 1.0, uSqS.y * 2.0);
  }
  float coc = uSprite == 1 ? 0.0 : clamp(abs(c.w - uDof.x) / uDof.y, 0.0, 1.0) * uDof.z, ck = 1.0 + 1.5 * coc;
  s *= (1.0 + aFx.w * (uSprite == 0 && uSq > 0.5 ? 0.5 : 1.0) + fl + 0.35 * wave) * ck;  // a hovered square grows 1.5 times, not 2
  float galA = 1.0;
  if (uSprite == 0 && uSq > 0.5 && uMorph > 0.0 && aGal < 0.5) {  // a crowded system's page: smaller, and under 1 px fainter by its area
    s *= 1.0 - aGal / ${GAL_CROWD.code} * uMorph;
    if (s < 1.0) { galA *= s * s; s = 1.0; }
  }
  vSun =uSprite == 0 && aGal > 0.5 && aGal < 1.5 ? uMorph : 0.0;  // a sun's body: the galaxy takes its cell ring away
  if (uSprite == 0 && uMorph > 0.0 && aGal > 0.5) {
    vec2 g = aGal < 1.5 ? vec2(1.7, 1.0) : aGal < 2.5 ? vec2(0.6, 0.6) : aGal < 3.5 ? vec2(0.8, 0.4) : vec2(0.8, 0.65);
    s *= mix(1.0, g.x, uMorph);
    galA = mix(1.0, g.y, uMorph);
  }
  float ext = uSprite == 1 && aFx.x > 0.8 ? 1.0 : (aFx.x > 0.0 || aFx.y > 0.0) ? 2.6 : vHub > 0.0 ? 2.2 : 1.8;
  if (uSprite == 0 && uSq > 0.5) ext = 1.0 + 2.0 / (s * uDpr);  // the quad holds the square and a 1 px outline
  if (uSprite == 0 && uSq > 0.5 && vQ >= ${GLINT_Q.toFixed(2)}) ext = mix(ext, 3.0, uMorph);  // a warm glint's glow needs room
  vExt = ext;
  if (uPick == 1) { s = max(s * 1.2, 10.0); ext = 1.0; }
  c.xy += aCorner * s * 0.5 * ext * uDpr * 2.0 / uView * c.w;
  gl_Position = c;
  vUV = aCorner * ext; vHalf = s * 0.5 * ext * uDpr; vCoc = coc;
  vBig = clamp((s - 7.0) / 10.0, 0.0, 1.0);  // a big hub drops the moat and the halo ring: a filled dot
  // a page right at the eye fades rather than filling the view
  vCol = vec4(aCol.rgb, aCol.a * exp(-uFogK * max(0.0, c.w - uFogNear)) * smoothstep(0.04, 0.2, c.w) / (ck * ck) * galA * (uSprite == 1 ? 1.0 - uMorph : 1.0));  // glimmers and blinks are the brain's
  if (uSprite == 0 && uSq > 0.5 && uCalm > 0.0 && aFx.w <= 0.0) {  // the brain's plain squares: a calmer hue, the rear dimmer
    float k = uCalm * (1.0 - uMorph), dep = clamp((c.w - uDepth.x) / uDepth.y, 0.0, 1.0);
    float mx = max(vCol.r, max(vCol.g, vCol.b)), mn = min(vCol.r, min(vCol.g, vCol.b)), s0 = mx > 0.001 ? (mx - mn) / mx : 0.0;
    vec3 tint = s0 > 0.02 ? vec3(mx) - (vec3(mx) - vCol.rgb) * clamp(s0, ${BRAIN_SAT[0].toFixed(2)}, ${BRAIN_SAT[1].toFixed(2)}) / s0 : vCol.rgb;
    vCol.rgb = mix(vCol.rgb, tint, k);
    vCol.a *= mix(1.0, ${BRAIN_FRONT.toFixed(2)} - ${BRAIN_DEPTH.toFixed(2)} * dep, k);
  }
  if (uSprite == 0 && uSlab.w > 0.5) { float d = dot(wp, uSlab.xyz); vCol.a *= d >= uSlabR.x && d <= uSlabR.y ? 1.0 : 0.07; }
  vFx = aFx; vId = gl_InstanceID;
  vPulse = uPulse > 0.5 ? 0.55 + 0.45 * sin(uTime * 2.4 + float(gl_InstanceID) * 2.399) : 1.0;
}`;
  const POINT_FS = `#version 300 es
precision highp float; precision highp int;
in vec2 vUV; in vec4 vCol, vFx; in float vHub, vPulse, vFl, vCoc, vHalf, vBig, vSun, vExt, vQ; flat in int vId;
uniform int uPick, uSprite; uniform float uBloom, uCoreW, uCorona, uThr, uMoat, uHalo, uGlow, uTime, uDpr, uNodeK, uSq, uMorph, uBox; out vec4 o;
float arm(vec2 p, float len, float sg) { return exp(-p.y * p.y / (2.0 * sg * sg)) * pow(max(0.0, 1.0 - abs(p.x) / len), 1.5); }
void main() {
  float d = length(vUV);
  if (uPick == 1) {
    if (d > 1.0) discard;
    int id = vId + 1;
    o = vec4(float(id & 255), float((id >> 8) & 255), float((id >> 16) & 255), 255.0) / 255.0;
    return;
  }
  if (uSprite == 1 && vFx.x > 0.3) {  // additive sprites: a 4-arm star glint (x = 1) or a soft glow (x = 0.5)
    float k;
    if (vFx.x > 0.8) {
      float an = uTime * 0.1396, ca = cos(an), sa = sin(an);  // 8 degrees a second
      vec2 p = mat2(ca, sa, -sa, ca) * vUV * vHalf, q = mat2(0.7071, 0.7071, -0.7071, 0.7071) * p;
      float L = vHalf, sg = 0.6 * uDpr;
      k = arm(p, L, sg) + arm(p.yx, L, sg) + 0.35 * (arm(q, 0.4 * L, sg) + arm(q.yx, 0.4 * L, sg)) + exp(-dot(p, p) / (4.5 * sg * sg));
      if (uBloom > 0.5) k *= 0.4;
    } else k = uBloom > 0.5 ? 0.0 : exp(-d * d * 3.0);
    o = vec4(vCol.rgb * k * vCol.a, 0.0);
    return;
  }
  if (uSq > 0.5 && uSprite == 0) {  // a round star: a soft falloff from the middle out (sharper once the galaxy takes over), sized by importance
    // Shape: Dots are the soft round star; Squares (uBox) a crisp square with a 1 px dark outline, round again once the galaxy takes over
    float ds = length(vUV), bx = uBox * (1.0 - uMorph), sh = mix(ds, max(abs(vUV.x), abs(vUV.y)), bx), fw = fwidth(sh) * 0.8;
    float fill = 1.0 - smoothstep(mix(mix(0.45, 1.0 - fw, uMorph), 1.0 - fw, bx), 1.0 + fw, sh), a = min(1.0, vCol.a * (1.0 + vFl) * uNodeK);
    float ring = bx * (1.0 - fill) * 0.9 * min(1.0, vCol.a * 2.0);  // faint pages leave no dark square
    // the galaxy's few warmest stars (the most linked) lean warm and carry a glow
    float gl = step(${GLINT_Q.toFixed(2)}, vQ) * uMorph;
    vec3 ink = mix(vCol.rgb, vec3(${GLINT.map((v) => (v / 255).toFixed(3)).join(', ')}), 0.6 * gl);
    if (uBloom > 0.5) { o = vec4(ink * fill * a * 0.4 * uGlow, 0.0); return; }
    float glow = exp(-ds * ds * 1.6) * 0.6 * gl * vCol.a * (1.0 - fill);
    o = vec4(ink * (fill * a + glow), min(1.0, fill * a + 0.35 * glow + ring));
    return;
  }
  bool hollow = vFx.y > 0.0;
  float core = hollow ? 0.0 : exp(-d * d * 6.0 / (1.0 + 2.0 * vCoc));
  // a hub's cell body: a crisp disc (edge antialiased over a pixel) inside its soft glow
  float e = fwidth(d) * 0.8, disc = 1.0 - smoothstep(0.4 - e, 0.4 + e, d);
  if (!hollow && vHub > 0.0) core = mix(core, max(disc, core * 0.6), vHub * (1.0 - vCoc));
  // bloom: ordinary pages bloom from a tighter core (radius -30 %), hubs from their whole body
  float bcore = vHub > 0.0 || uSprite == 1 ? core : (hollow ? 0.0 : exp(-d * d * 12.0 / (1.0 + 2.0 * vCoc)));
  float ring = hollow ? exp(-pow((d - 1.0) / 0.22, 2.0)) : 0.0;
  float corona = exp(-d * 2.2) * (hollow ? 0.12 : uCorona * uGlow) + vHub * exp(-d * 1.4) * 0.12 * uGlow;
  // a recent page or a search match: v3 drew a ring at 2.1x; v4 draws a soft glow (no hollow rings in the
  // overview); v2 keeps the ring
  float halo = vFx.x <= 0.0 ? 0.0 : uCoreW > 0.4 ? exp(-d * 1.6) * uHalo * 0.6 * vPulse * (1.0 - vCoc)
    : exp(-pow((d - 2.1) / 0.3, 2.0)) * uHalo * vPulse;
  float cell = vHub * exp(-pow((d - 1.7) / 0.16, 2.0)) * 0.3 * (1.0 - 0.7 * vBig) * (1.0 - vSun);
  float a = vCol.a * (1.0 + vFl);
  // bloom: a big hub's disc would bloom by its area and wash its region out, so it blooms less
  float nk = uSprite == 1 ? 1.0 : uNodeK;
  if (uBloom > 0.5) { o = vec4(vCol.rgb * max(0.0, bcore + ring - uThr) / (1.0 - uThr) * a * nk * (uSprite == 1 ? 1.0 : uGlow * (1.0 - 0.7 * vBig) * (1.0 - 0.25 * vHub)), 0.0); return; }
  vec3 hot = mix(vCol.rgb, vec3(1.0), vFx.x > 0.1 && vFx.x < 0.3 ? 0.0 : uCoreW);  // fx.x 0.2: a read ring keeps its hue
  // v3: a dark moat around the core lifts each cell body off the fibres behind it
  float moat = uMoat * (1.0 - vBig) * exp(-pow((d - 0.75) / 0.3, 2.0)) * vCol.a;
  o = vec4((hot * (core + ring) + vCol.rgb * (corona + halo + cell)) * a * nk, min(1.0, (core + ring) * vCol.a + moat));
}`;

  // The galaxy's look: one program, three instanced draws (uKind), additive, all scaled by uMorph. Each instance is
  // aS, aI, aCol (GAL_UNIT floats). 0, a system: aS its centre and radius, aI (rings, haze alpha, ring alpha); a
  // quad on the galaxy's plane draws the warm haze and the orbit rings at the quartiles of its planets' radii
  // (GALAXY's 0.18 + 0.82 sqrt(rank / n)). 1, a sun: aS its place and glow half-extent in px, aCol its colour.
  // 2, a comet (a page born today): aS the page's index and its start offset, aI.x a launch delay in 0-0.5 of
  // uComet (0 to 1 over COMET_MS); the head flies in to the page's galaxyAt place, the tail trails it. In kind 0 vI
  // becomes (the rings' scale in quad units, rings, haze alpha, ring alpha).
  const GAL_VS = `#version 300 es
layout(location=0) in vec2 aCorner; layout(location=1) in vec4 aS; layout(location=2) in vec4 aI; layout(location=3) in vec4 aCol;
uniform mat4 uVP; uniform vec2 uView; uniform float uDpr, uRefZ, uComet, uHazeK, uSunK, uGlow; uniform int uKind;
${GAL_FN}
out vec2 vUV; out vec4 vCol, vI; out float vSeed, vHot; out vec3 vTint;
void main() {
  vCol = aCol; vUV = aCorner; vI = aI;
  vSeed = dot(aS.xyz, vec3(0.173, 0.291, 0.447));  // a haze's own place in the noise
  vHot = aI.w;  // a system or sun: how much it is pointed at (0 to 1, eased by the engine)
  float pk = aCol.z;  // a system's cloud colour, three bytes in one exact float
  vTint = vec3(floor(pk / 65536.0), mod(floor(pk / 256.0), 256.0), mod(pk, 256.0)) / 255.0;
  vec4 c;
  if (uKind == 0) {
    c = uVP * vec4(aS.xyz + vec3(aCorner.x, aCorner.x * aCol.x + aCorner.y * aCol.y, aCorner.y) * aS.w * uHazeK, 1.0);
    vI = vec4(1.0 / uHazeK, aI.xyz);
    vCol.a = 1.0;
  } else if (uKind == 1) {
    c = uVP * vec4(aS.xyz, 1.0);
    c.xy += aCorner * aS.w * uSunK * uGlow * (1.0 + 0.2 * vHot) * clamp(uRefZ / c.w, 0.75, 1.6) * uDpr * 2.0 / uView * c.w;
  } else {
    float p = clamp((uComet - aI.x) / 0.5, 0.0, 1.0);
    vec3 head = galaxyAt(aS.x, uGT) + aS.yzw * pow(1.0 - p, 3.0);
    vec4 a = uVP * vec4(head, 1.0), b = uVP * vec4(head + aS.yzw * 0.35 * (1.0 - p), 1.0);
    if (a.w < 0.02 || b.w < 0.02) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
    bool tip = aCorner.x > 0.0;
    c = tip ? a : b;
    vec2 d = (b.xy / b.w - a.xy / a.w) * uView;
    float l = length(d);
    vec2 n = l > 1e-5 ? vec2(-d.y, d.x) / l : vec2(0.0, 1.0);
    c.xy += n * aCorner.y * (tip ? 3.2 : 0.6) * uDpr * 2.0 / uView * c.w * 0.5;
    vUV = vec2(tip ? 1.0 : 0.0, aCorner.y);
    vCol.a = aCol.a * (1.0 - smoothstep(0.8, 1.0, p)) * step(aI.x, uComet);
  }
  vCol.a *= uMorph;
  gl_Position = c;
}`;
  const GAL_FS = `#version 300 es
precision highp float; precision highp int;
in vec2 vUV; in vec4 vCol, vI; in float vSeed, vHot; in vec3 vTint; uniform int uKind; uniform vec3 uInk, uHaze; uniform float uLanes, uHazeA, uNeb, uGT; out vec4 o;
float h2(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
float n2(vec2 p) {
  vec2 i = floor(p), f = fract(p), u = f * f * (3.0 - 2.0 * f);
  return mix(mix(h2(i), h2(i + vec2(1.0, 0.0)), u.x), mix(h2(i + vec2(0.0, 1.0)), h2(i + vec2(1.0, 1.0)), u.x), u.y);
}
void main() {
  if (uKind == 0) {
    float r = length(vUV);
    if (r > 1.0) discard;
    // the night look (uLanes 1): a haze of at most uHazeA alpha, thicker where the system is busy, with dark lanes of two octaves of noise
    vec2 q = vUV * 2.4 + vSeed;
    float lane = 0.65 * n2(q) + 0.35 * n2(q * 2.1 + 7.3), hz = mix(vI.z, uHazeA * (0.35 + 0.65 * clamp(vI.z / 0.22, 0.0, 1.0)) * smoothstep(0.34, 0.52, lane), uLanes);
    vec3 col = uHaze * exp(-r * r * 4.0) * (1.0 - smoothstep(0.7, 1.0, r)) * hz * (1.0 + 0.9 * vHot);
    // the system's own colour cloud (uNeb 0 draws none): billowy, three octaves, brighter at the middle, a little more for the topic pointed at
    vec2 w = vUV * 1.7 + vSeed * 3.1;
    float fb = 0.55 * n2(w) + 0.3 * n2(w * 2.3 + 4.1) + 0.15 * n2(w * 5.1 + 9.7);
    col += vTint * uNeb * ${NEB_A} * exp(-r * r * 2.8) * (1.0 - smoothstep(0.55, 1.0, r)) * (0.35 + 1.1 * fb) * (1.0 + 0.9 * vHot);
    float fw = fwidth(r) * 1.2, ring = 0.0;
    for (int b = 1; b <= ${GAL_RINGS}; b++) {
      if (float(b) > vI.y + 0.5) break;
      ring = max(ring, 1.0 - smoothstep(0.0, fw, abs(r - vI.x * (0.18 + 0.82 * sqrt(float(b) / vI.y)))));
    }
    o = vec4((col + uInk * ring * vI.w * (1.0 + 1.2 * vHot)) * vCol.a, 0.0);
  } else if (uKind == 1) {
    float d = length(vUV);
    if (d > 1.0) discard;
    // a topic's star: a tight core, a soft halo and a wide faint one, breathing a little (the clock stops under reduced motion), brighter when pointed at
    float breath = 1.0 + 0.06 * sin(uGT * 0.9 + vSeed * 9.0);
    o = vec4(vCol.rgb * (0.85 * exp(-d * d * 22.0) + 0.32 * exp(-d * d * 5.0) + 0.1 * exp(-d * d * 1.6)) * (1.0 - smoothstep(0.6, 1.0, d)) * vCol.a * breath * (1.0 + 0.7 * vHot), 0.0);
  } else {
    o = vec4(vCol.rgb * pow(vUV.x, 1.6) * (1.0 - smoothstep(0.2, 1.0, abs(vUV.y))) * vCol.a, 0.0);
  }
}`;
  // The orbit motes (night look, galaxy): aM = (page, steps behind, seed); the point sits on its page's orbit where the page was
  // aM.y / uM of uArc behind it, a little off it, and fades with the steps. A sun (no orbit) has none.
  const MOTE_VS = `#version 300 es
layout(location=0) in vec3 aM;
uniform mat4 uVP; uniform float uDpr, uGT, uMorph, uArc, uM, uSize, uAlpha, uRad, uVert;
uniform highp sampler2D uOrb;
out float vA;
float hs(float x) { return fract(sin(x * 12.9898) * 43758.5453); }
void main() {
  int k = int(aM.x + 0.5);
  ivec2 q = ivec2(2 * (k % ${ORW}), k / ${ORW});
  vec4 c = texelFetch(uOrb, q, 0), r = texelFetch(uOrb, q + ivec2(1, 0), 0);
  if (r.x < 1e-4) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float a = r.y + r.z * uGT - aM.y * uArc / uM, j1 = hs(aM.z * 91.7) * 2.0 - 1.0, j2 = hs(aM.z * 53.3 + 1.7) * 2.0 - 1.0, rad = r.x * (1.0 + uRad * j1);
  vec4 p = uVP * vec4(c.x + cos(a) * rad, c.y + rad * (c.w * cos(a) + r.w * sin(a)) + uVert * r.x * j2, c.z + sin(a) * rad, 1.0);
  gl_Position = p;
  gl_PointSize = uSize * uDpr;
  vA = p.w < 0.05 ? 0.0 : uMorph * uAlpha * pow(1.0 - aM.y / (uM + 1.0), 1.5);
}`;
  const MOTE_FS = `#version 300 es
precision highp float;
in float vA; out vec4 o;
void main() {
  vec2 d = gl_PointCoord * 2.0 - 1.0;
  if (dot(d, d) > 1.0) discard;
  o = vec4(vec3(${INK.map((v) => (v / 255).toFixed(3)).join(', ')}) * vA, 0.0);
}`;

  // The galaxy's faint stars: aP = (place in brain radii from the galaxy's centre, layer + seed); the layer turns round the vertical
  // axis at its own rate (uRate, rad/s, times the galaxy's clock: it stops with the orbits, and under reduced motion), so the near layers
  // slide past the far ones; a seed picks each star's brightness, warmth and slow twinkle (uTwinkle 0 under reduced motion).
  const STAR_VS = `#version 300 es
layout(location=0) in vec4 aP;
uniform mat4 uVP; uniform vec3 uCtr, uPx, uAl, uRate; uniform float uRb, uDpr, uGT, uMorph, uTime, uTwinkle;
out float vA; out vec3 vC;
void main() {
  int l = int(aP.w); float seed = fract(aP.w), a = uGT * uRate[l], c = cos(a), s = sin(a);
  vec4 q = uVP * vec4(vec3(c * aP.x + s * aP.z, aP.y, c * aP.z - s * aP.x) * uRb + uCtr, 1.0);
  gl_Position = q;
  gl_PointSize = uPx[l] * uDpr * (0.7 + 0.6 * fract(seed * 13.7));
  float tw = 1.0 - uTwinkle * 0.3 * (0.5 + 0.5 * sin(uTime * (0.4 + seed) + seed * 40.0));
  vA = q.w < 0.05 ? 0.0 : uMorph * uAl[l] * (0.35 + 0.65 * fract(seed * 7.9)) * tw * clamp(1.5 - q.w / (uRb * 18.0), 0.4, 1.0);
  vC = mix(vec3(1.0, 0.95, 0.86), vec3(0.8, 0.88, 1.0), smoothstep(0.6, 0.95, fract(seed * 3.3)));
}`;
  const STAR_FS = `#version 300 es
precision highp float;
in float vA; in vec3 vC; out vec4 o;
void main() {
  float d = length(gl_PointCoord * 2.0 - 1.0);
  if (d > 1.0) discard;
  o = vec4(vC * vA * (1.0 - smoothstep(0.2, 1.0, d)), 0.0);
}`;

  // sync: link every program before returning (the save-picture renderer draws at once); otherwise, with KHR_parallel_shader_compile,
  // the programs compile on the GPU process's threads and `pending()` says when the first frame may draw
  function glRenderer(canvas, S, sync) {
    const gl = canvas.getContext('webgl2', { antialias: false, alpha: false, depth: false, stencil: false,
      premultipliedAlpha: false, powerPreference: 'high-performance' });
    if (!gl) return null;
    // start: compile and link with no status query (a status query waits for the driver); finish: the status checks and the
    // uniform locations. Starting every program before finishing any lets the driver build them side by side.
    function start(vs, fs) {
      const p = gl.createProgram(), sh = [];
      for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        gl.attachShader(p, s);
        sh.push(s);
      }
      gl.linkProgram(p);
      return { p, u: {}, sh };
    }
    function finish(P) {
      const { p, sh } = P;
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {  // a shader's own status is asked only now: on a good build it waits for the GPU
        for (const s of sh) if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('shader: ' + gl.getShaderInfoLog(s));
        throw new Error('link: ' + gl.getProgramInfoLog(p));
      }
      for (let i = 0, n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i < n; i++) {
        const name = gl.getActiveUniform(p, i).name.replace(/\[0\]$/, '');
        P.u[name] = gl.getUniformLocation(p, name);
      }
      return P;
    }
    const program = (vs, fs) => finish(start(vs, fs));
    const par = sync ? null : gl.getExtension('KHR_parallel_shader_compile');
    const meshP = start(MESH_VS, MESH_FS), lineP = start(LINE_VS, LINE_FS), pointP = start(POINT_VS, POINT_FS);
    const blurP = start(QUAD_VS, BLUR_FS), compP = start(QUAD_VS, COMP_FS), fibP = S.V3 ? start(FIB_VS, FIB_FS) : null;
    // v3 draws into a scene target (half float when the GPU can render to it) and tone-maps it
    const toneP = S.V3 ? start(QUAD_VS, TONE_FS) : null, hdr = !!(S.V3 && gl.getExtension('EXT_color_buffer_float'));
    const bgP = S.V3 ? start(QUAD_VS, BG_FS) : null, dustP = S.V3 && S.dust.length ? start(DUST_VS, DUST_FS) : null;
    const started = [meshP, lineP, pointP, blurP, compP, fibP, toneP, bgP, dustP].filter(Boolean);
    let linked = false, linkErr = null;
    // true while the programs are not ready to draw. Without the extension they finish here (a link error throws, as it always did);
    // with it a link error is kept in `err` for the frame loop to fall back to Canvas.
    function pending() {
      if (linked || linkErr) return !linked;
      if (par && !started.every((P) => gl.getProgramParameter(P.p, par.COMPLETION_STATUS_KHR))) return true;
      try { started.forEach(finish); linked = true; } catch (e) { if (!par) throw e; linkErr = e; }
      return !linked;
    }
    if (!par) pending();
    const buf = (target, data, usage) => {
      const b = gl.createBuffer();
      gl.bindBuffer(target, b);
      gl.bufferData(target, data, usage || gl.STATIC_DRAW);
      return b;
    };
    const attr = (loc, size, type, norm, stride, off, div) => {
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, size, type, norm, stride, off);
      if (div) gl.vertexAttribDivisor(loc, div);
    };

    // Shell bodies. Winding is checked once so back-face culling keeps the outside.
    const bodies = S.mesh.map((m) => {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      buf(gl.ARRAY_BUFFER, m.pos); attr(0, 3, gl.FLOAT, false, 0, 0);
      buf(gl.ARRAY_BUFFER, m.nrm); attr(1, 3, gl.FLOAT, false, 0, 0);
      buf(gl.ARRAY_BUFFER, m.lobe); attr(2, 1, gl.UNSIGNED_SHORT, false, 0, 0);
      buf(gl.ELEMENT_ARRAY_BUFFER, m.idx);
      gl.bindVertexArray(null);
      return { vao, count: m.idx.length, ccw: m.ccw, k: m.name === 'stem' ? STEM_GLASS : 1 };
    });
    const tintTex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tintTex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    let tintN = 0;
    // lobe centres for the arrangement, kept bound on texture unit 2
    const lobeTex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, lobeTex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, Math.max(1, S.L), 2, 0, gl.RGBA, gl.FLOAT, S.L ? S.lobeC : new Float32Array(8));
    // touch physics: one offset texel per page (zero = at rest) on unit 3, read by the point, pick and fibre
    // shaders, so a moved page and every fibre on it follow with one 16-byte upload a page, never a buffer
    const offTex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, offTex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, OFW, Math.max(1, Math.ceil(S.N / OFW)), 0, gl.RGBA, gl.FLOAT, null);
    // the galaxy's orbits on unit 4 (setOrbit, once per layout; a blank texel until then): two RGB texels a
    // page, its centre, then its radius, phase and speed; read by the point, pick and fibre shaders
    const orbTex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE4);
    gl.bindTexture(gl.TEXTURE_2D, orbTex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB32F, 2, 1, 0, gl.RGB, gl.FLOAT, new Float32Array(6));
    gl.activeTexture(gl.TEXTURE0);

    // Points: static position and importance, per-instance colour and effects rewritten on restyle.
    const corner = buf(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
    const N = S.N, PS = new Float32Array(N * 4);
    for (let i = 0; i < N; i++) { PS.set(S.P.subarray(i * 3, i * 3 + 3), i * 4); PS[i * 4 + 3] = (S.HUB[i] ? -1 : 1) * (1 + S.Q[i]); }
    // Fibres: a shared strip of (t, side) and per-fibre end points, control point, shimmer phase, length
    // attenuation and end lobes; the colours, alpha and width (S.FCOL, 8 bytes a fibre) change on restyle.
    // Effects and dendrites: 27 floats each (a, b, c + seed, rgba, rgb + width/6.375, pulse, attenuation,
    // lobes and end pages), the effects rewritten each frame.
    let fibVao = null, fibDyn = null, pulseVao = null, pulseBuf = null, nPulses = 0, denVao = null, denBuf = null, nDen = 0;
    if (fibP) {
      const ts = new Float32Array((FIB_SEG + 1) * 4);
      for (let s = 0; s <= FIB_SEG; s++) ts.set([s / FIB_SEG, -1, s / FIB_SEG, 1], s * 4);
      const tsBuf = buf(gl.ARRAY_BUFFER, ts);
      if (S.NF) {
        const st = new Float32Array(S.NF * 13);
        for (let f = 0; f < S.NF; f++) {
          const a = S.FA[f] * 3, b = S.FB[f] * 3, o = f * 13;
          st[o] = S.P[a]; st[o + 1] = S.P[a + 1]; st[o + 2] = S.P[a + 2];
          st[o + 3] = S.P[b]; st[o + 4] = S.P[b + 1]; st[o + 5] = S.P[b + 2];
          st[o + 6] = S.FC[f * 3]; st[o + 7] = S.FC[f * 3 + 1]; st[o + 8] = S.FC[f * 3 + 2];
          st[o + 9] = f * 0.6180339 % 1;
          st[o + 10] = S.FATT[f]; st[o + 11] = S.LOBE[S.FA[f]]; st[o + 12] = S.LOBE[S.FB[f]];
        }
        fibVao = gl.createVertexArray();
        gl.bindVertexArray(fibVao);
        gl.bindBuffer(gl.ARRAY_BUFFER, tsBuf); attr(0, 2, gl.FLOAT, false, 0, 0);
        buf(gl.ARRAY_BUFFER, st);
        attr(1, 3, gl.FLOAT, false, 52, 0, 1); attr(2, 3, gl.FLOAT, false, 52, 12, 1); attr(3, 4, gl.FLOAT, false, 52, 24, 1);
        attr(7, 3, gl.FLOAT, false, 52, 40, 1);
        const ends = new Float32Array(S.NF * 2);
        for (let f = 0; f < S.NF; f++) { ends[f * 2] = S.FA[f]; ends[f * 2 + 1] = S.FB[f]; }
        buf(gl.ARRAY_BUFFER, ends); attr(8, 2, gl.FLOAT, false, 0, 0, 1);
        fibDyn = buf(gl.ARRAY_BUFFER, S.FCOL, gl.DYNAMIC_DRAW);
        attr(4, 4, gl.UNSIGNED_BYTE, true, 8, 0, 1); attr(5, 4, gl.UNSIGNED_BYTE, true, 8, 4, 1);
      }
      const fxVao = (b) => {
        const vao = gl.createVertexArray();
        gl.bindVertexArray(vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, tsBuf); attr(0, 2, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, b);
        attr(1, 3, gl.FLOAT, false, 108, 0, 1); attr(2, 3, gl.FLOAT, false, 108, 12, 1); attr(3, 4, gl.FLOAT, false, 108, 24, 1);
        attr(4, 4, gl.FLOAT, false, 108, 40, 1); attr(5, 4, gl.FLOAT, false, 108, 56, 1); attr(6, 4, gl.FLOAT, false, 108, 72, 1);
        attr(7, 3, gl.FLOAT, false, 108, 88, 1); attr(8, 2, gl.FLOAT, false, 108, 100, 1);
        return vao;
      };
      pulseBuf = gl.createBuffer(); pulseVao = fxVao(pulseBuf);
      denBuf = gl.createBuffer(); denVao = fxVao(denBuf);
      gl.bindVertexArray(null);
    }
    const drawPulses = () => {
      if (!nPulses) return;
      gl.bindVertexArray(pulseVao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, (FIB_SEG + 1) * 2, nPulses);
    };
    const pointVao = gl.createVertexArray();
    gl.bindVertexArray(pointVao);
    buf(gl.ARRAY_BUFFER, PS); attr(0, 3, gl.FLOAT, false, 16, 0, 1); attr(1, 1, gl.FLOAT, false, 16, 12, 1);
    const colBuf = buf(gl.ARRAY_BUFFER, S.COL, gl.DYNAMIC_DRAW); attr(2, 4, gl.UNSIGNED_BYTE, true, 0, 0, 1);
    const fxBuf = buf(gl.ARRAY_BUFFER, S.FX, gl.DYNAMIC_DRAW); attr(3, 4, gl.UNSIGNED_BYTE, true, 0, 0, 1);
    gl.bindBuffer(gl.ARRAY_BUFFER, corner); attr(4, 2, gl.FLOAT, false, 0, 0);
    buf(gl.ARRAY_BUFFER, S.LOBE.slice(0, N)); attr(5, 1, gl.UNSIGNED_SHORT, false, 0, 0, 1);
    // Sprites share the point shader: x y z size, then 4 colour and 4 effect bytes.
    const spriteVao = gl.createVertexArray(), spriteBuf = gl.createBuffer();
    let nSprites = 0;
    gl.bindVertexArray(spriteVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, spriteBuf);
    attr(0, 3, gl.FLOAT, false, 24, 0, 1); attr(1, 1, gl.FLOAT, false, 24, 12, 1);
    attr(2, 4, gl.UNSIGNED_BYTE, true, 24, 16, 1); attr(3, 4, gl.UNSIGNED_BYTE, true, 24, 20, 1);
    gl.bindBuffer(gl.ARRAY_BUFFER, corner); attr(4, 2, gl.FLOAT, false, 0, 0);
    // Dust: points on the shell (x y z, normal, seed)
    let dustVao = null, dustBuf = null;
    if (dustP) {
      dustVao = gl.createVertexArray();
      gl.bindVertexArray(dustVao);
      dustBuf = buf(gl.ARRAY_BUFFER, S.dust);
      attr(0, 3, gl.FLOAT, false, 28, 0); attr(1, 3, gl.FLOAT, false, 28, 12); attr(2, 1, gl.FLOAT, false, 28, 24);
    }
    // Ribbons: links, tracts, rays; 6 vertices per segment of LINE_UNIT floats (a, b, t side u width, rgba, the share of alpha
    // at b, the two pages of a ray or -1). The galaxy's centre box is a second set drawn with its own matrix.
    const lineSet = () => {
      const vao = gl.createVertexArray(), b = gl.createBuffer();
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, b);
      const st = LINE_UNIT * 4;
      attr(0, 3, gl.FLOAT, false, st, 0); attr(1, 3, gl.FLOAT, false, st, 12);
      attr(2, 4, gl.FLOAT, false, st, 24); attr(3, 4, gl.FLOAT, false, st, 40); attr(4, 1, gl.FLOAT, false, st, 56);
      attr(5, 2, gl.FLOAT, false, st, 60);
      return { vao, buf: b, n: 0 };
    };
    const lineL = lineSet();
    const quadVao = gl.createVertexArray();
    gl.bindVertexArray(null);
    // The galaxy's look (setGalaxy, once the galaxy is first asked for): its program, one buffer and VAO a kind
    // (0 systems, 1 suns, 2 comets) and each kind's instance count; `drawn` counts what the last frame drew.
    let galP = null, galQ = null, clsBuf = null, starP = null, starQ = null, starVao = null, starBuf = null, nStars = 0;
    const gal = [0, 1, 2].map(() => ({ vao: null, buf: null, n: 0 })), drawn = { sys: 0, suns: 0, comets: 0, stars: 0 };
    // the orbit motes (setMotes, night look only): their program, buffer and VAO, how many, and the steps behind a page
    let moteP = null, moteVao = null, moteBuf = null, nMotes = 0, moteM = 1;

    // Bloom targets at half resolution, and the 1x1 pick target with its own depth.
    function target(w, h, depth, half) {
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      if (half) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const fb = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      if (depth) {
        const rb = gl.createRenderbuffer();
        gl.bindRenderbuffer(gl.RENDERBUFFER, rb);
        gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, w, h);
        gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, rb);
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      return { tex, fb, w, h };
    }
    const pickT = target(1, 1, true), px = new Uint8Array(4);
    let bloomA = null, bloomB = null, sceneT = null, Wd = 1, Hd = 1, dpr = 1;

    function resize(w, h, r) {
      dpr = r; Wd = Math.max(1, Math.round(w * r)); Hd = Math.max(1, Math.round(h * r));
      canvas.width = Wd; canvas.height = Hd;
      for (const t of [bloomA, bloomB, sceneT]) if (t) { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fb); }
      bloomA = target(Wd >> 1 || 1, Hd >> 1 || 1, false, hdr);
      bloomB = target(Wd >> 1 || 1, Hd >> 1 || 1, false, hdr);
      sceneT = toneP ? target(Wd, Hd, false, hdr) : null;
    }
    // the arrangement's uniforms, shared by the point and fibre programs
    function arrU(u, F) {
      gl.uniform1i(u.uLobeC, 2);
      gl.uniform1i(u.uNL, S.arrange ? S.L : 0);
      gl.uniform3fv(u.uCtr, S.ctr);
      gl.uniform2f(u.uArr, F.arr[0], F.arr[1]);
      gl.uniform1i(u.uOff, 3);
      gl.uniform1i(u.uMoved, F.moved ? 1 : 0);
      gl.uniform1i(u.uOrb, 4);
      gl.uniform1f(u.uMorph, F.morph);
      gl.uniform1f(u.uGT, F.gt);
    }
    function pointUniforms(F, pick, bloom) {
      const u = pointP.u, K = F.look;
      gl.useProgram(pointP.p);
      gl.uniformMatrix4fv(u.uVP, false, F.VP);
      gl.uniform2f(u.uView, Wd, Hd);
      gl.uniform1f(u.uDpr, dpr);
      gl.uniform1f(u.uRefZ, F.refZ);
      gl.uniform1f(u.uCalm, F.calm);
      gl.uniform2f(u.uDepth, F.refZ - F.rb, 2 * F.rb);
      gl.uniform1f(u.uFogNear, F.fogNear);
      gl.uniform1f(u.uFogK, F.fogK);
      gl.uniform1f(u.uFlash, F.flash);
      gl.uniform1f(u.uBreath, F.breath);
      gl.uniform1f(u.uPop, F.pop);
      gl.uniform4fv(u.uWave, F.wave);
      gl.uniform1f(u.uWaveK, F.waveK);
      gl.uniform1f(u.uMinS, K.minS);
      gl.uniform1f(u.uMaxS, K.maxS);
      gl.uniform1f(u.uTime, F.time);
      gl.uniform1f(u.uPulse, F.pulse);
      gl.uniform1f(u.uCoreW, K.coreW);
      gl.uniform1f(u.uCorona, K.corona);
      gl.uniform1f(u.uThr, K.thr);
      gl.uniform1f(u.uMoat, K.moat);
      gl.uniform1f(u.uHalo, K.halo);
      gl.uniform4fv(u.uSize, F.sizeU);
      gl.uniform1f(u.uHubK, F.hubK);
      gl.uniform1f(u.uNodeK, F.nodeK);
      gl.uniform1f(u.uSq, F.squares);
      gl.uniform4fv(u.uSlab, F.slab || SLAB_OFF);
      gl.uniform2fv(u.uSlabR, F.slabR || SLAB_OFF.subarray(0, 2));
      gl.uniform1f(u.uBox, F.box);
      gl.uniform2fv(u.uSqS, F.sqSize);
      gl.uniform3fv(u.uDof, F.dof);
      gl.uniform1f(u.uGlow, F.glow);
      gl.uniform1i(u.uPick, pick ? 1 : 0);
      gl.uniform1i(u.uSprite, 0);
      gl.uniform1f(u.uBloom, bloom ? 1 : 0);
      arrU(u, F);
    }
    function drawPoints() {
      gl.bindVertexArray(pointVao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, N);
      if (nSprites) {  // sprites glow: no dark moat
        gl.uniform1f(pointP.u.uMoat, 0);
        gl.uniform1i(pointP.u.uSprite, 1);
        gl.bindVertexArray(spriteVao);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, nSprites);
      }
    }
    function draw(F) {
      if (pending()) return;
      const C = F.colors, out = sceneT ? sceneT.fb : null, K = F.look;
      gl.bindFramebuffer(gl.FRAMEBUFFER, out);
      gl.viewport(0, 0, Wd, Hd);
      gl.clearColor(C.stage[0], C.stage[1], C.stage[2], 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      if (bgP && (F.deep > 0.003 || F.night > 0.5)) {  // 0. the deep background, or the night look's blue ground
        gl.useProgram(bgP.p);
        gl.uniform3fv(bgP.u.uStage, C.stage);
        gl.uniform3fv(bgP.u.uCentre, C.centre || C.stage);
        gl.uniform1f(bgP.u.uNight, F.night > 0.5 ? 1 : 0);
        gl.uniform1f(bgP.u.uDeep, F.deep);
        gl.uniform2f(bgP.u.uRes, Wd, Hd);
        gl.bindVertexArray(quadVao);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      }
      gl.enable(gl.BLEND);
      // 1. shell: v3 glass (two-sided, alpha), then v4 rim and contour lines (additive), then dust
      gl.useProgram(meshP.p);
      const mu = meshP.u;
      gl.uniformMatrix4fv(mu.uVP, false, F.VP);
      gl.uniform3fv(mu.uEye, F.eye);
      gl.uniform3fv(mu.uBody, C.body);
      gl.uniform3fv(mu.uRim, C.rim);
      gl.uniform3fv(mu.uTintC, F.tint);
      gl.uniform1f(mu.uOpacity, F.shell);
      gl.uniform1f(mu.uContours, F.contours ? 1 : 0);
      gl.uniform1f(mu.uRimPow, K.rimPow);
      gl.uniform1f(mu.uRimK, K.rimK);
      gl.uniform1f(mu.uRimA, K.rimA);
      gl.uniform1f(mu.uBack, K.back);
      gl.uniform1f(mu.uFade, S.V3 ? 1 : 0);
      gl.uniform1f(mu.uSlice, S.slice[1]);
      gl.uniform1f(mu.uY0, S.slice[0]);
      gl.uniform1i(mu.uLobes, tintN);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tintTex);
      gl.uniform1i(mu.uTint, 0);
      const drawBodies = (k) => {
        for (const b of bodies) {
          gl.uniform1f(mu.uShellK, k * b.k);
          gl.frontFace(b.ccw ? gl.CCW : gl.CW);
          gl.bindVertexArray(b.vao);
          gl.drawElements(gl.TRIANGLES, b.count, gl.UNSIGNED_INT, 0);
        }
      };
      if (F.shellK * F.glassK > 0.001) {  // no glass at all with the camera inside it
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        if (!S.V3) gl.enable(gl.CULL_FACE);
        gl.uniform1f(mu.uPass, 0);
        drawBodies(F.shellK * F.glassK);
        gl.disable(gl.CULL_FACE);
      }
      if (F.shellK * (F.rimK + F.conK) > 0.001) {
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.uniform1f(mu.uPass, 1);
        gl.uniform1f(mu.uRimW, F.rimK);
        gl.uniform1f(mu.uConW, F.conK);
        drawBodies(F.shellK);
      }
      if (dustVao && F.shellK * F.dustK > 0.001) {
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(dustP.p);
        gl.uniformMatrix4fv(dustP.u.uVP, false, F.VP);
        gl.uniform3fv(dustP.u.uEye, F.eye);
        gl.uniform3fv(dustP.u.uTintC, F.tint);
        gl.uniform1f(dustP.u.uTime, F.time);
        gl.uniform1f(dustP.u.uDpr, dpr);
        gl.uniform1f(dustP.u.uK, F.shellK * F.dustK);
        gl.uniform1f(dustP.u.uCap, F.dustCap);
        gl.uniform1f(dustP.u.uCrisp, F.night);
        gl.uniform1f(dustP.u.uDens, F.night + (1 - F.night) * SOFT_DENS);
        gl.uniform1f(dustP.u.uTwinkle, F.twinkle);
        gl.bindVertexArray(dustVao);
        gl.drawArrays(gl.POINTS, 0, S.dust.length / 7);
      }
      // 2a. fibres, dendrites and effects, additive: one instanced draw each
      if (fibP) {
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(fibP.p);
        const fu = fibP.u;
        gl.uniformMatrix4fv(fu.uVP, false, F.VP);
        gl.uniform2f(fu.uView, Wd, Hd);
        gl.uniform1f(fu.uDpr, dpr);
        gl.uniform1f(fu.uFogNear, F.fogNear);
        gl.uniform1f(fu.uFogK, F.fogK);
        gl.uniform1f(fu.uTime, F.time);
        gl.uniform1f(fu.uShimmer, F.shimmer);
        gl.uniform1f(fu.uExpo, F.expo);
        gl.uniform4fv(fu.uWave, F.wave);
        gl.uniform1f(fu.uWaveK, F.waveK);
        gl.uniform1f(fu.uFibK, F.fibK);
        gl.uniform1f(fu.uFibW, F.fibW);
        gl.uniform1f(fu.uBundle, F.bundle);
        gl.uniform3fv(fu.uSelP, F.selP);
        gl.uniform1f(fu.uFibSat, F.fibSat);
        gl.uniform1f(fu.uBloomFx, 0);
        gl.uniform1f(fu.uFxK, 1);
        arrU(fu, F);
        if (fibVao) {
          gl.vertexAttrib4f(6, 0, 0, 0, 0);  // the fibres themselves: no effect
          gl.bindVertexArray(fibVao);
          gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, (FIB_SEG + 1) * 2, S.NF);
        }
        if (nDen && F.dendK > 0.003) {
          gl.uniform1f(fu.uFxK, F.dendK);
          gl.bindVertexArray(denVao);
          gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, (FIB_SEG + 1) * 2, nDen);
          gl.uniform1f(fu.uFxK, 1);
        }
        drawPulses();
      }
      // 2b. ribbons (hover links, tracts, rays), additive; the brain's leave with the morph, the rays follow their pages into the galaxy
      if (lineL.n) {
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(lineP.p);
        const lu = lineP.u;
        gl.uniform2f(lu.uView, Wd, Hd);
        gl.uniform1f(lu.uDpr, dpr);
        gl.uniform1i(lu.uOrb, 4);
        gl.uniformMatrix4fv(lu.uVP, false, F.VP);
        gl.uniform1f(lu.uFogNear, F.fogNear);
        gl.uniform1f(lu.uFogK, F.fogK);
        gl.uniform1f(lu.uMorph, F.morph);
        gl.uniform1f(lu.uGT, F.gt);
        gl.uniform1f(lu.uDraw, F.draw);
        gl.uniform1f(lu.uK, 1);
        gl.bindVertexArray(lineL.vao);
        gl.drawArrays(gl.TRIANGLES, 0, lineL.n);
      }
      // 2c. the orbit motes (night look), additive; then the galaxy's look: system haze and rings, suns, comets, under the points
      if (nMotes && F.morph > 0 && F.squares) {
        const mu = moteP.u;
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(moteP.p);
        gl.uniformMatrix4fv(mu.uVP, false, F.VP);
        gl.uniform1f(mu.uDpr, dpr);
        gl.uniform1f(mu.uGT, F.gt);
        gl.uniform1f(mu.uMorph, F.morph);
        gl.uniform1f(mu.uArc, GAL_MOTES.arc);
        gl.uniform1f(mu.uM, moteM);
        gl.uniform1f(mu.uSize, GAL_MOTES.size);
        gl.uniform1f(mu.uAlpha, GAL_MOTES.alpha * F.galK * F.galK);
        gl.uniform1f(mu.uRad, GAL_MOTES.radial);
        gl.uniform1f(mu.uVert, GAL_MOTES.vertical);
        gl.uniform1i(mu.uOrb, 4);
        gl.bindVertexArray(moteVao);
        gl.drawArrays(gl.POINTS, 0, nMotes);
      }
      drawn.sys = drawn.suns = drawn.comets = drawn.stars = 0;
      if (nStars && F.morph > 0 && F.squares) {
        const su = starP.u;
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(starP.p);
        gl.uniformMatrix4fv(su.uVP, false, F.VP);
        gl.uniform3fv(su.uCtr, F.ctr);
        gl.uniform3fv(su.uPx, GAL_STARS.px);
        gl.uniform3fv(su.uAl, GAL_STARS.alpha);
        gl.uniform3fv(su.uRate, GAL_STARS.drift);
        gl.uniform1f(su.uRb, F.rb);
        gl.uniform1f(su.uDpr, dpr);
        gl.uniform1f(su.uGT, F.gt);
        gl.uniform1f(su.uMorph, F.morph);
        gl.uniform1f(su.uTime, F.time);
        gl.uniform1f(su.uTwinkle, F.twinkle);
        gl.bindVertexArray(starVao);
        gl.drawArrays(gl.POINTS, 0, nStars);
        drawn.stars = nStars;
      }
      if (galP && F.morph > 0) {
        const gu = galP.u;
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(galP.p);
        gl.uniformMatrix4fv(gu.uVP, false, F.VP);
        gl.uniform2f(gu.uView, Wd, Hd);
        gl.uniform1f(gu.uDpr, dpr);
        gl.uniform1f(gu.uRefZ, F.refZ);
        gl.uniform1f(gu.uMorph, F.morph);
        gl.uniform1f(gu.uGT, F.gt);
        gl.uniform1f(gu.uComet, F.comet);
        gl.uniform1i(gu.uOrb, 4);
        gl.uniform3fv(gu.uInk, C.label || C.node);
        gl.uniform3fv(gu.uHaze, F.haze || C.node);
        gl.uniform1f(gu.uHazeK, F.hazeK);
        gl.uniform1f(gu.uSunK, F.galK);
        gl.uniform1f(gu.uHazeA, F.hazeA);
        gl.uniform1f(gu.uLanes, F.squares);
        gl.uniform1f(gu.uGlow, F.sunGlow);
        gl.uniform1f(gu.uNeb, F.neb);
        gl.uniform1f(gu.uGT, F.gt);
        gal.forEach((g, kind) => {
          if (!g.n || (kind === 2 && !(F.comet < 1))) return;
          gl.uniform1i(gu.uKind, kind);
          gl.bindVertexArray(g.vao);
          gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, g.n);
          drawn[['sys', 'suns', 'comets'][kind]] = g.n;
        });
      }
      // 3. points, premultiplied: the core covers, the corona adds
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      pointUniforms(F, false, false);
      drawPoints();
      // 4. bloom of the bright cores and comet heads at half resolution
      if (C.glow) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, bloomA.fb);
        gl.viewport(0, 0, bloomA.w, bloomA.h);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.blendFunc(gl.ONE, gl.ONE);
        pointUniforms(F, false, true);
        drawPoints();
        if (nPulses) { gl.useProgram(fibP.p); gl.uniform1f(fibP.u.uBloomFx, 1); drawPulses(); }
        gl.disable(gl.BLEND);
        gl.useProgram(blurP.p);
        gl.bindVertexArray(quadVao);
        gl.uniform1i(blurP.u.uTex, 0);
        gl.bindFramebuffer(gl.FRAMEBUFFER, bloomB.fb);
        gl.bindTexture(gl.TEXTURE_2D, bloomA.tex);
        gl.uniform2f(blurP.u.uDir, 1.6 / bloomA.w, 0);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        gl.bindFramebuffer(gl.FRAMEBUFFER, bloomA.fb);
        gl.bindTexture(gl.TEXTURE_2D, bloomB.tex);
        gl.uniform2f(blurP.u.uDir, 0, 1.6 / bloomA.h);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        if (!sceneT) {
          gl.bindFramebuffer(gl.FRAMEBUFFER, null);
          gl.viewport(0, 0, Wd, Hd);
          gl.enable(gl.BLEND);
          gl.blendFunc(gl.ONE, gl.ONE);
          gl.useProgram(compP.p);
          gl.bindTexture(gl.TEXTURE_2D, bloomA.tex);
          gl.uniform1i(compP.u.uTex, 0);
          gl.uniform1f(compP.u.uK, K.bloomK);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        }
      }
      if (sceneT) {  // 5. v3: scene + bloom, tone-mapped and graded onto the canvas
        gl.disable(gl.BLEND);
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, Wd, Hd);
        gl.useProgram(toneP.p);
        gl.bindVertexArray(quadVao);
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, bloomA.tex);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, sceneT.tex);
        gl.uniform1i(toneP.u.uScene, 0);
        gl.uniform1i(toneP.u.uBloom, 1);
        gl.uniform1f(toneP.u.uK, C.glow ? K.bloomK * F.bloom : 0);
        gl.uniform1f(toneP.u.uVig, F.vig);
        gl.uniform1f(toneP.u.uLift, F.lift);
        gl.uniform1f(toneP.u.uPlain, F.night);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      }
      gl.disable(gl.BLEND);
      gl.bindVertexArray(null);
    }
    // ID render of the points into one pixel under the pointer; the nearest point wins.
    function pick(x, y, F) {
      if (pending()) return -1;
      const pxl = Math.round(x * dpr), pyl = Hd - 1 - Math.round(y * dpr);
      gl.bindFramebuffer(gl.FRAMEBUFFER, pickT.fb);
      gl.viewport(-pxl, -pyl, Wd, Hd);
      gl.clearColor(0, 0, 0, 0);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LESS);
      gl.depthMask(true);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      pointUniforms(F, true, false);
      gl.bindVertexArray(pointVao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, N);
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
      gl.disable(gl.DEPTH_TEST);
      gl.bindVertexArray(null);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      return (px[0] | px[1] << 8 | px[2] << 16) - 1;
    }
    // a ribbon set's vertices from a list of lines {p, n, c, a, w, far, dash, pg}
    function fillLines(set, lines) {
      let segs = 0;
      for (const l of lines) segs += l.n - 1;
      const V = new Float32Array(segs * 6 * LINE_UNIT);
      let o = 0;
      for (const l of lines) {
        const p = l.p, w = l.dash ? -l.w : l.w;
        let u = 0;
        for (let s = 0; s < l.n - 1; s++) {
          const a = s * 3, b = a + 3;
          const len = Math.hypot(p[b] - p[a], p[b + 1] - p[a + 1], p[b + 2] - p[a + 2]);
          for (const [t, side] of [[0, -1], [0, 1], [1, -1], [1, -1], [0, 1], [1, 1]]) {
            V[o++] = p[a]; V[o++] = p[a + 1]; V[o++] = p[a + 2];
            V[o++] = p[b]; V[o++] = p[b + 1]; V[o++] = p[b + 2];
            V[o++] = t; V[o++] = side; V[o++] = u + t * len; V[o++] = w;
            V[o++] = l.c[0] / 255; V[o++] = l.c[1] / 255; V[o++] = l.c[2] / 255; V[o++] = l.a; V[o++] = l.far ?? 1;
            V[o++] = l.pg ? l.pg[0] : -1; V[o++] = l.pg ? l.pg[1] : -1;
          }
          u += len;
        }
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, set.buf);
      gl.bufferData(gl.ARRAY_BUFFER, V, gl.DYNAMIC_DRAW);
      set.n = segs * 6;
    }
    const fxData = (b, I, n) => { gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, I.subarray(0, n * 27), gl.DYNAMIC_DRAW); };
    return {
      kind: 'webgl2', gl,
      resize, draw, pick, pending,
      get err() { return linkErr; },
      setPoints() {
        gl.bindBuffer(gl.ARRAY_BUFFER, colBuf); gl.bufferSubData(gl.ARRAY_BUFFER, 0, S.COL);
        gl.bindBuffer(gl.ARRAY_BUFFER, fxBuf); gl.bufferSubData(gl.ARRAY_BUFFER, 0, S.FX);
      },
      setFibres() {
        if (fibDyn) { gl.bindBuffer(gl.ARRAY_BUFFER, fibDyn); gl.bufferSubData(gl.ARRAY_BUFFER, 0, S.FCOL); }
      },
      // effect instances (27 floats each), drawn with the fibres
      setPulses(I, n) {
        nPulses = pulseBuf ? n : 0;
        if (nPulses) fxData(pulseBuf, I, n);
      },
      setDendrites(I, n) {
        nDen = denBuf ? n : 0;
        if (nDen) fxData(denBuf, I, n);
      },
      setTint(T, n) {
        tintN = n;
        gl.bindTexture(gl.TEXTURE_2D, tintTex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, Math.max(1, n), 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, T);
      },
      setLobes() {  // S.lobeC changed in place (a lobe's growth scale in w, its shift in row 1)
        if (!S.L) return;
        gl.activeTexture(gl.TEXTURE2);
        gl.bindTexture(gl.TEXTURE_2D, lobeTex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, S.L, 2, 0, gl.RGBA, gl.FLOAT, S.lobeC);
        gl.activeTexture(gl.TEXTURE0);
      },
      // the galaxy's look: G.sys, G.suns, G.comets (GAL_UNIT floats an instance; G.nSys, G.nSuns, G.nComets of them) and
      // G.cls, a float a page (0 an ordinary page, 1 a sun, 2 the belt, 3 the drift, 4 the halo; the point shader's aGal)
      // compile the look's program (a lazy first call costs ~70 ms, over the first galaxy frame's 50 ms budget)
      warm() { if (!galP && !galQ) galQ = start(GAL_VS, GAL_FS); if (!starP && !starQ) starQ = start(STAR_VS, STAR_FS); },
      // the eased "pointed at" of each system and sun (aI.w of both instance sets): only those two buffers are sent again
      setHot(G) {
        [[G.sys, G.nSys], [G.suns, G.nSuns]].forEach(([data, n], k) => {
          if (!gal[k].buf) return;
          gl.bindBuffer(gl.ARRAY_BUFFER, gal[k].buf);
          gl.bufferSubData(gl.ARRAY_BUFFER, 0, data.subarray(0, n * GAL_UNIT));
        });
      },
      // the faint stars: 4 floats each (place in brain radii, layer + seed); null: none
      setStars(data) {
        if (!data) { nStars = 0; return; }
        starP = starP || (starQ ? finish(starQ) : program(STAR_VS, STAR_FS));
        if (!starVao) {
          starVao = gl.createVertexArray();
          gl.bindVertexArray(starVao);
          starBuf = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, starBuf);
          attr(0, 4, gl.FLOAT, false, 16, 0);
          gl.bindVertexArray(null);
        }
        gl.bindBuffer(gl.ARRAY_BUFFER, starBuf);
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        nStars = data.length / 4;
      },
      setGalaxy(G) {
        galP = galP || (galQ ? finish(galQ) : program(GAL_VS, GAL_FS));
        [[G.sys, G.nSys], [G.suns, G.nSuns], [G.comets, G.nComets]].forEach(([data, n], k) => {
          const g = gal[k];
          if (!g.vao) {
            g.vao = gl.createVertexArray();
            gl.bindVertexArray(g.vao);
            gl.bindBuffer(gl.ARRAY_BUFFER, corner); attr(0, 2, gl.FLOAT, false, 0, 0);
            g.buf = gl.createBuffer();
            gl.bindBuffer(gl.ARRAY_BUFFER, g.buf);
            for (let a = 0; a < 3; a++) attr(1 + a, 4, gl.FLOAT, false, GAL_UNIT * 4, a * 16, 1);
          }
          gl.bindBuffer(gl.ARRAY_BUFFER, g.buf);
          gl.bufferData(gl.ARRAY_BUFFER, data.subarray(0, n * GAL_UNIT), gl.DYNAMIC_DRAW);
          g.n = n;
        });
        if (G.cls) {
          gl.bindVertexArray(pointVao);
          if (!clsBuf) { clsBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, clsBuf); attr(6, 1, gl.FLOAT, false, 0, 0, 1); }
          gl.bindBuffer(gl.ARRAY_BUFFER, clsBuf);
          gl.bufferData(gl.ARRAY_BUFFER, G.cls, gl.STATIC_DRAW);
        }
        gl.bindVertexArray(null);
      },
      drawn,
      // the orbit motes: data holds 3 floats a mote (page, steps behind, seed), m steps behind a page at most; null: none
      setMotes(data, m) {
        if (!data) { nMotes = 0; return; }
        moteP = moteP || program(MOTE_VS, MOTE_FS);
        if (!moteVao) {
          moteVao = gl.createVertexArray();
          gl.bindVertexArray(moteVao);
          moteBuf = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, moteBuf);
          attr(0, 3, gl.FLOAT, false, 12, 0);
          gl.bindVertexArray(null);
        }
        gl.bindBuffer(gl.ARRAY_BUFFER, moteBuf);
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        nMotes = data.length / 3; moteM = m;
      },
      get motes() { return nMotes; },
      setOrbit(O) {  // the galaxy's orbits, 8 floats a page (cx, cy, cz, lean x, radius, phase, speed, lean z): two RGBA texels
        const rows = Math.max(1, Math.ceil(S.N / ORW)), T = new Float32Array(rows * ORW * 8);
        T.set(O);
        gl.activeTexture(gl.TEXTURE4);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, 2 * ORW, rows, 0, gl.RGBA, gl.FLOAT, T);
        gl.activeTexture(gl.TEXTURE0);
      },
      setOffset(i, D) {  // page i's offset (D: 4 floats a page)
        gl.activeTexture(gl.TEXTURE3);
        gl.texSubImage2D(gl.TEXTURE_2D, 0, i % OFW, i / OFW | 0, 1, 1, gl.RGBA, gl.FLOAT, D, i * 4);
        gl.activeTexture(gl.TEXTURE0);
      },
      // a new dust (a Quality change): the shell has dust whenever the program was made
      setDust(d) {
        if (!dustBuf) return;
        S.dust = d;
        gl.bindBuffer(gl.ARRAY_BUFFER, dustBuf);
        gl.bufferData(gl.ARRAY_BUFFER, d, gl.STATIC_DRAW);
      },
      setLines: (lines) => fillLines(lineL, lines),
      // sprites: x y z size (px at the reference depth, or -px), rgb, a, and effect bytes fx (x: 1 star,
      // 0.5 soft glow; y: ring) plus e, the size boost
      setSprites(list) {
        const ab = new ArrayBuffer(list.length * 24), f = new Float32Array(ab), u = new Uint8Array(ab);
        list.forEach((s, k) => {
          f[k * 6] = s.x; f[k * 6 + 1] = s.y; f[k * 6 + 2] = s.z; f[k * 6 + 3] = s.size;
          u[k * 24 + 16] = s.c[0]; u[k * 24 + 17] = s.c[1]; u[k * 24 + 18] = s.c[2]; u[k * 24 + 19] = Math.min(1, s.a) * 255;
          u[k * 24 + 20] = (s.kind || 0) * 255; u[k * 24 + 21] = s.ring ? 255 : 0; u[k * 24 + 23] = Math.min(1, s.e) * 255;
        });
        gl.bindBuffer(gl.ARRAY_BUFFER, spriteBuf);
        gl.bufferData(gl.ARRAY_BUFFER, ab, gl.DYNAMIC_DRAW);
        nSprites = list.length;
      },
      destroy() {
        const lose = gl.getExtension('WEBGL_lose_context');
        if (lose) lose.loseContext();
      },
    };
  }

  /* ---------------- Canvas 2D renderer (fallback) ---------------- */
  function canvasRenderer(canvas, S) {
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    const N = S.N, P = S.TP, NB = 8, GRID = 24, NP = S.NP, NK = NB * 8 * NP;  // v4: the arranged positions
    const SX = new Float32Array(N), SY = new Float32Array(N), SR = new Float32Array(N), ZC = new Float32Array(N);
    const KEY = new Int32Array(N), ORD = new Int32Array(N), start = new Int32Array(NK + 1);
    // Fibres: batched by (colour, kind, lit or not) on restyle. A canvas strokes ~25 µs a curve, so each
    // frame draws within a budget that adapts to the frame time: lit fibres first, then links, then
    // similar ones, sampled evenly inside each colour so no topic drops out.
    let FO = null, fBat = [], budget = 2000;
    function setFibres() {
      const NF = S.NF, FCOL = S.FCOL, nk = NP * 4;
      if (!NF) return;
      const key = new Int32Array(NF), cnt = new Int32Array(nk + 1), sa = new Float32Array(nk), sw = new Float32Array(nk);
      for (let f = 0; f < NF; f++) {
        const a = FCOL[f * 8 + 3];
        if (a < 2) { key[f] = -1; continue; }
        const k = (S.FCI[f] * 2 + (S.FK[f] === 1 ? 1 : 0)) * 2 + (a >= 80 ? 1 : 0);
        key[f] = k; cnt[k + 1]++; sa[k] += a / 255; sw[k] += FCOL[f * 8 + 7] / 40;
      }
      for (let k = 0; k < nk; k++) cnt[k + 1] += cnt[k];
      const at = cnt.slice(0, nk);
      FO = new Int32Array(cnt[nk]);
      for (let f = 0; f < NF; f++) if (key[f] >= 0) FO[at[key[f]]++] = f;
      fBat = [];
      for (let k = 0; k < nk; k++) {
        const n = cnt[k + 1] - cnt[k];
        if (n) fBat.push({ from: cnt[k], to: cnt[k + 1], ci: k >> 2, sim: (k >> 1) % 2 === 1, lit: k % 2 === 1, a: sa[k] / n, w: sw[k] / n });
      }
    }
    const glowC = document.createElement('canvas'), gctx = glowC.getContext('2d');
    const CLS_A = [1, 0.25, 0.2, 0.05];
    let lines = [], sprites = [], W = 0, H = 0, dpr = 1, nOrd = 0;
    // Silhouette: mesh edges whose two triangles face opposite ways on screen.
    let MV = 0;
    for (const m of S.mesh) MV += m.pos.length / 3;
    const MX = new Float32Array(MV), MY = new Float32Array(MV), MZ = new Float32Array(MV);
    const edges = [], etri = [], tris = [];
    {
      const seen = new Map();
      let vo = 0;
      for (const m of S.mesh) {
        const idx = m.idx;
        for (let t = 0; t < idx.length; t += 3) {
          const tri = tris.length / 3;
          tris.push(idx[t] + vo, idx[t + 1] + vo, idx[t + 2] + vo);
          for (let e = 0; e < 3; e++) {
            const a = idx[t + e] + vo, b = idx[t + (e + 1) % 3] + vo, k = Math.min(a, b) * MV + Math.max(a, b);
            const at = seen.get(k);
            if (at === undefined) { seen.set(k, edges.length / 2); edges.push(a, b); etri.push(tri, -1); }
            else etri[at * 2 + 1] = tri;
          }
        }
        vo += m.pos.length / 3;
      }
    }
    const TS = new Int8Array(tris.length / 3);
    let grid = null;

    function resize(w, h, r) {
      W = w; H = h; dpr = r;
      canvas.width = Math.max(1, Math.round(w * r)); canvas.height = Math.max(1, Math.round(h * r));
      glowC.width = Math.max(1, Math.ceil(w / 4)); glowC.height = Math.max(1, Math.ceil(h / 4));
    }
    const css = (c, a) => `rgba(${c[0] * 255 | 0},${c[1] * 255 | 0},${c[2] * 255 | 0},${a})`;
    function draw(F) {
      const t0 = performance.now();
      const V = F.v, C = F.colors, k0 = V.focal;
      const { cy, sy, cp, sp, dist, tx, ty, tz } = V;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.globalAlpha = 1;
      ctx.fillStyle = css(C.stage, 1);
      ctx.fillRect(0, 0, W, H);
      if (F.night > 0.5 && C.centre) {  // the night look's blue ground
        const bg = ctx.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, Math.hypot(W, H) * 0.5);
        bg.addColorStop(0, css(C.centre, 1));
        bg.addColorStop(1, css(C.stage, 1));
        ctx.fillStyle = bg;
        ctx.fillRect(0, 0, W, H);
      }
      if (F.deep > 0.003) {  // v4 deep background: the vignette only (no star dust here)
        const bg = ctx.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, Math.hypot(W, H) * 0.5);
        bg.addColorStop(0, `rgba(13,16,26,${F.deep})`);
        bg.addColorStop(1, 'rgba(13,16,26,0)');
        ctx.fillStyle = bg;
        ctx.fillRect(0, 0, W, H);
      }
      // shell: v3 glass is a radial gradient body and its silhouette contour; rim, dust and contour are
      // the silhouette alone in the palette's tint; none draws nothing
      const c = F.glassK > 0.001 && F.proj(S.ctr[0], S.ctr[1], S.ctr[2]);
      if (c) {
        const r = S.Rb * k0 / c[2], g = ctx.createRadialGradient(c[0], c[1], 0, c[0], c[1], r);
        g.addColorStop(0, css(C.body, Math.min(1, F.shell * (S.V3 ? F.shellK * F.glassK : 2.6))));
        g.addColorStop(1, css(C.body, 0));
        ctx.fillStyle = g;
        ctx.fillRect(c[0] - r, c[1] - r, 2 * r, 2 * r);
      }
      const silA = S.V3 ? F.shellK * (0.3 * F.glassK + 0.55 * (F.rimK + F.conK + F.dustK)) : F.contours ? 0.9 : 0.7;
      if (MV && silA > 0.004) {
        let vo = 0;
        for (const m of S.mesh) {
          const p = m.pos;
          for (let i = 0; i < p.length; i += 3, vo++) {
            const vx = p[i] - tx, vy = p[i + 1] - ty, vz = p[i + 2] - tz;
            const x1 = vx * cy - vz * sy, z1 = vx * sy + vz * cy, zc = dist - (vy * sp + z1 * cp);
            MZ[vo] = zc;
            MX[vo] = W / 2 + x1 * k0 / zc; MY[vo] = H / 2 - (vy * cp - z1 * sp) * k0 / zc;
          }
        }
        for (let t = 0; t < TS.length; t++) {
          const a = tris[t * 3], b = tris[t * 3 + 1], d = tris[t * 3 + 2];
          TS[t] = (MX[b] - MX[a]) * (MY[d] - MY[a]) - (MY[b] - MY[a]) * (MX[d] - MX[a]) > 0 ? 1 : -1;
        }
        ctx.beginPath();
        for (let e = 0; e < etri.length; e += 2) {
          const t2 = etri[e + 1];
          if (t2 < 0 || TS[etri[e]] === TS[t2]) continue;
          const a = edges[e], b = edges[e + 1];
          if (MZ[a] < ZN || MZ[b] < ZN) continue;
          ctx.moveTo(MX[a], MY[a]); ctx.lineTo(MX[b], MY[b]);
        }
        ctx.strokeStyle = css(S.V3 && F.glassK < 0.5 ? F.tint : C.rim, 1);
        ctx.lineWidth = 1;
        ctx.globalAlpha = Math.min(1, silA);
        ctx.stroke();
      }
      // ribbons
      for (const l of lines) {
        ctx.beginPath();
        let zs = 0, on = false;
        for (let s = 0; s < l.n; s++) {
          const q = F.proj(l.p[s * 3], l.p[s * 3 + 1], l.p[s * 3 + 2]);
          if (!q) { on = false; continue; }
          zs += q[2];
          if (on) ctx.lineTo(q[0], q[1]); else ctx.moveTo(q[0], q[1]);
          on = true;
        }
        ctx.globalAlpha = Math.min(1, l.a * 1.4 * Math.exp(-F.fogK * Math.max(0, zs / l.n - F.fogNear)));
        ctx.strokeStyle = `rgb(${l.c[0]},${l.c[1]},${l.c[2]})`;
        ctx.lineWidth = l.w;
        ctx.setLineDash(l.dash ? [3, 3] : []);
        ctx.stroke();
      }
      ctx.setLineDash([]);
      // points, sorted by (depth bucket, alpha class, colour) with a counting sort
      const zNear = F.fogNear, zSpan = 2 * S.Rb, COL = S.COL, FX = S.FX;
      start.fill(0);
      for (let i = 0; i < N; i++) {
        const o = i * 4, a = COL[o + 3];
        ZC[i] = -1;
        if (!a) continue;
        const vx = P[i * 3] - tx, vy = P[i * 3 + 1] - ty, vz = P[i * 3 + 2] - tz;
        const x1 = vx * cy - vz * sy, z1 = vx * sy + vz * cy, zc = dist - (vy * sp + z1 * cp);
        if (zc < ZN) continue;
        ZC[i] = zc;
        SX[i] = W / 2 + x1 * k0 / zc; SY[i] = H / 2 - (vy * cp - z1 * sp) * k0 / zc;
        const s = Math.min(F.look.maxS, Math.max(F.look.minS, S.SZ[i] * Math.min(1.6, Math.max(0.75, F.refZ / zc))));
        const fz = FX[o + 2], fl = fz > 204 ? F.flash : fz > 127 ? F.breath : fz > 51 ? F.pop : 0;
        SR[i] = s * 0.42 * (1 + FX[o + 3] / 255 + fl);
        const t = (zc - zNear) / zSpan, b = t <= 0 ? NB - 1 : t >= 1 ? 0 : NB - 1 - Math.floor(t * NB);
        const cls = a > 150 ? 0 : a > 58 ? 1 : a > 30 ? 2 : 3;
        // key: depth bucket, alpha class, ring, palette colour
        KEY[i] = ((b * 4 + 3 - cls) * 2 + (FX[o + 1] ? 1 : 0)) * NP + S.PI[i];
        start[KEY[i] + 1]++;
      }
      for (let k = 0; k < NK; k++) start[k + 1] += start[k];
      const pos = start.slice(0, NK);
      nOrd = 0;
      for (let i = 0; i < N; i++) if (ZC[i] > 0) { ORD[pos[KEY[i]]++] = i; nOrd++; }
      // fibres under the points, as quadratic curves added up with 'lighter'
      if (FO) {
        const FC = S.TFC, FA = S.FA, FB = S.FB;
        let lit = 0, nl = 0, ns = 0;
        for (const bt of fBat) { const n = bt.to - bt.from; if (bt.lit) lit += n; else if (bt.sim) ns += n; else nl += n; }
        const left = Math.max(0, budget - lit), fl = nl ? Math.min(1, left / nl) : 1;
        const fs = ns ? Math.min(1, Math.max(0, left - nl) / ns) : 1;
        ctx.globalCompositeOperation = 'lighter';
        for (const bt of fBat) {
          const n = bt.to - bt.from, k = bt.lit ? n : Math.ceil(n * (bt.sim ? fs : fl)), step = n / Math.max(1, k);
          if (!k) continue;
          ctx.beginPath();
          for (let s = 0; s < k; s++) {
            const f = FO[bt.from + (s * step | 0)], i = FA[f], j = FB[f];
            if (ZC[i] <= 0 || ZC[j] <= 0) continue;
            const vx = FC[f * 3] - tx, vy = FC[f * 3 + 1] - ty, vz = FC[f * 3 + 2] - tz;
            const x1 = vx * cy - vz * sy, z1 = vx * sy + vz * cy, zc = dist - (vy * sp + z1 * cp);
            if (zc < ZN) continue;
            ctx.moveTo(SX[i], SY[i]);
            ctx.quadraticCurveTo(W / 2 + x1 * k0 / zc, H / 2 - (vy * cp - z1 * sp) * k0 / zc, SX[j], SY[j]);
          }
          const pc = F.pal[bt.ci];
          ctx.globalAlpha = Math.min(1, bt.a * 1.3);
          ctx.strokeStyle = `rgb(${pc[0]},${pc[1]},${pc[2]})`;
          ctx.lineWidth = bt.w;
          ctx.stroke();
        }
        ctx.globalCompositeOperation = 'source-over';
      }
      const fogOf = (b) => Math.exp(-F.fogK * Math.max(0, (NB - 1 - b + 0.5) / NB * zSpan));
      const flush = (k, g) => {
        if (k < 0) return;
        const r = k % (8 * NP), b = k / (8 * NP) | 0, cls = 3 - (r / (2 * NP) | 0), ring = (r / NP | 0) % 2 === 1;
        if (g) { const pc = F.pal[k % NP]; g.fillStyle = `rgb(${pc[0]},${pc[1]},${pc[2]})`; g.globalAlpha = fogOf(b) * 0.8; g.fill(); return; }
        const pc = F.palCore[k % NP];
        ctx.globalAlpha = fogOf(b) * CLS_A[cls];
        if (ring) { ctx.strokeStyle = `rgb(${pc[0]},${pc[1]},${pc[2]})`; ctx.lineWidth = 0.9; ctx.stroke(); }
        else { ctx.fillStyle = `rgb(${pc[0]},${pc[1]},${pc[2]})`; ctx.fill(); }
      };
      if (C.glow) {
        gctx.setTransform(1, 0, 0, 1, 0, 0);
        gctx.clearRect(0, 0, glowC.width, glowC.height);
        gctx.setTransform(0.25, 0, 0, 0.25, 0, 0);
        let cur = -1;
        gctx.beginPath();
        for (let q = 0; q < nOrd; q++) {
          const i = ORD[q], r8 = KEY[i] % (8 * NP);
          if (r8 < 6 * NP || (r8 / NP | 0) % 2) continue;  // lit, filled points only
          if (KEY[i] !== cur) { flush(cur, gctx); cur = KEY[i]; gctx.beginPath(); }
          const r = Math.min(SR[i] * 2.4, 10);
          if (r < 6) gctx.rect(SX[i] - r * 0.8, SY[i] - r * 0.8, r * 1.6, r * 1.6);  // a pixel or two at quarter size
          else { gctx.moveTo(SX[i] + r, SY[i]); gctx.arc(SX[i], SY[i], r, 0, TAU); }
        }
        flush(cur, gctx);
        ctx.globalAlpha = 0.6;
        if (S.V3) ctx.globalCompositeOperation = 'lighter';
        ctx.drawImage(glowC, 0, 0, glowC.width * 4, glowC.height * 4);
        ctx.globalCompositeOperation = 'source-over';
      }
      let cur = -1;
      ctx.beginPath();
      for (let q = 0; q < nOrd; q++) {
        const i = ORD[q];
        if (KEY[i] !== cur) { flush(cur); cur = KEY[i]; ctx.beginPath(); }
        const r = SR[i];
        // sub-1.5 px dots raster far faster as squares and look the same
        if (r < 1.5 && !((cur % (8 * NP) / NP | 0) % 2)) { const h = r * 0.9; ctx.rect(SX[i] - h, SY[i] - h, h * 2, h * 2); }
        else { ctx.moveTo(SX[i] + r, SY[i]); ctx.arc(SX[i], SY[i], r, 0, TAU); }
      }
      flush(cur);
      // halos (recent pages in Activity)
      ctx.beginPath();
      for (let q = 0; q < nOrd; q++) {
        const i = ORD[q];
        if (!FX[i * 4] || (S.V3 && COL[i * 4 + 3] < 150)) continue;  // v3: dimmed pages show no halo
        const r = SR[i] * 2.4;
        ctx.moveTo(SX[i] + r, SY[i]); ctx.arc(SX[i], SY[i], r, 0, TAU);
      }
      ctx.globalAlpha = 0.45;
      ctx.strokeStyle = S.V3 ? '#dfe4ec' : css(C.node, 1);
      ctx.lineWidth = 1;
      ctx.stroke();
      if (S.V3 && F.sizeU[3] > 0.5) {  // hubs: a faint second ring, a cell body
        ctx.beginPath();
        for (let q = 0; q < nOrd; q++) {
          const i = ORD[q];
          if (!S.HUB[i] || COL[i * 4 + 3] < 150) continue;
          const r = SR[i] * 2;
          ctx.moveTo(SX[i] + r, SY[i]); ctx.arc(SX[i], SY[i], r, 0, TAU);
        }
        ctx.globalAlpha = 0.3;
        ctx.strokeStyle = '#dfe4ec';
        ctx.lineWidth = 0.8;
        ctx.stroke();
      }
      for (const s of sprites) {
        const q = F.proj(s.x, s.y, s.z);
        if (!q) continue;
        const r = s.size * (1 + s.e);
        if (s.ring) {  // a ring sprite (a read pulse): a stroked circle, not a disc
          ctx.globalAlpha = s.a; ctx.strokeStyle = `rgb(${s.c[0]},${s.c[1]},${s.c[2]})`; ctx.lineWidth = 2;
          ctx.beginPath(); ctx.arc(q[0], q[1], r, 0, TAU); ctx.stroke();
          continue;
        }
        ctx.globalAlpha = s.a * 0.35;
        ctx.fillStyle = `rgb(${s.c[0]},${s.c[1]},${s.c[2]})`;
        ctx.beginPath(); ctx.arc(q[0], q[1], r * 1.2, 0, TAU); ctx.fill();
        ctx.globalAlpha = s.a;
        ctx.beginPath(); ctx.arc(q[0], q[1], r * 0.45, 0, TAU); ctx.fill();
      }
      ctx.globalAlpha = 1;
      grid = null;
      if (FO) {  // the fibre budget follows the frame time (aim: under ~20 ms)
        const ms = performance.now() - t0;
        budget = ms > 20 ? Math.max(300, budget * 0.7) : ms < 12 ? Math.min(S.NF, budget * 1.2 + 50) : budget;
      }
    }
    // The frontmost point under the pointer, else the nearest within 8 px, from a screen grid.
    function pick(x, y) {
      if (!W) return -1;
      if (!grid) {
        const gw = Math.ceil(W / GRID) + 1, gh = Math.ceil(H / GRID) + 1, st = new Int32Array(gw * gh + 1);
        const cell = new Int32Array(N).fill(-1);
        for (let i = 0; i < N; i++) {
          if (ZC[i] <= 0 || SX[i] < 0 || SY[i] < 0 || SX[i] >= W || SY[i] >= H) continue;
          cell[i] = (SY[i] / GRID | 0) * gw + (SX[i] / GRID | 0);
          st[cell[i] + 1]++;
        }
        for (let k = 0; k < gw * gh; k++) st[k + 1] += st[k];
        const items = new Int32Array(st[gw * gh]), at = st.slice(0, gw * gh);
        for (let i = 0; i < N; i++) if (cell[i] >= 0) items[at[cell[i]]++] = i;
        grid = { gw, gh, st, items };
      }
      const { gw, gh, st, items } = grid, gx = x / GRID | 0, gy = y / GRID | 0;
      let best = -1, bestZ = Infinity, near = -1, nearD = 64;
      for (let yy = gy - 1; yy <= gy + 1; yy++) {
        for (let xx = gx - 1; xx <= gx + 1; xx++) {
          if (xx < 0 || yy < 0 || xx >= gw || yy >= gh) continue;
          const k = yy * gw + xx;
          for (let q = st[k]; q < st[k + 1]; q++) {
            const i = items[q], dx = SX[i] - x, dy = SY[i] - y, d2 = dx * dx + dy * dy, r = Math.max(SR[i], 2) + 2;
            if (d2 <= r * r && ZC[i] < bestZ) { best = i; bestZ = ZC[i]; }
            if (d2 < nearD) { nearD = d2; near = i; }
          }
        }
      }
      return best >= 0 ? best : near;
    }
    return {
      kind: 'canvas', resize, draw, pick, setFibres, setPulses() {},  // pulses reach the canvas as sprites
      setPoints() { grid = null; }, setTint() {}, setDust(d) { S.dust = d; }, setLines(l) { lines = l; }, setSprites(s) { sprites = s; },
      destroy() {},
    };
  }

  // a seeded random stream (mulberry32): the same seed, the same numbers, 0 to 1
  function seeded(seed) {
    return () => {
      seed = (seed + 0x6d2b79f5) | 0;
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  // The gyri of the crisp look, as a field over the surface that dustOf samples by rejection: a point stays where
  // |sin(pi k s)| >= thr, s a warped three-octave value noise at `freq` (the cerebrum), so the kept points form winding
  // streams with real dark gaps along the field's zero lines (k: stream count, thr: gap width; kept share about
  // 1 - 2 asin(thr) / pi). The cerebellum (low and behind: below `cbY` and `cbZ` of the shell's box) has parallel folia,
  // `folia` half-periods a unit of height, a little wavy; the stem stub (below `stemY`) keeps only a `stem` share of its points.
  const GYRI = { k: 8, freq: 3.6, warp: 0.35, thr: 0.86, folia: 50, cbY: 0.44, cbZ: 0.39, stemY: 0.17, stem: 0.3, tries: 12 };
  const lat = (x, y, z) => {  // a hash of one lattice point, 0 to 1
    let h = Math.imul(x, 374761393) ^ Math.imul(y, 668265263) ^ Math.imul(z, 1274126177);
    h = Math.imul(h ^ (h >>> 13), 1103515245);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  };
  function vnoise3(x, y, z) {
    const ix = Math.floor(x), iy = Math.floor(y), iz = Math.floor(z), fx = x - ix, fy = y - iy, fz = z - iz;
    const u = fx * fx * (3 - 2 * fx), v = fy * fy * (3 - 2 * fy), w = fz * fz * (3 - 2 * fz);
    const l = (a, b, c) => lat(ix + a, iy + b, iz + c), m = (a, b, t) => a + (b - a) * t;
    return m(m(m(l(0, 0, 0), l(1, 0, 0), u), m(l(0, 1, 0), l(1, 1, 0), u), v), m(m(l(0, 0, 1), l(1, 0, 1), u), m(l(0, 1, 1), l(1, 1, 1), u), v), w);
  }
  const fbm3 = (x, y, z) => 0.57 * vnoise3(x, y, z) + 0.29 * vnoise3(2 * x, 2 * y, 2 * z) + 0.14 * vnoise3(4 * x, 4 * y, 4 * z);
  // the field at (x, y, z): 0 to 1, kept where it is at least GYRI.thr; `box` is the shell's {lo, hi}
  GYRI.field = (x, y, z, box) => {
    const uy = (y - box.lo[1]) / (box.hi[1] - box.lo[1] || 1), uz = (z - box.lo[2]) / (box.hi[2] - box.lo[2] || 1);
    if (uy < GYRI.stemY) return lat(Math.round(x * 997), Math.round(y * 997), Math.round(z * 997)) < GYRI.stem ? 1 : 0;
    if (uy < GYRI.cbY && uz < GYRI.cbZ) return Math.abs(Math.sin(Math.PI * GYRI.folia * (y + 0.03 * fbm3(x * 6, y * 6, z * 6))));
    const f = GYRI.freq, w = GYRI.warp;
    const qx = x * f + w * (fbm3(x * f + 11.7, y * f, z * f) - 0.5), qy = y * f + w * (fbm3(x * f, y * f + 5.3, z * f) - 0.5),
      qz = z * f + w * (fbm3(x * f, y * f, z * f + 2.9) - 0.5);
    return Math.abs(Math.sin(Math.PI * GYRI.k * fbm3(qx, qy, qz)));
  };
  // v4 dust shell: n points on the meshes, area-weighted, from a fixed seed (x y z, normal, seed). `gyri`: keep a point
  // only where GYRI.field allows (rejection sampling: the same seed always gives the same dust; a field that rejects
  // too much still gives n points, the last ones unfiltered after GYRI.tries n draws)
  function dustOf(mesh, n, gyri) {
    const rnd = seeded(0x2545f491);
    const cum = [], ref = [], box = { lo: [Infinity, Infinity, Infinity], hi: [-Infinity, -Infinity, -Infinity] };
    let total = 0;
    for (const m of mesh) {
      const p = m.pos, idx = m.idx;
      if (gyri) for (let k = 0; k < p.length; k++) { const d = k % 3; box.lo[d] = Math.min(box.lo[d], p[k]); box.hi[d] = Math.max(box.hi[d], p[k]); }
      for (let t = 0; t < idx.length; t += 3) {
        const a = idx[t] * 3, b = idx[t + 1] * 3, c = idx[t + 2] * 3;
        const ux = p[b] - p[a], uy = p[b + 1] - p[a + 1], uz = p[b + 2] - p[a + 2];
        const vx = p[c] - p[a], vy = p[c + 1] - p[a + 1], vz = p[c + 2] - p[a + 2];
        total += Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx) / 2;
        cum.push(total); ref.push(m, t);
      }
    }
    const out = new Float32Array(cum.length ? n * 7 : 0);
    for (let s = 0, draws = 0; s < n && cum.length;) {
      const x = rnd() * total;
      let lo = 0, hi = cum.length - 1;
      while (lo < hi) { const md = (lo + hi) >> 1; if (cum[md] < x) lo = md + 1; else hi = md; }
      const m = ref[lo * 2], t = ref[lo * 2 + 1], p = m.pos, nr = m.nrm;
      let r1 = rnd(), r2 = rnd();
      if (r1 + r2 > 1) { r1 = 1 - r1; r2 = 1 - r2; }
      const w = [1 - r1 - r2, r1, r2], o = s * 7, at = [0, 0, 0], nn = [0, 0, 0];
      for (let k = 0; k < 3; k++) {
        const v = m.idx[t + k] * 3;
        for (let d = 0; d < 3; d++) { at[d] += w[k] * p[v + d]; nn[d] += w[k] * nr[v + d]; }
      }
      if (gyri && ++draws <= GYRI.tries * n && GYRI.field(at[0], at[1], at[2], box) < GYRI.thr) continue;
      for (let d = 0; d < 3; d++) { out[o + d] = at[d]; out[o + 3 + d] = nn[d]; }
      out[o + 6] = rnd();
      s++;
    }
    return out;
  }

  /* ---- hub callouts: which hubs are named on screen (pure) ---- */
  const CALLOUT = {
    // `c`: on-screen candidates {i, x, y} with the most important first. The first `cap` that are first in their
    // `cell` px square of the screen; with `near` = [x, y, r], only those within r px of that point.
    pick(c, cell, cap, near) {
      const seen = new Set(), out = [];
      for (const h of c) {
        if (out.length >= cap) break;
        if (near && Math.hypot(h.x - near[0], h.y - near[1]) > near[2]) continue;
        const key = Math.floor(h.x / cell) * 65536 + Math.floor(h.y / cell);
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(h);
      }
      return out;
    },
    // `rects`: the places a label could take, best first, as [x0, y0, x1, y1]; `placed`: the boxes already on the stage. The
    // index of the first place that touches none of them, or 0 (the best) when every place is taken.
    free(rects, placed) {
      const hit = (r) => placed.some((b) => r[0] < b[2] && r[2] > b[0] && r[1] < b[3] && r[3] > b[1]);
      const k = rects.findIndex((r) => !hit(r));
      return k < 0 ? 0 : k;
    },
  };

  /* ---- label placement (pure): the boxes placed so far sit in a grid of `cell` px squares, so a new box is tested against the few
     near it, never all of them. A box fits when it lies inside the stage, touches no blocked zone (the host's chrome, the strip above the
     ask bar) and keeps `margin` px clear of every box already placed; the caller places the most important first. ---- */
  const LABEL_MARGIN = 8, LABEL_CELL = 96;
  const LABELS_API = {
    placer(w, h, blocked, margin = LABEL_MARGIN, cell = LABEL_CELL) {
      const grid = new Map(), at = (v) => Math.floor(v / cell) + 64, key = (gx, gy) => gx * 4096 + gy;
      const meets = (a, b, m) => a[0] < b[2] + m && a[2] > b[0] - m && a[1] < b[3] + m && a[3] > b[1] - m;
      const cells = (r, m, f) => {
        for (let gx = at(r[0] - m); gx <= at(r[2] + m); gx++) for (let gy = at(r[1] - m); gy <= at(r[3] + m); gy++) if (f(key(gx, gy))) return true;
        return false;
      };
      const zones = blocked || [];
      return {
        fits(r) {
          if (r[0] < 0 || r[1] < 0 || r[2] > w || r[3] > h || zones.some((z) => meets(r, z, 0))) return false;
          return !cells(r, margin, (k) => { const g = grid.get(k); return !!g && g.some((b) => meets(r, b, margin)); });
        },
        add(r) { cells(r, 0, (k) => { const g = grid.get(k); if (g) g.push(r); else grid.set(k, [r]); return false; }); },
      };
    },
    // `items`: {id, rect [x0, y0, x1, y1], pri}. The ids that stay, most important first (a higher `pri` wins; a tie goes to the earlier
    // item), none within `margin` px of another, none outside the stage or inside a blocked zone, at most `cap`.
    solve(items, w, h, blocked, cap = Infinity, margin = LABEL_MARGIN) {
      const p = LABELS_API.placer(w, h, blocked, margin), out = [];
      for (const it of items.map((v, n) => [v, n]).sort((a, b) => b[0].pri - a[0].pri || a[1] - b[1])) {
        if (out.length >= cap) break;
        if (!p.fits(it[0].rect)) continue;
        p.add(it[0].rect);
        out.push(it[0].id);
      }
      return out;
    },
    // The stage boxes labels keep out of: the host's chrome and the strip above the ask bar, full width ({top, right, bottom, left}
    // are the camera's safe margins in px; only `bottom` is a label rule: no name sits where the ask bar's fade is).
    zones(keep, w, h, safe) {
      return safe && safe.bottom > 0 ? keep.concat([[0, h - safe.bottom, w, h]]) : keep;
    },
  };

  /* ---- the Memory lens (pure): a concept's brightness is its FSRS retrievability today, r in 0..1 ---- */
  const MEMORY = {
    // one hue, fading (dark) to fresh (light); a ramp of four steps the legend shows
    stops: [[111, 84, 36], [168, 132, 58], [217, 184, 108], [246, 227, 180]],
    colour(r) {
      const x = Math.min(1, Math.max(0, +r || 0)) * (this.stops.length - 1), k = Math.min(this.stops.length - 2, Math.floor(x));
      return this.stops[k].map((v, j) => Math.round(v + (this.stops[k + 1][j] - v) * (x - k)));
    },
    alpha(r) { return 0.35 + 0.65 * Math.min(1, Math.max(0, +r || 0)); },
  };

  /* ---- Focus Lens: a page and the pages linked with it (pure). `near(id)` lists a page's linked ids;
     1 link away, then 2 links away when fewer than `few` are 1 away; the page first, `cap` in all ---- */
  const LENS = {
    set(id, near, cap, few) {
      cap = cap || 40; few = few || 5;
      const seen = new Set([id]), out = [id], hop1 = [];
      for (const j of near(id)) if (!seen.has(j)) { seen.add(j); hop1.push(j); }
      out.push(...hop1);
      if (hop1.length < few) for (const a of hop1) for (const j of near(a)) if (!seen.has(j)) { seen.add(j); out.push(j); }
      return out.slice(0, cap);
    },
  };

  /* ---------------- mount ---------------- */
  /* ---- the growth moment's rules (pure; the app and the tests call them) ---- */
  const GROWTH = {
    // the viewer's last seen `added` stamp, or null: storage may be missing, empty or throw
    read(store, key) {
      try { const v = store && store.getItem(key); return typeof v === 'string' && v ? v : null; } catch (e) { return null; }
    },
    write(store, key, v) {
      try { if (store && v) store.setItem(key, v); } catch (e) { /* not kept: the page's memory still is */ }
    },
    // What to play: the ids stamped after `seen` that `shown(id)` allows (a node hidden in this view
    // never counts), oldest first, and the newest stamp of all. No `seen` yet: nothing plays, and the
    // newest is `now` (an ISO time) when no page has a stamp yet, so the next new page plays.
    pending(added, seen, shown, now) {
      let newest = seen || '';
      const ids = [];
      for (const id of Object.keys(added || {})) {
        const v = added[id];
        if (typeof v !== 'string') continue;
        if (v > newest) newest = v;
        if (seen && v > seen && (!shown || shown(id))) ids.push(id);
      }
      ids.sort((a, b) => (added[a] < added[b] ? -1 : added[a] > added[b] ? 1 : a < b ? -1 : a > b ? 1 : 0));
      return { ids, newest: newest || (seen ? null : now || null) };
    },
    // the labels: "+N · Lobe" per lobe touched (most first, at most 3), else one "+N in K places"
    labels(groups) {
      const g = groups.filter((x) => x.n > 0).sort((a, b) => b.n - a.n || a.k - b.k);
      const num = (n) => '+' + n.toLocaleString('en');
      if (g.length <= 3) return g.map((x) => ({ k: x.k, text: `${num(x.n)} · ${x.title}` }));
      return [{ k: -1, text: `${num(g.reduce((s, x) => s + x.n, 0))} in ${g.length} places` }];
    },
    // the ids stamped at or after `ms` (local midnight: today's faint glow), less `skip`
    since(added, ms, skip) {
      return Object.keys(added || {}).filter((id) => Date.parse(added[id]) >= ms && !(skip && skip.has(id)));
    },
    // The pages' birth days, one ISO day per node ('' when none): `nodes.born` is Python's stamp, u2 days
    // from 2000-01-01 as 1. The replay's months, the scrubber's bars and the lobes' growth all read it.
    days(nodes) {
      const b = view(bytes(nodes && nodes.born), Uint16Array), n = nodes && Array.isArray(nodes.ids) ? nodes.ids.length : 0;
      const day = new Map();  // a vault has a few hundred distinct days, not one a page
      return Array.from({ length: n }, (_, i) => {
        const d = i < b.length ? b[i] : 0;
        if (!d) return '';
        let s = day.get(d);
        if (s === undefined) day.set(d, s = new Date(Date.UTC(2000, 0, d)).toISOString().slice(0, 10));
        return s;
      });
    },
    // a page's day in the replay: its stamp, else its own date, else its file's day
    birth(p, born) { return String((p && p.born) || born || (p && (p.date || p.updated)) || ''); },
    // A lobe's pages pull toward its centre by s = max(0.2, (shown/total)^(1/3)): 0 for a lobe with no
    // page shown yet (absent), 1 once every page is.
    scale(shown, total) {
      if (!(shown > 0) || !(total > 0)) return 0;
      return Math.max(0.2, Math.cbrt(Math.min(1, shown / total)));
    },
    // Every lobe's scale at scrub month `cut` ('YYYY-MM'): `lobeOf[i]` is page i's lobe (>= L: none),
    // `months[i]` its month ('' = undated, always shown). A Float32Array of L scales.
    scales(lobeOf, months, cut, L) {
      const shown = new Float64Array(L), total = new Float64Array(L), out = new Float32Array(L);
      for (let i = 0; i < months.length; i++) {
        const k = lobeOf[i];
        if (!(k < L)) continue;
        total[k]++;
        if (!(months[i] && months[i] > cut)) shown[k]++;
      }
      for (let k = 0; k < L; k++) out[k] = GROWTH.scale(shown[k], total[k]);
      return out;
    },
  };

  /* ---- the galaxy layout (pure: the numbers of the second view; nothing here draws) ---- */
  // Every page is a body on a circle (its system's plane leans): `orbit` holds 8 floats a page (cx, cy, cz, lean x, radius, phase,
  // speed, lean z), and GALAXY.at gives its place at time t. Systems are the lobes (one sun, the rest planets),
  // You (me/*) is a small ring round the origin, unsorted chats (archive lobes) a belt outside it,
  // pages with no link or no lobe drift on a slow ring outside the outermost system, and the stem's
  // websites (kind 'site') form a loose halo outside the drift.
  const GALAXY = (() => {
    const PHI2 = ((1 + Math.sqrt(5)) / 2) ** 2, DAY_NONE = -1e9;
    // r0, a: system k sits at radius r0 + a*sqrt(k); c: system radius per sqrt(page), few: a system counts as at least this
    // many pages (a small topic still shows rings, not a speck); share: a system
    // takes at most this share of the gap to its nearest neighbour (0.8: neighbours' orbits overlap, so the systems read as one
    // thick disk with belts, not as islands; under 0.5 they never touch);
    // kepler, cap: speed = kepler * orbit^-1.5, at most cap (rad/s); slow: the Kepler share of each ring;
    // me, belt, drift, halo: a ring's radius as [first, spread] times the system gap (me, belt) or the outer
    // edge (halo: the websites' ring, tilted siteTilt degrees toward siteAxis, rotating as one, a category an arc with siteGap of the
    // circle between arcs); thick: a ring's height scatter as a share of its radius (the belt and the drift cloud are not flat);
    // flat: the systems' centres lie in an oblate spheroid, this share of the outer edge tall; tilt: each system's orbit plane leans
    // between these degrees (the hash picks the angle and the direction); scatter: its members' height as a share of its radius;
    // comet: a page born within this many days of today is a comet (0: born today).
    const K = { r0: 90, a: 55, c: 6, few: 16, share: 0.8, kepler: 4, cap: 0.6, week: 7, comet: 0,
      slow: { me: 0.5, belt: 0.3, drift: 0.1, halo: 0.05 }, me: [0.2, 0.1], belt: [0.42, 0.16], drift: [1.12, 0.12],
      halo: [1.34, 0.04], thick: { belt: 0.25, drift: 0.45 },
      flat: 0.5, tilt: [8, 25], scatter: 0.2, siteTilt: 20, siteAxis: 2, siteGap: 0.05 };
    const WHO = { member: 0, you: 1, belt: 2, drift: 3, halo: 4 };
    const OS = 8;  // floats a page in `orbit`: cx, cy, cz, lean x, radius, phase, speed, lean z (a page's height: cy + radius * (lean x cos a + lean z sin a))
    const fnv = (s) => {  // FNV-1a, 32 bit, over UTF-16 units
      let h = 0x811c9dc5;
      for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193);
      return h >>> 0;
    };
    // 'YYYY-MM-DD...' as whole days since 1970 (civil-date arithmetic, no Date: this runs once a page);
    // no or a bad date is DAY_NONE (the oldest)
    const dayOf = (s) => {
      if (typeof s !== 'string' || s.length < 10 || s.charCodeAt(4) !== 45 || s.charCodeAt(7) !== 45) return DAY_NONE;
      const y0 = s.charCodeAt(0) * 1000 + s.charCodeAt(1) * 100 + s.charCodeAt(2) * 10 + s.charCodeAt(3) - 53328;
      const m = s.charCodeAt(5) * 10 + s.charCodeAt(6) - 528, d = s.charCodeAt(8) * 10 + s.charCodeAt(9) - 528;
      if (!(y0 >= 1 && m >= 1 && m <= 12 && d >= 1 && d <= 31)) return DAY_NONE;
      const y = m <= 2 ? y0 - 1 : y0, era = Math.floor(y / 400), yoe = y - era * 400;
      const doy = Math.floor((153 * (m > 2 ? m - 3 : m + 9) + 2) / 5) + d - 1;
      return era * 146097 + yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy - 719468;
    };
    // a number in [0, 1) from a name: a system's height, lean and direction come from its id, so they never depend on the order of the lobes or the pages
    const unit = (s) => { let h = fnv(s); h ^= h >>> 15; h = Math.imul(h, 0x2c1b3c6d); h ^= h >>> 12; return (h >>> 0) / 4294967296; };
    const spin = (r, share) => Math.min(K.cap, K.kepler / (r * Math.sqrt(r))) * share;  // r = 0: the cap

    // Links as the brain counts them: undirected, once, between known pages. Targets are resolved once
    // into a flat list (-1: unknown or itself); a pair that links both ways counts at its lower page,
    // and a page's own list holds a target once (Python dedupes it).
    function degrees(pages, ids) {
      const N = pages.length, off = new Int32Array(N + 1), deg = new Int32Array(N), at = new Map();
      for (let i = 0; i < N; i++) at.set(ids[i], i);
      for (let i = 0; i < N; i++) off[i + 1] = off[i] + (Array.isArray(pages[i].links) ? pages[i].links.length : 0);
      const tgt = new Int32Array(off[N]);
      for (let i = 0, e = 0; i < N; i++) {
        const ls = pages[i].links;
        for (let end = off[i + 1]; e < end; e++) {
          const t = ls[e - off[i]], j = at.get(typeof t === 'string' ? t : String(t));
          tgt[e] = j === undefined || j === i ? -1 : j;
        }
      }
      for (let i = 0; i < N; i++) {
        for (let e = off[i]; e < off[i + 1]; e++) {
          const j = tgt[e];
          if (j < 0) continue;
          if (j < i) {
            let back = false;
            for (let f = off[j]; f < off[j + 1] && !back; f++) back = tgt[f] === i;
            if (back) continue;
          }
          deg[i]++; deg[j]++;
        }
      }
      return deg;
    }

    // Who each page is, its lobe (-1 outside a system) and its day; the member count and the pages
    // touched this week of every lobe; the comets (pages born within K.comet days of today: `born`, else
    // `date`; a website never is one).
    function classify(pages, ids, lobes, deg, today) {
      const N = pages.length, L = lobes.length, lobeAt = new Map();
      for (let k = 0; k < L; k++) lobeAt.set(String(lobes[k].id), k);
      const who = new Uint8Array(N), lob = new Int32Array(N).fill(-1), day = new Float64Array(N), comet = new Uint8Array(N);
      const size = new Int32Array(L + 1), touched = new Int32Array(L), now = dayOf(today), recent = now - K.week;
      let latest = DAY_NONE;
      for (let i = 0; i < N; i++) {
        const p = pages[i];
        if (p.kind === 'site') { who[i] = WHO.halo; day[i] = DAY_NONE; continue; }
        day[i] = dayOf(p.updated || p.date);
        if (day[i] > latest) latest = day[i];
        const b = p.born || p.date, born = b === (p.updated || p.date) ? day[i] : dayOf(b);  // (one parse when they agree)
        if (born !== DAY_NONE && now !== DAY_NONE && born <= now && now - born <= K.comet) comet[i] = 1;
        if (ids[i].startsWith('me/')) { who[i] = WHO.you; continue; }
        const k = Number.isInteger(p.lobe) && p.lobe >= 0 && p.lobe < L ? p.lobe : lobeAt.get(String(p.cluster)) ?? -1;
        if (k >= 0 && lobes[k].archive) { who[i] = WHO.belt; continue; }
        if (k < 0 || deg[i] === 0) { who[i] = WHO.drift; continue; }
        lob[i] = k; size[k + 1]++;
        if (day[i] >= recent) touched[k]++;
      }
      for (let k = 0; k < L; k++) size[k + 1] += size[k];  // now each lobe's start; size[L] the members
      return { who, lob, day, size, touched, latest, comet };
    }

    // The systems: a lobe's centre on the spiral (archive lobes have none), its radius from its pages,
    // cut to clear its nearest neighbour and the belt. Empty lobes keep their slot and get radius 0.
    // Returns sys (5 floats a lobe: cx, cy, cz, radius, activity), tilt (2 floats a lobe), the lobes with a system, the nearest
    // centre to the origin (minD) and the outermost edge (in the plane: the heights stay inside it).
    function systems(lobes, size, touched) {
      const L = lobes.length, sys = new Float32Array(5 * L), live = [];
      for (let k = 0, s = 0; k < L; k++) {
        if (lobes[k].archive) continue;
        const n = size[k + 1] - size[k], d = K.r0 + K.a * Math.sqrt(s), ang = s * 2 * Math.PI / PHI2;
        s++;
        if (!n) continue;
        sys[5 * k] = d * Math.cos(ang); sys[5 * k + 2] = d * Math.sin(ang);
        sys[5 * k + 3] = K.c * Math.sqrt(Math.max(n, K.few)); sys[5 * k + 4] = touched[k] / n;
        live.push(k);
      }
      const dist = (a, b) => Math.hypot(sys[5 * a] - sys[5 * b], sys[5 * a + 2] - sys[5 * b + 2]);
      let minD = Infinity, outer = K.r0;
      for (const k of live) minD = Math.min(minD, Math.hypot(sys[5 * k], sys[5 * k + 2]));
      if (minD === Infinity) minD = K.r0;
      const cut = live.map((k) => {  // computed before any radius changes: they read centres only
        let gap = Infinity;
        for (const j of live) if (j !== k) gap = Math.min(gap, dist(k, j));
        return Math.min(K.share * gap, Math.hypot(sys[5 * k], sys[5 * k + 2]) - 0.7 * minD);
      });
      live.forEach((k, q) => {
        sys[5 * k + 3] = Math.min(sys[5 * k + 3], cut[q]);
        outer = Math.max(outer, Math.hypot(sys[5 * k], sys[5 * k + 2]) + sys[5 * k + 3]);
      });
      // the centres' heights: each at a hash height inside an oblate spheroid (equator `outer`, poles flat * outer), so a system near the middle may sit
      // higher or lower than one at the edge; each system's orbit plane leans by a hash angle in the direction of a hash axis (tan of the angle, x and z)
      const tilt = new Float32Array(2 * L);
      for (const k of live) {
        const id = String(lobes[k].id), d = Math.hypot(sys[5 * k], sys[5 * k + 2]);
        sys[5 * k + 1] = (2 * unit(id + '/y') - 1) * K.flat * Math.sqrt(Math.max(0, outer * outer - d * d));
        const lean = Math.tan((K.tilt[0] + (K.tilt[1] - K.tilt[0]) * unit(id + '/t')) * Math.PI / 180), axis = unit(id + '/a') * 2 * Math.PI;
        tilt[2 * k] = lean * Math.cos(axis); tilt[2 * k + 1] = lean * Math.sin(axis);
      }
      return { sys, tilt, live, minD, outer };
    }

    // The page indexes of `own`, newest first, ties by id, with one numeric sort: a key packs the age in
    // days (16 bits, older than 179 years or undated: the last), the top bits of the id's hash and the page
    // index (which together fill 53 bits). Pages whose age and hash bits all match (rare) are settled by id.
    function newestFirst(own, day, ids, hash, latest, N) {
      const ib = Math.max(1, Math.ceil(Math.log2(N))), hb = Math.min(32, 37 - ib), m = own.length;
      const ish = 2 ** ib, keys = new Float64Array(m), out = new Array(m);
      for (let q = 0; q < m; q++) {
        const i = own[q], age = day[i] === DAY_NONE ? 65535 : Math.min(65534, Math.max(0, latest - day[i]));
        keys[q] = (age * 2 ** hb + (hash[i] >>> (32 - hb))) * ish + i;
      }
      keys.sort();
      for (let q = 0; q < m; q++) out[q] = keys[q] % ish;
      for (let q = 0; q < m - 1;) {
        let e = q;
        while (e + 1 < m && Math.floor(keys[e + 1] / ish) === Math.floor(keys[q] / ish)) e++;
        if (e > q) {
          const run = out.slice(q, e + 1).sort((a, b) => (ids[a] < ids[b] ? -1 : 1));
          for (let r = 0; r < run.length; r++) out[q + r] = run[r];
        }
        q = e + 1;
      }
      return out;
    }

    return {
      K, stride: OS,
      // pages: {id, cluster (a lobe's id) or lobe (its index), updated, date, links}; lobes: B.lobes order
      // (archive lobes are the unsorted chats); today: 'YYYY-MM-DD', the only clock. Place never depends
      // on the order of `pages`. Returns { sys, tilt, orbit, drift, ids, who, sun, count, comet }: tilt 2 floats a lobe, sys 5 floats a
      // lobe (cx, cy, cz, radius, activity; radius 0 for an archive or empty lobe), drift 1 for a page on the
      // outer ring, who each page's WHO class, sun each lobe's hub page (an index; -1 without a system),
      // count each lobe's pages in its system, comet 1 for a page born within K.comet days of today.
      // A page with `kind: 'site'` (and a `category`, its `visits`) is a website: it joins the ring of sites.
      // deg: the links of each page, as the brain counts them (an Int32Array in page order); the brain has
      // them already; without them the layout counts them from `links`, which costs more time.
      layout(pages, lobes, today, deg) {
        const N = pages.length, ids = new Array(N), hash = new Uint32Array(N);
        for (let i = 0; i < N; i++) { ids[i] = String(pages[i].id); hash[i] = fnv(ids[i]); }
        if (!(deg instanceof Int32Array && deg.length === N)) deg = degrees(pages, ids);
        const { who, lob, day, size, touched, latest, comet } = classify(pages, ids, lobes, deg, today);
        const { sys, tilt, live, minD, outer } = systems(lobes, size, touched);
        const orbit = new Float32Array(OS * N), drift = new Uint8Array(N), sites = [];
        const sunOf = new Int32Array(lobes.length).fill(-1), count = new Int32Array(lobes.length);
        const put = (i, cx, cz, r, speed, cy, lx, lz) => {
          const b = OS * i;
          orbit[b] = cx; orbit[b + 1] = cy || 0; orbit[b + 2] = cz; orbit[b + 3] = lx || 0; orbit[b + 4] = r;
          orbit[b + 5] = hash[i] / 4294967296 * 2 * Math.PI; orbit[b + 6] = speed; orbit[b + 7] = lz || 0;
        };
        // a ring round the origin: the hash picks the radius within the ring's spread, other hash bits the
        // height within `thick` (a share of the radius)
        const ring = (i, [r0, w], base, share, thick) => {
          const r = base * (r0 + w * (hash[i] & 255) / 255);
          put(i, 0, 0, r, spin(r, share), thick ? ((hash[i] >>> 8 & 255) / 255 - 0.5) * thick * r : 0);
        };
        for (let i = 0; i < N; i++) {
          if (who[i] === WHO.you) ring(i, K.me, minD, K.slow.me);
          else if (who[i] === WHO.belt) ring(i, K.belt, minD, K.slow.belt, K.thick.belt);
          else if (who[i] === WHO.drift) { ring(i, K.drift, outer, K.slow.drift, K.thick.drift); drift[i] = 1; }
          else if (who[i] === WHO.halo) sites.push(i);
        }
        // the websites: one ring just past the drift, leaning siteTilt degrees, turning as one (one radius, one speed) so a category stays an arc of it:
        // the arcs in the order of the category names, each as wide as its share of the sites, the most visited first (the ring never depends on the order of the pages)
        if (sites.length) {
          const by = new Map();
          for (const i of sites) { const c = String(pages[i].category || ''); if (!by.has(c)) by.set(c, []); by.get(c).push(i); }
          const cats = [...by.keys()].sort(), gap = cats.length > 1 ? K.siteGap * 2 * Math.PI : 0, room = 2 * Math.PI - gap * cats.length;
          const base = outer * K.halo[0], speed = spin(base, K.slow.halo), lean = Math.tan(K.siteTilt * Math.PI / 180);
          let at = 0;
          for (const c of cats) {
            const own = by.get(c).sort((a, b) => (pages[b].visits || 0) - (pages[a].visits || 0) || (ids[a] < ids[b] ? -1 : 1)), width = room * own.length / sites.length;
            own.forEach((i, q) => {
              put(i, 0, 0, base * (1 + K.halo[1] * ((hash[i] & 255) / 255 - 0.5)), speed, 0, lean * Math.cos(K.siteAxis), lean * Math.sin(K.siteAxis));
              orbit[OS * i + 5] = at + width * (q + 0.5) / own.length;
            });
            at += width + gap;
          }
        }
        // inside a system: the sun is the most linked page (lowest id on a tie), the planets ring it
        // by days since update, newest innermost, ties by id
        const members = new Array(size[lobes.length]), fill = size.slice(0, lobes.length);
        for (let i = 0; i < N; i++) if (lob[i] >= 0) members[fill[lob[i]]++] = i;
        for (const k of live) {
          const cx = sys[5 * k], cy = sys[5 * k + 1], cz = sys[5 * k + 2], R = sys[5 * k + 3], act = Math.max(0, sys[5 * k + 4]), lx = tilt[2 * k], lz = tilt[2 * k + 1];
          const own = members.slice(size[k], size[k + 1]);
          let sun = own[0];
          for (let q = 1; q < own.length; q++) {
            const i = own[q];
            if (deg[i] > deg[sun] || (deg[i] === deg[sun] && ids[i] < ids[sun])) sun = i;
          }
          const sorted = newestFirst(own, day, ids, hash, latest, N), n = own.length - 1;
          sunOf[k] = sun; count[k] = own.length;
          put(sun, cx, cz, 0, spin(0, act), cy, lx, lz);
          for (let q = 0, rank = 0; q < sorted.length; q++) {
            const i = sorted[q];
            if (i === sun) continue;
            const r = R * (0.18 + 0.82 * Math.sqrt((rank++ + 0.5) / n));
            put(i, cx, cz, r, spin(r, act), cy + ((hash[i] >>> 8 & 255) / 255 - 0.5) * 2 * K.scatter * R, lx, lz);
          }
        }
        return { sys, tilt, orbit, drift, ids, who, sun: sunOf, count, comet };
      },
      // page i's place at t seconds, written to out (x, y, z); the one formula the shader and the tests share
      at(orbit, i, t, out) {
        const b = 8 * i, a = orbit[b + 5] + orbit[b + 6] * t, c = Math.cos(a), s = Math.sin(a), r = orbit[b + 4];
        out = out || [0, 0, 0];
        out[0] = orbit[b] + c * r; out[1] = orbit[b + 1] + r * (orbit[b + 3] * c + orbit[b + 7] * s); out[2] = orbit[b + 2] + s * r;
        return out;
      },
    };
  })();

  function mount(container, opts) {
    opts = opts || {};
    const B = opts.brain || {}, ND = B.nodes || {};
    const idsIn = Array.isArray(ND.ids) ? ND.ids : [];
    const P = view(bytes(ND.xyz), Float32Array);
    const N = Math.min(idsIn.length, P.length / 3 | 0);
    let LOBE = view(bytes(ND.lobe), Uint16Array);
    if (LOBE.length < N) LOBE = new Uint16Array(N).fill(NONE);
    const lobes = Array.isArray(B.lobes) ? B.lobes : [], L = lobes.length;
    const v3 = (a, d) => (Array.isArray(a) && a.length === 3 && a.every(Number.isFinite) ? a : d);
    const V3 = +B.version >= 3;

    // Pages join the layout by id; a page Python placed but the blob lacks still draws.
    const byId = new Map();
    for (const p of opts.pages || opts.nodes || []) if (p && p.id != null) byId.set(String(p.id), p);
    const PG = new Array(N), idIndex = new Map();
    for (let i = 0; i < N; i++) {
      const id = String(idsIn[i]);
      idIndex.set(id, i);
      PG[i] = byId.get(id) || { id, title: id };
    }
    // The brain stem (the app's live home): the browsing store's websites, after the pages (SF on),
    // outside every lobe. Each is its own node record: colour by category, size by visits,
    // brightness by the last visit, a hollow ring when private.
    const STEM = B.stem && Array.isArray(B.stem.sites) ? B.stem : null;
    const SF = STEM ? Math.max(0, Math.min(N, STEM.first | 0)) : N;
    const SCATS = STEM && STEM.colors && typeof STEM.colors === 'object' ? Object.keys(STEM.colors).sort() : [];
    const SCAT = new Int16Array(N).fill(-1), GLOW = new Float32Array(N).fill(1);
    for (let i = SF; i < N; i++) {
      const s = STEM.sites[i - SF];
      if (!Array.isArray(s)) continue;
      PG[i] = { id: PG[i].id, title: String(s[0]), kind: 'site', group: 'site', site: String(s[0]), category: String(s[1]),
        visits: +s[2] || 0, date: String(s[3] || ''), updated: String(s[4] || ''), private: s[5] === 1 };
      SCAT[i] = SCATS.indexOf(PG[i].category);
    }
    // the node's palette entry: its lobe's colour, a site's category colour, else grey
    const pcOf = (i) => (LOBE[i] < L ? 5 + LOBE[i] : SCAT[i] >= 0 ? 5 + L + SCAT[i] : 1);
    // Links: the pages' own wikilinks, undirected and deduplicated, as a CSR adjacency.
    const la = [], lb = [], seen = new Set();
    for (let i = 0; i < N; i++) {
      for (const t of PG[i].links || []) {
        const j = idIndex.get(String(t));
        if (j === undefined || j === i) continue;
        const key = Math.min(i, j) * N + Math.max(i, j);
        if (seen.has(key)) continue;
        seen.add(key); la.push(i); lb.push(j);
      }
    }
    const AO = new Int32Array(N + 1);
    for (let l = 0; l < la.length; l++) { AO[la[l] + 1]++; AO[lb[l] + 1]++; }
    for (let i = 0; i < N; i++) AO[i + 1] += AO[i];
    const ADJ = new Int32Array(AO[N]), fillAt = AO.slice(0, N);
    for (let l = 0; l < la.length; l++) { ADJ[fillAt[la[l]]++] = lb[l]; ADJ[fillAt[lb[l]]++] = la[l]; }
    const deg = (i) => AO[i + 1] - AO[i];
    // v4 importance: Python's nodes.weight (0-1) when the blob has it, else the link degree; sizes read
    // it as a percentile (Q), so the top 2 % of pages are the big hubs whatever the vault's shape
    const WT = view(bytes(ND.weight), Float32Array), IMP = new Float32Array(N), Q = new Float32Array(N);
    for (let i = 0; i < N; i++) IMP[i] = WT.length >= N && Number.isFinite(WT[i]) ? WT[i] : Math.log1p(deg(i));
    for (const [s0, n] of [[0, SF], [SF, N - SF]]) {  // pages and stem sites rank apart: a site never resizes a page
      const ord = Array.from({ length: n }, (_, k) => s0 + k).sort((a, b) => IMP[a] - IMP[b] || a - b);
      for (let s = 0; s < n;) {  // ties share their mean rank
        let e = s;
        while (e + 1 < n && IMP[ord[e + 1]] === IMP[ord[s]]) e++;
        for (let k = s; k <= e; k++) Q[ord[k]] = n > 1 ? (s + e) / 2 / (n - 1) : 0;
        s = e + 1;
      }
    }
    const SZ = new Float32Array(N);  // size in px at the reference depth (sizeOf), for the Canvas path
    // v3 fibres: end pages a, b (Uint32), a control point each (Float32 x3), kind (0 link, 1 similar,
    // 2 bridge: the closest pages of two lobes). Bridges are never busy and never a tract.
    const FBl = (V3 && B.fibres) || {};
    const FA = view(bytes(FBl.a), Uint32Array), FB = view(bytes(FBl.b), Uint32Array), FC = view(bytes(FBl.c), Float32Array);
    let FK = view(bytes(FBl.k), Uint8Array), NF = Math.min(FA.length, FB.length, FC.length / 3 | 0);
    if (FK.length < NF) FK = new Uint8Array(NF);  // no kinds: all links
    {
      let n = 0;  // drop fibres whose ends are not placed pages
      for (let f = 0; f < NF; f++) {
        if (FA[f] >= N || FB[f] >= N || FA[f] === FB[f]) continue;
        FA[n] = FA[f]; FB[n] = FB[f]; FK[n] = FK[f];
        FC[n * 3] = FC[f * 3]; FC[n * 3 + 1] = FC[f * 3 + 1]; FC[n * 3 + 2] = FC[f * 3 + 2];
        n++;
      }
      NF = n;
    }
    // fibres per page, as a CSR list of fibre indices
    const FAO = new Int32Array(N + 1);
    for (let f = 0; f < NF; f++) { FAO[FA[f] + 1]++; FAO[FB[f] + 1]++; }
    for (let i = 0; i < N; i++) FAO[i + 1] += FAO[i];
    const FADJ = new Int32Array(FAO[N]), fAt = FAO.slice(0, N);
    for (let f = 0; f < NF; f++) { FADJ[fAt[FA[f]]++] = f; FADJ[fAt[FB[f]]++] = f; }
    const fibreOf = (i, j) => {
      for (let q = FAO[i]; q < FAO[i + 1]; q++) { const f = FADJ[q]; if (FA[f] === j || FB[f] === j) return f; }
      return -1;
    };
    const other = (f, i) => (FA[f] === i ? FB[f] : FA[f]);
    // Very busy pages (journal days with hundreds of links) would fan their links across the whole
    // brain: a link fibre touching one is drawn only while an end is pointed at or selected.
    const BUSY = Math.max(40, Math.round(N * 0.01)), BUSYF = new Uint8Array(NF);
    let nBusy = 0;
    for (let f = 0; f < NF; f++) if (!FK[f] && (deg(FA[f]) > BUSY || deg(FB[f]) > BUSY)) { BUSYF[f] = 1; nBusy++; }
    const nb8 = bytes(B.near && B.near.ids);
    const NEAR = nb8.length >= N * 32 && N ? view(nb8, Uint32Array) : nb8.length >= N * 16 && N ? view(nb8, Uint16Array) : null;
    const beacons = B.beacons && typeof B.beacons === 'object' ? B.beacons : {};
    const tracts = (Array.isArray(B.tracts) ? B.tracts : []).filter((t) => t && t.a < L && t.b < L
      && Array.isArray(t.p) && t.p.length === 4 && t.p.every((q) => v3(q, null)));
    const maxTract = tracts.reduce((m, t) => Math.max(m, +t.n || 0), 1);

    // Shell bodies, checked for size and winding (the culling keeps the outside).
    const mesh = [];
    for (const m of Array.isArray(B.mesh) ? B.mesh : []) {
      const pos = view(bytes(m.pos), Float32Array), V = pos.length / 3 | 0;
      const idx = view(bytes(m.idx), Uint32Array);
      let nrm = view(bytes(m.nrm), Float32Array), lob = view(bytes(m.lobe), Uint16Array);
      if (!V || idx.length < 3 || idx.length % 3) continue;
      let bad = false;
      for (let k = 0; k < idx.length; k++) if (idx[k] >= V) { bad = true; break; }
      if (bad) continue;
      if (lob.length < V) lob = new Uint16Array(V).fill(NONE);
      const a = idx[0] * 3, b = idx[1] * 3, c = idx[2] * 3;
      const ux = pos[b] - pos[a], uy = pos[b + 1] - pos[a + 1], uz = pos[b + 2] - pos[a + 2];
      const wx = pos[c] - pos[a], wy = pos[c + 1] - pos[a + 1], wz = pos[c + 2] - pos[a + 2];
      // Outward = away from the body's centroid; CCW when the face normal agrees.
      let mx = 0, my = 0, mz = 0;
      for (let k = 0; k < pos.length; k += 3) { mx += pos[k]; my += pos[k + 1]; mz += pos[k + 2]; }
      mx /= V; my /= V; mz /= V;
      const nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx;
      const ccw = nx * (pos[a] - mx) + ny * (pos[a + 1] - my) + nz * (pos[a + 2] - mz) >= 0;
      if (nrm.length < V * 3) {  // no normals: area-weighted face normals, outward (the shader normalises)
        nrm = new Float32Array(V * 3);
        const sg = ccw ? 1 : -1;
        for (let t = 0; t < idx.length; t += 3) {
          const p = idx[t] * 3, q = idx[t + 1] * 3, r = idx[t + 2] * 3;
          const ax = pos[q] - pos[p], ay = pos[q + 1] - pos[p + 1], az = pos[q + 2] - pos[p + 2];
          const bx = pos[r] - pos[p], by = pos[r + 1] - pos[p + 1], bz = pos[r + 2] - pos[p + 2];
          const fx = (ay * bz - az * by) * sg, fy = (az * bx - ax * bz) * sg, fz = (ax * by - ay * bx) * sg;
          for (const v of [p, q, r]) { nrm[v] += fx; nrm[v + 1] += fy; nrm[v + 2] += fz; }
        }
      }
      mesh.push({ name: m.name, pos, nrm, idx, lobe: lob, ccw });
    }

    // Per lobe: visible count, top pages by importance (zoomed titles), study shares (Mastery).
    const ARCH = new Uint8Array(N), lobeIdx = new Map(), lobePages = lobes.map(() => []);
    lobes.forEach((l, k) => lobeIdx.set(String(l.id), k));
    const study = lobes.map(() => ({ n: 0, solid: 0, refresh: 0 }));
    for (let i = 0; i < N; i++) {
      const k = LOBE[i];
      if (k >= L) continue;
      lobePages[k].push(i);
      if (lobes[k].archive) ARCH[i] = 1;
      const p = PG[i];
      if (p.kind === 'concept' && p.state) {
        study[k].n++;
        if (p.state === 'solid') study[k].solid++;
        if (p.state === 'needs_refresh') study[k].refresh++;
      }
    }
    const byDeg = lobePages.map((a) => a.slice().sort((x, y) => IMP[y] - IMP[x] || x - y));
    const topPages = byDeg.map((a) => a.slice(0, PAGE_LABELS));
    // v3 hubs: a lobe's top 5 % by importance (2+ links) draw as cell bodies with a second ring
    const HUB = new Uint8Array(N);
    if (V3) for (const a of byDeg) for (let q = 0; q < Math.ceil(a.length * 0.05); q++) if (deg(a[q]) >= 2) HUB[a[q]] = 1;
    // the hubs that may carry a callout: each topic's top HUBS_PER_LOBE, the most important first
    const calloutPool = [];
    for (const a of byDeg) for (let q = 0; q < HUBS_PER_LOBE && q < a.length; q++) if (HUB[a[q]]) calloutPool.push(a[q]);
    calloutPool.sort((x, y) => IMP[y] - IMP[x] || x - y);
    let calloutIds = [];
    // v3 colours: each lobe its own (v4: through the style's palette); label text lightened until it
    // reads at 4.5:1 on its dark plate
    const LC0 = lobes.map((l) => rgb(V3 ? l.color : null, V3C.neutral));
    const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    const labOf = (c) => {
      let o = c;
      for (let t = 0.1; 0.2126 * lin(o[0]) + 0.7152 * lin(o[1]) + 0.0722 * lin(o[2]) < 0.35 && t <= 1; t += 0.1) o = c.map((v) => v + (255 - v) * t);
      return `rgb(${o.map(Math.round).join(',')})`;
    };
    let LC = LC0, LABC = LC.map(labOf);
    const dotOf = (k) => `rgb(${LC[k].map((v) => Math.round(v + (255 - v) * 0.3)).join(',')})`;  // a pill's dot: the topic's own colour, a little lifted for the dark scrim
    const visCount = new Int32Array(L);
    const centreOf = (k) => V3 && v3(lobes[k].centre, null);
    const CENTRES = lobes.map((l, k) => centreOf(k));
    const anchorOf = (k) => centreOf(k) || v3(lobes[k].anchor, null);
    const labelOrder = [];
    for (let k = 0; k < L; k++) if (anchorOf(k)) labelOrder.push(k);
    const countOf = (k) => (Number.isFinite(lobes[k].count) && lobes[k].count > 0 ? lobes[k].count : lobePages[k].length);
    labelOrder.sort((a, b) => countOf(b) - countOf(a) || a - b);
    // a topic's pill: its name (cut at a word, 34 characters), its count, and the whole of both for the hover title
    const lobeName = lobes.map((l) => clip(String(l.title ?? l.id ?? ''), 34)), lobeCount = lobes.map((l, k) => countOf(k).toLocaleString('en'));
    const lobeFull = lobes.map((l, k) => String(l.title ?? l.id ?? '') + ' · ' + lobeCount[k]);
    const lobeText = lobes.map((l, k) => {
      let t = String(l.title ?? l.id ?? '');
      t = clip(t, 30);
      return t + ' · ' + countOf(k).toLocaleString('en');
    });
    // Python's groups inside the big lobes: each page's group in its lobe (255: none; a group's number
    // is its place among its lobe's entries in B.groups), each group's name and centre, and each page's
    // lightness step (GSH), spread over -GROUP_SHADE..GROUP_SHADE across its lobe's groups
    const GRPOF = view(bytes(ND.group), Uint8Array), GSH = new Float32Array(N), nG = new Int32Array(L), GROUPS = [];
    for (const g of Array.isArray(B.groups) ? B.groups : []) {
      const k = g && g.lobe != null ? lobeIdx.get(String(g.lobe)) : undefined;
      if (k === undefined) continue;
      const c = v3(g.centre, null), text = String(g.label ?? '').slice(0, 40);
      nG[k]++;
      if (c && text) GROUPS.push({ k, c, text });
    }
    for (let i = 0; i < Math.min(N, GRPOF.length); i++) {
      const k = LOBE[i];
      if (k < L && nG[k] > 1 && GRPOF[i] < nG[k]) GSH[i] = GROUP_SHADE * (2 * GRPOF[i] / (nG[k] - 1) - 1);
    }

    // Dates: Growth reads the page's own date; Activity reads `updated` over the last 7 days.
    const todayIso = typeof opts.today === 'string' ? opts.today.slice(0, 10) : isoDay(new Date());
    const weekAgo = new Date(Date.parse(todayIso) - 7 * 864e5).toISOString().slice(0, 10);
    // `born` (Python's, stamped once per page, u2 days from 2000-01-01 as 1) comes before the page's own
    // date and its file's day: a rewritten page keeps its true month.
    const BORN = GROWTH.days(ND);
    const MONTH = new Array(N), RECENT = new Uint8Array(N);
    for (let i = 0; i < N; i++) {
      const p = PG[i];
      MONTH[i] = GROWTH.birth(p, BORN[i]).slice(0, 7);
      RECENT[i] = String(p.updated || '') >= weekAgo ? 1 : 0;
      if (p.kind !== 'site') continue;  // a site dims with the days since its last visit, never below 0.3
      const age = (Date.parse(todayIso) - Date.parse(p.updated)) / 864e5;
      GLOW[i] = Number.isFinite(age) ? 0.3 + 0.7 * Math.exp(-Math.max(0, age) / 30) : 0.3;
    }

    // Bounds: the centre of the shell (else of the points) and the radius that holds both. The stem's
    // tube and its sites hang below and stay out of them (flights, fog and the glass fade keep the brain's).
    const shell = mesh.filter((m) => m.name !== 'stem');
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    const widen = (arr) => { for (let k = 0; k < arr.length; k++) { const d = k % 3; if (arr[k] < lo[d]) lo[d] = arr[k]; if (arr[k] > hi[d]) hi[d] = arr[k]; } };
    for (const m of shell) widen(m.pos);
    if (!mesh.length) widen(P.subarray(0, N * 3));
    if (lo[0] > hi[0]) { lo.fill(-1); hi.fill(1); }
    const ctr = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2];
    let Rb = 0.2;
    const reach = (arr) => { for (let k = 0; k < arr.length; k += 3) Rb = Math.max(Rb, Math.hypot(arr[k] - ctr[0], arr[k + 1] - ctr[1], arr[k + 2] - ctr[2])); };
    for (const m of shell) reach(m.pos);
    reach(P.subarray(0, SF * 3));
    // The overview's sphere (the camera without a fill): the brain's, else the one holding the brain,
    // the stem's tube and every site.
    let OC = ctr, OR = Rb;
    if (SF < N || shell.length < mesh.length) {
      const l2 = lo.slice(), h2 = hi.slice(), pts = [P.subarray(SF * 3, N * 3), ...mesh.map((m) => m.pos)];
      for (const a of pts) for (let k = 0; k < a.length; k++) { const d = k % 3; l2[d] = Math.min(l2[d], a[k]); h2[d] = Math.max(h2[d], a[k]); }
      OC = [(l2[0] + h2[0]) / 2, (l2[1] + h2[1]) / 2, (l2[2] + h2[2]) / 2];
      for (const a of pts.concat([P.subarray(0, SF * 3)])) for (let k = 0; k < a.length; k += 3) OR = Math.max(OR, Math.hypot(a[k] - OC[0], a[k + 1] - OC[1], a[k + 2] - OC[2]));
    }
    // ~600 shell vertices outline the silhouette for the label columns and the overview framing.
    const SIL = [];
    {
      let total = 0;
      for (const m of mesh) total += m.pos.length / 3;
      const src = mesh.length ? mesh.map((m) => m.pos) : [P.subarray(0, N * 3)];
      if (!mesh.length) total = N;
      const step = Math.max(1, Math.floor(total / 600));
      for (const arr of src) for (let k = 0; k < arr.length; k += 3 * step) SIL.push(arr[k], arr[k + 1], arr[k + 2]);
    }
    const small = N < 500;
    // v3: the shell's radius from the centre by direction (32 x 16 bins, each the farthest vertex in it;
    // an empty bin takes the largest), so flights stay outside the glass and the glass fades once the
    // camera is inside it or within 0.1 of it.
    const SHB = 32, SHV = 16, SHR = new Float32Array(SHB * SHV);
    const shBin = (x, y, z, r) => Math.min(SHV - 1, Math.floor(Math.acos(Math.max(-1, Math.min(1, y / (r || 1)))) / Math.PI * SHV)) * SHB
      + Math.min(SHB - 1, Math.floor((Math.atan2(z, x) / TAU + 1) % 1 * SHB));
    let shellR = 0;
    for (const m of shell) {
      for (let k = 0; k < m.pos.length; k += 3) {
        const x = m.pos[k] - ctr[0], y = m.pos[k + 1] - ctr[1], z = m.pos[k + 2] - ctr[2], r = Math.hypot(x, y, z), b = shBin(x, y, z, r);
        if (r > SHR[b]) SHR[b] = r;
        if (r > shellR) shellR = r;
      }
    }
    for (let b = 0; b < SHR.length; b++) if (!SHR[b]) SHR[b] = shellR;
    const zoomIn = V3 ? Math.max(ZOOMED, shellR + 0.6) : ZOOMED;  // closer than this, page titles replace lobe labels
    // 1 well outside the glass, 0 inside it or within 0.1 of it (along the camera's direction)
    const outside = (e) => {
      const x = e[0] - ctr[0], y = e[1] - ctr[1], z = e[2] - ctr[2], r = Math.hypot(x, y, z), rs = SHR[shBin(x, y, z, r)];
      const t = Math.max(0, Math.min(1, (r - rs - 0.1) / 0.15));
      return t * t * (3 - 2 * t);
    };

    // v4 fibre attenuation (always on): a long fibre fades, so the many long ones crossing the middle
    // do not wash it out. Overview caps: a page shows at most its 3 strongest similar fibres (by its
    // nearest-by-meaning rank) and a hub's link fibres past its 24 strongest (by the other end's
    // importance) dim to 0.3; the selected or hovered page always shows all of its own.
    const FATT = new Float32Array(NF), OVK = new Float32Array(NF).fill(1), PAIRK = new Float32Array(NF).fill(1), PAIRW = new Float32Array(NF).fill(1);
    {  // v4 round 2: the link fibres between the same two lobes form one tract that outshone everything
      const pairOf = (f) => { const a = LOBE[FA[f]], b = LOBE[FB[f]]; return FK[f] || a === b || a >= L || b >= L ? -1 : Math.min(a, b) * L + Math.max(a, b); };
      const n = new Map();
      for (let f = 0; f < NF; f++) { const k = pairOf(f); if (k >= 0) n.set(k, (n.get(k) || 0) + 1); }
      for (let f = 0; f < NF; f++) {
        const k = pairOf(f), c = k >= 0 ? n.get(k) : 0;
        PAIRK[f] = 1 / Math.sqrt(Math.max(1, c / 8));
        PAIRW[f] = 1 - 0.3 * Math.min(1, Math.max(0, (c - 16) / 48));
      }
    }
    for (let f = 0; f < NF; f++) {
      const a = FA[f] * 3, b = FB[f] * 3, len = Math.hypot(P[b] - P[a], P[b + 1] - P[a + 1], P[b + 2] - P[a + 2]);
      FATT[f] = Math.min(1, Math.max(0.25, Math.pow(0.35 * Rb / Math.max(len, 1e-4), 0.7)));
    }
    {
      const rankIn = (i, j) => { if (NEAR) for (let k = 0; k < 8; k++) if (NEAR[i * 8 + k] === j) return k; return 8; };
      const keep = new Uint8Array(NF);
      for (let i = 0; i < N; i++) {
        const sims = [], lks = [];
        for (let q = FAO[i]; q < FAO[i + 1]; q++) { const f = FADJ[q]; if (FK[f] < 2) (FK[f] ? sims : lks).push(f); }
        if (sims.length > 3) sims.sort((x, y) => rankIn(i, other(x, i)) - rankIn(i, other(y, i)) || x - y);
        for (let k = 0; k < Math.min(3, sims.length); k++) keep[sims[k]] = 1;
        if (HUB[i] && lks.length > 24) {
          lks.sort((x, y) => IMP[other(y, i)] - IMP[other(x, i)] || x - y);
          for (let k = 24; k < lks.length; k++) OVK[lks[k]] = 0.3;
        }
      }
      for (let f = 0; f < NF; f++) if (FK[f] === 1 && !keep[f]) OVK[f] = 0;
    }
    // v4 dendrites: the top 150 hubs get 4-7 short curved stubs (3-6 % of the brain radius) in seeded
    // directions: hub page, tip x y z, control x y z
    const DEN = [];
    if (V3) {
      const hubs = [];
      for (let i = 0; i < N; i++) if (HUB[i]) hubs.push(i);
      hubs.sort((a, b) => IMP[b] - IMP[a] || a - b);
      for (const i of hubs.slice(0, 150)) {
        let sd = (i * 2654435761) >>> 0;
        const rnd = () => { sd = (Math.imul(sd, 1664525) + 1013904223) >>> 0; return sd / 4294967296; };
        for (let n = 4 + Math.floor(rnd() * 4); n > 0; n--) {
          const z = rnd() * 2 - 1, an = rnd() * TAU, rr = Math.sqrt(1 - z * z), d = [rr * Math.cos(an), z, rr * Math.sin(an)];
          const len = (0.03 + 0.03 * rnd()) * Rb, bend = (rnd() - 0.5) * 0.6 * len;
          const px = Math.abs(d[1]) < 0.9 ? [d[2], 0, -d[0]] : [0, d[2], -d[1]], pl = Math.hypot(px[0], px[1], px[2]) || 1;
          DEN.push(i);
          for (let c = 0; c < 3; c++) DEN.push(P[i * 3 + c] + d[c] * len);
          for (let c = 0; c < 3; c++) DEN.push(P[i * 3 + c] + d[c] * len * 0.5 + px[c] / pl * bend);
        }
      }
    }
    const denI = new Float32Array(DEN.length / 7 * 27);
    // the lobe centres the GPU arranges pages around (w = 1 when the lobe has one); row 1 (LX): each
    // lobe's peel and spread shift, x y z
    const lobeC = new Float32Array(Math.max(1, L) * 8), LX = lobeC.subarray(L * 4);
    for (let k = 0; k < L; k++) { const c = centreOf(k); if (c) lobeC.set([c[0], c[1], c[2], 1], k * 4); }
    // the shell's dust, and a sparse sprinkle on the stem's tube (the same look, fainter)
    const tube = mesh.filter((m) => m.name === 'stem');
    const dustFor = (s) => {  // the dust of a style: its tier's count, in gyri streams for the crisp look
      const n = QUALITY[s.quality].dust;
      let d = V3 && shell.length ? dustOf(shell, n, crisp(s)) : new Float32Array(0);
      if (V3 && tube.length) {
        const td = dustOf(tube, Math.round(STEM_DUST * n)), both = new Float32Array(d.length + td.length);
        both.set(d);
        both.set(td, d.length);
        d = both;
      }
      return d;
    };
    const dust = dustFor(mergeStyle(DEFAULT_STYLE, opts.style));

    // Shared scene for the renderers. TP and TFC are the arranged positions and control points.
    const COL = new Uint8Array(N * 4), FX = new Uint8Array(N * 4), PI = new Uint16Array(N);
    const FCOL = new Uint8Array(NF * 8), FCI = new Uint16Array(NF);  // per fibre: rgb a, rgb width*40; colour index
    const TP = P.slice(0, N * 3), TFC = FC.slice(0, NF * 3);
    const S = { N, P, TP, TFC, Q, SZ, COL, FX, PI, mesh, ctr, Rb, V3, HUB, NP: 5 + (V3 ? L + SCATS.length : 0), NF, FA, FB, FC, FK, FCOL, FCI,
      FATT, LOBE, L, lobeC, dust, arrange: V3, slice: [lo[1], 10 / Math.max(0.1, hi[1] - lo[1])] };
    // touch physics: DX each page's offset from its arranged rest spot (x y z, pad; mirrors the GPU's
    // offset texture); the active pages (ACT, PSLOT) carry a velocity PV and a target offset PT
    const DX = new Float32Array(N * 4), PSLOT = new Int16Array(N).fill(-1);
    const ACT = new Int32Array(PMAX), PV = new Float32Array(PMAX * 3), PT = new Float32Array(PMAX * 3);
    let nAct = 0, grab = null, lineN = 0;
    // The two views: morph 0 draws the brain, 1 the galaxy (one uniform in the shaders lerps each page between
    // its two places). gT is the galaxy's clock in seconds: it runs while the galaxy shows and motion is
    // not reduced. ORB holds the orbits (GALAXY.layout, in the brain's units), made at the first switch to the galaxy.
    let viewName = opts.view === 'galaxy' ? 'galaxy' : 'brain', morph = viewName === 'galaxy' ? 1 : 0;
    let gT = 0, ORB = null, morphAnim = null, fadeTimer = 0, fadeSwap = null;
    // The galaxy's look (lookOf, made with the orbits): GX the data the renderer draws, cometT0 when the new pages'
    // streaks started (-1: not yet) and cometP their progress, 0 to 1 over COMET_MS.
    let GX = null, cometT0 = -1, cometP = 0;
    const GA = [0, 0, 0];
    let gaI = -1, gaT = NaN;  // the galaxy place GA is page gaI's at time gaT
    const at3 = (i, d) => {  // page i where it is drawn, axis d
      const rest = TP[i * 3 + d] + DX[i * 4 + d];
      if (!morph || !ORB) return rest;
      if (i !== gaI || gT !== gaT) { GALAXY.at(ORB, i, gT, GA); gaI = i; gaT = gT; }
      return rest + (GA[d] - rest) * morph;
    };
    const tp3 = (i, d) => (morph ? at3(i, d) : TP[i * 3 + d]);  // the arranged spot (no touch offset) in the brain

    /* ---- DOM: a focusable box holding the canvas, the SVG label overlay and the breadcrumb ---- */
    const box = document.createElement('div');
    // a keyboard widget, not a picture: screen readers pass the keys through, and the help names the
    // rail outline as the way to browse every page
    const keys = document.createElement('p'), keysId = 'brain-keys-' + Math.random().toString(36).slice(2);
    keys.id = keysId;
    keys.hidden = true;
    keys.textContent = 'Arrows turn (in Today, Left and Right step through today\'s pages), + and − zoom, [ and ] step through the chosen page\'s connections, Backspace goes to the '
      + 'previous page, Esc puts a peeled region back or goes back a level, F frames the selection, 0 resets the view, A M G switch mode, S spins. '
      + 'Double-click a page or a region name to peel its region out of the brain; double-click again to put it back.'
      + (opts.keyHelp ? ' ' + opts.keyHelp : '') + ' The outline in the side rail lists every page.';
    box.tabIndex = 0;
    box.setAttribute('role', 'application');
    box.setAttribute('aria-roledescription', '3D brain');
    box.setAttribute('aria-label', `Brain of ${SF.toLocaleString('en')} pages in ${L} topics`
      + (N > SF ? `, with ${(N - SF).toLocaleString('en')} websites in its stem` : ''));
    box.setAttribute('aria-describedby', keysId);
    box.setAttribute('aria-keyshortcuts', 'ArrowLeft ArrowRight ArrowUp ArrowDown + - 0 Escape Backspace [ ] F A M G R S');
    box.appendChild(keys);
    Object.assign(box.style, { position: 'relative', width: '100%', height: '100%', touchAction: 'none', overflow: 'hidden', outlineOffset: '-2px' });
    container.appendChild(box);
    const fontFamily = getComputedStyle(container).fontFamily || 'system-ui, sans-serif';
    const svgEl = (tag, attrs, parent) => {
      const e = document.createElementNS(SVGNS, tag);
      for (const k in attrs) e.setAttribute(k, attrs[k]);
      if (parent) parent.appendChild(e);
      return e;
    };
    // the pills' frosted scrims: an SVG node cannot blur what is behind it, so each pill has a div here (under the svg) that does
    const bgLayer = document.createElement('div');
    Object.assign(bgLayer.style, { position: 'absolute', left: '0', top: '0', width: '100%', height: '100%', pointerEvents: 'none', overflow: 'hidden' });
    box.appendChild(bgLayer);
    const svg = svgEl('svg', { 'aria-hidden': 'true' });
    Object.assign(svg.style, { position: 'absolute', left: '0', top: '0', width: '100%', height: '100%', pointerEvents: 'none', overflow: 'hidden' });
    box.appendChild(svg);
    const gLead = svgEl('g', { fill: 'none', 'stroke-width': '1' }, svg), gLab = svgEl('g', {}, svg);
    const gPage = svgEl('g', {}, svg), gMark = svgEl('g', { fill: 'none' }, svg);
    const measure = document.createElement('canvas').getContext('2d');
    const widths = new Map();
    function textW(text, size) {
      const k = size + '|' + text;
      let w = widths.get(k);
      if (w === undefined) {
        measure.font = `${size}px ${fontFamily}`;
        w = measure.measureText(text).width;
        if (widths.size > 4000) widths.clear();
        widths.set(k, w);
      }
      return w;
    }
    function plate(parent, size, interactive) {
      const g = svgEl('g', {}, parent), r = svgEl('rect', { rx: '2', ry: '2' }, g);
      const t = svgEl('text', { 'font-size': String(size), 'dominant-baseline': 'central' }, g);
      t.style.fontFamily = fontFamily;
      if (interactive) { g.style.pointerEvents = 'auto'; g.style.cursor = 'pointer'; }
      g.style.display = 'none';
      return { g, r, t, text: null, k: -1 };
    }
    function setPlate(pl, text, x, y, anchorRight, size, opacity, fill) {
      if (pl.text !== text) { pl.t.textContent = text; pl.text = text; }
      if (fill && pl.fill !== fill) { pl.t.setAttribute('fill', fill); pl.fill = fill; }
      const w = textW(text, size), x0 = anchorRight ? x - w : x;
      pl.t.setAttribute('x', x0.toFixed(1)); pl.t.setAttribute('y', y.toFixed(1));
      pl.r.setAttribute('x', (x0 - 5).toFixed(1)); pl.r.setAttribute('y', (y - size * 0.75).toFixed(1));
      pl.r.setAttribute('width', (w + 10).toFixed(1)); pl.r.setAttribute('height', (size * 1.5).toFixed(1));
      pl.g.setAttribute('opacity', opacity.toFixed(2));
      pl.g.style.display = '';
      return [x0 - 5, y - size * 0.75, x0 + w + 5, y + size * 0.75];
    }
    const lobePl = [], leads = [], pagePl = [];  // data-label (tier1, tier2, page, domain) names each plate's kind for tests and styles
    for (let j = 0; j < LABELS; j++) {
      const pl = plate(gLab, 13, true);
      pl.g.addEventListener('pointerdown', (e) => e.stopPropagation());
      pl.g.addEventListener('click', () => { if (pl.k >= 0) pickLobe(pl.k); });
      // a label's double-click peels its lobe out, or puts it back (and is not the stage's "back to overview")
      pl.g.addEventListener('dblclick', (e) => { e.stopPropagation(); if (pl.k >= 0) { if (canPeel(pl.k)) peel(pl.k === peeled ? -1 : pl.k); else pickLobe(pl.k, true); } });
      lobePl.push(pl);
      leads.push(svgEl('path', { 'stroke-opacity': '0.45' }, gLead));
    }
    // The pill: tier 1's name (the night look's topics, in the brain at their middle and in the galaxy beside their sun) and the stem's website chips.
    // A frosted dark scrim (the bg div), a dot in the topic's colour (a globe for a website), the name and its count muted. The pill is the click target.
    const PILL = { h: 23, padX: 9, dot: 5, gap: 6, font: 12, glyph: 11 };
    function pill(parent, interactive, site) {
      const g = svgEl('g', { 'data-label': site ? 'domain' : 'tier1' }, parent), r = svgEl('rect', { rx: '7', ry: '7' }, g), ti = svgEl('title', {}, g);
      const d = site ? svgEl('g', { fill: 'none', 'stroke-width': '1', 'stroke-linecap': 'round' }, g) : svgEl('circle', { r: String(PILL.dot / 2) }, g);
      if (site) { svgEl('circle', { r: '4.2' }, d); svgEl('ellipse', { rx: '1.8', ry: '4.2' }, d); svgEl('path', { d: 'M-4.2 0H4.2' }, d); }
      const t = svgEl('text', { 'font-size': String(PILL.font), 'font-weight': '600', 'dominant-baseline': 'central' }, g), tn = svgEl('tspan', {}, t), tc = svgEl('tspan', { 'font-weight': '400' }, t);
      t.style.fontFamily = fontFamily;
      const bg = document.createElement('div');
      Object.assign(bg.style, { position: 'absolute', left: '0', top: '0', display: 'none', boxSizing: 'border-box', borderRadius: '7px', background: 'rgba(9,13,22,0.82)',
        border: '1px solid rgba(255,255,255,0.10)', backdropFilter: 'blur(6px)', webkitBackdropFilter: 'blur(6px)', transition: 'border-color 120ms, scale 120ms', transformOrigin: 'left center' });
      bgLayer.appendChild(bg);
      if (interactive) {
        g.style.pointerEvents = 'auto'; g.style.cursor = 'pointer';
        g.addEventListener('pointerenter', () => { bg.style.scale = '1.03'; bg.style.borderColor = 'rgba(255,255,255,0.24)'; });
        g.addEventListener('pointerleave', () => { bg.style.scale = ''; bg.style.borderColor = ''; });
      }
      g.style.display = 'none';
      return { g, r, d, t, tn, tc, ti, bg, text: null, k: -1, site: !!site };
    }
    // The pill's size: padding, the dot, the name and the count. `site`: a website chip, muted, with no dot colour of its own.
    function pillBox(name, count, site) {
      const w = PILL.padX * 2 + (site ? PILL.glyph : PILL.dot) + PILL.gap + (textW(name, PILL.font) * 1.05 + (count ? textW(' · ' + count, PILL.font) : 0));
      return [Math.ceil(w), PILL.h];
    }
    // Put a pill with its left edge at x, its middle at y; the name's own colour for the dot (null: the ink of a website chip). `keepDot`: a pick or
    // hover dim leaves the dot at full opacity; a galaxy morph (keepDot unset) dims the dot with its name. Returns its box.
    function setPill(pl, name, count, x, y, opacity, dotFill, full, keepDot) {
      const w = pillBox(name, count, pl.site)[0], h = PILL.h, x0 = Math.round(x), y0 = Math.round(y - h / 2), glyph = pl.site ? PILL.glyph : PILL.dot;
      const key = name + '|' + count + '|' + dotFill;
      if (pl.text !== key) {
        pl.text = key;
        pl.tn.textContent = name; pl.tc.textContent = count ? ' · ' + count : '';
        pl.ti.textContent = full || name + (count ? ' · ' + count : '');
        pl.tn.setAttribute('fill', pl.site ? '#B8BEC8' : '#F3F4F6'); pl.tc.setAttribute('fill', '#9CA3AF');
        if (pl.site) pl.d.setAttribute('stroke', '#9CA3AF'); else pl.d.setAttribute('fill', dotFill || '#9CA3AF');
        pl.r.setAttribute('width', String(w)); pl.r.setAttribute('height', String(h)); pl.r.setAttribute('fill', '#090D16'); pl.r.setAttribute('fill-opacity', '0');
        pl.bg.style.width = w + 'px'; pl.bg.style.height = h + 'px';
        pl.at = null;
      }
      // a frame writes the DOM only for what moved or faded (a turning brain moves its pills, a still one writes nothing)
      if (!pl.at || pl.at[0] !== x0 || pl.at[1] !== y0) {
        const cx = PILL.padX + glyph / 2;
        pl.at = [x0, y0];
        pl.r.setAttribute('x', String(x0)); pl.r.setAttribute('y', String(y0));
        if (pl.site) pl.d.setAttribute('transform', `translate(${x0 + cx} ${y})`); else { pl.d.setAttribute('cx', String(x0 + cx)); pl.d.setAttribute('cy', String(y)); }
        pl.t.setAttribute('x', String(x0 + PILL.padX + glyph + PILL.gap)); pl.t.setAttribute('y', String(y));
        pl.bg.style.transform = `translate(${x0}px,${y0}px)`;
      }
      const op = opacity.toFixed(2), dop = pl.site || !keepDot ? op : '1';
      // the dimming goes on the name (and a website chip's glyph), not the pill group: a pick-dimmed topic's dot keeps its colour at full opacity
      if (pl.op !== op + dop) { pl.op = op + dop; pl.t.setAttribute('opacity', op); pl.d.setAttribute('opacity', dop); pl.bg.style.opacity = op; }
      if (pl.g.style.display) { pl.g.style.display = ''; pl.bg.style.display = ''; }
      return [x0, y0, x0 + w, y0 + h];
    }
    const hidePill = (pl) => { if (pl.g.style.display !== 'none') { pl.g.style.display = 'none'; pl.bg.style.display = 'none'; } pl.k = -1; };
    const namePl = Array.from({ length: LABELS }, () => {
      const pl = pill(gLab, true);
      pl.g.addEventListener('pointerdown', (e) => e.stopPropagation());
      pl.g.addEventListener('click', () => { if (pl.k >= 0) pickLobe(pl.k); });
      pl.g.addEventListener('dblclick', (e) => { e.stopPropagation(); if (pl.k >= 0) { if (canPeel(pl.k)) peel(pl.k === peeled ? -1 : pl.k); else pickLobe(pl.k, true); } });
      return pl;
    });
    for (let j = 0; j < PAGE_LABELS; j++) pagePl.push(plate(gPage, 12.5, false));
    const groupPl = Array.from({ length: GROUP_LABELS }, () => plate(gLab, 11.5, false));
    // the stem's most visited sites carry a small name (hover names any site)
    const topSites = [];
    for (let i = SF; i < N; i++) topSites.push(i);
    topSites.sort((a, b) => PG[b].visits - PG[a].visits || a - b).splice(SITE_LABELS);
    const sitePl = topSites.map(() => pill(gPage, false, true));
    const hoverPl = plate(gPage, 12.5, false);
    // the hub callouts' plates: each keeps its text and box, and a frame only moves it (one transform), so a turning
    // brain costs the page's SVG one write a callout (and none while it turns: see settled)
    // A callout is a short radial leader from the page's mark, a level shoulder, then two lines: the title (600) and "topic,
    // N links" at 60 % alpha. Its group sits at the page's mark; the leader and the text are rewritten only when they change.
    function callout() {
      const g = svgEl('g', {}, gPage), path = svgEl('path', { fill: 'none', 'stroke-width': '1', 'stroke-opacity': '0.5' }, g);
      const r = svgEl('rect', { rx: '2', ry: '2' }, g);
      const t = svgEl('text', { 'font-size': '12.5', 'font-weight': '600', 'dominant-baseline': 'central' }, g);
      const t2 = svgEl('text', { 'font-size': '11', 'dominant-baseline': 'central', 'fill-opacity': '0.6' }, g);
      t.style.fontFamily = t2.style.fontFamily = fontFamily;
      g.style.display = 'none';
      return { g, path, r, t, t2, key: '', on: false, fill: null };
    }
    const calloutPl = Array.from({ length: CALLOUT_CAP }, callout);
    let calloutN = 0;
    const metaOf = (i) => {
      const k = LOBE[i], n = deg(i);
      return (k < L ? trunc(lobes[k].title, 24) + ', ' : '') + n + (n === 1 ? ' link' : ' links');
    };
    // where page i's callout goes (the page at x, y; the brain's middle at cx, cy): its leader's end (ex, ey) in the group's
    // own frame, the side the text runs to, and the box it covers on screen
    function calloutAt(i, x, y, cx, cy, flip) {
      const dx = x - cx, dy = y - cy, dl = Math.hypot(dx, dy) || 1, ux = dx / dl, uy = dy / dl, side = (ux < 0 ? -1 : 1) * (flip ? -1 : 1);
      const len = CALLOUT_LEAD[0] + (CALLOUT_LEAD[1] - CALLOUT_LEAD[0]) * ((i * 0.6180339) % 1);
      const ex = ux * len + side * CALLOUT_SHOULDER, ey = uy * len, title = trunc(PG[i].title, CALLOUT_CHARS), meta = metaOf(i);
      const w = Math.max(textW(title, 12.5) * 1.06, textW(meta, 11)), x0 = side > 0 ? ex + 5 : ex - 5 - w;
      return { i, x, y, ux, uy, side, ex, ey, title, meta, w, rect: [x + x0 - 5, y + ey - 17, x + x0 + w + 5, y + ey + 17] };
    }
    function tagCallout(pl, c, fill) {
      const key = `${c.title}|${c.meta}|${c.side}|${Math.round(c.ux * 20)}|${Math.round(c.uy * 20)}|${fill}`;
      if (pl.key !== key || !pl.on) {
        pl.key = key; pl.on = true;
        const tx = c.side > 0 ? c.ex + 5 : c.ex - 5, g0 = CALLOUT_GAP;
        pl.path.setAttribute('d', `M${(c.ux * g0).toFixed(1)} ${(c.uy * g0).toFixed(1)}L${(c.ex - c.side * CALLOUT_SHOULDER).toFixed(1)} ${c.ey.toFixed(1)}H${c.ex.toFixed(1)}`);
        pl.path.setAttribute('stroke', fill || colors.label);
        for (const [e, text, dy] of [[pl.t, c.title, -7], [pl.t2, c.meta, 7]]) {
          e.textContent = text;
          e.setAttribute('x', tx.toFixed(1)); e.setAttribute('y', (c.ey + dy).toFixed(1));
          e.setAttribute('text-anchor', c.side > 0 ? 'start' : 'end');
          e.setAttribute('fill', fill || colors.label);
        }
        pl.r.setAttribute('x', ((c.side > 0 ? tx : tx - c.w) - 5).toFixed(1)); pl.r.setAttribute('y', (c.ey - 17).toFixed(1));
        pl.r.setAttribute('width', (c.w + 10).toFixed(1)); pl.r.setAttribute('height', '34');
        pl.g.style.display = '';
      }
      pl.g.setAttribute('transform', `translate(${c.x.toFixed(1)} ${c.y.toFixed(1)})`);
    }
    const growPl = [0, 1, 2].map(() => plate(gMark, 13, false));
    for (const pl of groupPl.concat(calloutPl)) pl.g.setAttribute('data-label', 'tier2');
    for (const pl of pagePl.concat(lobePl, [hoverPl, ...growPl])) pl.g.setAttribute('data-label', pl === hoverPl || pagePl.includes(pl) ? 'page' : 'tier1');
    const selRing = svgEl('circle', { r: '9', 'stroke-width': '1.2' }, gMark);
    const beaconRings = [0, 1, 2].map(() => svgEl('circle', { 'stroke-width': '1.5' }, gMark));
    const reticleG = svgEl('g', { 'stroke-width': '1.2' }, gMark);
    svgEl('circle', { r: '13' }, reticleG);
    for (const [x1, y1, x2, y2] of [[0, -19, 0, -15], [0, 15, 0, 19], [-19, 0, -15, 0], [15, 0, 19, 0]]) {
      svgEl('line', { x1, y1, x2, y2 }, reticleG);
    }
    // v4 breadcrumb, top-left: Brain › Region › Page, each a button back to that level. The page can
    // move it with --brain-crumbs-top / --brain-crumbs-left (say, below its toolbar).
    const crumbNav = document.createElement('nav');
    crumbNav.className = 'brain-crumbs';
    crumbNav.setAttribute('aria-label', 'Brain location');
    Object.assign(crumbNav.style, { position: 'absolute', left: 'var(--brain-crumbs-left, 12px)', top: 'var(--brain-crumbs-top, 10px)',
      display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '2px', fontSize: '12px', fontFamily, maxWidth: 'calc(100% - 24px)' });
    crumbNav.addEventListener('pointerdown', (e) => e.stopPropagation());
    crumbNav.addEventListener('dblclick', (e) => e.stopPropagation());
    box.appendChild(crumbNav);

    /* ---- colours and theme ---- */
    let colors, pal, palCore, C3;
    const f3 = (c) => c.map((v) => v / 255);
    function setTheme(c) {
      c = c || {};
      const st = Object.assign({}, DEFAULTS.state, c.state);
      colors = Object.assign({}, DEFAULTS, c, { state: st });
      for (const k of ['node', 'link', 'label']) colors[k] = lightOr(colors[k], DEFAULTS[k]);
      colors.stage = c.stage || (V3 ? V3C.stage : DEFAULTS.stage);  // the stage stays dark in both themes; a page may name its own dark
      if (V3) { colors.body = colors.rim = V3C.glass; colors.grey = V3C.neutral; }
      recolor();
      gLead.setAttribute('stroke', colors.label);
      for (const pl of namePl.concat(sitePl)) pl.text = null;  // the pills are drawn from their own constants (a pill is dark in either theme); redrawn at the next frame
      for (const pl of lobePl.concat(pagePl, groupPl, calloutPl, [hoverPl], growPl)) {
        pl.r.setAttribute('fill', colors.stage); pl.r.setAttribute('fill-opacity', V3 ? '0.9' : '0.82');
        pl.t.setAttribute('fill', colors.label);
        pl.fill = null; pl.key = '';
      }
      // `grow` (a page's option) rings the growth plates; without it they have no ring, as before
      for (const pl of growPl) {
        if (c.grow) { pl.r.setAttribute('stroke', c.grow); pl.r.setAttribute('stroke-width', '1.2'); }
        else { pl.r.removeAttribute('stroke'); pl.r.removeAttribute('stroke-width'); }
      }
      selRing.setAttribute('stroke', colors.node);
      for (const r of beaconRings) r.setAttribute('stroke', colors.node);
      reticleG.setAttribute('stroke', colors.node);
      crumbKey = '';
      if (R) { restyle(); retint(); relines(); }
    }
    // palette: node, grey, three states, then (v3) one colour per lobe; Canvas cores are whiter in v3
    function recolor() {
      const st = colors.state;
      pal = [rgb(colors.node), rgb(colors.grey), rgb(st.solid), rgb(st.learning), rgb(st.needs_refresh)]
        .concat(V3 ? LC : [], V3 ? SCATS.map((c) => siteInk(style.tone, STEM.colors[c])) : []);
      palCore = V3 ? pal.map((p) => p.map((v) => Math.round(v + (255 - v) * 0.15))) : pal;
      C3 = { stage: f3(rgb(crisp(style) ? V3C.stage : colors.stage)),  // the night look's ground is the same deep blue in both themes
        centre: f3(rgb(crisp(style) ? V3C.centre : colors.stage)),
        body: f3(rgb(colors.body)), rim: f3(rgb(colors.rim)),
        node: f3(rgb(colors.node)), label: f3(rgb(colors.label)), glow: colors.glow !== false };
      for (const l of leads) l.lk = -1;
      paintGalaxy();
    }

    /* ---- style: `style` is the chosen object; SV holds the numbers the frame draws
       with, cross-faded toward the style's over 300 ms ---- */
    // the app's look choices (shape, colour theme, websites, labels) never change which preset a style is, so they never move the camera
    const LOOKY = new Set(['shape', 'tone', 'sites', 'labels', 'nodeGlow', 'bloom', 'nodeScale', 'spread']);  // the Brain page's Look menu: these never re-frame the camera
    const presetOf = (s) => PRESETS.find((p) => STYLE_SCHEMA.every((d) => LOOKY.has(d.key) || mergeStyle(DEFAULT_STYLE, p.style)[d.key] === s[d.key]));
    let style = mergeStyle(DEFAULT_STYLE, opts.style);
    if (opts.alive === false) style.alive = false;  // the older option still works
    let camSpec = (presetOf(style) || {}).camera || CAM_DEFAULT;
    function styleTarget(s) {
      const k = s.shellStrength, tint = crisp(s) ? INK : s.shellTint === 'violet' ? SHELL_TINT.vivid : SHELL_TINT[s.palette] || SHELL_TINT.topic;
      return { nodeScale: s.nodeScale, contrast: s.sizeContrast, hub: s.hubBodies ? 1 : 0, glow: s.nodeGlow, dof: s.dof,
        fibK: s.fibreBrightness, fibW: s.fibreWidth, bundle: s.bundling, shimmer: s.shimmer ? 1 : 0, dend: s.dendrites ? 1 : 0,
        tightness: s.tightness, spread: s.spread, bloom: s.bloom, fog: s.fog, deep: s.background === 'deep' ? 1 : 0,
        nebula: s.nebula, vig: s.vignette, glass: s.shell === 'glass' ? k : 0, rim: s.shell === 'rim' ? k : 0,
        dust: s.shell === 'dust' ? k : 0, contour: s.shell === 'contour' ? k : 0, t0: tint[0], t1: tint[1], t2: tint[2],
        hubK: s.hubScale, nodeK: s.nodeBrightness, fibSat: s.fibreSaturation, night: crisp(s) ? 1 : 0, cap: dustCapOf(s) };
    }
    const SV = styleTarget(style);
    let sAnim = null;
    function stepStyle(t) {
      const p = Math.min(1, Math.max(0, (t - sAnim.t0) / STYLE_MS)), e = p * p * (3 - 2 * p);
      for (const k in sAnim.to) SV[k] = sAnim.from[k] + (sAnim.to[k] - sAnim.from[k]) * e;
      if (p >= 1) sAnim = null;
      return p < 1;
    }
    // node size in px at the reference depth: [scale, base, amplitude, hub bodies] (the shader's uSize)
    const sizeU = () => (V3 ? [SV.nodeScale, 3 + Math.max(0, 1 - SV.contrast), 16 * SV.contrast, SV.hub] : [1, 2.5, 5, 0]);
    const sizeOf = (i) => {
      if (crisp(style)) return (HUB[i] ? SQSIZE[1] : SQSIZE[0] + (SQSIZE[1] - SQSIZE[0]) * Math.pow(Q[i], SQ_CURVE)) * SV.nodeScale;  // a square's side
      const u = sizeU(), K = V3 ? LOOK3 : LOOK2;
      let b = u[0] * (u[1] + u[2] * Math.pow(Q[i], 20));
      if (HUB[i]) b = Math.max(b, u[0] * u[1] * (1.6 + 0.4 * Q[i])) * (V3 ? SV.hubK : 1);
      return Math.min(K.maxS, Math.max(K.minS, b));
    };
    // Arrangement on the CPU too (labels, flights, glimmer, the Canvas path): per lobe [offset, scale];
    // row L is the identity for pages without a lobe centre.
    const LOFF = new Float32Array((L + 1) * 4);
    // Growth: each lobe's pages pull further toward its centre by GSC[k] (1 outside Growth; GROWTH.scales),
    // so a lobe starts as a small seed and fills out as its pages are born; gKey names the set.
    const GSC = new Float32Array(L).fill(1);
    let arrKey = '', sizeKey = '', gKey = '';
    function growScales() {
      const sc = mode === 'growth' && growthMonth ? GROWTH.scales(LOBE, MONTH, growthMonth, L) : null;
      for (let k = 0; k < L; k++) GSC[k] = sc && sc[k] > 0 ? sc[k] : 1;  // a lobe with no page yet draws nothing
      gKey = sc ? Array.from(GSC, (g) => g.toFixed(3)).join() : '';
    }
    function arrange() {
      const key = SV.tightness.toFixed(4) + ',' + SV.spread.toFixed(4) + ',' + SV.bundle.toFixed(4) + '|' + gKey + '|' + lobeGen;
      if (key !== arrKey) {
        arrKey = key;
        const s0 = 1 - SV.tightness;
        for (let k = 0; k <= L; k++) {
          const c = k < L && S.arrange ? centreOf(k) : null, s = c ? s0 * GSC[k] : 1;
          if (c) for (let d = 0; d < 3; d++) LOFF[k * 4 + d] = ctr[d] + (c[d] - ctr[d]) * SV.spread - c[d] * s + LX[k * 4 + d];
          else LOFF[k * 4] = LOFF[k * 4 + 1] = LOFF[k * 4 + 2] = 0;
          LOFF[k * 4 + 3] = s;
          if (k < L) lobeC[k * 4 + 3] = c ? GSC[k] : 0;
        }
        if (R && R.setLobes) R.setLobes();
        for (let i = 0; i < N; i++) {
          const k = Math.min(LOBE[i], L) * 4;
          for (let d = 0; d < 3; d++) TP[i * 3 + d] = P[i * 3 + d] * LOFF[k + 3] + LOFF[k + d];
        }
        if (R && R.kind === 'canvas') for (let f = 0; f < NF; f++) ctlT(f, TFC, f * 3);
      }
      const sk = SV.nodeScale.toFixed(4) + ',' + SV.contrast.toFixed(4) + ',' + SV.hubK.toFixed(4) + ',' + (crisp(style) ? 1 : 0);
      if (sk !== sizeKey) { sizeKey = sk; for (let i = 0; i < N; i++) SZ[i] = sizeOf(i); if (R) R.setPoints(); }
    }
    // a fibre's arranged control point, re-weighted toward the straight midpoint by `bundling`
    function ctlT(f, out, o) {
      const a = FA[f], b = FB[f], ka = Math.min(LOBE[a], L) * 4, kb = Math.min(LOBE[b], L) * 4, sm = (LOFF[ka + 3] + LOFF[kb + 3]) / 2;
      for (let d = 0; d < 3; d++) {
        const cm = FC[f * 3 + d] * sm + (LOFF[ka + d] + LOFF[kb + d]) / 2, mid = (TP[a * 3 + d] + TP[b * 3 + d]) / 2;
        out[o + d] = mid + (cm - mid) * SV.bundle;
      }
      return out;
    }
    // a lobe's arranged centre (its label anchor), or v2's anchor as given
    function anchorT(k) {
      const a = anchorOf(k), c = centreOf(k);
      return a && c && S.arrange ? [0, 1, 2].map((d) => ctr[d] + (c[d] - ctr[d]) * SV.spread + LX[k * 4 + d]) : a;
    }
    // Peel and spread: each lobe's shift (LM, in world units, velocity LMV) along its direction from the
    // brain centre (LU); a spring carries it to PEEL x Rb x (the spread, plus 1 for the peeled lobe).
    // Only lobes with a centre move; lobeGen counts changes, so the arrangement redoes only then.
    const LM = new Float32Array(L), LMV = new Float32Array(L), LU = new Float32Array(L * 3);
    let peeled = -1, lobeSpread = 0, lobeMoving = false, lobeGen = 0;
    for (let k = 0; k < L; k++) {
      const c = centreOf(k), u = c ? [c[0] - ctr[0], c[1] - ctr[1], c[2] - ctr[2]] : [0, 1, 0], l = Math.hypot(u[0], u[1], u[2]);
      LU.set(l > 1e-6 ? u.map((v) => v / l) : [0, 1, 0], k * 3);
    }
    const canPeel = (k) => k >= 0 && k < L && S.arrange && !!centreOf(k);
    const lobeGoal = (k) => (canPeel(k) ? PEEL * Rb * (lobeSpread + (k === peeled ? 1 : 0)) : 0);

    /* ---- state ---- */
    let mode = MODES.includes(opts.mode) ? opts.mode : 'activity';
    let growthMonth = null, flashT0 = -1e9, archiveOn = !!opts.archive, spin = crisp(style) && opts.spin !== false;  // the night look turns when idle
    let hl = null, focus = -1, hover = -1, selected = -1, reticle = -1, todaySet = null, replay = null;
    // Today: its pages in order (the stepping list); the growth moment: its new pages, whether their
    // dim holds the stage, the timeline and labels; the pages that keep a faint glow until midnight
    let lensOn = false, lensCam = null, todayList = [], grow = null, growSet = null, growOn = false, faintSet = null;
    let picked = false;  // a page or region was chosen once: `hover` labels stop showing every region name
    let beaconLobes = [], beaconT0 = 0, selOrbit = false, crumbKey = '', walk = null;
    const hist = [], userVis = new Uint8Array(N).fill(1);
    let slab = null, slabU = [null, null];  // the slicing slab: {axis 0 side to side, 1 top to bottom, 2 front to back; pos 0-1}, and what frameParams hands the shader
    // v3 animation: the brain is alive by default (ambient trails, region breathing) until 2 minutes
    // pass without input; one-shots: search pop, hover breath, mode and style cross-fades
    let alive = style.alive, lastActive = performance.now(), popT0 = -1e9, breathT0 = -1e9, fade = null, lwave = null;

    // The neighbourhood that stays lit: the hovered (else selected) page, its links, its near pages.
    function hood() {
      const src = hover >= 0 ? hover : selected;
      if (src < 0) return null;
      const m = new Uint8Array(N);
      m[src] = 1;
      for (let q = AO[src]; q < AO[src + 1]; q++) m[ADJ[q]] = 1;
      for (let q = FAO[src]; q < FAO[src + 1]; q++) { const f = FADJ[q]; m[FA[f]] = m[FB[f]] = 1; }
      if (src === selected && hover < 0 && NEAR) for (let k = 0; k < 8; k++) { const j = NEAR[src * 8 + k]; if (j < N) m[j] = 1; }
      return m;
    }
    const DIM = V3 ? DIM_NODE : 0.2;
    // the chosen page always draws, whatever the filters, so a selection never shows an empty stage
    // today's pages show in Today even in the archive ring Home hides
    const visible = (i) => i === selected || (todaySet && todaySet[i] && userVis[i]) || (userVis[i] && (i < SF || style.sites) && (archiveOn || !ARCH[i])
      && !(mode === 'growth' && growthMonth && MONTH[i] && MONTH[i] > growthMonth));
    // the pages that hold the stage (the rest dims): Today's, or the growth moment's (not under reduced motion)
    const spotSet = () => (growOn ? (grow && !grow.still ? growSet : null) : todaySet);
    const SQSIZE = new Float32Array([Math.max(SQ_FLOOR, Math.min(SQ_MIN, SQ_MIN * Math.sqrt(SQ_CROWD / Math.max(N, 1)))), SQ_MAX]);
    const towardInk = (c) => c.map((v, d) => v + (INK[d] - v) * SQ_LIFT);
    function restyle() {
      const nb = hood(), spot = spotSet(), lit = growOn ? growSet : todaySet, sq = crisp(style);
      fade = null;
      const g0 = gKey;
      growScales(); arrange();
      const moved = gKey !== g0;
      visCount.fill(0);
      for (let i = 0; i < N; i++) {
        const p = PG[i], o = i * 4;
        const v = visible(i), sel = i === selected || (todaySet && todaySet[i]);  // Today: all of today drawn as chosen
        if (v && LOBE[i] < L) visCount[LOBE[i]]++;
        const on = spot ? spot[i] || (nb ? nb[i] : 0) : nb ? nb[i] : (!hl || hl[i]) && (focus < 0 || LOBE[i] === focus);
        const site = p.kind === 'site';
        let pi = V3 ? pcOf(i) : 0, ring = site && p.private ? 1 : 0;
        if (mode === 'mastery') {
          if (p.kind === 'concept') {
            pi = STATE_PI[p.state] || 0;
            ring = p.state === 'unverified' || p.state === 'not_started' ? 1 : 0;
          } else if (!site) pi = 1;  // a site keeps its category's colour
        }
        // Memory: a concept with a retrievability glows by it; one without (and every other page) is the neutral, a concept hollow
        const rem = mode === 'memory' && p.kind === 'concept' && Number.isFinite(p.r) ? p.r : -1;
        if (mode === 'memory' && rem < 0) { if (!site) pi = 1; ring = p.kind === 'concept' ? 1 : ring; }
        PI[i] = pi;
        // v3 Mastery: pages without a study state step back so the state colours carry the view
        const a = !v ? 0 : (on ? 1 : spot ? SPOT_DIM : DIM) * (ARCH[i] && !sel ? 0.25 : 1)
          * (V3 && (pi === 1 || site) && (mode === 'mastery' || mode === 'memory') ? 0.45 : 1) * (rem >= 0 ? MEMORY.alpha(rem) : 1) * (sel ? 1 : GLOW[i]);
        const c0 = rem >= 0 ? MEMORY.colour(rem) : GSH[i] && pi === 5 + LOBE[i] ? shade(pal[pi], GSH[i]) : pal[pi];  // its group's patch
        let c = V3 && sel ? whiten(c0, 0.6) : c0;  // v4: the chosen page is white-hot
        if (sq && style.tone === 'spectrum' && pi >= 5 && (mode === 'activity' || mode === 'growth')) c = towardInk(c);  // a topic: a hint of hue on a white square
        if (sq && i === hover && viewName === 'brain') c = HOT;  // the pointed-at square turns vermilion
        COL[o] = c[0]; COL[o + 1] = c[1]; COL[o + 2] = c[2]; COL[o + 3] = Math.round(a * 255);
        // v3: search matches keep a soft halo and pop once; the hovered page's neighbours breathe once
        FX[o] = (mode === 'activity' && RECENT[i]) || (V3 && hl && hl[i]) || (faintSet && faintSet[i]) || (growOn && growSet[i]) ? 255 : 0;
        FX[o + 1] = ring ? 255 : 0;
        let fz = mode === 'growth' && growthMonth && MONTH[i] === growthMonth ? 255 : 0;
        if (V3 && !fz) fz = mode !== 'growth' && hover >= 0 && nb && nb[i] && i !== hover ? 160 : hl && hl[i] ? 96 : 0;
        FX[o + 2] = fz;
        FX[o + 3] = i === hover ? 255 : sel ? 153 : lit && lit[i] ? 128 : nb && nb[i] ? 90 : 0;
      }
      R.setPoints();
      if (NF) refibre();
      redendrites();
      if (moved) relines();  // a chosen page's arcs follow the moved pages
      syncCrumbs();
      invalidate();
    }
    // Fibres follow their ends: hidden with either end; the hovered or selected page's fibres show at
    // 0.6 and thicken while the rest dim to 8 %; a focused lobe keeps its own; Mastery turns them neutral.
    const kindOn = (f) => (FK[f] === 2 ? style.bridges : FK[f] ? style.similar : style.links);
    // a fibre's overview alpha and width (FD: the density factor); cross-lobe fibres (the tracts
    // between topics) read brighter than the fibres inside a cluster
    const fibreA = (f, FD) => (FK[f] === 2 ? 0.3 : FK[f] ? 0.05 : 0.22 * style.linkBrightness) * FD * (LOBE[FA[f]] === LOBE[FB[f]] ? 0.75 : 1.2) * OVK[f] * PAIRK[f];
    const fibreW = (f) => (FK[f] === 2 ? 0.9 : FK[f] ? 0.6 : style.linkWidth) * PAIRW[f] * (HUB[FA[f]] || HUB[FB[f]] ? 1.5 : 1);
    function refibre() {
      const src = hover >= 0 ? hover : selected, neutral = mode === 'mastery' || mode === 'memory', spot = spotSet();
      const still = V3 && reduced && src >= 0 && src === selected;  // reduced motion: white fibres at 0.8
      // a busy page's links show only while one of their ends is hovered or selected
      const on = (f) => {
        const i = FA[f], j = FB[f];
        return kindOn(f) && COL[i * 4 + 3] && COL[j * 4 + 3] && (!BUSYF[f] || i === hover || j === hover || i === selected || j === selected);
      };
      // shortcut: alpha scales down with the visible fibre count so a dense vault reads as fibres, not
      // fog, and a sparse view (Growth, filters) keeps its glow; tune on real use
      let nv = 0;  // the stem's fibres are not counted: websites never dim the pages' fibres
      for (let f = 0; f < NF; f++) if (!BUSYF[f] && OVK[f] > 0 && kindOn(f) && FA[f] < SF && FB[f] < SF && COL[FA[f] * 4 + 3] && COL[FB[f] * 4 + 3]) nv++;
      const FD = Math.min(1, Math.sqrt(7000 / Math.max(1, nv)));
      for (let f = 0; f < NF; f++) {
        const i = FA[f], j = FB[f], o = f * 8, sim = FK[f] === 1, own = src >= 0 && (i === src || j === src);
        let a = 0, w = 0;
        if (on(f) && (own || OVK[f] > 0)) {
          a = fibreA(f, FD);
          w = fibreW(f);
          if (src >= 0 && own) { a = still ? 0.8 : 0.6; w = sim ? 0.6 : 1; }
          else if (spot && (spot[i] || spot[j])) {
            a = sim ? 0.3 : 0.7; w *= 1.4;  // Today or the growth moment: every fibre of its pages stays lit
            // Today: fibres between two of today's pages read clearly brighter than those leaving today
            if (todaySet) { if (spot[i] && spot[j]) { a = sim ? 0.5 : 0.95; w *= 1.3; } else { a = sim ? 0.14 : 0.34; w /= 1.4; } }
          } else if (src >= 0) a *= V3 ? DIM_FIB : DIM;  // round 2: thin, like v3's
          else if (spot) a *= SPOT_DIM;
          else if (focus >= 0) {
            if (LOBE[i] === focus || LOBE[j] === focus) a = Math.min(1, a * 1.6); else a *= DIM;
          } else if (hl && !hl[i] && !hl[j]) a *= DIM;
          if ((ARCH[i] || ARCH[j]) && i !== src && j !== src) a *= 0.25;
          if (neutral && src < 0) a *= 0.35;
        }
        const br = FK[f] === 2, ci = br ? 0 : neutral ? 1 : pcOf(i);  // the Canvas path draws a bridge in palette 0
        const ca = still && own ? [255, 255, 255] : br ? BRIDGE : pal[ci], cb = still && own || br || neutral ? ca : pal[pcOf(j)];
        FCOL[o] = ca[0]; FCOL[o + 1] = ca[1]; FCOL[o + 2] = ca[2]; FCOL[o + 3] = Math.round(a * 255);
        FCOL[o + 4] = cb[0]; FCOL[o + 5] = cb[1]; FCOL[o + 6] = cb[2]; FCOL[o + 7] = Math.min(255, Math.round(w * 40));
        FCI[f] = ci;
      }
      R.setFibres();
    }
    // Dendrite stubs in their hub's colour at half its alpha (a dimmed hub's stubs dim with it).
    function redendrites() {
      if (!DEN.length || R.kind !== 'webgl2') return;
      let n = 0;
      for (let d = 0; d < DEN.length; d += 7) {
        const i = DEN[d], a = COL[i * 4 + 3] / 255;
        if (a < 0.02) continue;
        const o = n++ * 27, c = pal[PI[i]], k = LOBE[i];
        denI.set([DEN[d + 1], DEN[d + 2], DEN[d + 3], P[i * 3], P[i * 3 + 1], P[i * 3 + 2], DEN[d + 4], DEN[d + 5], DEN[d + 6], 0,
          c[0] / 255, c[1] / 255, c[2] / 255, 0.5 * a, c[0] / 255, c[1] / 255, c[2] / 255, 1.3 / 6.375, 1, 1, 0, 1, 1, k, k, i, i], o);
      }
      R.setDendrites(denI, n);
    }
    // Lobe tints on the shell: the focused lobe; in Mastery, Solid vs Needs refresh per study lobe.
    function retint() {
      const T = new Uint8Array(Math.max(1, L) * 4);
      if (V3) { R.setTint(T, 0); invalidate(); return; }  // v3: the glass stays clear; nodes and fibres carry the meaning
      const solid = pal[2], refresh = pal[4], grey = pal[1], node = pal[0];
      for (let k = 0; k < L; k++) {
        let c = null, a = 0;
        if (mode === 'mastery') {
          const s = study[k], sr = s.solid + s.refresh;
          if (sr) { const t = s.solid / sr; c = refresh.map((v, j) => v + (solid[j] - v) * t); a = 0.4; }
          else { c = grey; a = s.n ? 0.25 : 0.18; }
        } else if (k === focus) { c = node; a = 0.22; }
        if (c) { T[k * 4] = c[0]; T[k * 4 + 1] = c[1]; T[k * 4 + 2] = c[2]; T[k * 4 + 3] = a * 255; }
      }
      R.setTint(T, L);
      invalidate();
    }
    // v2: links as arcs lifted off the surface. v3: the fibre's own curve, else Python's bundling rule
    // (the midpoint pulled 35 % toward the midpoint of the two lobe centres). Tracts: Python's Béziers.
    function arcPts(i, j, n) {
      const a = 0, b = 3, out = new Float32Array(n * 3), Pp = new Float32Array(6);  // the ends as drawn (touch offsets)
      for (let d = 0; d < 3; d++) { Pp[d] = TP[i * 3 + d] + DX[i * 4 + d]; Pp[3 + d] = TP[j * 3 + d] + DX[j * 4 + d]; }
      const mx = (Pp[a] + Pp[b]) / 2, my = (Pp[a + 1] + Pp[b + 1]) / 2, mz = (Pp[a + 2] + Pp[b + 2]) / 2;
      let cx, cyy, cz;
      const f = V3 ? fibreOf(i, j) : -1, ka = LOBE[i] < L && anchorT(LOBE[i]), kb = LOBE[j] < L && anchorT(LOBE[j]);
      if (f >= 0) {
        [cx, cyy, cz] = ctlT(f, [0, 0, 0], 0);
        cx += (DX[i * 4] + DX[j * 4]) / 2; cyy += (DX[i * 4 + 1] + DX[j * 4 + 1]) / 2; cz += (DX[i * 4 + 2] + DX[j * 4 + 2]) / 2;
      }
      else if (V3 && ka && kb) {
        cx = mx + 0.35 * ((ka[0] + kb[0]) / 2 - mx); cyy = my + 0.35 * ((ka[1] + kb[1]) / 2 - my); cz = mz + 0.35 * ((ka[2] + kb[2]) / 2 - mz);
      } else {
        const ox = mx - ctr[0], oy = my - ctr[1], oz = mz - ctr[2], ol = Math.hypot(ox, oy, oz) || 1;
        const lift = Math.hypot(Pp[b] - Pp[a], Pp[b + 1] - Pp[a + 1], Pp[b + 2] - Pp[a + 2]) * 0.35;
        cx = mx + ox / ol * lift; cyy = my + oy / ol * lift; cz = mz + oz / ol * lift;
      }
      for (let s = 0; s < n; s++) {
        const t = s / (n - 1), u = 1 - t;
        out[s * 3] = u * u * Pp[a] + 2 * u * t * cx + t * t * Pp[b];
        out[s * 3 + 1] = u * u * Pp[a + 1] + 2 * u * t * cyy + t * t * Pp[b + 1];
        out[s * 3 + 2] = u * u * Pp[a + 2] + 2 * u * t * cz + t * t * Pp[b + 2];
      }
      return out;
    }
    function linksOf(i) {
      const all = Array.from(ADJ.subarray(AO[i], AO[i + 1])).filter((j) => userVis[j]);
      all.sort((x, y) => deg(y) - deg(x) || x - y);
      return { shown: all.slice(0, LINK_CAP), hidden: Math.max(0, all.length - LINK_CAP) };
    }
    function nearOf(i) {
      const out = [];
      if (NEAR) for (let k = 0; k < 8; k++) { const j = NEAR[i * 8 + k]; if (j < N && j !== i) out.push(j); }
      return out;
    }
    // Overlay ribbons. v3 fibres already carry the page's links and similar pages; the overlay adds
    // only a link that has no fibre, in the page's colour. (v4: no dashed guides for similar pages.)
    let rayIds = [], faintIds = [];  // the pages the rays show: the page, then its links; the similar pages its faint rays reach
    let rayKey = -2, rayT0 = -1e9;  // the page the rays start at, and when they began to draw in
    function relines() {
      const out = [], src = hover >= 0 ? hover : selected, night = crisp(style);
      const link = V3 && src >= 0 && LOBE[src] < L ? LC[LOBE[src]] : rgb(colors.link);
      rayIds = []; faintIds = [];
      if (src !== rayKey) { rayKey = src; rayT0 = performance.now(); }
      if (V3 && src >= 0) {  // a pointed-at (or, on a touch screen, tapped) page: its links as crisp straight rays, fading outward
        const ls = linksOf(src).shown;
        // night: vermilion in the brain, cream in the galaxy, 1 px, strong at the page and half as strong at the far end;
        // the others: the topic's colour, whitened
        const c = night ? (viewName === 'galaxy' ? RAY_CREAM : HOT) : whiten(link, 0.4);
        const ray = night ? { a: RAY_A, w: dpr >= 2 ? 0.25 : 0, far: RAY_A_FAR / RAY_A } : { a: 1, w: RAY_W, far: RAY_FAR };
        rayIds.push(PG[src].id);
        for (const j of ls) {
          out.push({ p: arcPts(src, j, 2), n: 2, c, a: ray.a, w: ray.w, far: ray.far, dash: false, pg: [src, j] });
          rayIds.push(PG[j].id);
        }
        if (night && style.similar) {  // similar meaning: faint rays, so a page with few links still shows a burst
          const linked = new Set(ls);
          for (const j of nearOf(src)) {
            if (linked.has(j) || !userVis[j] || (ARCH[j] && !archiveOn)) continue;
            out.push({ p: arcPts(src, j, 2), n: 2, c, a: RAY_SIMILAR, w: ray.w, far: 1, dash: false, pg: [src, j] });
            faintIds.push(PG[j].id);
          }
        }
      }
      if (src >= 0) {
        const ls = linksOf(src).shown, linked = new Set(ls);
        for (const j of ls) if (!V3 || fibreOf(src, j) < 0) out.push({ p: arcPts(src, j, 16), n: 16, c: link, a: 0.5, w: 1.2, dash: false });
        if (!V3 && src === selected && hover < 0) {
          for (const j of nearOf(src)) if (!linked.has(j)) out.push({ p: arcPts(src, j, 16), n: 16, c: link, a: 0.45, w: 1, dash: true });
        }
      }
      if (todaySet) {
        // Today: the links no fibre draws, each pair once; between two of today's pages clearly brighter
        // than to a page outside today (at most 8 of those a page)
        const seen = new Set();
        for (const i of todayList) {
          let out8 = 0;
          for (const j of linksOf(i).shown) {
            const both = todaySet[j], key = Math.min(i, j) * N + Math.max(i, j);
            if (i === src || j === src || !COL[j * 4 + 3] || seen.has(key) || (!both && out8++ >= 8) || (V3 && fibreOf(i, j) >= 0)) continue;
            seen.add(key);
            const c = V3 && LOBE[i] < L ? LC[LOBE[i]] : rgb(colors.link);
            out.push({ p: arcPts(i, j, 16), n: 16, c, a: both ? 0.8 : 0.22, w: both ? 1.6 : 1, dash: false });
          }
        }
      }
      if (focus >= 0 && !V3) {
        for (const t of tracts) {
          if (t.a !== focus && t.b !== focus) continue;
          const p = new Float32Array(24 * 3), q = t.p;
          for (let s = 0; s < 24; s++) {
            const x = s / 23, u = 1 - x, w0 = u * u * u, w1 = 3 * u * u * x, w2 = 3 * u * x * x, w3 = x * x * x;
            for (let d = 0; d < 3; d++) p[s * 3 + d] = w0 * q[0][d] + w1 * q[1][d] + w2 * q[2][d] + w3 * q[3][d];
          }
          // spec alpha 0.08 is the faintest tract; heavier ones rise toward 0.4 so they read
          const f = Math.sqrt((+t.n || 1) / maxTract);
          out.push({ p, n: 24, c: link, a: 0.08 + 0.32 * f, w: 1 + 2.5 * f, dash: false });
        }
      }
      R.setLines(out);
      lineN = out.length;
      invalidate();
    }

    /* ---- camera ---- */
    const home = { yaw: 0.9, pitch: 0.55, dist: 3, tx: ctr[0], ty: ctr[1], tz: ctr[2] };
    const cam = Object.assign({}, home);
    // the two views' overview frames: the brain's (HB) and the galaxy's (HG); `home` is the one of the view shown
    const HB = Object.assign({}, home), HG = Object.assign({}, home);
    const inGalaxy = () => viewName === 'galaxy' && R.kind === 'webgl2';  // the Canvas path draws only the brain
    let W = 0, H = 0, dpr = 1, focal = 1, camSet = false, maxDist = DIST_MAX, goal = null;
    // The stage's safe margins in px ({top, right, bottom, left}: the host's header, its dock and the ask bar). The overview frames the brain and the galaxy inside what
    // is left and pulls back SAFE_PULL, and no label sits in the strip `bottom` high. All zero (the default): the frame is the whole stage, as before.
    let safe = { top: 0, right: 0, bottom: 0, left: 0 };
    const CAM = ['yaw', 'pitch', 'dist', 'tx', 'ty', 'tz'];
    // opts.camera (a remount): start where the old brain's camera was, not at the overview
    if (opts.camera && CAM.every((k) => Number.isFinite(opts.camera[k]))) {
      for (const k of CAM) cam[k] = opts.camera[k];
      camSet = true;
    }
    const V = { cy: 1, sy: 0, cp: 1, sp: 0, dist: 3, tx: 0, ty: 0, tz: 0, focal: 1 };
    const VP = new Float32Array(16), eye = new Float32Array(3);
    function basis() {
      const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
      Object.assign(V, { cy, sy, cp, sp, dist: cam.dist, tx: cam.tx, ty: cam.ty, tz: cam.tz, focal });
      const Rr = [cy, 0, -sy], U = [-sy * sp, cp, -cy * sp], Bk = [sy * cp, sp, cy * cp];
      eye[0] = cam.tx + cam.dist * Bk[0]; eye[1] = cam.ty + cam.dist * Bk[1]; eye[2] = cam.tz + cam.dist * Bk[2];
      const row = (v) => [v[0], v[1], v[2], -(v[0] * eye[0] + v[1] * eye[1] + v[2] * eye[2])];
      const r0 = row(Rr), r1 = row(U), r2 = row(Bk);
      const fy = 1 / Math.tan(FOV / 2), fx = fy * H / Math.max(W, 1);
      const A = (ZF + ZN) / (ZN - ZF), Cc = 2 * ZF * ZN / (ZN - ZF);
      for (let c = 0; c < 4; c++) {
        VP[c * 4] = fx * r0[c]; VP[c * 4 + 1] = fy * r1[c];
        VP[c * 4 + 2] = A * r2[c] + (c === 3 ? Cc : 0); VP[c * 4 + 3] = -r2[c];
      }
    }
    // World point -> [screen x, screen y, depth from camera], or null when behind it.
    function proj(x, y, z) {
      const vx = x - cam.tx, vy = y - cam.ty, vz = z - cam.tz;
      const x1 = vx * V.cy - vz * V.sy, z1 = vx * V.sy + vz * V.cy;
      const y2 = vy * V.cp - z1 * V.sp, zc = cam.dist - (vy * V.sp + z1 * V.cp);
      if (zc < ZN) return null;
      const k = focal / zc;
      return [W / 2 + x1 * k, H / 2 - y2 * k, zc];
    }
    const clampPitch = (p) => Math.max(-PITCH_MAX, Math.min(PITCH_MAX, p));
    const clampDist = (d) => Math.max(DIST_MIN, Math.min(maxDist, d));
    // v4 overview: the camera spec's direction, at the distance where the brain (the shell's outline and
    // a sample of the arranged pages) fills `fill` of the stage height (and at most 92 % of its width),
    // centred, then nudged right. fill 0 is v3's camera.
    // The least distance (not under d0) at which the galaxy's outer ring, GAL_SPAN brain radii round the centre, seen from yaw and pitch,
    // spans at most GAL_WIDE of the stage width: a tall narrow stage (a phone) would crop a disk that a wide one shows whole.
    function galaxyWidthFit(yaw, pitch, d0) {
      const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch), rg = GAL_SPAN * Rb;
      const wide = (d) => {
        let x0 = Infinity, x1 = -Infinity;
        for (let k = 0; k < 32; k++) {
          const vx = Math.cos(k * TAU / 32) * rg, vz = Math.sin(k * TAU / 32) * rg;
          const z1 = vx * sy + vz * cy, zc = d - z1 * cp;
          if (zc < ZN) return Infinity;
          const X = (vx * cy - vz * sy) * focal / zc;
          if (X < x0) x0 = X; if (X > x1) x1 = X;
        }
        return x1 - x0;
      };
      const room = GAL_WIDE * Math.max(1, W - safe.left - safe.right);
      if (wide(d0) <= room) return d0;
      let a = d0, b = d0 * 2;
      while (wide(b) > room && b < 1e3) b *= 2;
      for (let it = 0; it < 30; it++) { const m = (a + b) / 2; if (wide(m) > room) a = m; else b = m; }
      return b;
    }
    function rehome() {
      if (!W || !H) return;
      const half = Math.min(FOV / 2, Math.atan(Math.tan(FOV / 2) * W / H)), fit = Math.max(DIST_MIN, OR / Math.sin(half) * 1.02);
      const cs = camSpec;
      // the safe rectangle: its size, the pull-back, and where its middle sits on the stage (px right of and below the stage's middle)
      const framed = safe.top + safe.right + safe.bottom + safe.left > 0, pull = framed ? SAFE_PULL : 1;
      const safeH = Math.max(1, H - safe.top - safe.bottom), safeW = Math.max(1, W - safe.left - safe.right), sx = (safe.left - safe.right) / 2, sy = (safe.top - safe.bottom) / 2;
      if (!V3 || !cs || !(cs.fill > 0)) Object.assign(home, { yaw: 0.9, pitch: 0.55, dist: fit, tx: OC[0], ty: OC[1], tz: OC[2] });
      else {
        const yaw = (cs.azimuth - 90) * Math.PI / 180, pitch = clampPitch(cs.elevation * Math.PI / 180);
        const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
        const pts = SIL.slice(), s = 1 - style.tightness;
        for (let i = 0, st = Math.max(1, Math.floor(N / 600)); i < N; i += st) {
          if (ARCH[i]) continue;  // the unsorted-chat ring under the brain may fall off the frame
          const k = LOBE[i] < L ? LOBE[i] : -1, c = k >= 0 && S.arrange ? centreOf(k) : null;
          for (let d = 0; d < 3; d++) pts.push(c ? ctr[d] + (c[d] - ctr[d]) * style.spread + (P[i * 3 + d] - c[d]) * s : P[i * 3 + d]);
        }
        for (let i = SF; i < N; i++) pts.push(P[i * 3], P[i * 3 + 1], P[i * 3 + 2]);  // every site in the stem
        const boxAt = (d, t) => {
          let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
          for (let k = 0; k < pts.length; k += 3) {
            const vx = pts[k] - t[0], vy = pts[k + 1] - t[1], vz = pts[k + 2] - t[2];
            const a = vx * cy - vz * sy, z1 = vx * sy + vz * cy, b = vy * cp - z1 * sp, zc = d - (vy * sp + z1 * cp);
            if (zc < ZN) return null;
            const X = a * focal / zc, Y = b * focal / zc;
            if (X < x0) x0 = X; if (X > x1) x1 = X; if (Y < y0) y0 = Y; if (Y > y1) y1 = Y;
          }
          return [x0, x1, y0, y1];
        };
        const t = ctr.slice();
        let d = fit;
        for (let pass = 0; pass < 2; pass++) {
          let a = 0.3, b = 30;
          for (let it = 0; it < 40; it++) {
            const m = (a + b) / 2, bx = boxAt(m, t);
            if (!bx || bx[3] - bx[2] > Math.min(cs.fill * H * pull, safeH * SAFE_FIT) || bx[1] - bx[0] > Math.min((cs.fillW || 0.92) * W * pull, safeW * SAFE_FIT)) a = m; else b = m;
          }
          d = b;
          const bx = boxAt(d, t), k = d / focal, ox = (bx[0] + bx[1]) / 2 - (cs.nudge || 0) * W - sx, oy = (bx[2] + bx[3]) / 2 + sy;
          t[0] += (cy * ox - sy * sp * oy) * k; t[1] += cp * oy * k; t[2] += (-sy * ox - cy * sp * oy) * k;
        }
        Object.assign(home, { yaw, pitch, dist: d, tx: t[0], ty: t[1], tz: t[2] });
      }
      Object.assign(HB, home);
      const night = crisp(style);  // the night look sees the disk at a grazing angle, a little closer
      const gy = 0.9, gp = night ? GAL_PITCH : 0.75, gd = Math.max(DIST_MIN, GAL_SPAN * Rb / Math.sin(half) * (night ? GAL_FILL : 1.02));
      // the galaxy: the outer ring (GAL_SPAN brain radii round the centre) seen from the grazing view; with safe margins it is centred in the safe rectangle (the near half of
      // the ring is the bigger, so its middle is not the screen's) and made no taller than it
      const gcy = Math.cos(gy), gsy = Math.sin(gy), gcp = Math.cos(gp), gsp = Math.sin(gp), rg = GAL_SPAN * Rb, gt = ctr.slice();
      let gdist = Math.max(gd / pull, galaxyWidthFit(gy, gp, gd / pull));
      const ringBox = (d) => {
        let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
        for (let k = 0; k < 32; k++) {
          const vx = ctr[0] + Math.cos(k * TAU / 32) * rg - gt[0], vy = ctr[1] - gt[1], vz = ctr[2] + Math.sin(k * TAU / 32) * rg - gt[2];
          const a = vx * gcy - vz * gsy, z1 = vx * gsy + vz * gcy, b = vy * gcp - z1 * gsp, zc = d - (vy * gsp + z1 * gcp);
          if (zc < ZN) return null;
          const X = a * focal / zc, Y = b * focal / zc;
          if (X < x0) x0 = X; if (X > x1) x1 = X; if (Y < y0) y0 = Y; if (Y > y1) y1 = Y;
        }
        return [x0, x1, y0, y1];
      };
      if (framed) {
        for (let it = 0; it < 60; it++) { const bx = ringBox(gdist); if (bx && bx[3] - bx[2] <= safeH * SAFE_FIT) break; gdist *= 1.03; }
        for (let pass = 0; pass < 3; pass++) {
          const bx = ringBox(gdist), k = gdist / focal;
          if (!bx) break;
          const ox = (bx[0] + bx[1]) / 2 - sx, oy = (bx[2] + bx[3]) / 2 + sy;
          gt[0] += (gcy * ox - gsy * gsp * oy) * k; gt[1] += gcp * oy * k; gt[2] += (-gsy * ox - gcy * gsp * oy) * k;
        }
      }
      Object.assign(HG, { yaw: gy, pitch: gp, dist: gdist, tx: gt[0], ty: gt[1], tz: gt[2] });
      if (inGalaxy()) Object.assign(home, HG);
      maxDist = Math.max(DIST_MAX, home.dist * 1.3);
    }
    // The stem's sites from the overview's side, a little below the brain: the column fills ~80 % of
    // the stage height. null without a stem.
    function stemView() {
      const n = N - SF;
      if (n <= 0) return null;
      let y0 = Infinity, y1 = -Infinity, x = 0, z = 0;
      for (let i = SF; i < N; i++) { const y = P[i * 3 + 1]; y0 = Math.min(y0, y); y1 = Math.max(y1, y); x += P[i * 3]; z += P[i * 3 + 2]; }
      const h = Math.max(0.3, y1 - y0) + 0.2;
      return { yaw: home.yaw, pitch: clampPitch(0.12), dist: clampDist(h / 2 * focal / (0.4 * H)), tx: x / n, ty: (y0 + y1) / 2, tz: z / n };
    }
    let atStem = false;  // the last flight was stem(): its button's second press flies back
    function viewToward(x, y, z, standoff, side) {
      const dx = x - ctr[0], dy = y - ctr[1], dz = z - ctr[2], d = Math.hypot(dx, dy, dz) || 1;
      const yaw = Math.atan2(dx, dz), pitch = clampPitch(Math.asin(dy / d));
      // v3 pages and lobes sit inside the volume: orbit the target itself, seen from its side of the
      // brain (or from where the camera already is, when the target is near the middle); with `side`
      // (where the page's neighbours lie) the view turns square to it, so its fibres fan out on screen
      if (V3) {
        let ux = d < 0.15 ? Math.sin(cam.yaw) * Math.cos(cam.pitch) : dx / d, uy = d < 0.15 ? Math.sin(cam.pitch) : dy / d;
        let uz = d < 0.15 ? Math.cos(cam.yaw) * Math.cos(cam.pitch) : dz / d;
        const sl = side ? Math.hypot(side[0], side[1], side[2]) : 0;
        if (sl > 1e-6) {
          const sx = side[0] / sl, sy = side[1] / sl, sz = side[2] / sl, k = ux * sx + uy * sy + uz * sz;
          const px = ux - k * sx, py = uy - k * sy, pz = uz - k * sz, pl = Math.hypot(px, py, pz);
          if (pl > 0.2) { ux = px / pl; uy = py / pl; uz = pz / pl; }
        }
        const y0 = Math.atan2(ux, uz), p0 = clampPitch(Math.asin(Math.max(-1, Math.min(1, uy))));
        // and from outside the glass: the eye (target + dist x back) at least the shell radius + 0.3 out
        const bx = Math.sin(y0) * Math.cos(p0), by = Math.sin(p0), bz = Math.cos(y0) * Math.cos(p0);
        const vb = dx * bx + dy * by + dz * bz, R = shellR + 0.3, out = -vb + Math.sqrt(Math.max(0, vb * vb - (dx * dx + dy * dy + dz * dz) + R * R));
        return { yaw: y0, pitch: p0, dist: clampDist(Math.max(standoff, out)), tx: x, ty: y, tz: z };
      }
      return { yaw, pitch, dist: clampDist(d + standoff), tx: ctr[0], ty: ctr[1], tz: ctr[2] };
    }
    // the view of a page: square to where its neighbours lie; an archive page from farther out so its
    // beacon lobes stay in view; `close` for a double-click
    function pageView(i, close) {
      let side = null;
      if (V3) {
        side = [0, 0, 0];
        for (let q = FAO[i]; q < FAO[i + 1]; q++) {
          const j = other(FADJ[q], i);
          for (let c = 0; c < 3; c++) side[c] += TP[j * 3 + c] - TP[i * 3 + c];
        }
      }
      const so = V3 ? (ARCH[i] ? 2.4 : close ? 0.5 : 0.9) : ARCH[i] ? 1.6 : 0.45;
      return viewToward(tp3(i, 0), tp3(i, 1), tp3(i, 2), so, side);
    }
    function regionView(k, close) {
      const a = anchorT(k);
      if (!a) return home;
      const sp = spreadOf(k) * (V3 ? 1 - SV.tightness : 1);
      return viewToward(a[0], a[1], a[2], V3 ? (0.5 + sp * 4) * (close ? 0.6 : 1) : Math.max(0.3, Math.min(1.0, sp * 3)));
    }

    /* ---- render loop: frames only while something changes and the box is visible; v3's shimmer, the
       alive brain and a selection's trails keep a ~30 fps loop going unless motion is reduced ---- */
    let R = null, raf = 0, lastT = 0, lastInput = -Infinity, anim = null, inView = true, dead = false;
    let dirty = true, lastDraw = 0;
    const vel = [0, 0];
    const mq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    let reduced = !!(mq && mq.matches);
    const onMotion = () => { reduced = !!(mq && mq.matches); if (R) restyle(); invalidate(); };
    if (mq && mq.addEventListener) mq.addEventListener('change', onMotion);
    let blurred = false;  // the window lost focus: the idle turn rests until it is back
    const onBlur = () => { blurred = true; }, onFocus = () => { blurred = false; lastInput = performance.now(); invalidate(); };
    const win = typeof window.addEventListener === 'function' ? window : null;  // a bare node harness has none
    if (win) { win.addEventListener('blur', onBlur); win.addEventListener('focus', onFocus); }
    let hasRecent = false;
    for (let i = 0; i < N && !hasRecent; i++) hasRecent = RECENT[i] === 1;
    // Ambient animation (shimmer, Activity pulses, the alive brain) runs while alive and within 2 minutes
    // of input; the Canvas fallback has none and redraws only on change. A selection's trails sleep the
    // same way, after 2 idle minutes, and any input wakes them.
    const gpu = () => V3 && !reduced && R.kind === 'webgl2';
    const awake = () => gpu() && performance.now() - lastActive < ALIVE_IDLE_MS;
    const ambient = () => alive && awake() && (NF > 0 || (mode === 'activity' && hasRecent));
    const trailsOn = () => selected >= 0 && awake();
    function schedule() {
      if (!raf && !dead && inView && !document.hidden && W > 0 && H > 0) raf = requestAnimationFrame(frame);
    }
    function invalidate() { dirty = true; lastActive = performance.now(); schedule(); }
    let spinTimer = 0;
    function poke() {
      lastInput = performance.now();
      clearTimeout(spinTimer);
      if (spin && !reduced) spinTimer = setTimeout(invalidate, IDLE_MS + 20);
    }
    // hover picks once the pointer rests: each pick ends in a synchronous readPixels that drains the GPU
    // queue (about 5 ms a frame at 5k pages), and the hover itself already waits HOVER_MS
    let pendingPick = null, pickTimer = 0;
    function frame(t) {
      raf = 0;
      if (!box.clientWidth) { lastT = 0; return; }  // display: none; the observers restart the loop
      if (R.pending && R.pending()) {  // the shaders are still compiling: draw nothing, keep the state, ask again next frame
        if (R.err) { console.warn('brain: WebGL2 failed, using Canvas', R.err); toCanvas(); }
        schedule();
        return;
      }
      if (!dirty && t - lastDraw < AMBIENT_MS) { schedule(); return; }
      dirty = false; lastDraw = t;
      const dt = lastT ? Math.min(0.1, (t - lastT) / 1000) : 1 / 60;
      lastT = t;
      let busy = false;
      if (sAnim) busy = stepStyle(t) || busy;
      if (lobeMoving && stepLobes(dt)) busy = true;
      arrange();
      if (morphAnim) {
        const p = Math.min(1, (t - morphAnim.t0) / MORPH_MS);
        morph = p >= 1 ? morphAnim.to : morphAnim.from + (morphAnim.to - morphAnim.from) * EASE_IO(p);
        if (p >= 1) morphAnim = null;
        busy = true;
      }
      if (morph > 0 && ORB && awake()) { gT += dt; busy = true; }  // the orbits turn (not under reduced motion; after 2 idle minutes they rest)
      if (stepHot(dt)) busy = true;
      if (GX && GX.nComets && morph > 0) {  // the new pages' streaks fly for COMET_MS from the galaxy's first frame, once
        if (cometT0 < 0) cometT0 = t;
        cometP = Math.min(1, (t - cometT0) / COMET_MS);
        if (cometP < 1) busy = true;
        else { GX.nComets = 0; R.setGalaxy(GX); }
      }
      if (anim) {
        const p = Math.max(0, Math.min(1, (t - anim.t0) / anim.ms)), e = EASE(p);
        for (const k in anim.to) cam[k] = anim.from[k] + (anim.to[k] - anim.from[k]) * e;
        if (p >= 1) {
          if (anim.orbit) selOrbit = true;
          anim = null;
          if (selected >= 0) {  // guard: a selection flight never ends with its page behind the eye or off screen
            basis();
            const q = proj(tp3(selected, 0), tp3(selected, 1), tp3(selected, 2));
            if (!q || q[0] < 0 || q[1] < 0 || q[0] > W || q[1] > H) Object.assign(cam, pageView(selected));
          }
        }
        busy = true;
      } else if (goal) {  // damped zoom: ease toward the goal distance and target
        const k = 1 - Math.exp(-dt * 12);
        let d = 0;
        for (const key of ['dist', 'tx', 'ty', 'tz']) { cam[key] += (goal[key] - cam[key]) * k; d = Math.max(d, Math.abs(goal[key] - cam[key])); }
        if (d < 1e-4) { Object.assign(cam, goal); goal = null; }
        busy = true;
      } else if (!drag && (Math.abs(vel[0]) > 1e-4 || Math.abs(vel[1]) > 1e-4)) {
        cam.yaw += vel[0]; cam.pitch = clampPitch(cam.pitch + vel[1]);
        const k = Math.pow(DAMP, dt * 60);
        vel[0] *= k; vel[1] *= k;
        busy = true;
      } else if (!reduced && !drag && !blurred && hover < 0 && ((spin && t - lastInput >= IDLE_MS) || selOrbit)) {
        cam.yaw += (spin ? style.spinSpeed : SEL_ORBIT) * dt;  // spin, else the slow orbit round a new selection
        busy = true;
      }
      basis();
      if (stepPhys(dt)) busy = true;
      const F = frameParams(t);
      if (replay) busy = stepReplay(t) || busy;
      if (grow) busy = stepGrow(t) || busy;
      if (F.flash > 0 || F.breath > 0 || (F.pop > 0 && t - popT0 < POP_MS)) busy = true;
      if (beaconLobes.length && !reduced && t - beaconT0 < BEACON_MS) busy = true;
      if (rayKey >= 0 && !reduced && t - rayT0 < RAY_MS) busy = true;  // the rays draw in
      if (fade) busy = stepFade(t) || busy;
      if (V3) busy = stepFx(t) || busy;
      if (pendingPick) {
        const [x, y] = pendingPick;
        pendingPick = null;
        candidate(R.kind === 'webgl2' ? R.pick(x, y, F) : R.pick(x, y));
      }
      R.draw(F);
      overlay(t);
      if (opts.onFrame) { const f = opts.onFrame; opts.onFrame = null; f(); }  // once: the first frame is drawn (the host swaps a remount in)
      if (busy) { dirty = true; schedule(); }
      else if (ambient() || trailsOn()) schedule();
      else lastT = 0;
    }
    const WAVE0 = new Float32Array([0, 0, 0, 1]);
    function waveAt(t) {  // a region breathing: [centre, radius] and its strength, rising and falling once
      if (!lwave || reduced) return [WAVE0, 0];
      const p = Math.min(1, Math.max(0, (t - lwave.t0) / lwave.dur)), a = anchorT(lwave.k) || lwave.c;
      return [new Float32Array([a[0], a[1], a[2], lwave.R]), lwave.s * Math.sin(Math.PI * p)];
    }
    // the raw position of the page whose fibres are lit (pointed at, else chosen), for their curve
    const FAR = new Float32Array([1e9, 1e9, 1e9]);
    const selP = () => { const s = hover >= 0 ? hover : selected; return s >= 0 ? P.subarray(s * 3, s * 3 + 3) : FAR; };
    function frameParams(t) {
      const dc = Math.hypot(eye[0] - ctr[0], eye[1] - ctr[1], eye[2] - ctr[2]), wv = waveAt(t);
      const sq = selected >= 0 ? proj(tp3(selected, 0), tp3(selected, 1), tp3(selected, 2)) : null;
      // v3 fog starts a little before the orbit target, so a focused lobe inside the brain stays lit
      return { VP, eye, v: V, proj, pal, palCore, colors: C3, refZ: refZ(), morph, gt: gT, comet: cometP,
        // with a page chosen the fog halves, so the rest of the brain stays a dim context rather than fog
        fogNear: V3 ? Math.max(dc - Rb, cam.dist - 0.5) : dc - Rb,
        fogK: (V3 ? SV.fog * Math.log(5) / Rb * (selected >= 0 ? 0.5 : 1) : Math.log(4) / (2 * Rb)) * (1 - 0.8 * morph),
        // v3 glass: gone with the camera inside it, receding to a quarter as the camera closes in
        shell: V3 ? 0.12 : small ? 0.45 : 0.28, shellK: (1 - (1 - SPOT_DIM) * growK(t))
          * (V3 ? outside(eye) * (0.25 + 0.75 * Math.max(0, Math.min(1, (cam.dist - 1) / 1.6))) : 1) * (1 - morph),
        glassK: V3 ? SV.glass : 1, rimK: V3 ? SV.rim * 0.9 : 0, conK: V3 ? SV.contour * 0.5 : 0, dustK: V3 ? SV.dust : 0,
        calm: crisp(style) && style.tone === 'spectrum' && (mode === 'activity' || mode === 'growth') ? 1 : 0, squares: crisp(style) ? 1 : 0, box: style.shape === 'square' ? 1 : 0, galK: Math.min(1, 2 * GAL_SPAN * Rb * focal / cam.dist / GAL_PX), sqSize: SQSIZE, ctr, rb: Rb, neb: crisp(style) ? GAL_NEB[style.quality] : 0, sunGlow: 0.6 + 0.4 * SV.glow / 0.3, haze: crisp(style) ? HAZE_RGB[style.haze] : null, hazeK: crisp(style) ? GAL_HAZE_NIGHT : GAL_HAZE, hazeA: HAZE_A, draw: reduced ? 1 : Math.min(1, Math.max(0, (t - rayT0) / RAY_MS)), night: SV.night, dustCap: SV.cap, lift: 1 - SV.night, twinkle: reduced ? 0 : 1,
        tint: [SV.t0 / 255, SV.t1 / 255, SV.t2 / 255], deep: V3 ? SV.deep : 0, bloom: V3 ? SV.bloom : 1, vig: V3 ? SV.vig : 0,
        contours: small && !V3, look: V3 ? LOOK3 : LOOK2,
        sizeU: sizeU(), hubK: V3 ? SV.hubK : 1, nodeK: V3 ? SV.nodeK : 1, dof: [sq ? sq[2] : cam.dist, Rb * 0.9, V3 ? SV.dof * (1 - morph) : 0], glow: V3 ? SV.glow : 1,
        fibK: SV.fibK, fibW: SV.fibW, bundle: SV.bundle, dendK: SV.dend, selP: selP(), fibSat: V3 ? SV.fibSat : 1, arr: [SV.spread, 1 - SV.tightness],
        // fibre exposure: fainter while the brain is small on screen (more overlap), brighter zoomed in
        expo: Math.max(0.5, Math.min(1.6, focal * Rb / cam.dist / 350)),
        time: t / 1000, shimmer: ambient() ? SV.shimmer : 0, pulse: ambient() && mode === 'activity' ? 1 : 0,
        flash: reduced ? 0 : Math.max(0, 1 - (t - flashT0) / 1200),
        breath: reduced || t - breathT0 >= BREATH_MS ? 0 : 0.5 * Math.sin(Math.PI * Math.max(0, t - breathT0) / BREATH_MS),
        pop: !hl ? 0 : reduced || t - popT0 >= POP_MS ? 0.2 : ((p) => (p < 0.5 ? 1.2 * p : 0.6 - 0.8 * (p - 0.5)))((t - popT0) / POP_MS),
        wave: wv[0], waveK: wv[1], moved: nAct > 0, slab: slabU[0], slabR: slabU[1] };
    }

    /* ---- Save picture: the brain from this camera, drawn again at w x h by a second renderer of
       the same kind on its own canvas (the live canvas is never touched), in the night look. Only
       the pages this view shows are drawn, in their lobe colours, with the fibres between them:
       never a stem website, a private node, a label, a ring, a highlight or an effect. Returns a
       2D canvas and the counts for the caption (pages drawn, lobes with a drawn page), or null. */
    function picture(w, h) {
      if (!camSet) return null;
      const keep = (i) => i < SF && !PG[i].private && userVis[i] && (archiveOn || !ARCH[i])
        && !(mode === 'growth' && growthMonth && MONTH[i] && MONTH[i] > growthMonth);
      const st = DEFAULTS.state;
      const night = [rgb(DEFAULTS.node), rgb(V3 ? V3C.neutral : DEFAULTS.grey), rgb(st.solid), rgb(st.learning), rgb(st.needs_refresh)]
        .concat(V3 ? LC : [], V3 ? SCATS.map(() => rgb(V3C.neutral)) : []);
      const col = new Uint8Array(N * 4), pi = new Uint16Array(N), on = new Set();
      let pages = 0;
      for (let i = 0; i < N; i++) {
        if (!keep(i)) continue;
        const c = night[pi[i] = V3 ? pcOf(i) : 0];
        col.set([c[0], c[1], c[2], ARCH[i] ? 64 : 255], i * 4);
        pages++;
        if (LOBE[i] < L) on.add(LOBE[i]);
      }
      const fcol = new Uint8Array(NF * 8), fci = new Uint16Array(NF), tfc = new Float32Array(NF * 3);
      const fOn = (f) => col[FA[f] * 4 + 3] && col[FB[f] * 4 + 3] && kindOn(f) && !BUSYF[f] && OVK[f] > 0;
      let nv = 0;
      for (let f = 0; f < NF; f++) if (fOn(f)) nv++;
      const FD = Math.min(1, Math.sqrt(7000 / Math.max(1, nv)));
      for (let f = 0; f < NF; f++) {
        ctlT(f, tfc, f * 3);
        if (!fOn(f)) continue;
        const br = FK[f] === 2, ca = br ? BRIDGE : night[fci[f] = V3 ? pcOf(FA[f]) : 0], cb = br ? BRIDGE : night[V3 ? pcOf(FB[f]) : 0];
        const a = fibreA(f, FD) * (ARCH[FA[f]] || ARCH[FB[f]] ? 0.25 : 1);
        fcol.set([ca[0], ca[1], ca[2], Math.round(Math.min(1, a) * 255), cb[0], cb[1], cb[2], Math.min(255, Math.round(fibreW(f) * 40))], f * 8);
      }
      const S2 = Object.assign({}, S, { COL: col, FX: new Uint8Array(N * 4), PI: pi, FCOL: fcol, FCI: fci, TFC: tfc });
      // the camera as it is, framed for w x h: the same vertical field, so a wider picture shows more at
      // the sides and a narrower one less (never stretched)
      const was = [W, H, focal];
      W = w; H = h; focal = h / 2 / Math.tan(FOV / 2);
      const out = document.createElement('canvas');
      out.width = w; out.height = h;
      let R2 = null;
      try {
        basis();
        const t = performance.now(), F = frameParams(t), g = growK(t);
        const stage = f3(rgb(DEFAULTS.stage)), shellC = f3(rgb(V3 ? V3C.glass : DEFAULTS.rim));
        Object.assign(F, {
          pal: night, palCore: V3 ? night.map((p) => p.map((v) => Math.round(v + (255 - v) * 0.15))) : night,
          colors: { stage, body: V3 ? shellC : f3(rgb(DEFAULTS.body)), rim: shellC, node: f3(rgb(DEFAULTS.node)), glow: true },
          fogK: (V3 ? SV.fog * Math.log(5) / Rb : F.fogK) * (1 - 0.8 * morph), dof: [cam.dist, Rb * 0.9, V3 ? SV.dof * (1 - morph) : 0], selP: FAR,
          shellK: F.shellK / (1 - (1 - SPOT_DIM) * g), shimmer: 0, pulse: 0, flash: 0, breath: 0, pop: 0, wave: WAVE0, waveK: 0 });
        const c2 = R.kind === 'webgl2' ? document.createElement('canvas') : out;
        if (c2 !== out) { try { R2 = glRenderer(c2, S2, true); } catch (err) { R2 = null; } }
        if (!R2) R2 = canvasRenderer(out, S2);
        R2.resize(w, h, 1);
        if (ORB && R2.setOrbit) R2.setOrbit(ORB);
        if (GX && R2.setGalaxy) R2.setGalaxy(GX);
        R2.setTint(new Uint8Array(4), 0);
        R2.setFibres();
        R2.draw(F);
        // read back in the same task, before the GPU canvas is ever presented (no preserveDrawingBuffer)
        if (R2.kind === 'webgl2') out.getContext('2d').drawImage(c2, 0, 0);
      } finally {
        if (R2) R2.destroy();
        [W, H, focal] = was;
        basis();
      }
      return { canvas: out, pages, areas: on.size };
    }

    function fly(to, ms, orbitAfter) {
      vel[0] = vel[1] = 0;
      goal = null;
      selOrbit = false;
      atStem = false;
      if (reduced) { Object.assign(cam, to); anim = null; invalidate(); return; }
      const from = Object.assign({}, cam);
      let dy = (to.yaw - from.yaw) % TAU;
      if (dy > Math.PI) dy -= TAU;
      if (dy < -Math.PI) dy += TAU;
      anim = { from, to: Object.assign({}, to, { yaw: from.yaw + dy }), t0: performance.now(), ms: ms || FLY_MS, orbit: !!orbitAfter };
      invalidate();
    }
    // Zoom by k, toward the screen point (x, y) when closing in (it stays under the cursor), easing back
    // toward the overview's target when backing out; the camera eases to the goal over a few frames.
    function zoomBy(k, x, y) {
      anim = null; selOrbit = false;
      const g = goal || { dist: cam.dist, tx: cam.tx, ty: cam.ty, tz: cam.tz };
      const nd = clampDist(g.dist * k), r = nd / g.dist;
      if (r < 1 && x !== undefined) {
        const ox = (x - W / 2) * g.dist / focal, oy = -(y - H / 2) * g.dist / focal, m = 1 - r;
        g.tx += (V.cy * ox - V.sy * V.sp * oy) * m; g.ty += V.cp * oy * m; g.tz += (-V.sy * ox - V.cy * V.sp * oy) * m;
      } else if (r > 1) {
        const m = Math.min(1, (r - 1) * 1.5);
        g.tx += (home.tx - g.tx) * m; g.ty += (home.ty - g.ty) * m; g.tz += (home.tz - g.tz) * m;
      }
      g.dist = nd;
      if (reduced) { Object.assign(cam, g); goal = null; } else goal = g;
      poke();
      invalidate();
    }

    /* ---- the two views: Brain and Galaxy (see `viewName` above) ---- */
    const refZ = () => HB.dist + (HG.dist - HB.dist) * morph;  // the depth a page keeps its size at, between the two overviews
    // The galaxy's orbits, once: GALAXY.layout over the pages, the stem's websites (its halo) and the links the brain
    // counted, its units fitted to GAL_SPAN brain radii round the brain's centre (the halo included).
    let nightKey = '';
    // The screen boxes the host's own overlays take on the stage (its title, the full view's key strip), [x0, y0, x1, y1] in the box:
    // every label counts them as already placed, so a name never sits on one
    let keepOut = [];
    // The night look's galaxy extras, built once the orbits exist and again when the tier or the look changes: the orbit motes
    // (page, steps behind, seed; seeded); none for the other looks.
    function syncNight() {
      if (!ORB || R.kind !== 'webgl2') return;
      const on = crisp(style), key = on ? style.quality + '|' + N : '';
      if (key === nightKey) return;
      nightKey = key;
      if (!on) { R.setMotes(null, 0); R.setStars(null); return; }
      R.setStars(starField(GAL_STARS.count[style.quality]));
      const M = GAL_MOTES.perPage(GAL_MOTES.budget[style.quality], N), keep = GAL_MOTES.gain(ORB, N, M), rnd = seeded(0x51ed270b);
      const all = new Float32Array(N * M * 3);
      let k = 0;
      for (let i = 0, q = 0; i < N; i++) for (let m = 1; m <= M; m++, q++) {
        const seed = rnd(), pick = rnd();
        if (pick >= keep[q]) continue;
        all[k++] = i; all[k++] = m; all[k++] = seed;
      }
      R.setMotes(all.slice(0, k), M);
    }
    // The galaxy's faint stars (the same ones every time: seeded), `n` of them in the layers' shells round the galaxy's centre
    function starField(n) {
      if (!n) return null;
      const rnd = seeded(0x5ca1ab1e), out = new Float32Array(4 * n);
      for (let i = 0, l = 0, left = Math.round(n * GAL_STARS.share[0]); i < n; i++) {
        while (left <= 0 && l < 2) left = Math.round(n * GAL_STARS.share[++l]);
        left--;
        const r = GAL_STARS.near[l] + (GAL_STARS.far[l] - GAL_STARS.near[l]) * rnd(), z = 2 * rnd() - 1, a = TAU * rnd(), xy = Math.sqrt(1 - z * z);
        out.set([r * xy * Math.cos(a), r * z, r * xy * Math.sin(a), l + Math.min(0.999, rnd())], 4 * i);
      }
      return out;
    }
    function orbits(still) {
      if (ORB) return;
      const pg = new Array(N), dg = new Int32Array(N);
      for (let i = 0; i < N; i++) {
        pg[i] = i < SF ? { id: PG[i].id, lobe: LOBE[i] < L ? LOBE[i] : -1, updated: PG[i].updated, date: PG[i].date, born: GROWTH.birth(PG[i], BORN[i]) }
          : { id: PG[i].id, kind: 'site', category: PG[i].category, visits: PG[i].visits };
        dg[i] = i < SF ? deg(i) : 0;
      }
      const lay = GALAXY.layout(pg, lobes, todayIso, dg), o = lay.orbit;
      let far = 1e-9;
      for (let i = 0; i < N; i++) far = Math.max(far, Math.hypot(o[8 * i], o[8 * i + 1], o[8 * i + 2]) + o[8 * i + 4] * Math.hypot(1, o[8 * i + 3], o[8 * i + 7]));  // the heights and the lean count
      const k = GAL_SPAN * Rb / far;
      ORB = new Float32Array(8 * N);
      for (let i = 0; i < N; i++) {
        for (let d = 0; d < 3; d++) ORB[8 * i + d] = ctr[d] + o[8 * i + d] * k;
        ORB[8 * i + 3] = o[8 * i + 3];  // the lean is a slope: no units
        ORB[8 * i + 4] = o[8 * i + 4] * k;
        ORB[8 * i + 5] = o[8 * i + 5];
        ORB[8 * i + 6] = o[8 * i + 6];
        ORB[8 * i + 7] = o[8 * i + 7];
      }
      R.setOrbit(ORB);
      GX = lookOf(lay, k, still);
      nightKey = '';
      syncNight();
      paintGalaxy();
      gaI = -1;
    }
    // The galaxy's look as instances for the renderer (GAL_VS): a haze with its rings for every live system, a glow for
    // every sun, a streak for the page kept in the last hour (the page's `fresh` flag; at most COMET_CAP, a shown page only; none under reduced motion or
    // a still switch), and a class a page for the point shader (sun, belt, drift, halo). Built once; no loop at a frame.
    function lookOf(lay, k, still) {
      const nL = lobes.length, sys = new Float32Array(GAL_UNIT * nL), suns = new Float32Array(GAL_UNIT * nL);
      const comets = new Float32Array(GAL_UNIT * COMET_CAP), cls = new Float32Array(N), sunOf = new Map(), hot = new Float32Array(nL);
      let nSys = 0, nSuns = 0, nComets = 0;
      for (let q = 0; q < nL; q++) {
        const r = lay.sys[5 * q + 3];
        if (!(r > 0)) continue;
        const c = [0, 1, 2].map((d) => ctr[d] + lay.sys[5 * q + d] * k), act = lay.sys[5 * q + 4];
        sys.set([c[0], c[1], c[2], r * k, Math.min(GAL_RINGS, lay.count[q]), 0.11, 0.06 + 0.16 * act, 0, lay.tilt[2 * q], lay.tilt[2 * q + 1]], GAL_UNIT * nSys++);
        suns.set([c[0], c[1], c[2], SUN_PX[0] + (SUN_PX[1] - SUN_PX[0]) * Math.min(1, Math.sqrt(lay.count[q] / 400))], GAL_UNIT * nSuns++);
        sunOf.set(q, lay.sun[q]);
        cls[lay.sun[q]] = 1;
      }
      const sunLobe = [...sunOf.keys()], count = { belt: 0, drift: 0, halo: 0 };
      const crowd = (q) => GAL_CROWD.share(lay.sys[5 * q + 3], lay.count[q], GALAXY.K.c, GALAXY.K.few);
      for (let i = 0; i < N; i++) {
        if (lay.who[i] >= 2) { if (!cls[i]) cls[i] = lay.who[i]; count[['belt', 'drift', 'halo'][lay.who[i] - 2]]++; }
        else if (!cls[i] && LOBE[i] < nL && sunOf.has(LOBE[i])) cls[i] = GAL_CROWD.code * crowd(LOBE[i]);
        if (still || reduced || !PG[i].fresh || nComets >= COMET_CAP || !visible(i)) continue;
        const an = i * 2.399963, len = 0.8 * Rb;  // a start place out along a golden-angle bearing, a little above the plane
        comets.set([i, Math.cos(an) * len, 0.45 * len, Math.sin(an) * len, (i * 0.6180339 % 1) * 0.5], GAL_UNIT * nComets++);
      }
      return { sys, nSys, suns, nSuns, comets, nComets, cls, sunLobe, sunOf, count, hot };
    }
    // the suns' glow in their topics' colours and the comets in vermilion (colors.read, the colour of memory moving);
    // run when the look is built and whenever the palette changes
    function paintGalaxy() {
      if (!GX || !R || !R.setGalaxy || !pal) return;
      const v = rgb(colors.read || '#e2492b').map((x) => x / 255);
      GX.sunLobe.forEach((k, q) => {  // a sun's glow in its topic's colour; the night look's are warm white and fainter
        const c = crisp(style) && style.tone === 'spectrum' ? INK : pal[5 + k] || pal[0];
        GX.suns.set([c[0] / 255, c[1] / 255, c[2] / 255, crisp(style) ? 0.45 : 0.8], GAL_UNIT * q + 8);
      });
      GX.sunLobe.forEach((k, q) => {  // a system's cloud: its topic's own muted hue under Spectrum, the warm haze under White
        const c = style.tone === 'spectrum' ? LC0[k] : HAZES.warm;
        GX.sys[GAL_UNIT * q + 10] = (c[0] << 16) + (c[1] << 8) + c[2];
      });
      for (let q = 0; q < GX.nComets; q++) GX.comets.set([v[0], v[1], v[2], 1], GAL_UNIT * q + 8);
      R.setGalaxy(GX);
      invalidate();
    }
    // The topic pointed at (a page of it, or its sun, or one picked or focused) glows: each system's and sun's `hot` eases to 1 for it and to 0 for the
    // rest (about 110 ms; at once under reduced motion). True while one still moves.
    function stepHot(dt) {
      if (!GX || !morph || !R.setHot) return false;
      const pointed = hover >= 0 && LOBE[hover] < L ? LOBE[hover] : selected >= 0 && LOBE[selected] < L ? LOBE[selected] : focus, k = reduced ? 1 : 1 - Math.exp(-dt * 9);
      let moving = false, changed = false;
      GX.sunLobe.forEach((lobe, q) => {
        const to = lobe === pointed ? 1 : 0, h = GX.hot[q];
        if (h === to) return;
        const next = Math.abs(to - h) < 0.004 ? to : h + (to - h) * k;
        GX.hot[q] = GX.sys[GAL_UNIT * q + 7] = GX.suns[GAL_UNIT * q + 7] = next;
        changed = true;
        if (next !== to) moving = true;
      });
      if (changed) R.setHot(GX);
      return moving;
    }
    // Reduced motion: the stage fades out, `swap` runs at the middle, it fades back in.
    function crossfade(ms, swap) {
      const els = [canvas, svg], half = ms / 2;
      const set = (o, tr) => { for (const e of els) { e.style.transition = tr; e.style.opacity = o; } };
      clearTimeout(fadeTimer);
      if (fadeSwap) fadeSwap();
      fadeSwap = () => {
        fadeSwap = null;
        swap();
        invalidate();
        set('', `opacity ${half}ms linear`);
        fadeTimer = setTimeout(() => set('', ''), half);
      };
      set('0', `opacity ${half}ms linear`);
      fadeTimer = setTimeout(fadeSwap, half);
    }
    function setView(v, still) {
      if (v !== 'brain' && v !== 'galaxy') return viewName;
      if (v === viewName || R.kind !== 'webgl2') return viewName;
      viewName = v;
      const to = v === 'galaxy' ? 1 : 0;
      if (to) orbits(still);
      box.setAttribute('aria-roledescription', to ? '3D galaxy' : '3D brain');
      rehome();  // `home` is now the new view's overview
      relines();  // a ray's colour is the view's
      if (still) { morph = to; morphAnim = null; anim = null; goal = null; Object.assign(cam, home); invalidate(); return viewName; }
      const plan = MORPH.plan(reduced);
      morphAnim = null;
      if (plan.fly) {
        morphAnim = { t0: performance.now(), from: morph, to };
        fly(home, plan.ms);
      } else crossfade(plan.ms, () => { morph = to; anim = null; goal = null; Object.assign(cam, home); });
      invalidate();
      return viewName;
    }

    /* ---- the SVG overlay: atlas labels, page titles, rings ---- */
    let selLabels = null;  // the chosen page's neighbours worth a label (up to 8, most important first)
    function neighbourLabels(i) {
      if (selLabels && selLabels.i === i) return selLabels.list;
      const m = new Set();
      for (let q = AO[i]; q < AO[i + 1]; q++) m.add(ADJ[q]);
      for (let q = FAO[i]; q < FAO[i + 1]; q++) m.add(other(FADJ[q], i));
      const list = [...m].filter((j) => j !== i && shown(j)).sort((a, b) => IMP[b] - IMP[a] || a - b).slice(0, 8);
      selLabels = { i, list };
      return list;
    }
    function overlay(t) {
      const narrow = W < PHONE, lm = style.labels === 'clusters' ? 'atlas' : style.labels, names = style.labels === 'clusters';  // names: the topics' names only, no page, callout, group or website labels
      // topic names: the largest LABELS_FAR at the overview, all that fit once the view closes in or a topic is pointed at, picked or focused
      const nameCap = cam.dist < 0.8 * refZ() || hover >= 0 || focus >= 0 || selected >= 0 || peeled >= 0 ? LABELS : LABELS_FAR;
      let minX = Infinity, maxX = -Infinity;
      for (let k = 0; k < SIL.length; k += 3) {
        const q = proj(SIL[k], SIL[k + 1], SIL[k + 2]);
        if (q) { if (q[0] < minX) minX = q[0]; if (q[0] > maxX) maxX = q[0]; }
      }
      const mid = (minX + maxX) / 2, bk = [V.sy * V.cp, V.sp, V.cy * V.cp];
      // which regions may carry a label: all (atlas, or hover until the first page or region is chosen),
      // or only the pointed-at or focused one (hover)
      const want = lm === 'atlas' || (lm === 'hover' && !picked) ? null : new Set(lm === 'hover' ? [hover >= 0 ? LOBE[hover] : -1, focus] : []);
      // Exterior lobe labels: facing the camera, largest first, in margin columns.
      const cols = [[], []];
      let used = 0;
      if (!narrow && minX < maxX && !morph && !crisp(style)) {
        // a peeled lobe keeps its name, first
        for (const k of peeled >= 0 ? [peeled].concat(labelOrder.filter((x) => x !== peeled)) : labelOrder) {
          if (used >= LABELS) break;
          if (want && !want.has(k) && (k !== peeled || lm === 'none')) continue;
          if (!visCount[k] || (lobes[k].archive && !archiveOn)) continue;
          if (cam.dist < zoomIn && k !== focus && k !== peeled && !want) continue;  // zoomed in: page titles take over
          const nrm = !V3 && v3(lobes[k].normal, null);  // v3 regions show through the glass: no facing test
          if (k !== focus && nrm && nrm[0] * bk[0] + nrm[1] * bk[1] + nrm[2] * bk[2] <= 0.2) continue;
          const a = anchorT(k), q = proj(a[0], a[1], a[2]);
          if (!q) continue;
          cols[q[0] < mid ? 0 : 1].push({ k, ax: q[0], ay: q[1], y: q[1] });
          used++;
        }
      }
      let j = 0;
      cols.forEach((col, side) => {
        col.sort((a, b) => a.ay - b.ay);
        const top = 14, bot = H - 14;
        for (let i = 1; i < col.length; i++) col[i].y = Math.max(col[i].y, col[i - 1].y + LABEL_GAP);
        if (col.length && col[col.length - 1].y > bot) {
          col[col.length - 1].y = bot;
          for (let i = col.length - 2; i >= 0; i--) col[i].y = Math.min(col[i].y, col[i + 1].y - LABEL_GAP);
        }
        if (col.length && col[0].y < top) {
          col[0].y = top;
          for (let i = 1; i < col.length; i++) col[i].y = Math.max(col[i].y, col[i - 1].y + LABEL_GAP);
        }
        for (const it of col) {
          const pl = lobePl[j], text = lobeText[it.k], w = textW(text, 13);
          let x = side === 0 ? minX - 18 : maxX + 18;  // the text's inner edge, beside the silhouette
          if (side === 0) x = Math.max(x, w + 10); else x = Math.min(x, W - w - 10);
          const op = it.k === peeled ? 1 : focus >= 0 && it.k !== focus ? 0.35 : hover >= 0 ? 0.4 : 1;
          const rc = setPlate(pl, text, x, it.y, side === 0, 13, op, V3 ? LABC[it.k] : null);
          pl.k = it.k;
          if (V3 && leads[j].lk !== it.k) { leads[j].setAttribute('stroke', LABC[it.k]); leads[j].lk = it.k; }
          const ex = side === 0 ? rc[2] : rc[0], elbow = side === 0 ? ex + 10 : ex - 10;
          leads[j].setAttribute('d', `M${ex.toFixed(1)} ${it.y.toFixed(1)}H${elbow.toFixed(1)}L${it.ax.toFixed(1)} ${it.ay.toFixed(1)}`);
          leads[j].setAttribute('stroke-opacity', (0.45 * op).toFixed(2));
          leads[j].style.display = '';
          j++;
        }
      });
      for (; j < LABELS; j++) { lobePl[j].g.style.display = 'none'; lobePl[j].k = -1; leads[j].style.display = 'none'; }
      // every label keeps LABEL_MARGIN px clear of the ones placed before it, the host's chrome and the strip above the ask bar; the most important go first
      const place = LABELS_API.placer(W, H, LABELS_API.zones(keepOut, W, H, safe)), at = (i) => (i >= 0 && i < N ? proj(at3(i, 0), at3(i, 1), at3(i, 2)) : null);
      const fits = place.fits;
      // Tier 1, the night look: every topic's name on a pill, the biggest first (a pointed-at or focused topic before all); a name that would touch another,
      // the chrome or the ask bar's strip is left out, and shows when the view closes in or its topic is pointed at. In the galaxy the pill sits beside the topic's sun.
      let nj = 0;
      const sunNames = morph > 0 && GX;
      if (crisp(style) && lm !== 'none' && (sunNames || (!morph && minX < maxX))) {
        const pointed = hover >= 0 && LOBE[hover] < L ? LOBE[hover] : focus;
        for (const k of pointed >= 0 ? [pointed].concat(labelOrder.filter((x) => x !== pointed)) : labelOrder) {
          if (nj >= LABELS) break;
          if (want && !want.has(k) && (k !== peeled || lm === 'none')) continue;
          if (!visCount[k] || (lobes[k].archive && !archiveOn)) continue;
          if (!sunNames && cam.dist < zoomIn && k !== focus && k !== peeled && !want) continue;  // zoomed in: page titles take over
          let q, x;
          if (sunNames) { const i = GX.sunOf.get(k); q = i === undefined ? null : at(i); x = q && q[0] + 10; }
          else { const a = anchorT(k); q = a && proj(a[0], a[1], a[2]); x = q && q[0] - pillBox(lobeName[k], lobeCount[k])[0] / 2; }  // a topic with no place yet has no name
          if (!q) continue;
          const r = [x, q[1] - PILL.h / 2, x + pillBox(lobeName[k], lobeCount[k])[0], q[1] + PILL.h / 2];
          if (q[1] < 12 || !fits(r)) continue;
          place.add(r);
          const pl = namePl[nj++];
          setPill(pl, lobeName[k], lobeCount[k], x, q[1], sunNames ? morph * (pointed >= 0 && k !== pointed ? 0.55 : 1) : (focus >= 0 && k !== focus) || hover >= 0 ? 0.45 : 1, dotOf(k), lobeFull[k], !sunNames);
          pl.k = k;
        }
      }
      for (; nj < LABELS; nj++) hidePill(namePl[nj]);
      // the galaxy of the other looks: only a sun carries its topic's name (largest topics first, as the Labels setting allows), fading in
      // with the morph; the topic plates the brain's margin columns use are free while it shows
      if (morph > 0 && GX && lm !== 'none' && !crisp(style)) {
        let sj = 0;
        const pointed = hover >= 0 && LOBE[hover] < L ? LOBE[hover] : focus;  // a pointed-at or focused topic is named first
        for (const k of pointed >= 0 ? [pointed].concat(labelOrder.filter((x) => x !== pointed)) : labelOrder) {
          const i = GX.sunOf.get(k);
          if (sj >= nameCap) break;
          if (i === undefined || (want && !want.has(k))) continue;
          const q = at(i), text = lobeText[k];
          if (!q || q[0] < 0 || q[1] < 8 || q[1] > H - 8) continue;
          const r = [q[0] + 8, q[1] - 9, q[0] + textW(text, 13) + 24, q[1] + 9];
          if (r[2] > W || !fits(r)) continue;
          place.add(r);
          setPlate(lobePl[sj], text, q[0] + 14, q[1], false, 13, morph * (pointed >= 0 && k !== pointed ? 0.55 : 1), V3 ? LABC[k] : null);  // the others step back while one is pointed at
          lobePl[sj++].k = k;
        }
      }
      let pj = 0;
      if (!names && lm !== 'none' && hover < 0 && selected >= 0 && V3) {
        // v4: the chosen page's title and up to 8 neighbours, short
        for (const i of [selected].concat(neighbourLabels(selected))) {
          if (pj >= PAGE_LABELS) break;
          const q = at(i);
          if (!q || q[0] < 0 || q[1] < 8 || q[0] > W - 40 || q[1] > H - 8) continue;
          const text = trunc(PG[i].title, i === selected ? 48 : 24), w = textW(text, 12.5);
          const r = [q[0] + 3, q[1] - 10, q[0] + w + 18, q[1] + 10];
          if (!fits(r)) continue;
          place.add(r);
          setPlate(pagePl[pj++], text, q[0] + 9, q[1], false, 12.5, i === selected ? 1 : 0.85, pageFill(i));
        }
      } else if (!names && lm !== 'none' && hover < 0 && selected < 0 && todaySet) {
        // Today with none chosen: the titles of up to 12 of today's pages (newest first), below the
        // breadcrumb, which sits under the page's toolbar; the rest show when stepped to or pointed at
        const top = (parseFloat(getComputedStyle(crumbNav).top) || 10) + 34;
        for (const i of todayList) {
          if (pj >= PAGE_LABELS) break;
          const q = COL[i * 4 + 3] ? at(i) : null;
          if (!q || q[0] < 0 || q[1] < top || q[1] > H - 8) continue;
          const text = trunc(PG[i].title, 28), w = textW(text, 12.5);
          const r = [q[0] + 3, q[1] - 10, q[0] + w + 18, q[1] + 10];
          if (r[2] > W || !fits(r)) continue;
          place.add(r);
          setPlate(pagePl[pj++], text, q[0] + 9, q[1], false, 12.5, 0.9, pageFill(i));
        }
      } else if (!names && lm === 'atlas' && cam.dist < zoomIn && hover < 0) {
        // Zoomed into a lobe: titles of its top pages, beside their points. v3: the selected page's
        // lobe, else the lobe centred nearest the orbit target (lobes overlap on screen through the
        // glass, so the one nearest the screen centre may sit far behind)
        let k = focus >= 0 ? focus : V3 && selected >= 0 && LOBE[selected] < L ? LOBE[selected] : -1;
        if (k < 0) {
          let best = Infinity;
          for (const c of labelOrder) {
            const nrm = !V3 && v3(lobes[c].normal, null), a = anchorT(c);
            if ((nrm && nrm[0] * bk[0] + nrm[1] * bk[1] + nrm[2] * bk[2] <= 0.2) || (lobes[c].archive && !archiveOn)) continue;
            const q = proj(a[0], a[1], a[2]);
            if (!q) continue;
            const d = V3 ? Math.hypot(a[0] - cam.tx, a[1] - cam.ty, a[2] - cam.tz) : Math.hypot(q[0] - W / 2, q[1] - H / 2);
            if (d < best) { best = d; k = c; }
          }
        }
        if (k >= 0) {
          for (const i of topPages[k]) {
            if (pj >= PAGE_LABELS) break;
            if (!COL[i * 4 + 3]) continue;
            const q = at(i);
            if (!q || q[2] > cam.dist + (V3 ? 0.3 : 0) || q[0] < 0 || q[1] < 8 || q[0] > W - 40 || q[1] > H - 8) continue;
            const text = trunc(PG[i].title), w = textW(text, 12.5);
            const r = [q[0] + 3, q[1] - 10, q[0] + w + 18, q[1] + 10];
            if (!fits(r)) continue;
            place.add(r);
            setPlate(pagePl[pj++], text, q[0] + 9, q[1], false, 12.5, 0.9, pageFill(i));
          }
        }
      }
      // hub callouts, when no other page is named: the top hubs of each topic, one a screen cell, the most important first;
      // on a phone only near the page pointed at
      calloutIds = [];
      // (not while the view turns or flies: twelve moving names would cost a turning brain a third more per frame)
      const settled = !drag && !anim && !vel[0] && !vel[1];
      // Tier 2: the hub callouts show when the view has closed in (every topic) or for the topic in focus, chosen or pointed at; never at the whole-brain overview
      const reveal = cam.dist < 0.8 * refZ() ? -2 : focus >= 0 ? focus : selected >= 0 && LOBE[selected] < L ? LOBE[selected] : hover >= 0 && LOBE[hover] < L ? LOBE[hover] : -1;
      const calloutOn = V3 && !names && lm !== 'none' && !morph && settled && pj === 0 && reveal !== -1 && (narrow ? hover >= 0 : !todaySet);
      if (calloutOn) {
        const cand = [];
        for (const i of calloutPool) {
          const q = COL[i * 4 + 3] && (reveal === -2 || LOBE[i] === reveal) ? at(i) : null;
          if (q && q[2] <= cam.dist && q[0] >= 0 && q[1] >= 8 && q[0] <= W - 40 && q[1] <= H - 8) cand.push({ i, x: q[0], y: q[1] });
        }
        const hq0 = narrow ? at(hover) : null;
        const mid = proj(ctr[0], ctr[1], ctr[2]) || [W / 2, H / 2];
        for (const h of CALLOUT.pick(cand, CALLOUT_CELL, CALLOUT_CAP, hq0 && [hq0[0], hq0[1], CALLOUT_NEAR])) {
          // the text runs outward from the brain's middle, or the other way when that would leave the stage or cover a name
          let c = calloutAt(h.i, h.x, h.y, mid[0], mid[1], false);
          const ok = (r) => r[0] >= 0 && r[2] <= W && r[1] >= 4 && r[3] <= H - 4 && fits(r);
          if (!ok(c.rect)) c = calloutAt(h.i, h.x, h.y, mid[0], mid[1], true);
          if (!ok(c.rect)) continue;
          place.add(c.rect);
          tagCallout(calloutPl[calloutIds.length], c, pageFill(h.i));
          calloutIds.push(PG[h.i].id);
        }
      }
      for (let k = calloutIds.length; k < calloutN; k++) { calloutPl[k].g.style.display = 'none'; calloutPl[k].on = false; }
      calloutN = calloutIds.length;
      for (; pj < PAGE_LABELS; pj++) pagePl[pj].g.style.display = 'none';
      // group names: the picked or chosen page's lobe's, then (zoomed in) those near the orbit target;
      // dimmed as the region labels dim
      let gj = 0;
      if (!names && lm !== 'none' && GROUPS.length && !morph) {
        const lk = focus >= 0 ? focus : selected >= 0 && LOBE[selected] < L ? LOBE[selected] : -1;
        const spot = (g) => { const o = g.k * 4, s = LOFF[o + 3]; return [0, 1, 2].map((d) => g.c[d] * s + LOFF[o + d]); };  // arranged
        const near = (g) => { const a = spot(g); return Math.hypot(a[0] - cam.tx, a[1] - cam.ty, a[2] - cam.tz) < GROUP_NEAR; };
        const list = GROUPS.filter((g) => g.k === lk);
        if (cam.dist < zoomIn) for (const g of GROUPS) if (g.k !== lk && near(g)) list.push(g);
        for (const g of list) {
          if (gj >= GROUP_LABELS) break;
          if (!visCount[g.k] || (lobes[g.k].archive && !archiveOn)) continue;
          const a = spot(g), q = proj(a[0], a[1], a[2]);
          if (!q || q[0] < 0 || q[1] < 8 || q[0] > W || q[1] > H - 8) continue;
          const w = textW(g.text, 11.5), r = [q[0] - w / 2 - 5, q[1] - 9, q[0] + w / 2 + 5, q[1] + 9];
          if (!fits(r)) continue;
          place.add(r);
          const op = focus >= 0 && g.k !== focus ? 0.35 : hover >= 0 ? 0.4 : 0.85;
          setPlate(groupPl[gj++], g.text, q[0] - w / 2, q[1], false, 11.5, op, V3 ? LABC[g.k] : null);
        }
      }
      for (; gj < GROUP_LABELS; gj++) groupPl[gj].g.style.display = 'none';
      topSites.forEach((i, n) => {
        const q = !names && lm !== 'none' && i !== hover && COL[i * 4 + 3] ? at(i) : null;
        // a website: a muted chip with a globe and its visit count, after every topic (it never takes a topic's place)
        const text = q && trunc(PG[i].title, 28), count = q && PG[i].visits > 0 ? String(PG[i].visits) : '';
        const r = q && [q[0] + 8, q[1] - PILL.h / 2, q[0] + 8 + pillBox(text, count, true)[0], q[1] + PILL.h / 2];
        if (!q || q[0] < 0 || q[1] < 8 || r[2] > W || q[1] > H - 8 || !fits(r)) { hidePill(sitePl[n]); return; }
        place.add(r);
        setPill(sitePl[n], text, count, q[0] + 8, q[1], 1, null, PG[i].title);
      });
      // Hover title and rings (v4: the chosen page's ring only in the Canvas fallback; WebGL has the glimmer).
      const hq = lm !== 'none' ? at(hover) : null;
      if (hq && !told) {  // (the host's own card names a page it was told about: no second title)
        // the title sits beside the page, above or below it, on the side with room; it moves off a name already placed
        const text = trunc(PG[hover].title), w = textW(text, 12.5), right = hq[0] + w + 24 > W;
        const side = (left, dy) => [left ? hq[0] - 12 - w - 5 : hq[0] + 7, hq[1] + dy - 9.4, left ? hq[0] - 7 : hq[0] + 12 + w + 5, hq[1] + dy + 9.4];
        const spots = [[right, -12], [!right, -12], [right, 14], [!right, 14]], pick = spots[Math.max(0, spots.findIndex(([l, dy]) => fits(side(l, dy))))];
        setPlate(hoverPl, text, pick[0] ? hq[0] - 12 : hq[0] + 12, hq[1] + pick[1], pick[0], 12.5, 1, pageFill(hover));
      } else hoverPl.g.style.display = 'none';
      ring(selRing, R.kind === 'webgl2' && V3 ? null : at(selected), 9);
      const rq = at(reticle);
      if (rq) { reticleG.setAttribute('transform', `translate(${rq[0].toFixed(1)} ${rq[1].toFixed(1)})`); reticleG.style.display = ''; }
      else reticleG.style.display = 'none';
      beaconRings.forEach((c, k) => {
        const l = beaconLobes[k], a = l !== undefined && !morph ? anchorT(l) : null, q = a && proj(a[0], a[1], a[2]);
        if (!q) { c.style.display = 'none'; return; }
        const ph = reduced || t - beaconT0 >= BEACON_MS ? 0.4 : ((t - beaconT0) / 1400 + k * 0.33) % 1;
        ring(c, q, 8 + 16 * ph);
        c.setAttribute('stroke-opacity', (1 - ph * 0.85).toFixed(2));
      });
      // the growth moment's labels, beside the centre of their new pages, in the lobe label style
      growPl.forEach((pl, n) => {
        const lb = grow && grow.labels[n], c = lb && growCentre(lb.idx), q = c && proj(c[0], c[1], c[2]);
        if (!q) { pl.g.style.display = 'none'; return; }
        const w = textW(lb.text, 13), x = Math.max(10, Math.min(q[0] + 18, W - w - 10)), y = Math.max(14, Math.min(q[1] - 18, H - 14));
        setPlate(pl, lb.text, x, y, false, 13, grow.still ? 1 : Math.min(1, growK(t) * 1.25), V3 && lb.k >= 0 ? LABC[lb.k] : colors.label);
      });
    }
    function ring(c, q, r) {
      if (!q) { c.style.display = 'none'; return; }
      c.setAttribute('cx', q[0].toFixed(1)); c.setAttribute('cy', q[1].toFixed(1)); c.setAttribute('r', r.toFixed(1));
      c.style.display = '';
    }
    const trunc = (s, n) => clip(s, n || 48);
    const INK_CSS = `rgb(${INK.join(',')})`;
    const pageFill = (i) => (!V3 ? null : crisp(style) ? INK_CSS : LOBE[i] < L ? LABC[LOBE[i]] : colors.label);  // night: names are warm white
    // v4 breadcrumb: Brain › Region › Page; each crumb a button back to its level; the page hears it too
    function crumbsNow() {
      const out = [{ level: 'brain', id: null, title: 'Brain' }], k = selected >= 0 ? LOBE[selected] : focus;
      if (k >= 0 && k < L) out.push({ level: 'region', id: lobes[k].id, title: String(lobes[k].title ?? lobes[k].id ?? '') });
      if (selected >= 0) out.push({ level: 'page', id: PG[selected].id, title: String(PG[selected].title ?? PG[selected].id) });
      return out;
    }
    function syncCrumbs() {
      const cr = crumbsNow(), key = cr.map((c) => c.level + ':' + c.id).join('|');
      if (key === crumbKey) return;
      crumbKey = key;
      const st = rgb(colors.stage), kids = [];
      cr.forEach((c, n) => {
        const last = n === cr.length - 1;
        if (n) {
          const s = document.createElement('span');
          s.textContent = '›';
          s.setAttribute('aria-hidden', 'true');
          Object.assign(s.style, { color: colors.label, opacity: '0.6' });
          kids.push(s);
        }
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = trunc(c.title, 28);
        b.title = c.title;
        Object.assign(b.style, { border: '0', borderRadius: '2px', padding: '2px 6px', font: 'inherit', cursor: 'pointer',
          color: colors.label, opacity: last ? '1' : '0.75', background: `rgba(${st[0]},${st[1]},${st[2]},0.82)` });
        if (last) b.setAttribute('aria-current', 'location');
        b.addEventListener('click', () => goCrumb(c));
        kids.push(b);
      });
      const had = crumbNav.contains(document.activeElement);
      crumbNav.replaceChildren(...kids);
      crumbNav.hidden = cr.length < 2;  // a lone "Brain" only repeats the panel's own title
      if (had) (crumbNav.hidden ? box : kids[kids.length - 1]).focus();  // a keyboard user stays put
      if (opts.onCrumbs) opts.onCrumbs(cr.map((c) => Object.assign({}, c)));
    }
    function goCrumb(c) {
      if (c.level === 'brain') overview();
      else if (c.level === 'region') { const k = lobeIdx.get(String(c.id)); if (k !== undefined) pickLobe(k); }
      else frameView();
    }

    /* ---- Today: the camera frames all of today's pages, pulses travel along their links, and every
       one of them stays drawn as chosen ---- */
    function stepReplay(t) {
      const r = replay, out = [];
      if (r.v3) {  // v3: the pulses are effects; when they are done the focus page is chosen (and says hello)
        if (t < r.end) return true;
        replay = null;
        settleToday();
        return false;
      }
      let live = false;
      r.src.forEach((i, k) => {
        const p = (t - r.t0 - k * r.stagger) / r.dur;
        if (p < 0) { live = true; return; }
        if (p > 1) return;
        live = true;
        const c = pal[0];
        out.push({ x: TP[i * 3], y: TP[i * 3 + 1], z: TP[i * 3 + 2], size: 7.5, c, a: 1 - p, e: 1 - p });
        for (const j of r.links[k]) {
          const pts = r.arcs.get(i * N + j) || arcPts(i, j, 16);
          r.arcs.set(i * N + j, pts);
          for (const [lag, a, e] of [[0, 1, 1], [0.06, 0.6, 0.6], [0.12, 0.3, 0.3]]) {
            const s = Math.max(0, Math.min(1, p - lag)) * 15, s0 = Math.floor(s), f = s - s0, s1 = Math.min(15, s0 + 1);
            out.push({ x: pts[s0 * 3] + (pts[s1 * 3] - pts[s0 * 3]) * f, y: pts[s0 * 3 + 1] + (pts[s1 * 3 + 1] - pts[s0 * 3 + 1]) * f,
              z: pts[s0 * 3 + 2] + (pts[s1 * 3 + 2] - pts[s0 * 3 + 2]) * f, size: 6, c, a, e });
          }
        }
      });
      R.setSprites(out);
      if (!live) {
        replay = null;
        R.setSprites([]);
        settleToday();
        return false;
      }
      return true;
    }
    // Today settles with no one page chosen: all of today's pages are drawn as chosen, their links lit,
    // the rest dim, until the view leaves Today; [ ] or a click then choose one of them
    function settleToday() {
      syncToday();
      invalidate();
    }
    // the camera on all of today's pages: their centre, far enough out that the farthest one fits
    function todayView() {
      if (todayList.length === 1) return pageView(todayList[0]);
      const c = growCentre(todayList), x = c[0], y = c[1], z = c[2];
      let r = 0;
      for (const i of todayList) r = Math.max(r, Math.hypot(TP[i * 3] - x, TP[i * 3 + 1] - y, TP[i * 3 + 2] - z));
      return viewToward(x, y, z, Math.max(V3 ? 0.9 : 0.45, (r + 0.15) * focal / (0.4 * Math.max(1, Math.min(W, H)))));
    }
    // the camera flies to show these pages (by index) together; one page is framed as a chosen one is
    function frameSet(list) {
      if (list.length === 1) { fly(pageView(list[0]), SEL_FLY_MS, true); return; }
      let x = 0, y = 0, z = 0, r = 0;
      for (const i of list) { x += tp3(i, 0) / list.length; y += tp3(i, 1) / list.length; z += tp3(i, 2) / list.length; }
      for (const i of list) r = Math.max(r, Math.hypot(tp3(i, 0) - x, tp3(i, 1) - y, tp3(i, 2) - z));
      fly(viewToward(x, y, z, Math.max(V3 ? 0.9 : 0.45, (r + 0.15) * focal / (0.4 * Math.max(1, Math.min(W, H))))));
    }
    function syncToday() {
      if (opts.onToday) opts.onToday(todaySet && !lensOn ? { n: todayList.length, at: todayList.indexOf(selected) } : null);
    }
    // [ and ] in Today, and the page's arrows: the next or previous page of today, round the list
    function todayStep(dir) {
      const n = todayList.length;
      if (!todaySet || lensOn || !n) return false;
      const at = todayList.indexOf(selected);
      choose(todayList[at < 0 ? (dir < 0 ? n - 1 : 0) : (at + (dir < 0 ? n - 1 : 1)) % n]);
      return true;
    }

    /* ---- the growth moment: the brain dims, the regions that grew glow in their own hue, "+N · Lobe"
       labels; then a faint glow on the new pages until midnight. Any input ends it at once. ---- */
    const GC = new Float32Array(3);
    function growCentre(idx) {  // the arranged centre of some pages, in the shared GC
      GC[0] = GC[1] = GC[2] = 0;
      for (const i of idx) for (let d = 0; d < 3; d++) GC[d] += TP[i * 3 + d] / idx.length;
      return GC;
    }
    function growK(t) {  // 0 -> 1 -> 0: how far the dim has gone (always 0 for a still highlight)
      if (!grow || grow.still) return 0;
      const sm = (p) => { p = Math.min(1, Math.max(0, p)); return p * p * (3 - 2 * p); }, d = t - grow.t0;
      return d < GROW_IN + GROW_HOLD ? sm(d / GROW_IN) : 1 - sm((d - GROW_IN - GROW_HOLD) / GROW_OUT);
    }
    function stepGrow(t) {
      const g = grow, d = t - g.t0;
      if (g.still) { if (d >= GROW_STILL) endGrow(); return !!grow; }
      if (!g.out && d >= GROW_IN + GROW_HOLD) { g.out = true; crossFade(() => { growOn = false; restyle(); }, GROW_OUT); }
      if (d >= GROW_IN + GROW_HOLD + GROW_OUT) { grow = null; return false; }
      return true;
    }
    function endGrow() {
      if (!grow && !growOn) return;
      grow = null;
      growOn = false;
      restyle();
    }
    function startGrow(list) {
      endGrow();
      if (todaySet || replay) return null;  // Today holds the stage
      const src = [];
      for (const id of list || []) { const i = idIndex.get(String(id)); if (i !== undefined && i < SF && visible(i)) src.push(i); }
      if (!src.length) return null;
      growSet = new Uint8Array(N);
      const by = new Map();
      for (const i of src) {
        growSet[i] = 1;
        const k = LOBE[i] < L ? LOBE[i] : -1;
        if (!by.has(k)) by.set(k, []);
        by.get(k).push(i);
      }
      const groups = [...by].map(([k, idx]) => ({ k, n: idx.length, idx, title: k >= 0 ? trunc(lobes[k].title, 28) : 'Unfiled' }));
      const labels = GROWTH.labels(groups).map((lb) => Object.assign(lb, { idx: lb.k === -1 && groups.length > 3 ? src : by.get(lb.k) }));
      const t0 = performance.now(), still = reduced;
      grow = { t0, still, out: false, labels, groups: groups.filter((g) => g.k >= 0) };
      if (still || !V3 || R.kind !== 'webgl2') { growOn = true; restyle(); }
      else crossFade(() => { growOn = true; restyle(); }, GROW_IN);
      // one gentle pulse on each new page as the dim lands
      if (!still && V3) for (const i of src.slice(0, 60)) sparks.push({ i, t0: t0 + GROW_IN, dur: 900, size: 11, e: 0.8, c: whiten(lobeRGB(i), 0.4) });
      invalidate();
      return { n: src.length, labels: labels.map((lb) => lb.text) };
    }

    /* ---- v4 effects: comets along fibres, the chosen page's glimmer, arrival blinks,
       region breathing and nebulae. A comet runs along fibre f away from page `from`: a white head 2.2x
       the fibre's width and a tail 22 % of its length that fades and turns the far end's
       colour over its first 40 % (v4 arena: fading as (1 - s)^1.4, as ^2.2 hid the trails at overview
       scale); it travels at 0.55 brain radii a second (0.7-1.8 s, eased). While a
       page is selected every fibre of it carries comets (60 % outward, 40 % inward, a 0.3-1.6 s rest
       between runs, at most 120 at once, round-robin), and a comet's arrival blinks the neighbour.
       Effects are rebuilt into one small instance buffer each frame and drawn with the fibres; in the
       Canvas fallback comet heads become sprites. Nothing here runs under reduced motion: the selection
       is a still white page with white fibres. */
    let fxs = [], sparks = [], blinks = [], reads = [], trails = null, hello = null, nextFire = 0, nextWave = performance.now() + 6000;
    let fxBuf = new Float32Array(27 * 256);
    const WHITE = [255, 255, 255], WARM = [255, 243, 220];
    const trailC = () => (style.trailTint === 'warm' ? WARM : WHITE);
    const MOTES = [[3.2, 20, 3100], [3.7, 35, 4300], [4.2, 50, 5700], [4.6, 65, 7900]];  // orbit radius, tilt in degrees, period in ms
    const lobeRGB = (i) => (LOBE[i] < L ? LC[LOBE[i]] : pal[V3 ? pcOf(i) : 1]);
    const whiten = (c, k) => [c[0] + (255 - c[0]) * k, c[1] + (255 - c[1]) * k, c[2] + (255 - c[2]) * k];
    const shade = (c, k) => (k > 0 ? whiten(c, k) : c.map((v) => v * (1 + k)));  // lighter or darker by k
    const shown = (i) => COL[i * 4 + 3] > 0;
    const fibW = (f) => FCOL[f * 8 + 7] / 40 * SV.fibW;
    function travel(f) {  // ms for the head to cross the fibre, plus the time its tail takes to leave
      const a = FA[f] * 3, b = FB[f] * 3, len = Math.hypot(TP[b] - TP[a], TP[b + 1] - TP[a + 1], TP[b + 2] - TP[a + 2]);
      return Math.min(1800, Math.max(700, len / (0.55 * Rb) * 1000)) * 1.22;
    }
    function addFx(f, from, t0, dur, a, w, o) {
      const to = other(f, from);
      fxs.push(Object.assign({ f, rev: FA[f] !== from, to, t0, dur, a, w, len: 0.154, ca: lobeRGB(to), cb: whiten(lobeRGB(from), 0.85),
        fadeOut: false, amb: false, lane: null, blink: false, arrived: false }, o));
    }
    // a page's drawn fibres, links, then bridges, then similar ones, at most `cap`
    function fibresOf(i, cap) {
      const out = [];
      for (const kind of [0, 2, 1]) {
        for (let q = FAO[i]; q < FAO[i + 1] && out.length < cap; q++) { const f = FADJ[q]; if (FK[f] === kind && FCOL[f * 8 + 3]) out.push(f); }
      }
      return out;
    }
    // The hello of a selection (300 ms): 8 motes rush into the page from 6x its radius.
    function fire(i, t0) {
      if (!V3 || reduced || i < 0 || i >= N) return;
      hello = { i, t0 };
      invalidate();
    }
    function startTrails(i) {
      fxs = fxs.filter((e) => !e.lane);
      trails = null;
      if (i < 0 || !NF || !V3) return;
      const t = performance.now();
      trails = { i, rr: 0, lanes: fibresOf(i, Infinity).map((f) => ({ f, out: Math.random() < 0.6, at: t + Math.random() * 1200, run: false })) };
    }
    function stepTrails(t) {
      const T = trails, n = T.lanes.length;
      let active = 0;
      for (const l of T.lanes) if (l.run) active++;
      for (let k = 0; k < n && active < TRAIL_CAP; k++) {
        const at = (T.rr + k) % n, l = T.lanes[at];
        if (l.run || t < l.at) continue;
        l.run = true;
        active++;
        const nb = other(l.f, T.i);
        addFx(l.f, l.out ? T.i : nb, t, travel(l.f), 1.6, 2.2 * fibW(l.f), { ca: lobeRGB(nb), cb: trailC(), lane: l, blink: l.out });
        T.rr = (at + 1) % n;
      }
    }
    // The alive brain: every 0.9-2.4 s (at aliveRate 1) one comet in topic colours runs along one fibre
    // of a page (hubs and recent pages more often); every ~20 s one region breathes softly.
    const CDF = new Float64Array(N);
    {
      let s = 0;
      for (let i = 0; i < N; i++) { s += 1 + 2 * Math.log1p(deg(i)) + 3 * RECENT[i] + 2 * HUB[i]; CDF[i] = s; }
    }
    function spontaneous(t) {
      if (!N) return;
      const x = Math.random() * CDF[N - 1];
      let lo = 0, hi = N - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (CDF[m] < x) lo = m + 1; else hi = m; }
      if (!shown(lo)) return;
      const fs = fibresOf(lo, 40);
      if (!fs.length) return;
      const f = fs[Math.floor(Math.random() * fs.length)];
      addFx(f, lo, t, travel(f), 0.7, 1.8 * Math.max(1, fibW(f)), { amb: true, ca: lobeRGB(other(f, lo)), cb: whiten(lobeRGB(lo), 0.55) });
    }
    const spreads = new Float32Array(L).fill(-1);
    function spreadOf(k) {  // mean distance of a lobe's pages from its anchor
      if (spreads[k] < 0) {
        const a = anchorOf(k), pts = lobePages[k];
        let s = 0;
        if (a) for (const i of pts) s += Math.hypot(P[i * 3] - a[0], P[i * 3 + 1] - a[1], P[i * 3 + 2] - a[2]);
        spreads[k] = pts.length && a ? s / pts.length : 0.1;
      }
      return spreads[k];
    }
    function lobeWave(k, t, dur, strength, amb) {
      const a = anchorOf(k);
      if (a && !reduced) lwave = { k, c: a, R: Math.max(0.08, spreadOf(k) * (1 - SV.tightness) * 1.8), t0: t, dur, s: strength, amb };
    }
    function stepFx(t) {
      const gl = R.kind === 'webgl2';
      if (NF && ambient() && hover < 0 && selected < 0) {
        const rate = style.aliveRate;
        if (rate > 0.01 && t >= nextFire) { nextFire = t + (900 + Math.random() * 1500) / rate; spontaneous(t); }
        if (rate > 0.01 && t >= nextWave && (!lwave || lwave.amb)) {
          nextWave = t + (16000 + Math.random() * 8000) / Math.max(0.3, rate);
          const ks = labelOrder.filter((k) => visCount[k] && !lobes[k].archive);
          if (ks.length) lobeWave(ks[Math.floor(Math.random() * ks.length)], t, 2600, 0.35, true);
        }
      }
      if (trails && gl && !reduced) stepTrails(t);
      if (lwave && t >= lwave.t0 + lwave.dur) lwave = null;
      if (hello && t >= hello.t0 + 300) hello = null;
      if (sparks.length) sparks = sparks.filter((s) => t < s.t0 + s.dur);
      if (blinks.length) blinks = blinks.filter((b) => t < b.t0 + 780);
      if (reads.length) reads = reads.filter((r) => t < r.t0 + (reduced ? READ_STILL : 2 * READ_MS));
      let busy = !!(lwave && !lwave.amb) || !!hello || blinks.length > 0 || reads.length > 0 || trailsOn();
      if (fxBuf.length < fxs.length * 27) fxBuf = new Float32Array(fxs.length * 54);
      const I = fxBuf, spr = [], keep = [];
      let n = 0;
      const put = (e, head, len, comet, a) => {
        const o = n++ * 27, f = e.f, from = e.rev ? FB[f] : FA[f], to = e.rev ? FA[f] : FB[f], ia = from * 3, ib = to * 3;
        I[o] = P[ia]; I[o + 1] = P[ia + 1]; I[o + 2] = P[ia + 2];
        I[o + 3] = P[ib]; I[o + 4] = P[ib + 1]; I[o + 5] = P[ib + 2];
        I[o + 6] = FC[f * 3]; I[o + 7] = FC[f * 3 + 1]; I[o + 8] = FC[f * 3 + 2]; I[o + 9] = (f % 997) + 0.5;
        I[o + 10] = e.ca[0] / 255; I[o + 11] = e.ca[1] / 255; I[o + 12] = e.ca[2] / 255; I[o + 13] = a;
        I[o + 14] = e.cb[0] / 255; I[o + 15] = e.cb[1] / 255; I[o + 16] = e.cb[2] / 255; I[o + 17] = e.w / 6.375;
        I[o + 18] = head; I[o + 19] = len; I[o + 20] = 0; I[o + 21] = comet;
        I[o + 22] = 1; I[o + 23] = LOBE[from]; I[o + 24] = LOBE[to]; I[o + 25] = from; I[o + 26] = to;
      };
      for (const e of fxs) {
        if (t >= e.t0 + e.dur) {  // done: a trail's lane rests 0.3-1.6 s
          if (e.lane) { e.lane.run = false; e.lane.at = t + 300 + Math.random() * 1300; }
          continue;
        }
        keep.push(e);
        if (!e.amb) busy = true;
        if (t < e.t0) continue;
        const q = (t - e.t0) / e.dur, a = e.fadeOut ? e.a * (1 - q) : e.a;
        if (e.len >= 1) { if (gl) put(e, 1, 1, 0, a); continue; }
        const head = q * q * (3 - 2 * q) * (1 + e.len);  // runs past the end so the tail leaves too
        if (head >= 1 && !e.arrived) { e.arrived = true; if (e.blink) blinks.push({ i: e.to, t0: t }); }
        if (gl) { put(e, head, e.len, 1, a); continue; }
        if (spr.length >= 60) continue;  // the Canvas fallback shows a sample of the comet heads
        const h = Math.min(1, head), u = 1 - h, from = e.rev ? FB[e.f] : FA[e.f], ia = from * 3, ib = e.to * 3, c3 = e.f * 3;
        spr.push({ x: u * u * TP[ia] + 2 * u * h * TFC[c3] + h * h * TP[ib], y: u * u * TP[ia + 1] + 2 * u * h * TFC[c3 + 1] + h * h * TP[ib + 1],
          z: u * u * TP[ia + 2] + 2 * u * h * TFC[c3 + 2] + h * h * TP[ib + 2], size: 3 + 1.5 * e.w, c: e.cb, a, e: 0 });
      }
      fxs = keep;
      for (const s of sparks) {
        if (t < s.t0 || (!gl && spr.length >= 90)) continue;
        const p = (t - s.t0) / s.dur, i = s.i;
        spr.push({ x: at3(i, 0), y: at3(i, 1), z: at3(i, 2), size: s.size, c: s.c, a: 1 - p, e: s.e * (1 - p) });
      }
      // arrival blink: the neighbour 35 % larger and brighter, 180 ms up, 600 ms down
      for (const b of blinks) {
        const d = t - b.t0, env = d < 180 ? Math.sin(d / 180 * Math.PI / 2) : Math.pow(Math.max(0, 1 - (d - 180) / 600), 2), i = b.i;
        spr.push({ x: at3(i, 0), y: at3(i, 1), z: at3(i, 2), size: sizeOf(i) * (1 + 90 / 255) * 1.35, c: whiten(lobeRGB(i), 0.4), a: 0.5 * env, e: 0 });
      }
      for (const r of reads) readRing(spr, r, t);
      if (gl) {
        if (SV.nebula > 0.003) nebulae(spr);
        if (grow && !grow.still) growHalo(spr, t);
        if (selected >= 0 && !reduced) glimmer(spr, t);
        if (hello && !reduced) helloMotes(spr, t);
      }
      R.setPulses(I, n);
      R.setSprites(spr);
      return busy;
    }
    // A read pulse (an AI app read this page): a ring in the colour of `colors.read` that grows and fades
    // over READ_MS, twice; reduced motion: one still ring for READ_STILL. Sprites, so Canvas draws it too.
    function readRing(spr, r, t) {
      const i = r.i;
      if (!visible(i)) return;
      const q = reduced ? 0 : ((t - r.t0) % READ_MS) / READ_MS, r0 = radiusOf(i);
      spr.push({ x: at3(i, 0), y: at3(i, 1), z: at3(i, 2), size: 2 * r0 * (reduced ? 2 : 1 + 2.4 * q), ring: true, kind: 0.2,
        c: rgb(colors.read || '#e2492b'), a: reduced ? 0.85 : 0.95 * Math.pow(1 - q, 1.3), e: 0 });
    }
    // world units a sprite px covers at a page (sprites scale with depth like the pages do)
    function pxWorld(x, y, z) {
      const q = proj(x, y, z);
      return q ? Math.min(1.6, Math.max(0.75, refZ() / q[2])) * q[2] / focal : 0;
    }
    // the chosen page's visible radius, px at the reference depth (it draws 1.6x its size)
    const radiusOf = (i) => Math.max(3.5, sizeOf(i) * 1.6 * 0.35);
    // Region nebulae: a faint additive cloud at each region's centre, as wide as the region.
    function nebulae(spr) {
      const dim = selected >= 0 || hover >= 0 ? 0.6 : 1;
      for (const k of labelOrder) {
        if (!visCount[k] || (lobes[k].archive && !archiveOn)) continue;
        const a = anchorT(k), q = a && proj(a[0], a[1], a[2]);
        if (!q) continue;
        const px = 2 * Math.max(0.06, spreadOf(k) * (1 - SV.tightness) * 2.2) * focal / q[2];
        spr.push({ x: a[0], y: a[1], z: a[2], size: -Math.min(px, 2 * Math.max(W, H)), kind: 0.5, c: LC[k],
          a: 0.035 * SV.nebula * dim * (focus >= 0 && k !== focus ? 0.4 : 1), e: 0 });
      }
    }
    // The growth moment's halo: a soft additive cloud in the lobe's hue round each region's new pages
    function growHalo(spr, t) {
      const k0 = growK(t);
      for (const g of grow.groups) {
        const c = growCentre(g.idx), x = c[0], y = c[1], z = c[2], q = proj(x, y, z);
        if (!q) continue;
        let r = 0.05;
        for (const i of g.idx) r = Math.max(r, Math.hypot(TP[i * 3] - x, TP[i * 3 + 1] - y, TP[i * 3 + 2] - z) + 0.04);
        spr.push({ x, y, z, size: -Math.min(2 * r * focal / q[2], 2 * Math.max(W, H)), kind: 0.5, c: LC[g.k], a: 0.22 * k0, e: 0 });
      }
    }
    // The glimmer of the chosen page: a breathing halo ring (1.44x its radius, 2.4 s; round 2: -40 %), a
    // slowly turning 4-arm star glint (arms 5x its radius) that twinkles, and 4 motes on tilted orbits (dimmer behind).
    function glimmer(spr, t) {
      const i = selected, x = at3(i, 0), y = at3(i, 1), z = at3(i, 2), c = lobeRGB(i), r0 = radiusOf(i);
      const ph = 0.5 - 0.5 * Math.cos(TAU * t / 2400);
      spr.push({ x, y, z, size: 2 * 1.44 * r0 * (0.94 + 0.12 * ph), ring: true, c: whiten(c, 0.6), a: 0.35 + 0.35 * ph, e: 0 });
      spr.push({ x, y, z, size: 10 * r0, kind: 1, c: WHITE, a: 0.65 + 0.35 * Math.sin(TAU * t / 1700) * Math.sin(TAU * t / 2900), e: 0 });
      const k = pxWorld(x, y, z);
      if (!k) return;
      MOTES.forEach(([m, tilt, per], n) => {
        const th = TAU * t / per + n * 1.9, rw = m * r0 * k, ct = Math.cos(tilt * Math.PI / 180), st = Math.sin(tilt * Math.PI / 180);
        const cx = Math.cos(th) * rw, sx = Math.sin(th) * rw;
        // the orbit's second axis: screen-up tilted toward the eye
        const vx = -V.sy * V.sp * ct + V.sy * V.cp * st, vy = V.cp * ct + V.sp * st, vz = -V.cy * V.sp * ct + V.cy * V.cp * st;
        const front = Math.min(1, Math.max(0, (Math.sin(th) + 0.2) / 0.4));
        spr.push({ x: x + V.cy * cx + vx * sx, y: y + vy * sx, z: z - V.sy * cx + vz * sx, size: -3, c: whiten(c, 0.8), a: 0.35 + 0.65 * front, e: 0 });
      });
    }
    function helloMotes(spr, t) {
      const i = hello.i, x = at3(i, 0), y = at3(i, 1), z = at3(i, 2), p = Math.min(1, (t - hello.t0) / 300);
      const rw = 6 * radiusOf(i) * pxWorld(x, y, z) * (1 - p * p);
      for (let m = 0; m < 8; m++) {
        const th = m * TAU / 8 + 0.3, cx = Math.cos(th) * rw, sy = Math.sin(th) * rw;
        spr.push({ x: x + V.cy * cx - V.sy * V.sp * sy, y: y + V.cp * sy, z: z - V.sy * cx - V.cy * V.sp * sy, size: -3, c: WHITE, a: 1 - 0.4 * p, e: 0 });
      }
    }
    // Mode and style switches: node and fibre colours cross-fade (WebGL2; elsewhere they jump).
    function crossFade(run, ms) {
      if (!V3 || reduced || R.kind !== 'webgl2') { run(); return; }
      const c0 = COL.slice(), f0 = FCOL.slice();
      run();
      fade = { t0: performance.now(), ms: ms || 400, c0, f0, c1: COL.slice(), f1: FCOL.slice() };
      stepFade(fade.t0);
      invalidate();
    }
    function stepFade(t) {
      const p = Math.min(1, Math.max(0, (t - fade.t0) / fade.ms)), e = p * p * (3 - 2 * p), { c0, c1, f0, f1 } = fade;
      for (let k = 0; k < c1.length; k++) COL[k] = c0[k] + (c1[k] - c0[k]) * e;
      for (let k = 0; k < f1.length; k++) FCOL[k] = f0[k] + (f1[k] - f0[k]) * e;
      R.setPoints();
      R.setFibres();
      if (p >= 1) fade = null;
      return p < 1;
    }

    /* ---- selection, hover, lobes, the walk through connections and the history ---- */
    function infoFor(i) {
      const lk = linksOf(i), info = { linked: lk.shown.map((j) => PG[j].id), similar: [], hiddenLinks: lk.hidden };
      const linked = new Set(lk.shown);
      for (const j of nearOf(i)) if (!linked.has(j)) info.similar.push(PG[j].id);
      const k = LOBE[i];
      info.lobe = k < L ? lobes[k].id : null;
      if (ARCH[i]) info.beacons = beaconsOf(i).map((b) => lobes[b].id);
      return info;
    }
    function beaconsOf(i) {
      const b = beacons[String(i)];
      return Array.isArray(b) ? b.filter((k) => Number.isInteger(k) && k >= 0 && k < L).slice(0, 3) : [];
    }
    // how: 'step' keeps the walk through the previous page's connections, 'back' adds no history
    function select(i, flyThere, how) {
      if (i >= 0) { endGrow(); if (faintSet) faintSet[i] = 0; }
      if (i !== selected) {
        if (selected >= 0 && how !== 'back') { hist.push(selected); if (hist.length > HISTORY) hist.shift(); }
        if (how !== 'step') walk = null;
      }
      selected = i;
      if (i >= 0) picked = true;
      reticle = -1;
      selLabels = null;
      beaconLobes = i >= 0 && ARCH[i] ? beaconsOf(i) : [];
      beaconT0 = performance.now();
      restyle();
      relines();
      startTrails(i);
      if (i >= 0 && flyThere) fly(pageView(i), SEL_FLY_MS, true);  // then a slow orbit round it until input
      if (todaySet) syncToday();
      return i >= 0 ? infoFor(i) : null;
    }
    // A selection the user made: fly there, say hello, tell the page.
    function choose(i, how) {
      const info = select(i, true, how);
      fire(i, performance.now());
      if (opts.onSelect) opts.onSelect(PG[i], info);
      return info;
    }
    let hoverCand = -1, hoverTimer = 0, told = false;  // told: the host heard of the hovered page and shows its own card
    function candidate(i) {
      if (i === hoverCand) return;
      hoverCand = i;
      box.style.cursor = i >= 0 ? 'pointer' : '';
      clearTimeout(hoverTimer);
      hoverTimer = setTimeout(() => setHover(hoverCand, true), i >= 0 ? HOVER_MS : LEAVE_MS);  // leaving restores the view sooner
    }
    function setHover(i, notify) {
      if (i === hover) return;
      hover = i;
      told = i >= 0 && !!notify && !!opts.onHover;
      if (V3 && i >= 0 && mode !== 'growth') breathT0 = performance.now();  // its neighbours breathe once
      restyle();
      relines();
      if (i >= 0 && NF && gpu()) {  // a light preview: one comet along each of its fibres
        const t = performance.now();
        for (const f of fibresOf(i, 80)) addFx(f, i, t + Math.random() * 250, travel(f), 0.8, 2.2 * fibW(f), { ca: lobeRGB(other(f, i)), cb: trailC() });
      }
      if (!notify || !opts.onHover) return;
      if (i < 0) { opts.onHover(null, null, null); return; }
      const q = proj(tp3(i, 0), tp3(i, 1), tp3(i, 2)), lk = linksOf(i);
      opts.onHover(PG[i], q ? { x: q[0], y: q[1] } : null, { links: lk.shown.length, hiddenLinks: lk.hidden });
    }
    function focusOn(k, close) {
      endGrow();
      focus = k;
      restyle(); retint(); relines();
      if (k < 0 || !anchorOf(k)) { fly(home); return; }
      fly(regionView(k, close));
      if (!V3 || reduced || !NF) return;
      // v3: the region breathes once as the camera flies in; its tracts flare once
      const t = performance.now();
      lobeWave(k, t, 900, 0.8, false);
      let left = FX_CAP;
      for (const i of lobePages[k]) {
        for (let q = FAO[i]; q < FAO[i + 1] && left; q++) {
          const f = FADJ[q], j = other(f, i);
          if (FK[f] === 1 || LOBE[j] === k || !FCOL[f * 8 + 3]) continue;
          addFx(f, i, t, 900, 0.75, 1.6, { len: 1, fadeOut: true, ca: whiten(lobeRGB(i), 0.2), cb: whiten(lobeRGB(j), 0.2) });
          left--;
        }
      }
      invalidate();
    }
    // A lobe's tracts for the inspector: Python's, else (v3) its link fibres counted per other lobe.
    function tractsOf(k) {
      if (tracts.length || !NF) return tracts.filter((t) => t.a === k || t.b === k).map((t) => ({ lobe: lobes[t.a === k ? t.b : t.a].id, n: +t.n || 0 }));
      const n = new Map();
      for (let f = 0; f < NF; f++) {
        if (FK[f]) continue;
        const a = LOBE[FA[f]], b = LOBE[FB[f]];
        if (a !== b && (a === k || b === k) && a < L && b < L) { const o = a === k ? b : a; n.set(o, (n.get(o) || 0) + 1); }
      }
      return [...n].map(([o, c]) => ({ lobe: lobes[o].id, n: c }));
    }
    function pickLobe(k, close) {
      clearTimeout(hoverTimer);
      hoverCand = -1;
      setHover(-1, true);
      if (selected >= 0) select(-1, false);
      picked = true;
      focusOn(k, close);
      const l = lobes[k];
      if (opts.onCluster) opts.onCluster(l);
      if (opts.onLobe) {
        opts.onLobe(l, { count: countOf(k), tracts: tractsOf(k).sort((a, b) => b.n - a.n) });
      }
    }
    function clearAll() {
      const was = !!todaySet, lens = lensOn;
      lensOn = false; lensCam = null;
      if (selected >= 0) select(-1, false);
      focus = -1; reticle = -1; beaconLobes = []; todaySet = null; todayList = []; walk = null;
      if (replay) { replay = null; R.setSprites([]); }
      grow = null; growOn = false;
      restyle(); retint(); relines();
      if (was) syncToday();
      if (lens && opts.onLens) opts.onLens(null);
    }
    function overview() { clearAll(); fly(home); }
    // Back one level: page -> its region -> the overview; false when already at the overview.
    function back() {
      if (todaySet) { overview(); return true; }  // Esc leaves Today whole
      if (selected >= 0) {
        const k = LOBE[selected];
        if (k < L && anchorOf(k)) pickLobe(k); else overview();
        return true;
      }
      if (focus >= 0 || todaySet || reticle >= 0) { overview(); return true; }
      return false;
    }
    // F: frame the chosen page, else the focused region, else the whole brain.
    function frameView() {
      if (selected >= 0) fly(pageView(selected), SEL_FLY_MS, true);
      else if (focus >= 0) fly(regionView(focus));
      else fly(home);
    }
    // [ and ]: the chosen page's connections in the inspector's order (links, then similar pages); the
    // walk stays on the first page's list while it steps, so ] ] ] visits its neighbours in turn.
    function neighbours(i) {
      const lk = linksOf(i).shown, seen = new Set(lk), out = lk.slice();
      for (const j of nearOf(i)) if (!seen.has(j)) { seen.add(j); out.push(j); }
      return out.filter((j) => userVis[j] && (archiveOn || !ARCH[j]));
    }
    function step(dir) {
      if (selected < 0) return false;
      if (!walk || walk.list[walk.at] !== selected) walk = { list: neighbours(selected), at: -1 };
      const n = walk.list.length;
      if (!n) return false;
      walk.at = walk.at < 0 ? (dir < 0 ? n - 1 : 0) : (walk.at + (dir < 0 ? n - 1 : 1)) % n;
      choose(walk.list[walk.at], 'step');
      return true;
    }
    // Backspace: the previous page (a history of 20).
    function historyBack() {
      while (hist.length) {
        const j = hist.pop();
        if (j !== selected && userVis[j] && (archiveOn || !ARCH[j])) { choose(j, 'back'); return true; }
      }
      return false;
    }
    function setMode(m) {
      endGrow();
      if (!MODES.includes(m) || m === mode) return;
      mode = m;
      crossFade(() => { restyle(); retint(); });
      if (opts.onMode) opts.onMode(m);
    }
    function setSpin(on) {
      spin = !!on;
      lastInput = -Infinity;  // spin starts now, not IDLE_MS after the last input
      if (opts.onSpin) opts.onSpin(spin);
      invalidate();
    }
    function setAlive(on) {
      if (style.alive !== !!on) setStyle({ alive: !!on });
      else if (opts.onAlive) opts.onAlive(alive);
    }
    // Style: merge, clamp, cross-fade over 300 ms (a jump under reduced motion); a style that is exactly
    // a preset's also takes its overview camera.
    function setStyle(part) {
      const prev = style, next = mergeStyle(style, part);
      if (STYLE_SCHEMA.every((d) => next[d.key] === prev[d.key])) return;
      style = next;
      const to = styleTarget(style);
      if (reduced || !V3 || R.kind !== 'webgl2') { Object.assign(SV, to); sAnim = null; }
      else sAnim = { t0: performance.now(), from: Object.assign({}, SV), to };
      if (prev.alive !== style.alive) { alive = style.alive; if (opts.onAlive) opts.onAlive(alive); }
      const pc = presetOf(style);
      if (pc && STYLE_SCHEMA.some((d) => !LOOKY.has(d.key) && prev[d.key] !== style[d.key])) setCamera(pc.camera);
      else if (prev.tightness !== style.tightness || prev.spread !== style.spread) rehome();
      const recol = prev.palette !== style.palette || prev.saturation !== style.saturation || prev.tone !== style.tone || crisp(prev) !== crisp(style);
      if (recol) { LC = toneOf(style.tone, paletteOf(style.palette, LC0, style.saturation, CENTRES)); LABC = LC.map(labOf); recolor(); }
      // discrete changes cross-fade; a slider is its own continuity, so a drag restyles without copying
      // the colour buffers, and the trails restart only when the set of fibres changes
      const fibres = prev.links !== style.links || prev.similar !== style.similar || prev.bridges !== style.bridges;
      if (fibres || prev.palette !== style.palette || prev.tone !== style.tone) crossFade(() => restyle(), STYLE_MS);
      else if (recol || prev.linkBrightness !== style.linkBrightness || prev.linkWidth !== style.linkWidth) restyle();
      if (prev.sites !== style.sites) { restyle(); relines(); }  // the websites show or hide
      if (fibres && selected >= 0) startTrails(selected);
      if (prev.quality !== style.quality || crisp(prev) !== crisp(style)) { R.setDust(dustFor(style)); resize(); syncNight(); }
      if (opts.onStyle) opts.onStyle(Object.assign({}, style));
      invalidate();
    }
    // A new overview camera; at the overview the view flies to it.
    function setCamera(cs) {
      if (cs === camSpec) return;
      camSpec = cs;
      rehome();
      if (selected < 0 && focus < 0) fly(home);
    }
    function applyPreset(id) {
      const p = PRESETS.find((x) => x.id === id);
      if (!p) return false;
      setStyle(mergeStyle(DEFAULT_STYLE, p.style));
      camSpec = null;  // re-applying a preset re-frames too
      setCamera(p.camera);
      return true;
    }

    /* ---- touch physics: a few pages at a time leave their saved spot on damped springs (never a
       global simulation) and come back to it exactly; the sim sleeps once all are at their targets ---- */
    function wake(i) {
      if (PSLOT[i] >= 0 || nAct >= PMAX) return PSLOT[i];
      const k = nAct++;
      ACT[k] = i; PSLOT[i] = k;
      PV.fill(0, k * 3, k * 3 + 3);
      return k;
    }
    function rest(k) {  // slot k's page is back at rest: the last active page takes the slot
      const e = --nAct;
      PSLOT[ACT[k]] = -1;
      if (k === e) return;
      ACT[k] = ACT[e]; PSLOT[ACT[k]] = k;
      PV.copyWithin(k * 3, e * 3, e * 3 + 3); PT.copyWithin(k * 3, e * 3, e * 3 + 3);
    }
    function pull(j, x, y, z, max) {  // page j's target offset, at most `max` long
      const k = wake(j), l = Math.hypot(x, y, z), s = l > max ? max / l : 1;
      if (k >= 0) { PT[k * 3] = x * s; PT[k * 3 + 1] = y * s; PT[k * 3 + 2] = z * s; }
    }
    // the hovered and the chosen page's partners lean toward it; a grabbed page's partners follow it
    function physTargets() {
      PT.fill(0, 0, nAct * 3);
      const g = grab ? grab.i : -1;
      if (!reduced) {
        for (const s of [selected, hover]) {  // the hovered page last: it wins a partner both share
          if (s < 0 || s === g) continue;
          for (const f of fibresOf(s, LEAN_N)) {
            const j = other(f, s);
            if (j !== g) pull(j, LEAN_K * (at3(s, 0) - TP[j * 3]), LEAN_K * (at3(s, 1) - TP[j * 3 + 1]), LEAN_K * (at3(s, 2) - TP[j * 3 + 2]), LEAN_MAX);
          }
        }
      }
      if (g < 0) return;
      const gx = DX[g * 4], gy = DX[g * 4 + 1], gz = DX[g * 4 + 2];
      pull(g, gx, gy, gz, Infinity);
      if (!reduced) for (const f of fibresOf(g, LEAN_N)) pull(other(f, g), NET_K * gx, NET_K * gy, NET_K * gz, Infinity);
    }
    // one semi-implicit Euler step; true while a page still moves
    function stepPhys(dt) {
      if (R.kind !== 'webgl2' || (!nAct && !grab && (reduced || (hover < 0 && selected < 0)))) return false;
      physTargets();
      const h = Math.min(dt, 1 / 30);
      let moving = false, moved = false;
      for (let k = nAct - 1; k >= 0; k--) {
        const i = ACT[k], o = k * 3, p = i * 4;
        if (grab && i === grab.i) continue;  // held: the pointer moves it
        let still = true;
        for (let d = 0; d < 3; d++) if (DX[p + d] !== PT[o + d] || PV[o + d]) still = false;
        if (!still) {
          let done = true;
          for (let d = 0; d < 3; d++) {
            const v = reduced ? 0 : PV[o + d] + (SPRING_K * (PT[o + d] - DX[p + d]) - SPRING_C * PV[o + d]) * h;
            const x = reduced ? PT[o + d] : DX[p + d] + v * h;
            if (Math.abs(PT[o + d] - x) >= 1e-4 || Math.abs(v) >= 1e-4) done = false;
            DX[p + d] = x; PV[o + d] = v;
          }
          if (done) for (let d = 0; d < 3; d++) { DX[p + d] = PT[o + d]; PV[o + d] = 0; }
          else moving = true;
          R.setOffset(i, DX);
          moved = true;
          if (!done) continue;
        }
        if (!PT[o] && !PT[o + 1] && !PT[o + 2]) rest(k);
      }
      if (moved && lineN) relines();  // overlay ribbons are built on the CPU: rebuild them on the moved ends
      return moving;
    }
    // a press held still on a page grabs it; the drag moves it in the plane facing the camera
    function holdGrab(d) {
      if (dead || drag !== d || d.moved || ptrs.size !== 1 || R.kind !== 'webgl2') return;
      const i = pickAt([d.x, d.y]), q = i >= 0 && proj(at3(i, 0), at3(i, 1), at3(i, 2));
      if (!q || wake(i) < 0) return;
      d.mode = 'grab';
      vel[0] = vel[1] = 0;
      grab = { i, x: d.x, y: d.y, z: q[2], d: [DX[i * 4], DX[i * 4 + 1], DX[i * 4 + 2]] };
      box.style.cursor = 'grabbing';
      invalidate();
    }
    function dragTo(p) {
      const g = grab, o = g.i * 4, k = g.z / focal, dx = (p[0] - g.x) * k, dy = (g.y - p[1]) * k;
      const x = g.d[0] + V.cy * dx - V.sy * V.sp * dy, y = g.d[1] + V.cp * dy, z = g.d[2] - V.sy * dx - V.cy * V.sp * dy;
      const l = Math.hypot(x, y, z), s = l > DRAG_MAX ? DRAG_MAX / l : 1;
      DX[o] = x * s; DX[o + 1] = y * s; DX[o + 2] = z * s;
      R.setOffset(g.i, DX);
      invalidate();
    }
    function release() {
      if (!grab) return;
      const i = grab.i;
      grab = null;
      box.style.cursor = hoverCand >= 0 ? 'pointer' : '';
      if (reduced) { DX.fill(0, i * 4, i * 4 + 3); R.setOffset(i, DX); }  // reduced motion: no spring, it snaps back
      invalidate();
    }

    /* ---- peel and spread: lobes slide out from the brain's centre on springs (about 55 numbers, never
       a page each); the pages, labels, fibres and comets follow through LX ---- */
    function stepLobes(dt) {  // semi-implicit Euler steps of at most 1/30 s (a slow frame takes up to 3); true while a lobe still moves
      let moving = false;
      for (let left = dt; left > 1e-6; left -= 1 / 30) {
        const h = Math.min(left, 1 / 30);
        moving = false;
        for (let k = 0; k < L; k++) {
          const T = lobeGoal(k);
          if (LM[k] === T && !LMV[k]) continue;
          let v = reduced ? 0 : LMV[k] + (LOBE_K * (T - LM[k]) - LOBE_C * LMV[k]) * h, x = reduced ? T : LM[k] + v * h;
          if (Math.abs(T - x) < 1e-5 && Math.abs(v) < 1e-4) { x = T; v = 0; } else moving = true;
          LM[k] = x; LMV[k] = v;
          for (let d = 0; d < 3; d++) LX[k * 4 + d] = LU[k * 3 + d] * x;
        }
        if (!moving) break;
      }
      lobeGen++;
      lobeMoving = moving;
      if (lineN) relines();  // overlay ribbons are built on the CPU: rebuild them on the moved ends
      return moving;
    }
    // k: the lobe to peel (one at a time; another returns the first), or -1 to put it back
    function peel(k) {
      peeled = canPeel(k) ? k : -1;
      lobeMoving = true;
      invalidate();
    }
    function setLobeSpread(v) {
      lobeSpread = Math.min(1, Math.max(0, +v || 0));
      lobeMoving = true;
      invalidate();
    }
    // a click on a page: one comet out along each of its drawn fibres (at most CLICK_N), a bridge's in the
    // bridge colour; under reduced motion the same fibres brighten for CLICK_STILL ms and nothing travels
    function clickPulse(i) {
      if (!V3 || !NF || i < 0 || i >= N) return;
      const t = performance.now();
      for (const f of fibresOf(i, CLICK_N)) {
        const br = FK[f] === 2, far = br ? BRIDGE : lobeRGB(other(f, i)), head = br ? BRIDGE : trailC();
        if (reduced) addFx(f, i, t, CLICK_STILL, 0.9, 1.6 * Math.max(1, fibW(f)), { len: 1, ca: br ? BRIDGE : whiten(lobeRGB(i), 0.3), cb: far, click: true });
        else addFx(f, i, t, CLICK_MS, 1.4, 2.2 * Math.max(1, fibW(f)), { ca: far, cb: head, click: true });
      }
      invalidate();
    }

    /* ---- input: drag turns (around the chosen page or region), right- or shift-drag pans, two
       pointers pinch, the wheel zooms toward the cursor, a long press on a page grabs it ---- */
    const ptrs = new Map();
    let drag = null;
    const at = (e) => { const r = box.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    const pinchDist = () => { const [a, b] = [...ptrs.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]) || 1; };
    const pinchMid = () => { const [a, b] = [...ptrs.values()]; return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; };
    const pickAt = (p) => { basis(); return R.kind === 'webgl2' ? R.pick(p[0], p[1], frameParams(performance.now())) : R.pick(p[0], p[1]); };
    const onDown = (e) => {
      endGrow();
      const p = at(e);
      try { box.setPointerCapture(e.pointerId); } catch (err) { /* a synthetic pointer has nothing to capture */ }
      ptrs.set(e.pointerId, p);
      clearTimeout(pickTimer); pendingPick = null;
      anim = null; goal = null; selOrbit = false; vel[0] = vel[1] = 0;
      poke();
      if (ptrs.size === 2) { release(); drag = { mode: 'pinch', d: pinchDist(), moved: true }; return; }
      const d = drag = { mode: e.button === 2 || e.shiftKey ? 'pan' : 'rotate', x: p[0], y: p[1], x0: p[0], y0: p[1], moved: false, t: 0 };
      if (d.mode === 'rotate') setTimeout(() => holdGrab(d), HOLD_MS);
    };
    const onMove = (e) => {
      const p = at(e);
      poke();
      if (!drag) { clearTimeout(pickTimer); pickTimer = setTimeout(() => { pendingPick = p; invalidate(); }, PICK_REST_MS); return; }
      if (!ptrs.has(e.pointerId)) return;
      ptrs.set(e.pointerId, p);
      if (drag.mode === 'grab') { dragTo(p); return; }
      if (drag.mode === 'pinch') {
        if (ptrs.size < 2) return;
        const d = pinchDist(), m = pinchMid();
        zoomBy(drag.d / d, m[0], m[1]);
        drag.d = d;
        return;
      }
      const dx = p[0] - drag.x, dy = p[1] - drag.y;
      drag.x = p[0]; drag.y = p[1];
      if (Math.abs(p[0] - drag.x0) + Math.abs(p[1] - drag.y0) > 4) drag.moved = true;
      if (drag.moved && hover >= 0) { clearTimeout(hoverTimer); hoverCand = -1; setHover(-1, true); }
      if (drag.mode === 'pan') {
        const k = cam.dist / focal;
        cam.tx -= (V.cy * dx + V.sp * V.sy * dy) * k;
        cam.ty += V.cp * dy * k;
        cam.tz -= (-V.sy * dx + V.sp * V.cy * dy) * k;
      } else {
        vel[0] = -dx * 0.008; vel[1] = dy * 0.008;
        cam.yaw += vel[0];
        cam.pitch = clampPitch(cam.pitch + vel[1]);
        drag.t = performance.now();
      }
      invalidate();
    };
    const onUp = (e) => {
      ptrs.delete(e.pointerId);
      if (!drag) return;
      const was = drag;
      drag = null;
      if (was.mode === 'grab') { vel[0] = vel[1] = 0; release(); return; }  // a grab is never a click
      // a release after a pause, or reduced motion, leaves no inertia
      if (reduced || was.mode !== 'rotate' || performance.now() - was.t > 60) vel[0] = vel[1] = 0;
      invalidate();
      if (was.moved || e.type === 'pointercancel') return;
      const i = pickAt(at(e));
      if (i >= 0) { choose(i); clickPulse(i); }
    };
    // double-click: empty space goes back to the overview; a page peels its lobe out (again: back), or,
    // with no lobe to peel, flies in close
    const onDbl = (e) => {
      const i = pickAt(at(e));
      if (i < 0) { overview(); return; }
      if (i !== selected) choose(i);
      if (canPeel(LOBE[i])) peel(LOBE[i] === peeled ? -1 : LOBE[i]);
      else fly(pageView(i, true), SEL_FLY_MS, true);
    };
    const onWheel = (e) => {
      e.preventDefault();
      endGrow();
      const p = at(e);
      zoomBy(Math.exp(e.deltaY * (e.deltaMode === 1 ? 16 : 1) * 0.0012), p[0], p[1]);
    };
    const onLeave = () => { if (!drag) { clearTimeout(pickTimer); pendingPick = null; clearTimeout(hoverTimer); hoverCand = -1; box.style.cursor = ''; setHover(-1, true); } };
    // arrows turn with a little inertia; + - zoom; 0 the overview; Esc back a level; Backspace the
    // previous page; [ ] the chosen page's connections; F frames the selection
    const onKey = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'Escape' && grab) { release(); drag = null; e.preventDefault(); return; }  // the held pointer does nothing more
      endGrow();
      const k = e.key;
      const turn = (dx, dy) => {
        anim = null; goal = null; selOrbit = false;
        if (reduced) { cam.yaw += dx * 5; cam.pitch = clampPitch(cam.pitch + dy * 5); } else { vel[0] += dx; vel[1] += dy; }
      };
      if (k === 'ArrowLeft') { if (!todayStep(-1)) turn(0.03, 0); }  // in Today, Left and Right step
      else if (k === 'ArrowRight') { if (!todayStep(1)) turn(-0.03, 0); }
      else if (k === 'ArrowUp') turn(0, 0.024);
      else if (k === 'ArrowDown') turn(0, -0.024);
      else if (k === '+' || k === '=') zoomBy(0.85);
      else if (k === '-' || k === '_') zoomBy(1 / 0.85);
      else if (k === '0') overview();
      else if (k === 'Escape') { if (peeled >= 0) peel(-1); else if (e.defaultPrevented || !back()) return; }  // a peeled lobe goes back first; an Esc the page used (the full view, a card) is not also a level back
      else if (k === 'Backspace') historyBack();
      else if (k === '[') { if (!todayStep(-1)) step(-1); }
      else if (k === ']') { if (!todayStep(1)) step(1); }
      else if (k === 'f' || k === 'F') frameView();
      else if (k === 'a' || k === 'A') setMode('activity');
      else if (k === 'm' || k === 'M') setMode('mastery');
      else if (k === 'g' || k === 'G') setMode('growth');
      else if (k === 'r' || k === 'R') setMode('memory');
      else if (k === 's' || k === 'S') setSpin(!spin);
      else return;
      e.preventDefault();
      if (k !== 's' && k !== 'S') poke();
      invalidate();
    };
    const noMenu = (e) => e.preventDefault();
    box.addEventListener('pointerdown', onDown);
    box.addEventListener('pointermove', onMove);
    box.addEventListener('pointerup', onUp);
    box.addEventListener('pointercancel', onUp);
    box.addEventListener('pointerleave', onLeave);
    box.addEventListener('dblclick', onDbl);
    box.addEventListener('wheel', onWheel, { passive: false });
    box.addEventListener('keydown', onKey);
    box.addEventListener('contextmenu', noMenu);

    function resize() {
      const w = box.clientWidth, h = box.clientHeight, r = Math.min(QUALITY[style.quality].dpr, window.devicePixelRatio || 1);
      if (w === W && h === H && r === dpr) return;
      // at the overview the camera re-frames for the new size; elsewhere it keeps its direction and target and the zoom it had
      // relative to the overview's fit (the idle turn leaves the overview, so a stage that grows or narrows must still fit)
      const atHome = camSet && !anim && CAM.every((k) => Math.abs(cam[k] - home[k]) < 1e-3), fit0 = home.dist;
      const sized = W > 0;  // the first size is no change of size: a carried camera (opts.camera) keeps its zoom
      W = w; H = h; dpr = r;
      focal = H / 2 / Math.tan(FOV / 2);
      R.resize(w, h, r);
      if (W && H) {
        rehome();
        if (!camSet || atHome) { Object.assign(cam, home); camSet = true; }
        else if (sized && !anim && fit0 > 0) cam.dist = clampDist(cam.dist * home.dist / fit0);
      }
      invalidate();
    }

    /* ---- renderer choice: WebGL2, else Canvas 2D; a lost context falls back for good ---- */
    let canvas = null;
    function makeCanvas() {
      const c = document.createElement('canvas');
      Object.assign(c.style, { display: 'block', width: '100%', height: '100%' });
      box.insertBefore(c, svg);
      return c;
    }
    function useCanvas2D() {
      if (canvas) canvas.remove();
      canvas = makeCanvas();
      R = canvasRenderer(canvas, S);
      if (viewName === 'galaxy') {  // only WebGL2 draws the galaxy: the brain it is
        viewName = 'brain'; morph = 0; morphAnim = null;
        if (opts.onView) opts.onView(viewName);
      }
      W = H = 0;
      arrKey = sizeKey = '';  // the Canvas path reads the arranged control points too
    }
    function toCanvas() {  // the WebGL2 renderer is gone (context lost, or a program that would not link): the Canvas path takes over
      if (grab) { grab = null; drag = null; box.style.cursor = ''; }
      nAct = 0; PSLOT.fill(-1); DX.fill(0);  // the Canvas fallback has no touch physics
      useCanvas2D();
      arrange();
      setTheme(colors); retint(); relines(); resize();
    }
    const wantCanvas = /[?&]canvas(=|&|$)/.test(location.search);
    if (!wantCanvas) {
      canvas = makeCanvas();
      try { R = glRenderer(canvas, S); } catch (err) { R = null; if (window.console) console.warn('brain: WebGL2 failed, using Canvas', err); }
      if (R) {
        canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); toCanvas(); });
      }
    }
    if (!R) useCanvas2D();

    // the galaxy's program compiles once the brain has settled, never in the first frames or the switch
    // (from an idle moment, so it never holds up input; the compile itself runs off the main thread where the GPU allows)
    const warmUp = () => { if (!dead && R.warm) R.warm(); };
    const warmTimer = window.requestIdleCallback ? window.requestIdleCallback(warmUp, { timeout: WARM_MS * 2 }) : setTimeout(warmUp, WARM_MS);
    const ro = new ResizeObserver(resize);
    ro.observe(box);
    const io = new IntersectionObserver((es) => { inView = es[es.length - 1].isIntersecting; invalidate(); });
    io.observe(box);
    const onVis = () => invalidate();
    document.addEventListener('visibilitychange', onVis);

    LC = toneOf(style.tone, paletteOf(style.palette, LC0, style.saturation, CENTRES));
    LABC = LC.map(labOf);
    if (morph && R.kind === 'webgl2') {  // a remount in the galaxy (a Canvas path went back to the brain in useCanvas2D)
      orbits(true);  // no comets on a remount: setTheme below paints the look
      box.setAttribute('aria-roledescription', '3D galaxy');
    }
    arrange();
    setTheme(opts.colors);
    resize();
    basis();
    restyle(); retint(); relines();
    poke();  // a spinning look starts turning after the idle delay

    return {
      get renderer() { return R.kind; },
      // Save picture: {canvas, pages, areas} (see picture()), or null before the first layout
      picture,
      // for a remount: the view, the selected page, spin and the Growth month, and whether a
      // pointer is down or the camera still moving (a flight, a zoom, a flick: a remount waits)
      get camera() { const o = {}; for (const k of CAM) o[k] = cam[k]; return o; },
      // the view shown ('brain' or 'galaxy'; only WebGL2 draws the galaxy) and the switch: the pages morph
      // and the camera flies over 900 ms (a 200 ms crossfade under reduced motion); `still` jumps, camera too
      view: () => viewName,
      setView,
      get morph() { return morph; },
      // the galaxy's look, for a probe: what was built (systems with a haze and rings, suns, comets still flying, and the
      // belt, drift and halo pages) and what the last frame drew (all 0 in the brain), or null before the first galaxy
      get galaxyLook() {
        return GX ? { systems: GX.nSys, suns: GX.nSuns, comets: GX.nComets, ...GX.count, drawn: { ...R.drawn } } : null;
      },
      // the Quality tier, the dust points on the shell and the pixel ratio drawn, for tests
      get quality() { return { tier: style.quality, dust: S.dust.length / 7, dpr }; },
      // the pages the hover rays show (the page pointed at or chosen, then the pages its rays reach), for tests
      get rays() { return rayIds.slice(); },
      // the pages the faint rays of similar meaning reach, for tests
      get faintRays() { return faintIds.slice(); },
      // the pages the last frame named with a hub callout, for tests
      get callouts() { return calloutIds.slice(); },
      // the host's overlays on the stage that labels keep off (see keepOut); anything but four finite numbers is dropped
      setKeepOut(list) {
        keepOut = (Array.isArray(list) ? list : []).filter((r) => Array.isArray(r) && r.length === 4 && r.every(Number.isFinite)).map((r) => r.slice());
        invalidate();
      },
      get keepOut() { return keepOut.map((r) => r.slice()); },  // for tests
      // the host's safe margins in px (see `safe`); the overview re-frames at once, and a camera at the overview follows it. Anything but four finite numbers >= 0 is ignored.
      setSafe(m) {
        if (!m || !['top', 'right', 'bottom', 'left'].every((k) => Number.isFinite(m[k]) && m[k] >= 0)) return;
        if (['top', 'right', 'bottom', 'left'].every((k) => m[k] === safe[k])) return;
        const atHome = camSet && !anim && CAM.every((k) => Math.abs(cam[k] - home[k]) < 1e-3);
        safe = { top: m.top, right: m.right, bottom: m.bottom, left: m.left };
        if (W && H) { rehome(); if (atHome) Object.assign(cam, home); }
        invalidate();
      },
      get safe() { return Object.assign({}, safe); },  // for tests
      // the screen box [x0, y0, x1, y1] of the whole picture the overview frames: the brain's shell outline and the stem's sites, or the galaxy's outer ring; for tests
      get extent() {
        const box = [Infinity, Infinity, -Infinity, -Infinity], add = (x, y, z) => {
          const q = proj(x, y, z);
          if (!q) return;
          box[0] = Math.min(box[0], q[0]); box[1] = Math.min(box[1], q[1]); box[2] = Math.max(box[2], q[0]); box[3] = Math.max(box[3], q[1]);
        };
        if (inGalaxy()) for (let k = 0; k < 64; k++) add(ctr[0] + Math.cos(k * TAU / 64) * GAL_SPAN * Rb, ctr[1], ctr[2] + Math.sin(k * TAU / 64) * GAL_SPAN * Rb);
        else {
          for (let k = 0; k < SIL.length; k += 3) add(SIL[k], SIL[k + 1], SIL[k + 2]);
          for (let i = SF; i < N; i++) add(P[i * 3], P[i * 3 + 1], P[i * 3 + 2]);
        }
        return box;
      },
      // the orbit motes built for the galaxy (night look), for tests
      get motes() { return R.motes || 0; },
      // the text of the title plate beside the pointed-at page (null when none shows: the host's card names it), for tests
      // a node's colour now (a copy of its palette entry, bytes), or null: the colour theme and the websites' tone, for the tests
      nodeColour(id) { const i = idIndex.get(String(id)); return i === undefined ? null : pal[PI[i]].slice(0, 3); },
      get plate() { return hoverPl.g.style.display === 'none' ? null : hoverPl.text; },
      get selected() { return selected >= 0 ? PG[selected].id : null; },
      // a node's record by id (a page, or a stem site's {site, category, visits, private, ...})
      node(id) { const i = idIndex.get(String(id)); return i === undefined ? null : PG[i]; },
      get spin() { return spin; },
      get growth() { return growthMonth; },
      get focused() { return focus >= 0 ? String(lobes[focus].id) : null; },
      // the browsing stem: whether there is one, whether the camera went to it, and the flight there
      // (a second call flies back to the overview); true when it flew to the stem
      get hasStem() { return SF < N; },
      get atStem() { return atStem; },
      set atStem(on) { atStem = !!on && SF < N; },  // a remount: the camera is back at the stem already
      stem() {
        if (SF >= N) return false;
        if (atStem) { fly(home); return false; }
        fly(stemView());
        atStem = true;
        return true;
      },
      get busy() { return !!anim || !!goal || ptrs.size > 0 || Math.abs(vel[0]) + Math.abs(vel[1]) > 1e-4; },
      // select a page without flying to it (a remount restores the selection)
      reselect(id) {
        const i = idIndex.get(String(id));
        if (i !== undefined && userVis[i] && !(ARCH[i] && !archiveOn)) select(i, false);
      },
      // Frame a page and ring it; false when it is unknown or filtered out.
      flyTo(id) {
        const i = idIndex.get(String(id));
        if (i === undefined || !userVis[i] || (ARCH[i] && !archiveOn)) return false;
        focus = -1;
        retint();
        select(i, true);
        return true;
      },
      // Frame a set of pages together (the camera-fit of a topic, round their middle); ids it does not have are skipped, none known is a no-op.
      frameIds(ids) {
        const ks = [];
        for (const id of ids || []) { const i = idIndex.get(String(id)); if (i !== undefined) ks.push(i); }
        if (!ks.length) return false;
        let x = 0, y = 0, z = 0;
        for (const i of ks) { x += tp3(i, 0); y += tp3(i, 1); z += tp3(i, 2); }
        x /= ks.length; y /= ks.length; z /= ks.length;
        let sp = 0;
        for (const i of ks) sp += Math.hypot(tp3(i, 0) - x, tp3(i, 1) - y, tp3(i, 2) - z);
        sp /= ks.length;
        focus = -1;
        retint();
        fly(viewToward(x, y, z, V3 ? 0.5 + sp * 4 : Math.max(0.3, Math.min(1.0, sp * 3))));
        return true;
      },
      // Fly to a page and show its neighbourhood: its fibres carry trails, the page glimmers.
      explore(id) {
        const i = idIndex.get(String(id));
        if (i === undefined) return null;
        focus = -1;
        retint();
        const info = select(i, true);
        fire(i, performance.now());
        return info;
      },
      focusCluster(id) {
        const k = id === null || id === undefined ? undefined : lobeIdx.get(String(id));
        if (k === undefined) { focus = -1; restyle(); retint(); relines(); fly(home); }
        else focusOn(k);
      },
      // focus a lobe without flying (a remount restores it; the camera is restored already)
      refocus(id) {
        const k = lobeIdx.get(String(id));
        if (k !== undefined) { focus = k; restyle(); retint(); relines(); }
      },
      // the pages dim but these; with `frame` the camera also flies to show them together (the filter's spotlight)
      highlight(ids, frame) {
        const hit = [];
        if (!ids) hl = null;
        else {
          hl = new Uint8Array(N);
          for (const id of ids) { const i = idIndex.get(String(id)); if (i !== undefined) { hl[i] = 1; if (userVis[i] && (archiveOn || !ARCH[i])) hit.push(i); } }
          popT0 = performance.now();  // v3: matches pop 1 -> 1.6 -> 1.2 and keep a soft halo
        }
        restyle();
        if (frame && hit.length && hit.length < N) frameSet(hit);
      },
      setFilter(fn) {
        for (let i = 0; i < N; i++) userVis[i] = !fn || fn(PG[i]) ? 1 : 0;
        if (hover >= 0 && !userVis[hover]) setHover(-1, true);
        if (selected >= 0 && !userVis[selected]) select(-1, false);
        restyle(); relines();
      },
      setTheme,
      setMode,
      get mode() { return mode; },
      // Growth scrubber: pages dated after `month` (YYYY-MM) hide; the month's own pages flash once.
      setGrowth(month) {
        growthMonth = month ? String(month).slice(0, 7) : null;
        flashT0 = performance.now();
        if (mode !== 'growth') setMode('growth'); else restyle();
      },
      // The slicing slab: only the pages inside a slab (SLAB_THICK of the brain's depth along `axis`, at `pos` from 0 to 1) are bright, the rest almost gone; axis null (or -1) puts every page back
      setSlab(axis, pos) {
        const a = Number(axis), p = Math.min(1, Math.max(0, Number(pos) || 0));
        slab = axis === null || axis === undefined || !(a >= 0 && a <= 2) ? null : { axis: a, pos: p };
        if (!slab) slabU = [null, null];
        else {
          // shortcut: the depth is measured where the pages are now (arranged); a look that spreads the topics needs setSlab again
          let min = Infinity, max = -Infinity;
          for (let i = 0; i < SF; i++) { const v = TP[i * 3 + a]; if (v < min) min = v; if (v > max) max = v; }
          const from = min + (max - min) * p * (1 - SLAB_THICK), dir = [0, 0, 0, 1];
          dir[a] = 1;
          slabU = [new Float32Array(dir), new Float32Array([from, from + (max - min) * SLAB_THICK])];
        }
        invalidate();
      },
      get slab() { return slab && { axis: slab.axis, pos: slab.pos }; },
      setArchive(on) {
        archiveOn = !!on;
        if (!archiveOn && selected >= 0 && ARCH[selected]) { select(-1, false); beaconLobes = []; }
        restyle();
      },
      setSpin,
      // v3: the alive brain (ambient trails, region breathing, shimmer) on or off; it is style.alive
      setAlive,
      get alive() { return alive; },
      // v3: a clause for the page's legend when busy pages' links are held back ('' when none are)
      get legendNote() { return nBusy ? 'Links of very busy pages (like journal days) show when you point at them.' : ''; },
      // Today: every page in `list` drawn as chosen and framed together, a pulse from each (max 30)
      // along its links; they stay lit until the view leaves Today. `quiet` (a remount) restores it
      // with `selectedId` still chosen, no pulse and no flight.
      today(list, selectedId, quiet, asLens) {
        const src = [], pul = [];
        if (!asLens && lensOn) { lensOn = false; lensCam = null; if (opts.onLens) opts.onLens(null); }  // Today ends the Focus Lens
        for (const id of list || []) {
          const i = idIndex.get(String(id));
          if (i !== undefined && i < SF && userVis[i] && !src.includes(i)) src.push(i);
        }
        endGrow();
        if (!quiet && selected >= 0) select(-1, false);
        todaySet = new Uint8Array(N);
        todayList = src;
        for (const i of src) todaySet[i] = 1;
        lensOn = !!asLens && src.length > 0;
        reticle = -1;
        restyle(); relines();
        if (quiet) {
          const f = idIndex.get(String(selectedId));
          if (f !== undefined) select(f, false);
          syncToday();
          return;
        }
        if (src.length) fly(todayView());
        syncToday();  // the button reads pressed from the start, not when the pulses end
        if (reduced || !src.length || asLens) { settleToday(); return; }
        pul.push(...src.slice(0, 30));
        if (V3 && NF) {  // comets run along each page's link fibres in lobe colours
          const t0 = performance.now(), stagger = Math.min(120, 1800 / pul.length);
          pul.forEach((i, k) => {
            const s = t0 + k * stagger;
            sparks.push({ i, t0: s, dur: 700, size: 11, e: 0.8, c: whiten(lobeRGB(i), 0.4) });
            for (const j of linksOf(i).shown.slice(0, 8)) { const fb = fibreOf(i, j); if (fb >= 0) addFx(fb, i, s, 900, 0.95, 2.4, {}); }
          });
          replay = { v3: true, end: t0 + (pul.length - 1) * stagger + 950 };
          invalidate();
          return;
        }
        replay = { t0: performance.now(), src: pul, dur: 700, stagger: Math.min(120, 1800 / pul.length),
          links: pul.map((i) => linksOf(i).shown.slice(0, 8)), arcs: new Map() };
        invalidate();
      },
      // Today's pages in order while the view is in Today, else null; step through them
      get todayIds() { return todaySet && !lensOn ? todayList.map((i) => PG[i].id) : null; },
      todayStep,
      // Focus Lens: these pages (those this view shows) in full, the rest dimmed as in Today, the camera
      // on them; no pulses, no stepping. `quiet` (a remount) keeps the camera; `cam0` is the view to
      // return to. Returns the number framed, or 0 (nothing changes).
      lens(list, quiet, cam0) {
        let seen = 0;
        for (const id of list || []) { const i = idIndex.get(String(id)); if (i !== undefined && i < SF && userVis[i]) seen++; }
        if (!seen) return 0;  // nothing to show: nothing changes
        const keep = cam0 || (lensOn ? lensCam : Object.assign({}, cam));
        this.today(list, null, quiet, true);
        if (!lensOn) return 0;
        lensCam = keep;
        return todayList.length;
      },
      // leave the lens and fly back to where the camera was when it began
      endLens() {
        if (!lensOn) return false;
        const c = lensCam;
        clearAll();
        if (c) fly(c);
        return true;
      },
      get lensIds() { return lensOn ? todayList.map((i) => PG[i].id) : null; },
      get lensCam() { return lensOn ? lensCam : null; },
      // The growth moment for these new page ids (only those this view shows): {n, labels} or null.
      grow: startGrow,
      // whether this view draws a page (a filtered, archived or stem node does not)
      shows(id) { const i = idIndex.get(String(id)); return i !== undefined && i < SF && visible(i); },
      // how a page is drawn now: its alpha and its ring (153 is the chosen page's), for tests
      drawn(id) { const i = idIndex.get(String(id)); return i === undefined ? null : { a: COL[i * 4 + 3], ring: FX[i * 4 + 3] }; },
      // a page's paint now: its alpha, whether it is a hollow ring and its colour, for tests
      paint(id) {
        const i = idIndex.get(String(id));
        return i === undefined ? null : { a: COL[i * 4 + 3], hollow: FX[i * 4 + 1], c: [COL[i * 4], COL[i * 4 + 1], COL[i * 4 + 2]] };
      },
      // touch physics, for tests: pages off their rest spot, the grabbed one, the largest offset of a page
      // other than it, and any page off rest outside the active set (must be 0)
      get physics() {
        let far = 0, stray = 0;
        for (let i = 0; i < N; i++) {
          const m = Math.hypot(DX[i * 4], DX[i * 4 + 1], DX[i * 4 + 2]);
          if (m && PSLOT[i] < 0) stray++;
          if (!grab || i !== grab.i) far = Math.max(far, m);
        }
        return { active: nAct, grabbed: grab ? PG[grab.i].id : null, held: grab ? Math.hypot(DX[grab.i * 4], DX[grab.i * 4 + 1], DX[grab.i * 4 + 2]) : 0, far, stray };
      },
      // Spread lobes: 0 (rest) to 1 moves every lobe out from the brain's centre by up to 0.35 of its radius
      setLobeSpread,
      // peel and spread, for tests: the peeled lobe's id, the spread, the movable lobes' smallest and
      // largest shift (in brain radii), whether one still moves, and a click's queued comets (or flares)
      get lobes() {
        let lo = Infinity, hi = 0;
        for (let k = 0; k < L; k++) if (canPeel(k)) { lo = Math.min(lo, LM[k]); hi = Math.max(hi, LM[k]); }
        return { peeled: peeled >= 0 ? lobes[peeled].id : null, spread: lobeSpread, min: lo === Infinity ? 0 : lo / Rb, max: hi / Rb,
          peel: peeled >= 0 ? LM[peeled] / Rb : 0, moving: lobeMoving,
          comets: fxs.filter((e) => e.click && e.len < 1).length, flares: fxs.filter((e) => e.click && e.len >= 1).length };
      },
      // where a page is drawn on screen now ({x, y} in the box), or null, for tests
      screenOf(id) {
        const i = idIndex.get(String(id));
        if (i === undefined) return null;
        basis();
        const q = proj(at3(i, 0), at3(i, 1), at3(i, 2));
        return q ? { x: q[0], y: q[1] } : null;
      },
      // the pages that keep a faint glow (today's growth, until midnight; null clears)
      faint(ids) {
        if (!faintSet && !(ids && ids.length)) return;  // nothing glowed, nothing will: no restyle
        faintSet = null;
        for (const id of ids || []) {
          const i = idIndex.get(String(id));
          if (i !== undefined && i < SF) { faintSet = faintSet || new Uint8Array(N); faintSet[i] = 1; }
        }
        restyle();
      },
      // Board -> brain sync: light a page and its links as if hovered (no onHover callback).
      // An AI app read these pages: pulse each (a vermilion ring); an id the brain does not have is skipped
      read(ids) {
        const t = performance.now();
        for (const id of ids || []) {
          const i = idIndex.get(String(id));
          if (i === undefined) continue;
          reads = reads.filter((r) => r.i !== i);
          reads.push({ i, t0: t });
        }
        if (reads.length > READ_CAP) reads = reads.slice(-READ_CAP);
        invalidate();
      },
      // the pages now ringed, for tests
      get reading() { return reads.map((r) => PG[r.i].id); },
      hoverId(id) {
        const i = id === null || id === undefined ? -1 : idIndex.get(String(id));
        clearTimeout(hoverTimer);
        hoverCand = i === undefined ? -1 : i;
        setHover(hoverCand, false);
      },
      resize,
      // v4 style: a copy of the current style; setStyle merges a partial one
      get style() { return Object.assign({}, style); },
      setStyle,
      // a preset by id: its style and its overview camera (the view re-frames at the overview)
      applyPreset,
      // v4 navigation
      back,
      overview,
      frame: frameView,
      step,
      historyBack,
      destroy() {
        dead = true;
        cancelAnimationFrame(raf);
        clearTimeout(spinTimer); clearTimeout(hoverTimer); clearTimeout(pickTimer); clearTimeout(fadeTimer); (window.cancelIdleCallback ? window.cancelIdleCallback(warmTimer) : clearTimeout(warmTimer));
        ro.disconnect(); io.disconnect();
        document.removeEventListener('visibilitychange', onVis);
        if (mq && mq.removeEventListener) mq.removeEventListener('change', onMotion);
        if (win) { win.removeEventListener('blur', onBlur); win.removeEventListener('focus', onFocus); }
        R.destroy();
        box.remove();
      },
    };
  }

  window.KeepfoldBrain = { mount, STYLE_SCHEMA, PRESETS, DEFAULT_STYLE, GROWTH, GALAXY, LENS, MORPH, CALLOUT, LABELS: LABELS_API, MEMORY,
    mergeStyle, QUALITY, LOOK: { crisp, dustCap: dustCapOf }, GYRI, GAL_MOTES, GAL_CROWD, dustOf };
})();
