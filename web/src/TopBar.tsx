import Mascot from './Mascot';
import { QuitButton, ThemeToggle } from './Rail';
import { app } from './state';
import { useEyes } from './eyes';
import { route, show } from './route';
import { GROUPS, HOME, META, isSection } from './sections';
import { useStore } from './store';

// Under 720 px the rail becomes a top bar: the eyes, the native section select (three optgroups,
// as the rail's groups), the theme and Quit. There is no fold here.
export default function TopBar() {
  const cur = useStore(route).current;
  const { edition, review } = useStore(app);
  return (
    <nav className="topbar" aria-label="Sections">
      <div className="rail-eyes" data-eyes="">
        <Mascot state={useEyes()} crop="eyes" size={48} />
      </div>
      <select
        className="section-select"
        aria-label="Section"
        value={cur ?? ''}
        onChange={(e) => (e.target.value === 'home' ? location.assign('/') : isSection(e.target.value) && show(e.target.value, true))}
      >
        {GROUPS.map((g) => (
          <optgroup key={g.id} label={g.title}>
            {g.items.filter((id) => id !== 'business' || edition === 'business').map((id) => (
              <option key={id} value={id}>
                {id === 'home' ? HOME.title : META[id].title}{id === 'review' && review > 0 ? ` (${review})` : ''}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      <ThemeToggle />
      <QuitButton />
    </nav>
  );
}
