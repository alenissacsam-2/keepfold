import type { ComponentProps } from 'react';
import { Button } from './settings/ui';
import { t } from './i18n';
import { jobLabel } from './jobnames';
import { useJobWait } from './job';

/** A button that starts a job. The server runs one job at a time, so while another runs this one says what it waits for.
 *  Its accessible name follows the visible words while it waits (an aria-label would hide them).
 *  It is aria-disabled, not disabled: a disabled button drops keyboard focus when its own job starts (the one it just clicked), so focus stays and the click is ignored. */
export function StartButton({ disabled, onClick, children, ...rest }: ComponentProps<typeof Button>) {
  const wait = useJobWait();
  return (
    <Button {...rest} aria-label={wait ? undefined : rest['aria-label']} aria-disabled={wait ? true : undefined} disabled={disabled}
      onClick={wait ? undefined : onClick}>
      {wait ? t('Waiting for {job}', { job: jobLabel(wait) }) : children}
    </Button>
  );
}
