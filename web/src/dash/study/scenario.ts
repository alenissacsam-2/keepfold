import { createStore, useStore } from '../../store';
import { dash } from '../store';
import { availability, firstScenario, type Availability, type Scenario } from './model';

// The scenario chip the learner picked. The head (which holds the chips) and the body (which they reorder) both read it.
const picked = createStore({ scenario: null as Scenario | null });

/** The scenario in force: the pick when it still has data, else the first scenario that has. */
export function useScenario() {
  const home = useStore(dash).home;
  const choice = useStore(picked).scenario;
  const av: Record<Scenario, Availability> | null = home ? availability(home) : null;
  const scenario = av ? (choice && av[choice].on ? choice : firstScenario(av)) : null;
  return { home, av, scenario, pick: (s: Scenario) => picked.set({ scenario: s }) };
}
