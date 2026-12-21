import { t } from '../../i18n';

/** The Brain section of Help's keyboard list: the page's own keys (dash/keys.ts handles / and V). */
export const BRAIN_KEYS: { k: string; t: string }[] = [
  { k: t('In the Brain'), t: t('/ goes to the filter (Esc clears it and leaves it), V switches between the Brain, the Galaxy and the List') },
  { k: t('In the Brain and the Galaxy'), t: t('drag to turn, scroll or + and − to zoom, 0 fits the whole view, arrows turn, Esc goes back a level or closes the card') },
  { k: t('In the Brain and the Galaxy'), t: t('E fills the window with the stage and Esc leaves it, R lights each concept by how well you remember it today') },
  { k: t('In the map'), t: t('drag to move, scroll or + and − to zoom, 0 fits the whole map, arrows move, Esc closes the card') },
  { k: t('In the map'), t: t('each cluster name is a button: Tab reaches it, Enter opens its card') },
];
