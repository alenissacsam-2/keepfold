/* Pre: code text the user copies (data-user-content: never translated, the pseudo sweep skips it) (a command, a file path, a config snippet, a prompt): an inset kraft sheet,
   --font-code at 14 px, a Copy button at its top right (the copy check). It wraps (pre-wrap, anywhere), so
   320 px never scrolls sideways. Under 480 px the button sits above the text, still at the right.
   Inline code is a plain <code>; theme.css gives it the same font. Everything else stays Anek.

   Props:
     text   the exact text; it is set as text (never HTML) and is what Copy writes
     fail   what Copy says when the clipboard is blocked (an error toast); default "Copy failed; select the text and copy it." */
import CopyButton from './CopyButton';
import { t } from './i18n';

export default function Pre({ text, fail = t('Copy failed; select the text and copy it.') }: { text: string; fail?: string }) {
  return (
    <div className="pre inset">
      <pre data-user-content>{text}</pre>
      <div className="pre-copy"><CopyButton text={() => text} fail={fail} /></div>
    </div>
  );
}
