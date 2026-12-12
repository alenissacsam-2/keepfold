import Mascot, { type MascotState } from './Mascot';

const STATES: MascotState[] = ['idle', 'wake', 'saving', 'recall', 'sleep'];

// Shown at #mascot (#mascot-fast shortens the blink wait, for the tests). Every state, both crops, both themes.
export default function MascotStory() {
  const fast = location.hash === '#mascot-fast';
  return (
    <main className="mk-story">
      {(['light', 'dark'] as const).map((theme) => (
        <section key={theme} className="mk-panel" data-theme={theme}>
          {STATES.map((s) => (
            <div key={s} className="mk-cell">
              <Mascot state={s} blinkMs={fast ? [150, 250] : undefined} />
              <Mascot state={s} crop="eyes" blinkMs={fast ? [150, 250] : undefined} />
              <span>{s}</span>
            </div>
          ))}
        </section>
      ))}
    </main>
  );
}
