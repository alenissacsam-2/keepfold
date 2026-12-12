import { useEffect, useState } from 'react';
import './mascot.css';

export type MascotState = 'idle' | 'wake' | 'saving' | 'recall' | 'sleep';
type Props = {
  state: MascotState;
  crop?: 'full' | 'eyes';
  /** width in px: the full crop keeps the art's ratio, the eyes crop is 4:3 (64 x 48 at 64) */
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

// Shapes are the owner's keepfold.svg (viewBox 100 0 190 268), only what each pose needs.
const Eyes = () => (
  <g className="mk-eyes mk-fill-eye">
    <circle className="mk-eye" cx="203" cy="176" r="5" />
    <circle className="mk-eye" cx="238" cy="166" r="5" />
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

const Legs = () => (
  <>
    <ellipse className="mk-fill-ink" cx="194" cy="258" rx="64" ry="6" fillOpacity=".1" />
    <g className="mk-fill-ink">
      <path d="M154 214L166 218L149 257H141Z" />
      <path d="M188 225L198 222L197 246H190Z" />
      <path d="M220 216L230 213L245 257H237Z" />
    </g>
  </>
);
const Faces = () => (
  <>
    <path className="mk-fill-face" d="M131 125L182 147V226L131 203Z" />
    <path className="mk-fill-crease" d="M131 125L157 174L182 226L155 176ZM182 147L156 177L131 203L158 174Z" />
    <path className="mk-fill-ink" d="M182 147L256 128V206L182 226Z" />
  </>
);
const Closed = () => (
  <>
    <Faces />
    <path className="mk-fill-face" d="M131 125L205 106L256 128L182 147Z" />
    <path className="mk-stroke-ink" fill="none" strokeWidth="2" d="M156 136L231 117" />
  </>
);
const Open = ({ note }: { note?: boolean }) => (
  <>
    <path className="mk-fill-ink" d="M131 125L161 92L178 103L215 94L205 110L256 128L182 147Z" />
    <path className="mk-fill-face" d="M161 92L230 74Q235 74 238 79Q240 85 233 88L179 103Q170 104 161 92Z" />
    <path className="mk-fill-face" d="M189 111L205 107L256 128L224 133Z" />
    {note && (
      <g className="mk-note">
        <path className="mk-fill-red" d="M184 40H206V54H184Z" />
      </g>
    )}
    <Faces />
    <path className="mk-fill-red" d="M175 125L204 118V131L182 147Z" />
    <path className="mk-fill-flap" d="M131 125L159 118L193 133L182 147Z" />
  </>
);

function pose(state: MascotState, eyesOnly: boolean) {
  const arcs = (
    <g className="mk-recall-arcs mk-stroke-red" fill="none" strokeWidth="2.6" strokeLinecap="round">
      <path d="M244 70Q252 78 244 88" />
      <path d="M251 63Q264 78 251 95" />
    </g>
  );
  switch (state) {
    case 'idle':
      return [<Closed key="b" />, <Eyes key="e" />];
    case 'sleep':
      return [<Closed key="b" />, <Arcs key="e" d={SHUT} />];
    case 'wake':
      return [<Open key="b" />, <Eyes key="e" />];
    case 'saving':
      return [<Open key="b" note />, <Arcs key="e" d={HAPPY} />];
    case 'recall':
      return [<Open key="b" />, <Eyes key="e" />, ...(eyesOnly ? [] : [arcs])];
  }
}

export default function Mascot({ state, crop = 'full', size = crop === 'eyes' ? 64 : 96, blinkMs = [6000, 9000] }: Props) {
  const reduced = useReducedMotion();
  const [blink, setBlink] = useState(false);
  const [lo, hi] = blinkMs;
  useEffect(() => {
    setBlink(false);
    if (state !== 'idle' || reduced) return;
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
  }, [state, reduced, lo, hi]);

  const eyes = crop === 'eyes';
  const parts = pose(state, eyes);
  return (
    <svg
      className="mascot"
      aria-hidden="true"
      focusable="false"
      data-state={state}
      data-crop={crop}
      data-blinking={blink}
      width={size}
      height={eyes ? (size * 3) / 4 : (size * 268) / 190}
      viewBox={eyes ? '186 145 64 48' : '100 0 190 268'}
    >
      {eyes ? (
        // the box's ink face, so the eyes read on any ground; only the eyes and arcs of the pose
        <>
          <rect className="mk-fill-ink" x="186" y="145" width="64" height="48" />
          <g data-pose={state}>{parts.slice(1)}</g>
        </>
      ) : (
        <g data-pose={state}>
          <Legs />
          {parts}
        </g>
      )}
    </svg>
  );
}
