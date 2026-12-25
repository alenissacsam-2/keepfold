import './mascot.css';

/* The Keepfold logo: the mascot's box (greige left face with one crease line, ink right face with two paper
   eyes, the vermilion flap in the top slot) and the wordmark "keepfold" (Mona Sans, 118 % width, weight 820,
   -0.035em, drawn as paths so it needs no font). Geometry is the owner's keepfold.svg (docs/images/brand/
   mascot). Legs from 48 px up; the box alone from 17 to 47 px; at 16 px or less the crease and the lid go
   and the eyes grow. `on="ink"` gives the ink face a crease hairline so it reads on an ink bar; the dark
   theme does the same on `paper` (logo.css rules in mascot.css). */

type Props = {
  /** the mark's height in px (the lockup's mark; the mark alone fits a size x size square) */
  size?: number;
  variant?: 'mark' | 'lockup';
  /** the ground the logo sits on: paper (light) or ink (the frame) */
  on?: 'paper' | 'ink';
  /** an accessible name for a mark that stands alone; the lockup is always named Keepfold */
  label?: string;
};

export const WORD = 'M49 0V-729H242.2V-341.9L301.4 -401.1L449.7 -540.9H689.2L449 -325.3L693.7 0H458L343.1 -158.5L310.8 -208.4L242.2 -146.8V0H49ZM951.4 9.8Q852.5 9.8 782.6 -24.8Q712.8 -59.5 675.6 -121.6Q638.5 -183.8 638.5 -266.6Q638.5 -355.9 677.3 -419.2Q716.1 -482.6 786.6 -516.3Q857.1 -550 951.8 -550Q1060.8 -550 1132.5 -509Q1204.1 -468 1236.2 -394.9Q1268.4 -321.9 1257.8 -225.3H837.8Q838.5 -192.8 853.8 -170.7Q869.1 -148.6 896.4 -137.4Q923.8 -126.1 959.6 -126.1Q999.1 -126.1 1028.1 -139.7Q1057.1 -153.3 1065.6 -174.4H1253.4Q1243.6 -116.5 1202.8 -75.3Q1161.9 -34.1 1097.4 -12.2Q1032.8 9.8 951.4 9.8ZM833.5 -319.7 825.1 -331.2H1076L1065.9 -320.5Q1065.9 -352.5 1052.7 -374.6Q1039.5 -396.7 1014 -408Q988.5 -419.4 951.8 -419.4Q915.9 -419.4 889.8 -407.4Q863.7 -395.4 849.4 -373.1Q835.1 -350.7 833.5 -319.7ZM1588.4 9.8Q1489.5 9.8 1419.6 -24.8Q1349.8 -59.5 1312.6 -121.6Q1275.5 -183.8 1275.5 -266.6Q1275.5 -355.9 1314.3 -419.2Q1353.1 -482.6 1423.6 -516.3Q1494.1 -550 1588.8 -550Q1697.8 -550 1769.5 -509Q1841.1 -468 1873.2 -394.9Q1905.4 -321.9 1894.8 -225.3H1474.8Q1475.5 -192.8 1490.8 -170.7Q1506.1 -148.6 1533.4 -137.4Q1560.8 -126.1 1596.6 -126.1Q1636.1 -126.1 1665.1 -139.7Q1694.1 -153.3 1702.6 -174.4H1890.4Q1880.6 -116.5 1839.8 -75.3Q1798.9 -34.1 1734.4 -12.2Q1669.8 9.8 1588.4 9.8ZM1470.5 -319.7 1462.1 -331.2H1713L1702.9 -320.5Q1702.9 -352.5 1689.7 -374.6Q1676.5 -396.7 1651 -408Q1625.5 -419.4 1588.8 -419.4Q1552.9 -419.4 1526.8 -407.4Q1500.7 -395.4 1486.4 -373.1Q1472.1 -350.7 1470.5 -319.7ZM1928 167V-540.9H2110.3L2116.8 -462.4H2123.9Q2145.8 -501.2 2192 -525.3Q2238.2 -549.5 2307.9 -549.5Q2364.3 -549.5 2410 -530.2Q2455.6 -511 2489 -474.8Q2522.4 -438.7 2540.4 -386.8Q2558.5 -335 2558.5 -269.8Q2558.5 -183.6 2527.1 -120.8Q2495.8 -58 2439.1 -24.1Q2382.4 9.9 2306.7 9.9Q2266.8 9.9 2231.4 -0.9Q2196.1 -11.6 2169.6 -31.3Q2143.1 -51 2127.3 -78.1H2120.5V167H1928ZM2243.2 -137.1Q2281.3 -137.1 2308.2 -152.7Q2335.2 -168.2 2350 -198.1Q2364.8 -228.1 2364.8 -269.8Q2364.8 -312.2 2350.5 -341.6Q2336.1 -371 2309.2 -386.7Q2282.4 -402.4 2244.5 -402.4Q2204.8 -402.4 2177 -387.1Q2149.1 -371.7 2134.8 -345Q2120.5 -318.2 2120.5 -283.4V-257.1Q2120.5 -222.3 2135.1 -195.2Q2149.7 -168.1 2177.4 -152.6Q2205.2 -137.1 2243.2 -137.1ZM2643.9 0V-394.2H2555.5V-541H2643.9V-580.2Q2643.9 -652.1 2689.1 -690.5Q2734.3 -729 2818.6 -729H2959.4V-604.4H2881.6Q2858.4 -604.4 2847.4 -595.6Q2836.4 -586.7 2836.4 -566.3V-541H2949.2V-394.2H2836.4V0H2643.9ZM3256.5 9.9Q3185.4 9.9 3127.4 -8.6Q3069.5 -27.2 3027.8 -63.2Q2986.1 -99.3 2963.5 -151.4Q2941 -203.5 2941 -270.3Q2941 -358 2979.8 -420.6Q3018.6 -483.3 3089.3 -517Q3160 -550.7 3256.5 -550.7Q3327.6 -550.7 3385.5 -532.1Q3443.4 -513.6 3485.1 -477.5Q3526.8 -441.4 3549.3 -389.4Q3571.8 -337.4 3571.8 -270.3Q3571.8 -183.7 3533.4 -120.6Q3494.9 -57.5 3424.4 -23.8Q3353.9 9.9 3256.5 9.9ZM3256.5 -138.5Q3295.9 -138.5 3323.3 -153.9Q3350.8 -169.3 3365.1 -199Q3379.3 -228.6 3379.3 -270.3Q3379.3 -302.2 3371.2 -326.9Q3363 -351.6 3347.4 -368.5Q3331.8 -385.4 3308.9 -394.2Q3286 -402.9 3256.5 -402.9Q3217.7 -402.9 3190.2 -387.5Q3162.7 -372.1 3148.5 -342.6Q3134.2 -313 3134.2 -270.3Q3134.2 -238.5 3142.3 -214.1Q3150.5 -189.7 3166.1 -172.9Q3181.8 -156 3204.5 -147.3Q3227.1 -138.5 3256.5 -138.5ZM3603 0V-729H3795.5V0H3603ZM4079.3 9.1Q4023 9.1 3977 -10.2Q3931 -29.5 3897.6 -66.1Q3864.3 -102.7 3846.3 -154.6Q3828.2 -206.5 3828.2 -270.9Q3828.2 -357.5 3859.7 -420.2Q3891.2 -482.9 3948.2 -516.8Q4005.2 -550.8 4080.5 -550.8Q4120.8 -550.8 4155.9 -540.4Q4191 -530 4217.6 -510.4Q4244.3 -490.8 4259.4 -462.8H4266.8V-729H4459.4V0H4276.2L4270.6 -78.3H4262.5Q4241.5 -39.7 4195.2 -15.3Q4148.9 9.1 4079.3 9.1ZM4143.3 -138Q4182.5 -138 4210 -153.2Q4237.5 -168.5 4251.8 -195.7Q4266.2 -223 4266.2 -258V-283.8Q4266.2 -319.4 4251.6 -346.2Q4237 -372.9 4209.9 -388Q4182.9 -403.1 4144.5 -403.1Q4106 -403.1 4078.7 -387.6Q4051.4 -372.1 4036.9 -342.6Q4022.5 -313.1 4022.5 -270.9Q4022.5 -229.7 4036.7 -199.7Q4050.9 -169.8 4078 -153.9Q4105 -138 4143.3 -138Z';
export const W = 0.19; // wordmark units (1000 per em) to mark units
export const WORD_X = 286 - 49 * W; // the k's stem sits 22 units right of the box
const LEGS_MIN = 48;
const SMALL = 16;

/** The mark's shapes in paint order, class first (mascot.css gives each its fill; the numbers are comma-separated so the string checks do not take them for prose); `full` ones go at 16 px and under. The share card paints the same paths on a canvas (cardArt.ts). */
export const MARK_PATHS: [cls: string, d: string, full?: true][] = [
  ['mk-fill-ink', 'M131,125L161,92L178,103L215,94L205,110L256,128L182,147Z'],
  ['mk-fill-face', 'M161,92L230,74Q235,74,238,79Q240,85,233,88L179,103Q170,104,161,92Z', true],
  ['mk-fill-face', 'M189,111L205,107L256,128L224,133Z'],
  ['mk-fill-face', 'M131,125L182,147V226L131,203Z'],
  ['mk-fill-crease', 'M131,125L157,174L182,226L155,176ZM182,147L156,177L131,203L158,174Z', true],
  ['mk-fill-ink', 'M182,147L256,128V206L182,226Z'],
  ['mk-fill-red', 'M175,125L204,118V131L182,147Z'],
  ['mk-fill-flap', 'M131,125L159,118L193,133L182,147Z'],
];
export const LEG_PATHS = ['M154,214L166,218L149,257H141Z', 'M188,225L198,222L197,246H190Z', 'M220,216L230,213L245,257H237Z'];

const Legs = () => (
  <g className="lg-legs mk-fill-ink">
    {LEG_PATHS.map((d) => <path key={d} d={d} />)}
  </g>
);
const Hair = () => <path className="lg-hair" fill="none" strokeWidth="6.3" strokeLinejoin="round" strokeLinecap="round" d="M182 147L256 128V206L182 226" />;
const Eyes = ({ r, tiny }: { r: number; tiny: boolean }) => (
  <g className="mk-fill-eye">
    <circle cx={tiny ? 204 : 203} cy={tiny ? 178 : 176} r={r} />
    <circle cx={tiny ? 237 : 238} cy={tiny ? 169 : 166} r={r} />
  </g>
);

// the box without legs; `tiny` drops the lid and the crease (16 px and under)
const Box = ({ tiny, eye }: { tiny: boolean; eye: number }) => (
  <>
    {MARK_PATHS.filter(([, , full]) => !tiny || !full).map(([cls, d]) => <path key={d} className={cls} d={d} />)}
    <Eyes r={eye} tiny={tiny} />
    <Hair />
  </>
);

function Mark({ size, legs, tiny }: { size: number; legs: boolean; tiny: boolean }) {
  return (
    <>
      {legs && <Legs />}
      <Box tiny={tiny} eye={tiny ? 9 : size <= 32 ? 6.5 : 5} />
    </>
  );
}

export default function Logo({ size = 32, variant = 'mark', on = 'paper', label }: Props) {
  const legs = size >= LEGS_MIN, tiny = size <= SMALL;
  if (variant === 'mark') {
    const named = label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true };
    return (
      <svg className="logo" data-on={on} focusable="false" width={size} height={size} viewBox={tiny ? '125 101 136 130' : legs ? '124 68 140 192' : '124 68 140 162'} {...named}>
        <Mark size={size} legs={legs} tiny={tiny} />
      </svg>
    );
  }
  // the lockup: the mark left of the word, the feet (or the box's bottom) on the baseline
  const base = legs ? 257.5 : 226.5;
  const unit = size / (legs ? 192 : 162);
  const width = WORD_X + 4410 * W - 124, height = base + 167 * W - 68;
  return (
    <svg className="logo" data-on={on} focusable="false" role="img" aria-label="Keepfold" width={width * unit} height={height * unit} viewBox={`124 68 ${width} ${height}`}>
      <Mark size={size} legs={legs} tiny={false} />
      <path className="lg-word" transform={`translate(${WORD_X} ${base}) scale(${W})`} d={WORD} />
    </svg>
  );
}
