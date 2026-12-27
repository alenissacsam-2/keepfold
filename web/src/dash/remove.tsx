import { Trash2 } from 'lucide-react';
import { confirmDialog, toast } from '../feedback';
import { canMove } from '../motion';
import { createStore, useStore } from '../store';
import { t } from '../i18n';
import Tip from '../Tip';
import { dapi } from './api';
import { pollNow } from './store';

// Remove from Keepfold: the owner's own click on a page (a Just kept row, the reader's header). It names the page, says what it does and that it cannot be undone, then asks the app
// (POST /api/page/forget: keepfold.forget, the same one `keepfold forget` runs); the answer's receipt becomes one line. A row being removed fades out first (home.css [data-leaving]),
// then stays out of every list until the data catches up (`gone`: the poll may be a moment behind).
const removed = createStore({ leaving: [] as string[], gone: [] as string[] });
export const useRemoved = () => useStore(removed);

const EXIT_MS = 180;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** The forget wording the Needs you cards use, for a whole page. */
export function askRemove(id: string, title: string, done?: () => void) {
  // the same four "cannot remove" lines as docs/PRIVACY.md ("What it cannot remove") and the receipt
  const stays = [
    t("The vault's git history: every old version of the page stays there."),
    t('Backups: the zips in `.keepfold/backups/` and any made with `keepfold backup --to`.'),
    t('Raw exports under `raw/` and the export files you imported, wherever you saved them.'),
    t("What AI apps already received: their own chat histories, memories and Claude Code's transcripts in `~/.claude/projects`."),
  ];
  confirmDialog({
    title: t('Remove “{title}” from Keepfold?', { title }),
    ok: t('Remove'),
    cancelFirst: true,
    body: (
      <>
        <p>{t('It is removed everywhere Keepfold keeps it: the page, search and the logs. This cannot be undone.')}</p>
        <p>{t('What Keepfold cannot remove:')}</p>
        <ul>{stays.map((s) => <li key={s}>{s}</li>)}</ul>
      </>
    ),
    run: async () => {
      let receipt: { receipt_lines?: string[]; removed?: number };
      try {
        receipt = await dapi('/api/page/forget', { id });
      } catch (e) {
        toast.error((e as Error).message);
        return;
      }
      removed.set({ leaving: [...removed.get().leaving, id] });
      if (canMove()) await sleep(EXIT_MS);
      removed.set({ leaving: removed.get().leaving.filter((x) => x !== id), gone: [...removed.get().gone, id] });
      void pollNow(); // the page leaves the data, so every list drops it
      // the receipt's own lines follow the one-line summary, so what stayed and what was swept is on screen
      const lines = (receipt.receipt_lines ?? []).join(' ');
      toast([t('Removed “{title}”. Keepfold cleaned {n} places.', { title, n: String(receipt.removed ?? 0) }), lines].filter(Boolean).join(' '), { kind: 'ok', long: true });
      done?.();
    },
  });
}

/** The small icon button: hidden until the row is hovered or holds focus (always shown on touch widths, home.css .hm-remove). */
export function RemoveBtn({ id, title, className = 'dbtn hm-remove', side = 'left', done }: { id: string; title: string; className?: string; side?: 'left' | 'bottom'; done?: () => void }) {
  const label = t('Remove from Keepfold');
  return (
    <Tip label={label} side={side}>
      <button type="button" className={className} aria-label={`${label}: ${title}`} onClick={() => askRemove(id, title, done)}>
        <Trash2 size={16} strokeWidth={1.75} aria-hidden="true" />
      </button>
    </Tip>
  );
}
