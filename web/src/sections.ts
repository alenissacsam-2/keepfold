import { t } from './i18n';
import {
  Activity, Building2, Cpu, FolderOpen, Globe, House, Inbox, MessageSquare, Plug, ScrollText,
  SlidersHorizontal, Sunset, UserRound,
  type LucideIcon,
} from 'lucide-react';

// The twelve section ids, in the rail's and the boot's order (tests/test_web_shell.py pins them). Titles and
// ledes are the words of the page.
export const SECTIONS = ['tonight', 'setup', 'chat', 'status', 'review', 'xray', 'connect', 'llm', 'browse', 'vault', 'about', 'business'] as const;
export type SectionId = (typeof SECTIONS)[number];
export const isSection = (s: string): s is SectionId => (SECTIONS as readonly string[]).includes(s);

type Meta = { title: string; lede: string; icon: LucideIcon };
export const META: Record<SectionId, Meta> = {
  tonight: { title: t('Today’s wrap-up'), icon: Sunset, lede: t('Close the day: what happened, what waits for you, what comes tomorrow.') },
  setup: { title: t('Setup'), icon: SlidersHorizontal, lede: t('Get Keepfold working on this computer, one step at a time. Every step can be skipped and done later.') },
  chat: { title: t('Chat'), icon: MessageSquare, lede: t('Talk with a model on this computer about your notes, saved AI chats, mistakes and browsing. Each answer shows the pages it used.') },
  status: { title: t('Status'), icon: Activity, lede: t('Each part of Keepfold on this computer, and what to do when one needs you.') },
  review: { title: t('Needs you'), icon: Inbox, lede: t('Lines about you and your rules that wait for your own click. A teaching rule an AI app suggests applies only after you approve it here.') },
  xray: { title: t('What AI apps were told'), icon: ScrollText, lede: t('What Keepfold told each AI app about you in its first calls: the pages and lines it served, and what it cut for space. Pin a page or line to have it served every time; mute one to keep it out. Private pages show only as “a private page”.') },
  connect: { title: t('Connect AI apps'), icon: Plug, lede: t('Tick each AI app that should use Keepfold. Apply adds Keepfold to the ticked ones and removes it from the others, after showing exactly which files change. Every file is backed up first.') },
  llm: { title: t('Local model'), icon: Cpu, lede: t('An optional small AI that runs on this computer. Chat answers with it, and the browse import uses it to sort your browsing into topics. Nothing is sent anywhere.') },
  browse: { title: t('Browsing'), icon: Globe, lede: t('Your browsing, kept on this computer. This page only ever shows counts, never page titles, addresses or searches.') },
  vault: { title: t('Dashboard and notes folder'), icon: FolderOpen, lede: t('Your notes folder, its dashboard, backups and health checks.') },
  about: { title: t('About you'), icon: UserRound, lede: t('What you use Keepfold for, your goals and some starter playbooks. Goals you change here are saved as your own words.') },
  business: { title: t('Business'), icon: Building2, lede: t('Run a team server for your firm’s AI apps, join one, or stay on your own for now. Your own notes stay on this computer either way.') },
};

// The rail and the narrow select hold the same groups in the same order (index.html's). Home is a
// link to `/`, not a section.
export type NavId = 'home' | SectionId;
export const HOME = { title: t('Home'), icon: House };
export const GROUPS: { id: string; title: string; items: NavId[] }[] = [
  { id: 'day', title: t('Every day'), items: ['home', 'tonight', 'chat', 'review'] },
  { id: 'setup', title: t('Your setup'), items: ['setup', 'connect', 'llm', 'browse', 'about', 'business'] },
  { id: 'check', title: t('Check'), items: ['status', 'xray', 'vault'] },
];
