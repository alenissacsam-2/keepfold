// react is not installed under tests: a tiny stand-in for the two names web/src/i18n.ts imports
import { registerHooks } from 'node:module';
const stub = 'data:text/javascript,export const Fragment="frag";export const createElement=(type,props,...c)=>({type,props:{...props,children:c[0]}});';
registerHooks({ resolve: (s, c, next) => (s === 'react' ? { url: stub, shortCircuit: true } : next(s, c)) });
