// Whether two brain blobs draw the same scene. The server may send a blob again though nothing in it moved; the 3D stage is made for a blob, so an equal one
// must not replace the one it has (Stage3D.tsx). Lobe titles are left out: the stored blob has them worded, the incoming one has not.
const key = (b: unknown) => JSON.stringify(b, (k, v) => (k === 'title' ? undefined : v));

export const sameScene = (a: unknown, b: unknown): boolean => !!a && !!b && (a === b || key(a) === key(b));
