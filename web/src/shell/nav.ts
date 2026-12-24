import { SlidersHorizontal, type LucideIcon } from 'lucide-react';
import { BrainGlyph, ChatGlyph, HomeGlyph, InboxGlyph, StudyGlyph, SunsetGlyph } from '../kit';
import { t } from '../i18n';
import { createStore } from '../store';
import { LIVE } from '../dash/mode';

// The one navigation both groups share: Home, Brain and Study are the dashboard group, the rest the app group. One document hosts both (App.tsx),
// so every item is routed in place; the snapshot (dash.tsx) shows the dashboard rows only.
export type Entry = 'dash' | 'app';
export type NavId = 'home' | 'brain' | 'chat' | 'study' | 'review' | 'tonight' | 'settings';
export type Edition = 'student' | 'memory';
export type NavItem = { id: NavId; label: string; icon: LucideIcon; entry: Entry; hash: string; /** the page is a night stage: the whole frame wears the night set, whichever sky or theme is on */ night?: true };

export const ITEMS: Record<NavId, NavItem> = {
  home: { id: 'home', label: t('Home'), icon: HomeGlyph, entry: 'dash', hash: '#home' },
  brain: { id: 'brain', label: t('Brain'), icon: BrainGlyph, entry: 'dash', hash: '#brain', night: true },
  chat: { id: 'chat', label: t('Chat'), icon: ChatGlyph, entry: 'app', hash: '#chat' },
  study: { id: 'study', label: t('Study'), icon: StudyGlyph, entry: 'dash', hash: '#study' },
  review: { id: 'review', label: t('Needs you'), icon: InboxGlyph, entry: 'app', hash: '#review' },
  tonight: { id: 'tonight', label: t('Wrap-up'), icon: SunsetGlyph, entry: 'app', hash: '#tonight' },
  settings: { id: 'settings', label: t('Vault & Settings'), icon: SlidersHorizontal, entry: 'app', hash: '#settings' },
};

/** The sidebar's places, in order: the student edition has Study between Chat and Needs you, the memory edition does not. */
export const places = (edition: Edition): NavItem[] =>
  (['home', 'brain', 'chat', ...(edition === 'student' ? ['study'] : []), 'review', 'tonight'] as NavId[]).map((id) => ITEMS[id]);

let isApp: (name: string) => boolean = () => false;
/** The app registers how to tell its page names (route.ts); the snapshot has no app, so there no name is one. */
export const knowApp = (f: (name: string) => boolean) => { isApp = f; };

/** Which group is on screen: only the two routers set it (route.ts, dash/route.ts). The snapshot is the dashboard group alone. */
export const where = createStore({ g: (LIVE ? groupOf(location.hash) : 'dash') as Entry });

/** The group an address belongs to: Home, Brain, Study (and the old names #library, #ideas, and a #read= link) are the dashboard's, an app page name is the app's;
 *  a bare or unknown address goes by the path: `/` is Home, `/manage` the app's own pick (Status, or where Setup is due). */
export function groupOf(hash: string): Entry {
  const h = hash.replace(/^#/, '').split('/')[0];
  if (['home', 'brain', 'study', 'library', 'ideas'].includes(h) || h.startsWith('read=')) return 'dash';
  return h && isApp(h) ? 'app' : location.pathname === '/manage' ? 'app' : 'dash';
}
