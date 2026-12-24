import { createContext, type ReactNode } from 'react';

/** Opens the entry's search palette; the Shell provides it so the phone's top bar (PageHead) can draw its search button. */
export const SearchContext = createContext<(() => void) | null>(null);

/** Something the Shell's page heads draw at the left of their pill row (the dashboard's update chip). It lives in the head, not above it, so its arrival never moves the page. */
export const HeadExtraContext = createContext<ReactNode>(null);

/** The privacy pill a live page head draws when it is given none: the app's button that opens What can leave this computer in place. The snapshot gives none, so its head keeps the plain pill. */
export const PillContext = createContext<ReactNode>(null);
