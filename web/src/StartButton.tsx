import type { ComponentProps } from 'react';
import { Button } from './settings/ui';
import { t } from './i18n';
import { useJobWait } from './job';

/** A button that starts a job. The server runs one job at a time, so while another runs this one is disabled and says what it waits for.
 *  Its accessible name follows the visible words while it waits (an aria-label would hide them). */
export function StartButton({ disabled, children, ...rest }: ComponentProps<typeof Button>) {
  const wait = useJobWait();
  return (
    <Button {...rest} aria-label={wait ? undefined : rest['aria-label']} disabled={disabled || !!wait}>
      {wait ? t('Waiting for {job}', { job: wait }) : children}
    </Button>
  );
}
