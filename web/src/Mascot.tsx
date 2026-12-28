import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode } from 'react';
import { t } from './i18n';
import { mascotAwake, useFidget, useHungry, useMood } from './eyes';
import { useAwake, useBlink, useLook, useMicro, useNight, useReactions, useReducedMotion, useTwitch, useYawn, type Micro, type Reaction } from './mascotlive';
import { BLINK_MS, REST_BLINK_MS, isDouble } from './mascotmath';
import './mascot.css';

export type MascotState = 'idle' | 'wake' | 'saving' | 'recall' | 'sleep';
/** Switches that hold a moment still, for the story page and the shots: each one shows what a real event would. */
export type Force = { react?: Reaction; micro?: Micro; hungry?: boolean; listen?: boolean; rest?: boolean; press?: boolean; yawn?: boolean };
type Props = {
  state: MascotState;
  crop?: 'full' | 'eyes' | 'bar';
  /** width in px: the full crop keeps the art's ratio, the eyes crop is 4:3 (64 x 48 at 64), the bar crop is the legless box (140:162) */
  size?: number;
  /** the calm blink waits a random time in this range (ms; 3-6 s, and slower at night); the test shortens it */
  blinkMs?: [number, number];
  /** a button named "Say hi to Keepfold": Enter or Space is one tap (a tap on any full mascot already reacts) */
  pettable?: boolean;
  force?: Force;
};

// Shapes are the owner's keepfold.svg (viewBox 100 0 190 268). The eyes-only crop (rail, top bar) draws
// just the box's ink face with the eyes of the state; the full box draws the owner's poses, which mascot.css
// animates (one CSS animation per class, scoped to .mascot). Drawing order, back to front, inside the SVG:
//   .react (turns toward the pointer)  >  .act (squish, hop, rattle)  >  .shadow, .rig (state loops)
//   .rig holds the legs (each hangs from its own hip) and .body (the chassis: faces, eyes, lid).
const EYE_L = { cx: 203, cy: 176 }, EYE_R = { cx: 238, cy: 166 };
const Eyes = () => (
  <g className="mk-eyes mk-fill-eye">
    <circle className="mk-eye" {...EYE_L} r="5" />
    <circle className="mk-eye" {...EYE_R} r="5" />
  </g>
);
const Arcs = ({ d }: { d: [string, string] }) => (
  <g className="mk-arcs mk-stroke-eye" fill="none" strokeWidth="2.4" strokeLinecap="round">
    <path d={d[0]} />
    <path d={d[1]} />
  </g>
);
const HAPPY: [string, string] = ['M197 178Q203 170 209 177', 'M232 168Q238 160 244 166'];
const SHUT: [string, string] = ['M197 176Q203 182 209 174', 'M232 166Q238 171 244 163'];
/** ^ ^ eyes: shown over the open ones for a moment after a tap (an opacity swap) */
const Glad = ({ cls }: { cls: string }) => (
  <g className={`${cls} mk-stroke-eye`} fill="none" strokeWidth="2.4" strokeLinecap="round">
    <path d={HAPPY[0]} />
    <path d={HAPPY[1]} />
  </g>
);

function eyesPose(state: MascotState) {
  switch (state) {
    case 'sleep': return <Arcs d={SHUT} />;
    case 'saving': return <Arcs d={HAPPY} />;
    default: return <><Eyes /><Glad cls="mk-glad" /></>;
  }
}

const Legs = () => (
  <g className="legs mk-fill-ink">
    <path className="leg-l" d="M154 214L166 218L149 257H141Z" />
    <path className="leg-m" d="M188 225L198 222L197 246H190Z" />
    <path className="leg-r" d="M220 216L230 213L245 257H237Z" />
  </g>
);
const Faces = () => (
  <>
    <path className="mk-box" d="M131 125L182 147V226L131 203Z" />
    <path className="mk-fill-crease" d="M131 125L157 174L182 226L155 176ZM182 147L156 177L131 203L158 174Z" />
    <path className="mk-fill-ink" d="M182 147L256 128V206L182 226Z" />
  </>
);
const Top = () => (
  <>
    <path className="mk-box" d="M131 125L205 106L256 128L182 147Z" />
    <path className="mk-stroke-ink" fill="none" strokeWidth="2" d="M156 136L231 117" />
  </>
);
// the box's open top, a hair inside the lid's outline: what shows when the closed lid lifts
const Opening = () => <path className="mk-fill-ink" d="M132.4 125.5L205 107.1L254.6 128.2L182 145.8Z" />;
const Inner = () => <path className="mk-fill-ink" d="M131 125L161 92L178 103L215 94L205 110L256 128L182 147Z" />;
const Lid = () => (
  <>
    <path className="lid mk-box" d="M161 92L230 74Q235 74 238 79Q240 85 233 88L179 103Q170 104 161 92Z" />
    <path className="mk-box" d="M189 111L205 107L256 128L224 133Z" />
  </>
);
const TAB = 'M175 125L204 118V131L182 147Z';
// the part of the tab below the lid's seam crease: at rest it shows as a vermilion sliver, so the closed box reads as a box even at 40 px
const SLIVER = 'M177 131L204 124V131L182 147Z';
const Flap = () => (
  <>
    <path className="mk-fill-red" d={TAB} />
    <path className="mk-fill-flap" d="M131 125L159 118L193 133L182 147Z" />
  </>
);
const Note = () => (
  <g className="note">
    <path className="mk-fill-red" d="M184 40H206V54H184Z" />
    <path className="mk-stroke-ink" fill="none" strokeOpacity=".35" strokeWidth="1.4" d="M184 40L195 49L206 40" />
  </g>
);
/** The eyes live inside the ink face's own outline, so a squeeze or a glance never leaves the face. */
const FaceClip = ({ id, children }: { id: string; children: ReactNode }) => (
  <>
    <clipPath id={id}><path d="M182 147L256 128V206L182 226Z" /></clipPath>
    <g clipPath={`url(#${id})`}>{children}</g>
  </>
);
const BigEyes = () => (
  <g className="eyes mk-fill-eye">
    <circle className="eye" {...EYE_L} r="5" />
    <circle className="eye" {...EYE_R} r="5" />
  </g>
);
const Shut = ({ cls, d = SHUT }: { cls?: string; d?: [string, string] }) => (
  <g className={`${cls ?? ''} mk-stroke-eye`} fill="none" strokeWidth="2.4" strokeLinecap="round">
    <path d={d[0]} />
    <path d={d[1]} />
  </g>
);
const Zzz = () => (
  <g className="mk-stroke-ink" fill="none" strokeLinecap="round" strokeLinejoin="round">
    <path className="z1" strokeWidth="2" d="M250 104h8l-8 9h8" />
    <path className="z2" strokeWidth="1.6" d="M262 96h6l-6 7h6" />
  </g>
);

// Each pose is the rig (legs + body) plus what stands outside the body. Wake and sleep are one drawing
// that animates forward or in reverse; the idle box is awake: closed lid, open eyes.
function Box({ state, clip }: { state: MascotState; clip: string }) {
  let body: ReactNode, outside: ReactNode = null;
  switch (state) {
    case 'idle':
      body = (
        <>
          <Faces />
          <Opening />
          <FaceClip id={clip}><BigEyes /><Glad cls="glad" /></FaceClip>
          <g className="lidg"><Top /><path className="sliver mk-fill-red" d={SLIVER} /></g>
          <path className="tab mk-fill-red" d={TAB} />
          <g className="pop"><Flap /></g>
        </>
      );
      break;
    case 'wake':
    case 'sleep':
      body = (
        <>
          <g className="fl-back"><Inner /><Lid /></g>
          <Faces />
          <g className="fl-front"><Flap /></g>
          <g className="top"><Top /></g>
          <Shut cls="shut" />
          <FaceClip id={clip}><BigEyes /></FaceClip>
        </>
      );
      if (state === 'sleep') outside = <Zzz />;
      break;
    case 'saving':
      body = (
        <>
          <Inner />
          <Lid />
          <Note />
          <Faces />
          <Flap />
          <FaceClip id={clip}><BigEyes /></FaceClip>
          <Shut cls="happy" d={HAPPY} />
          {[3, 2.4, 3.4, 2.6, 2].map((r, i) => <circle key={i} className={`p${i + 1} mk-fill-red`} cx="193" cy="120" r={r} />)}
        </>
      );
      break;
    case 'recall':
      // one vermilion slip comes up out of the lid: no tether, no waves, no ring
      body = (
        <>
          <Inner />
          <Lid />
          <Note />
          <Faces />
          <Flap />
          <FaceClip id={clip}><BigEyes /></FaceClip>
        </>
      );
      break;
  }
  return (
    <g className="act">
      <ellipse className="shadow mk-fill-ink" cx="194" cy="258" rx="64" ry="6" fillOpacity=".1" />
      <g className="rig">
        <Legs />
        <g className="body"><g className="breath">{body}</g></g>
        {outside}
      </g>
    </g>
  );
}

// the legless box for an ink bar (the phone's top bar): the owner's faces, a crease hairline round the ink face so it reads on ink,
// and the eyes of the state drawn over the face
const BarBox = () => (
  <>
    <path className="mk-fill-ink" d="M131 125L161 92L178 103L215 94L205 110L256 128L182 147Z" />
    <path className="mk-fill-face" d="M161 92L230 74Q235 74 238 79Q240 85 233 88L179 103Q170 104 161 92Z" />
    <path className="mk-fill-face" d="M189 111L205 107L256 128L224 133Z" />
    <path className="mk-fill-face" d="M131 125L182 147V226L131 203Z" />
    <path className="mk-fill-crease" d="M131 125L157 174L182 226L155 176ZM182 147L156 177L131 203L158 174Z" />
    <path className="mk-fill-ink" d="M182 147L256 128V206L182 226Z" />
    <path className="mk-fill-red" d="M175 125L204 118V131L182 147Z" />
    <path className="mk-fill-flap" d="M131 125L159 118L193 133L182 147Z" />
    <path className="mk-hair" fill="none" strokeWidth="6.3" strokeLinejoin="round" strokeLinecap="round" d="M182 147L256 128V206L182 226" />
  </>
);

/** What sits inside the box turn for each crop: the bar's box and pose, the eyes on the ink face, or the whole box. */
function cropBody(crop: Props['crop'], state: Props['state'], clip: string) {
  if (crop === 'bar') {
    return (
      <>
        <BarBox />
        <g data-pose={state}>{eyesPose(state)}</g>
      </>
    );
  }
  if (crop === 'eyes') {
    // the box's ink face, so the eyes read on any ground; only the eyes and arcs of the pose, and a
    // dog-ear (a folded corner) that flashes when something is kept or recalled
    return (
      <>
        <rect className="mk-fill-ink" x="186" y="145" width="64" height="48" />
        <g data-pose={state}>{eyesPose(state)}</g>
        <path className="mk-ear mk-fill-red" d="M241 145H250V154Z" />
      </>
    );
  }
  return (
    <g data-pose={state}>
      <Box state={state} clip={clip} />
    </g>
  );
}

export default function Mascot({ state, crop = 'full', size = crop === 'eyes' ? 64 : 96, blinkMs, pettable, force = {} }: Props) {
  const ref = useRef<SVGSVGElement>(null);
  const clip = useId().replace(/\W/g, '');
  const reduced = useReducedMotion();
  const awake = useAwake(ref);
  const night = useNight();
  const fidgets = useFidget();
  const mood = useMood();
  const hungry = useHungry();
  const full = crop === 'full', eyes = crop === 'eyes', bar = crop === 'bar';
  const calm = state === 'idle';
  const live = awake && !reduced; // a still face when false: no ambient timer, no listener, no frame (blinks stay)
  const reacts = full ? size >= 40 && (calm || state === 'wake') : state !== 'sleep'; // a full box under 40 px is too small to poke
  const yawning = useYawn(night, live && calm && full);
  const range = blinkMs ?? (night ? REST_BLINK_MS : BLINK_MS);

  const blink = useBlink(awake && calm, range, isDouble);
  const micro = useMicro(live && calm && fidgets);
  useLook(ref, live && (calm || state === 'wake'), live && calm, full);
  useTwitch(ref, live && full && mood === 'listen');
  const tap = useReactions(ref, { reacts, full, night: night && calm, live });

  useEffect(() => {
    if (!awake) return undefined;
    mascotAwake(1);
    return () => mascotAwake(-1);
  }, [awake]);
  const { play } = tap;
  useEffect(() => {
    if (force.react) play(force.react);
  }, [force.react, play]);

  const key = (e: KeyboardEvent) => (e.key === 'Enter' || e.key === ' ') && !e.repeat;
  const art = (
    <svg
      ref={ref}
      className="mascot"
      aria-hidden="true"
      focusable="false"
      data-state={state}
      data-crop={crop}
      data-blinking={!!blink}
      data-double={blink === 'two' || undefined}
      data-mood={force.listen ? 'listen' : live && calm ? (mood ?? undefined) : undefined}
      data-rest={force.rest || (night && calm && !yawning) || undefined}
      data-yawn={force.yawn || yawning || undefined}
      data-fidget={force.micro ?? micro ?? undefined}
      data-hungry={force.hungry || (live && full && reacts && hungry) || undefined}
      data-press={force.press || undefined}
      data-paused={!awake || undefined}
      onPointerDown={(e) => e.isPrimary && tap.press()}
      onPointerUp={tap.release}
      onPointerCancel={tap.unpress}
      onPointerLeave={tap.unpress}
      width={size}
      height={eyes ? (size * 3) / 4 : bar ? (size * 162) / 140 : (size * 268) / 190}
      viewBox={eyes ? '186 145 64 48' : bar ? '124 68 140 162' : '100 0 190 268'}
    >
      {/* .react carries the whole-box turn and moods; nothing else animates it */}
      <g className="react">
        {cropBody(crop, state, clip)}
      </g>
    </svg>
  );
  if (!pettable) return art;
  return (
    <button type="button" className="mk-pet" aria-label={t('Say hi to Keepfold')}
      onKeyDown={(e) => key(e) && tap.press()} onKeyUp={tap.unpress}
      onClick={(e) => e.detail === 0 && tap.touch()}>
      {art}
    </button>
  );
}
