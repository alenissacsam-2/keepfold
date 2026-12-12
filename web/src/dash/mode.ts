// LIVE is decided once, at boot, from the one thing that tells the two modes apart: a snapshot
// (Export snapshot) carries its data in a JSON block; the app's live page has none and asks /api.
// Never re-decided: nothing here reads the document again.
export const BLOB = document.getElementById('data');
export const LIVE = !BLOB;
