import { t } from './i18n';

// The server names every job in English (routes/*.py, jobs.start); that text is the stable key the pages
// compare. What a person reads goes through here: a known name is translated, an unknown one shows as sent.
// tests/test_job_names.py fails when a server job name has no entry below, so a new job cannot slip by.
const STATIC: Record<string, () => string> = {
  'Running the Chat test': () => t('Running the Chat test'),
  'Syncing your computers': () => t('Syncing your computers'),
  'Joining a computer': () => t('Joining a computer'),
  'Chat import': () => t('Chat import'),
  'Moving site pages into Keepfold': () => t('Moving site pages into Keepfold'),
  "Undoing an AI app's changes": () => t("Undoing an AI app's changes"),
  'Setting up the team server': () => t('Setting up the team server'),
  'Joining the team': () => t('Joining the team'),
  'Connecting AI apps': () => t('Connecting AI apps'),
  'Uninstalling Keepfold': () => t('Uninstalling Keepfold'),
  'Testing the local model': () => t('Testing the local model'),
  'Start at login': () => t('Start at login'),
  'Removing start at login': () => t('Removing start at login'),
  'Processing browsing': () => t('Processing browsing'),
  'Browse self-test': () => t('Browse self-test'),
  'Counting browser history': () => t('Counting browser history'),
  'Importing past history': () => t('Importing past history'),
  'Setting up the vault': () => t('Setting up the vault'),
  'Downloading the search model': () => t('Downloading the search model'),
  'Installing the speech model': () => t('Installing the speech model'),
  'Indexing your notes': () => t('Indexing your notes'),
  'Installing Ollama': () => t('Installing Ollama'),
  'Installing Git': () => t('Installing Git'),
  'Checking the room folders': () => t('Checking the room folders'),
  'Moving back to kind folders': () => t('Moving back to kind folders'),
  'Moving to room folders': () => t('Moving to room folders'),
  'Checking for updates': () => t('Checking for updates'),
  'Updating Keepfold': () => t('Updating Keepfold'),
  'Backing up your notes folder': () => t('Backing up your notes folder'),
  'Weekly backup': () => t('Weekly backup'),
  'Testing the newest backup': () => t('Testing the newest backup'),
  'Running the doctor': () => t('Running the doctor'),
  'Exporting a snapshot': () => t('Exporting a snapshot'),
  'Upgrading the notes': () => t('Upgrading the notes'),
  "Moving this computer's data out of the vault": () => t("Moving this computer's data out of the vault"),
  'Checking the file': () => t('Checking the file'),
  Importing: () => t('Importing'),
};
// names with a variable part (a model or app name): the known start is translated, the rest is the slot
const PATTERNS: [RegExp, (name: string) => string][] = [
  [/^Restarting (.+)$/, (name) => t('Restarting {name}', { name })],
  [/^Loading (.+)$/, (name) => t('Loading {name}', { name })],
  [/^Downloading (.+)$/, (name) => t('Downloading {name}', { name })],
  [/^Testing (.+)$/, (name) => t('Testing {name}', { name })],
  [/^Starting (.+)$/, (name) => t('Starting {name}', { name })],
  [/^Setting up (.+)$/, (name) => t('Setting up {name}', { name })],
];

/** The words to show for a server job name. */
export function jobLabel(name: string): string {
  const s = Object.hasOwn(STATIC, name) ? STATIC[name] : null;
  if (s) return s();
  for (const [re, say] of PATTERNS) {
    const m = re.exec(name);
    if (m) return say(m[1]);
  }
  return name;
}
