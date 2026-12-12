import type { ReactNode } from 'react';
import { chatScreen } from './screens/chat';
import { llmScreen } from './screens/llm';
import { setupScreen } from './screens/setup';
import { statusScreen } from './screens/status';
import type { SectionId } from './sections';

// A section's screen: given the answer of GET /api/<s>, what to draw. Wave 3 adds one entry per
// section (src/screens/<s>.tsx); a section with no entry shows the "not in the new design yet" sheet
// and asks the app for nothing. The one lifecycle for every screen is useSection (lifecycle.ts).
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Screen = (data: any) => ReactNode;
export const SCREENS: Partial<Record<SectionId, Screen>> = {
  chat: chatScreen,
  status: statusScreen,
  llm: llmScreen,
  setup: setupScreen,
};
