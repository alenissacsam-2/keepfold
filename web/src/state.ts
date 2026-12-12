import { createStore } from './store';

export type Egress = { rows?: { on?: boolean; loopback?: boolean; module?: string; dest?: string }[]; apps?: number };

// Page-wide state: the banner text once the app is gone, the edition (Business shows only for
// business), the Needs you count, the Local badge's answer.
export const app = createStore({
  gone: '',
  edition: 'student',
  review: 0,
  egress: null as Egress | null,
});
