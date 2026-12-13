import { useEffect, useState, type ReactNode } from 'react';
import './mascot.css';

export type MascotState = 'idle' | 'wake' | 'saving' | 'recall' | 'sleep';
type Props = {
  state: MascotState;
  crop?: 'full' | 'eyes' | 'bar';
  /** width in px: the full crop keeps the art's ratio, the eyes crop is 4:3 (64 x 48 at 64), the bar crop is the legless box (140:162) */
  size?: number;
  /** the idle blink waits a random time in this range (ms); the test shortens it */
  blinkMs?: [number, number];
};

const REDUCE = '(prefers-reduced-motion: reduce)';
function useReducedMotion() {
  const [r, setR] = useState(() => matchMedia(REDUCE).matches);
  useEffect(() => {
    const m = matchMedia(REDUCE);
    const f = () => setR(m.matches);
    f();
    m.addEventListener('change', f);
    return () => m.removeEventListener('change', f);
  }, []);
  return r;
}

// Shapes are the owner's keepfold.svg (viewBox 100 0 190 268). The eyes-only crop (rail, top bar) draws
// just the box's ink face with the eyes of the state; the full box draws the owner's five poses, which
// mascot.css animates (one CSS animation per class, scoped to .mascot).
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

function eyesPose(state: MascotState) {
  switch (state) {
    case 'sleep': return <Arcs d={SHUT} />;
    case 'saving': return <Arcs d={HAPPY} />;
    default: return <Eyes />;
  }
}

const Legs = () => (
  <g className="mk-fill-ink">
    <path className="leg-l" d="M154 214L166 218L149 257H141Z" />
    <path className="leg-m" d="M188 225L198 222L197 246H190Z" />
    <path className="leg-r" d="M220 216L230 213L245 257H237Z" />
  </g>
);
const Faces = () => (
  <>
    <path className="mk-fill-face" d="M131 125L182 147V226L131 203Z" />
    <path className="mk-fill-crease" d="M131 125L157 174L182 226L155 176ZM182 147L156 177L131 203L158 174Z" />
    <path className="mk-fill-ink" d="M182 147L256 128V206L182 226Z" />
  </>
);
const Top = () => (
  <>
    <path className="mk-fill-face" d="M131 125L205 106L256 128L182 147Z" />
    <path className="mk-stroke-ink" fill="none" strokeWidth="2" d="M156 136L231 117" />
  </>
);
const Inner = () => <path className="mk-fill-ink" d="M131 125L161 92L178 103L215 94L205 110L256 128L182 147Z" />;
const Lid = () => (
  <>
    <path className="lid mk-fill-face" d="M161 92L230 74Q235 74 238 79Q240 85 233 88L179 103Q170 104 161 92Z" />
    <path className="mk-fill-face" d="M189 111L205 107L256 128L224 133Z" />
  </>
);
const Flap = () => (
  <>
    <path className="mk-fill-red" d="M175 125L204 118V131L182 147Z" />
    <path className="mk-fill-flap" d="M131 125L159 118L193 133L182 147Z" />
  </>
);
const Note = () => (
  <g className="note">
    <path className="mk-fill-red" d="M184 40H206V54H184Z" />
    <path className="mk-stroke-ink" fill="none" strokeOpacity=".35" strokeWidth="1.4" d="M184 40L195 49L206 40" />
  </g>
);
const BigEyes = () => (
  <g className="eyes mk-fill-eye">
    <circle className="eye" {...EYE_L} r="5" />
    <circle className="eye" {...EYE_R} r="5" />
  </g>
);
const Shut = ({ cls }: { cls?: string }) => (
  <g className={`${cls ?? ''} mk-stroke-eye`} fill="none" strokeWidth="2.4" strokeLinecap="round">
    <path d={SHUT[0]} />
    <path d={SHUT[1]} />
  </g>
);

// Each pose is the rig (legs + body) plus what stands outside the body. Wake and sleep are one drawing
// that animates forward or in reverse.
function Box({ state }: { state: MascotState }) {
  let body: ReactNode, outside: ReactNode = null;
  switch (state) {
    case 'idle':
      body = (
        <>
          <Faces />
          <Top />
          <g className="rarcs mk-stroke-eye" fill="none" strokeWidth="2.4" strokeLinecap="round">
            <path d={SHUT[0]} />
            <path className="rshut" d={SHUT[1]} />
          </g>
          <circle className="peek mk-fill-eye" cx="238" cy="166" r="5" />
        </>
      );
      outside = (
        <g className="mk-stroke-ink" fill="none" strokeLinecap="round" strokeLinejoin="round">
          <path className="z1" strokeWidth="2" d="M250 104h8l-8 9h8" />
          <path className="z2" strokeWidth="1.6" d="M262 96h6l-6 7h6" />
        </g>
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
          <BigEyes />
        </>
      );
      break;
    case 'saving':
      body = (
        <>
          <Inner />
          <Lid />
          <Note />
          <Faces />
          <Flap />
          <BigEyes />
          <Shut cls="happy" />
          {[3, 2.4, 3.4, 2.6, 2].map((r, i) => <circle key={i} className={`p${i + 1} mk-fill-red`} cx="193" cy="120" r={r} />)}
        </>
      );
      break;
    case 'recall':
      body = (
        <>
          <Inner />
          <Lid />
          <Note />
          <Faces />
          <Flap />
          <BigEyes />
          <path className="link mk-stroke-red" d="M184 80L154 61" fill="none" strokeWidth="2" strokeLinecap="round" />
          <circle className="ring mk-stroke-red" cx="150" cy="58" r="7" fill="none" strokeWidth="1.6" />
          <g className="node">
            <circle className="mk-fill-red" cx="150" cy="58" r="7" />
            <circle className="mk-fill-eye" cx="150" cy="58" r="2.6" />
          </g>
        </>
      );
      outside = (
        <g className="mk-recall-arcs mk-stroke-red" fill="none" strokeWidth="2.6" strokeLinecap="round">
          <path className="arc1" d="M244 70Q252 78 244 88" />
          <path className="arc2" d="M251 63Q264 78 251 95" />
        </g>
      );
      break;
  }
  return (
    <>
      <ellipse className="shadow mk-fill-ink" cx="194" cy="258" rx="64" ry="6" fillOpacity=".1" />
      <g className="rig">
        <Legs />
        <g className="body">{body}</g>
        {outside}
      </g>
    </>
  );
}

// the legless box for an ink bar (the phone's top bar): the owner's faces, a crease hairline round the ink face so it reads on ink,
// and the eyes of the state drawn over the face
const BarBox = () => (
  <>
    <path className="mk-fill-ink" d="M131 125L161 92L178 103L215 94L205 110L256 128L182 147Z" />
    <path className="mk-fill-face" d="M161 92L230 74Q235 74 238 79Q240 85 233 88L179 103Q170 104 161 92Z" />
    <path className="mk-fill-face" d="M189 111L205 107L256 128L224 133Z" />
    <Faces />
    <path className="mk-fill-red" d="M175 125L204 118V131L182 147Z" />
    <path className="mk-fill-flap" d="M131 125L159 118L193 133L182 147Z" />
    <path className="mk-hair" fill="none" strokeWidth="6.3" strokeLinejoin="round" strokeLinecap="round" d="M182 147L256 128V206L182 226" />
  </>
);

export default function Mascot({ state, crop = 'full', size = crop === 'eyes' ? 64 : 96, blinkMs = [6000, 9000] }: Props) {
  const reduced = useReducedMotion();
  const [blink, setBlink] = useState(false);
  const [lo, hi] = blinkMs;
  useEffect(() => {
    setBlink(false);
    if (state !== 'idle' || reduced || crop === 'full') return; // the full box idles in CSS (it sleeps and peeks)
    let t = 0;
    const wait = () => {
      t = window.setTimeout(() => {
        setBlink(true);
        t = window.setTimeout(() => {
          setBlink(false);
          wait();
        }, 220);
      }, lo + Math.random() * (hi - lo));
    };
    wait();
    return () => clearTimeout(t);
  }, [state, reduced, crop, lo, hi]);

  const eyes = crop === 'eyes', bar = crop === 'bar';
  return (
    <svg
      className="mascot"
      aria-hidden="true"
      focusable="false"
      data-state={state}
      data-crop={crop}
      data-blinking={blink}
      width={size}
      height={eyes ? (size * 3) / 4 : bar ? (size * 162) / 140 : (size * 268) / 190}
      viewBox={eyes ? '186 145 64 48' : bar ? '124 68 140 162' : '100 0 190 268'}
    >
      {bar ? (
        <>
          <BarBox />
          <g data-pose={state}>{eyesPose(state)}</g>
        </>
      ) : eyes ? (
        // the box's ink face, so the eyes read on any ground; only the eyes and arcs of the pose
        <>
          <rect className="mk-fill-ink" x="186" y="145" width="64" height="48" />
          <g data-pose={state}>{eyesPose(state)}</g>
        </>
      ) : (
        <g data-pose={state}>
          <Box state={state} />
        </g>
      )}
    </svg>
  );
}
