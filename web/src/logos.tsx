import { Bot } from 'lucide-react';
import type { ReactNode } from 'react';

/* Small monochrome marks for the AI apps, drawn here (no download, no CDN) in the text colour, for naming an app next to its
   name. They are simplified shapes, not the vendors' artwork. */
const G = ({ children }: { children: ReactNode }) => (
  <svg className="app-logo" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    {children}
  </svg>
);

const rays = [0, 45, 90, 135, 180, 225, 270, 315];
const MARKS: Record<string, ReactNode> = {
  claude: <G>{rays.map((a) => <path key={a} d="M12 3.5V8" strokeWidth="2.4" transform={`rotate(${a} 12 12)`} />)}</G>,
  chatgpt: <G>{[0, 60, 120].map((a) => <rect key={a} x="8.5" y="2.5" width="7" height="19" rx="3.5" transform={`rotate(${a} 12 12)`} />)}</G>,
  gemini: <G><path d="M12 2.5C12.7 8 16 11.3 21.5 12C16 12.7 12.7 16 12 21.5C11.3 16 8 12.7 2.5 12C8 11.3 11.3 8 12 2.5Z" fill="currentColor" stroke="none" /></G>,
  cursor: <G><path d="M12 2.5L20.5 7.5V16.5L12 21.5L3.5 16.5V7.5Z" /><path d="M12 12L20.5 7.5M12 12V21.5M12 12L3.5 7.5" /></G>,
  codex: <G><rect x="3" y="4" width="18" height="16" rx="4.5" /><path d="M8 10l3 2.5L8 15M13 15h3.5" /></G>,
  lmstudio: <G><path d="M5 5h9M8 10h11M5 15h9M8 20h11" strokeWidth="2.6" /></G>,
  ollama: <G><path d="M7.5 9V4.5a1.5 1.5 0 0 1 3 0V8M16.5 9V4.5a1.5 1.5 0 0 0-3 0V8" /><rect x="5.5" y="7.5" width="13" height="13" rx="6.5" /><path d="M9.5 13v.01M14.5 13v.01" strokeWidth="2.4" /></G>,
};

/** The mark of an AI app by its id (claude-code, cursor ...), or a plain bot for an app with none. */
export function AppLogo({ id }: { id: string }) {
  const key = /^claude/.test(id) ? 'claude' : /^(codex|openai)/.test(id) ? 'codex' : /^chatgpt/.test(id) ? 'chatgpt' : /^gemini/.test(id) ? 'gemini' : id;
  return <>{MARKS[key] ?? <Bot className="app-logo" size={20} strokeWidth={1.8} aria-hidden="true" focusable="false" />}</>;
}
