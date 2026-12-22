// Other words for a place or an action in the palette (the Superhuman habit): "revise" finds Study and Start review, "settings" finds Vault & Settings,
// a Hindi or a Malayalam word finds the same row. These are search keywords, never shown, so they sit outside the translation files. A needle
// matches when it is part of any of them. Keys are a nav id (shell/nav.ts), a settings page id (Palette.tsx) or an action id.
const WORDS: Record<string, string> = {
  home: 'today overview start होम आज घर ഹോം ഇന്ന്',
  brain: 'memory map notes graph ब्रेन दिमाग मैप തലച്ചോറ് ബ്രെയിൻ',
  chat: 'ask talk question assistant चैट बातचीत सवाल ചാറ്റ് ചോദ്യം',
  study: 'review revise revision practice quiz test flashcards learn अध्ययन पढ़ाई समीक्षा दोहराना अभ्यास പഠനം അവലോകനം',
  review: 'inbox suggestions approve confirm tasks सुझाव ശുപാർശ',
  tonight: 'night evening summary end of day wrap up शाम सारांश സായാഹ്നം',
  settings: 'preferences options configuration setup vault सेटिंग्स विकल्प ക്രമീകരണങ്ങൾ',
  connect: 'apps mcp integrate link जोड़ें ബന്ധിപ്പിക്കുക',
  appearance: 'colour color dark mode night day text size language sound रूप ध्वनि രൂപം ശബ്ദം',
  about: 'profile me goals who am i मेरे बारे में ഞാൻ',
  status: 'health problems update version check स्थिति നില',
  'act:review': 'start review revise revision practice quiz test समीक्षा शुरू दोहराएँ दोहराना അവലോകനം തുടങ്ങുക',
  'act:theme': 'theme dark light night day mode appearance थीम डार्क ലൈറ്റ് തീം',
};

/** The extra words for an id (an empty string when it has none). */
export const aliasesOf = (id: string): string => WORDS[id] ?? '';
/** Does `needle` (already lower case) appear in the text or in the id's other words? */
export const hasWord = (needle: string, id: string, text: string): boolean => (text + ' ' + aliasesOf(id)).toLowerCase().includes(needle);
