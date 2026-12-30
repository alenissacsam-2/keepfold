import { t } from './i18n';
import {
  Activity, Building2, CalendarClock, Cpu, FolderOpen, Globe, Inbox, MessageSquare, Plug, ScrollText,
  Laptop, Palette, Smartphone, SlidersHorizontal, Sunset, UserRound,
  type LucideIcon,
} from 'lucide-react';

// The sixteen page bodies the app draws, in the boot's order (tests/test_web_shell_jobs.py pins them). Titles and ledes are the
// words of the page. Chat, Needs you and Wrap-up are places of their own; the other thirteen are the sub-pages of Vault & Settings.
export const SECTIONS = ['tonight', 'setup', 'chat', 'status', 'review', 'xray', 'connect', 'llm', 'browse', 'vault', 'about', 'business', 'appearance', 'routines', 'devices', 'phone'] as const;
export type SectionId = (typeof SECTIONS)[number];
export const isSection = (s: string): s is SectionId => (SECTIONS as readonly string[]).includes(s);

type Meta = { title: string; lede: string; icon: LucideIcon };
export const META: Record<SectionId, Meta> = {
  tonight: { title: t('Today’s wrap-up'), icon: Sunset, lede: t('What happened today, what waits for you, what is due tomorrow.') },
  setup: { title: t('Setup'), icon: SlidersHorizontal, lede: t('Get Keepfold working here, one step at a time. Skip any step.') },
  chat: { title: t('Chat'), icon: MessageSquare, lede: t('Ask your notes. Answers show the pages they used.') },
  status: { title: t('Status'), icon: Activity, lede: t('How each part of Keepfold is doing, and what to do about a problem.') },
  review: { title: t('Needs you'), icon: Inbox, lede: t('Lines about you that wait for your click.') },
  xray: { title: t('What AI apps were told'), icon: ScrollText, lede: t('The pages and lines each AI app was served.') },
  connect: { title: t('Connect AI apps'), icon: Plug, lede: t('Choose the AI apps that use Keepfold. Files are backed up first.') },
  llm: { title: t('Local model'), icon: Cpu, lede: t('An optional small AI that runs on this computer. Nothing is sent.') },
  browse: { title: t('Browsing'), icon: Globe, lede: t('Your browsing, kept here. This page shows counts only.') },
  vault: { title: t('Dashboard and notes folder'), icon: FolderOpen, lede: t('Your notes folder, its dashboard, backups and health checks.') },
  about: { title: t('About you'), icon: UserRound, lede: t('What you use Keepfold for, and your goals.') },
  appearance: { title: t('Appearance & sound'), icon: Palette, lede: t('Theme, language, sounds, the mascot and the capture key.') },
  routines: { title: t('Routines'), icon: CalendarClock, lede: t('Jobs Keepfold does for you on a schedule. Switch one off, or run it once to see it work.') },
  devices: { title: t('Devices'), icon: Laptop, lede: t('Computers that share your notes through a sync folder. A short code adds a new one.') },
  phone: { title: t('Phone'), icon: Smartphone, lede: t('Capture, check what is due and do your daily review from Telegram on your phone. Off until you switch it on.') },
  business: { title: t('Keepfold Teams'), icon: Building2, lede: t('Run a team server, join one, or stay on your own for now.') },
};

// A page of the app is a section body, or the Vault & Settings index. Sub-pages live at #settings/<id>; the bare ids
// (#setup, #xray, #status ...) of the old rail still open the same page.
export const SUBS: SectionId[] = ['setup', 'connect', 'llm', 'browse', 'about', 'business', 'status', 'xray', 'vault', 'appearance', 'routines', 'devices', 'phone'];
export type PageId = SectionId | 'settings';
export const SETTINGS = { title: t('Vault & Settings'), lede: t('Your notes, your AI apps, and how Keepfold looks and sounds.') };
export const isSub = (id: PageId | null): id is SectionId => !!id && (SUBS as string[]).includes(id);

/** Which sidebar place a page lights: Chat, Needs you and Wrap-up are their own, everything else is Vault & Settings. */
export const placeOf = (id: PageId | null): 'chat' | 'review' | 'tonight' | 'settings' | null =>
  id === null ? null : id === 'chat' || id === 'review' || id === 'tonight' ? id : 'settings';

/** The address of a page: #chat, #settings, #settings/xray. */
export const hashOf = (id: PageId): string => (isSub(id) ? `#settings/${id}` : '#' + id);

// words an old link may carry (the app's own messages and the docs name them)
const ALIAS: Record<string, PageId> = { updates: 'status', help: 'settings', 'import-claude': 'setup', you: 'about', timeline: 'tonight' };
/** A hash (without the #) to a page, or null when it names none. */
export function parseHash(h: string): PageId | null {
  const id = h.startsWith('settings/') ? h.slice(9) : h;
  if (id === 'settings') return 'settings';
  return ALIAS[id] ?? (isSection(id) ? id : null);
}
