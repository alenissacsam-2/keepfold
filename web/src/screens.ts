import type { ReactNode } from 'react';
import { chatScreen } from './screens/chat';
import { connectScreen } from './screens/connect';
import { llmScreen } from './screens/llm';
import { appearanceScreen } from './screens/appearance';
import { routinesScreen } from './screens/routines';
import { devicesScreen } from './screens/devices';
import { phoneScreen } from './screens/phone';
import { aboutScreen } from './screens/about';
import { setupScreen } from './screens/setup';
import { browseScreen } from './screens/browse';
import { businessScreen } from './screens/business';
import { statusScreen } from './screens/status';
import { vaultScreen } from './screens/vault';
import { xrayScreen } from './screens/xray';
import type { SectionId } from './sections';
import { screen as reviewScreen } from './screens/review';
import { screen as tonightScreen } from './screens/tonight';

// A section's screen: given the answer of GET /api/<s>, what to draw. One entry per section
// (src/screens/<s>.tsx), so a section without a screen is a type error. The one lifecycle for every
// screen is useSection (lifecycle.ts).
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Screen = (data: any) => ReactNode;
// one `key: value` per line: test_web_lifecycle reads the keys from this file
export const SCREENS: Record<SectionId, Screen> = {
  chat: chatScreen,
  review: reviewScreen,
  tonight: tonightScreen,
  connect: connectScreen,
  status: statusScreen,
  vault: vaultScreen,
  xray: xrayScreen,
  llm: llmScreen,
  setup: setupScreen,
  browse: browseScreen,
  about: aboutScreen,
  business: businessScreen,
  appearance: appearanceScreen,
  routines: routinesScreen,
  devices: devicesScreen,
  phone: phoneScreen,
};
