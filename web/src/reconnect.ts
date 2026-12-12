import { createStore } from './store';

/* After a vault change whose answer says `reconnect`: the AI apps still name the old folder, and Connect's Apply moves them
   (app.js vaultChange.reconnect). The vault screen sets it and reads it for its "Your AI apps still use your old folder" row;
   screens/connect.tsx clears it when an Apply job ends without failing. */
export const reconnect = createStore({ on: false });
