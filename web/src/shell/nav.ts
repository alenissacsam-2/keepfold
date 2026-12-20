import { Brain, House, Inbox, Layers, Lock, MessageSquare, Sunset, type LucideIcon } from 'lucide-react';
import { t } from '../i18n';

// The one navigation both entries share. `/` (the dashboard) owns Home, Brain and Study; `/manage` (the app) owns the rest.
// An item owned by the other entry is a plain link (`/manage#chat`, `/#brain`); one owned by this entry is routed in place.
export type Entry = 'dash' | 'app';
export type NavId = 'home' | 'brain' | 'chat' | 'study' | 'review' | 'tonight' | 'settings';
export type Edition = 'student' | 'memory';
export type NavItem = { id: NavId; label: string; icon: LucideIcon; entry: Entry; hash: string };

export const ITEMS: Record<NavId, NavItem> = {
  home: { id: 'home', label: t('Home'), icon: House, entry: 'dash', hash: '#home' },
  brain: { id: 'brain', label: t('Brain'), icon: Brain, entry: 'dash', hash: '#brain' },
  chat: { id: 'chat', label: t('Chat'), icon: MessageSquare, entry: 'app', hash: '#chat' },
  study: { id: 'study', label: t('Study'), icon: Layers, entry: 'dash', hash: '#study' },
  review: { id: 'review', label: t('Needs you'), icon: Inbox, entry: 'app', hash: '#review' },
  tonight: { id: 'tonight', label: t('Wrap-up'), icon: Sunset, entry: 'app', hash: '#tonight' },
  settings: { id: 'settings', label: t('Vault & Settings'), icon: Lock, entry: 'app', hash: '#settings' },
};

/** The sidebar's places, in order: the student edition has Study between Chat and Needs you, the memory edition does not. */
export const places = (edition: Edition): NavItem[] =>
  (['home', 'brain', 'chat', ...(edition === 'student' ? ['study'] : []), 'review', 'tonight'] as NavId[]).map((id) => ITEMS[id]);

/** Where an item leads from the entry `here`: its own hash, or the other entry's page. */
export const hrefOf = (it: NavItem, here: Entry): string => (it.entry === here ? it.hash : (it.entry === 'app' ? '/manage' : '/') + it.hash);
