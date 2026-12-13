import Mascot from './Mascot';
import { useEyes } from './eyes';
import { route } from './route';
import { META } from './sections';
import { useStore } from './store';
import './tabbar.css';

// Under 900 px the rail becomes an ink top bar: the live mascot at the left, the screen's title at the right. The sections
// are in the tab bar (TabBar.tsx) and its More sheet; theme and Quit are in the sheet. The h1 below names the screen for
// assistive tech, so the title here is decoration (aria-hidden); the bar is not a landmark.
export default function TopBar() {
  const cur = useStore(route).current;
  return (
    <div className="topbar">
      <div className="rail-eyes" data-eyes="">
        <Mascot state={useEyes()} crop="bar" size={34} />
      </div>
      {cur && <p className="topbar-title" aria-hidden="true">{META[cur].title}</p>}
    </div>
  );
}
