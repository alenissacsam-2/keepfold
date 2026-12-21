import { createContext } from 'react';

/** Opens the entry's search palette; the Shell provides it so the phone's top bar (PageHead) can draw its search button. */
export const SearchContext = createContext<(() => void) | null>(null);
