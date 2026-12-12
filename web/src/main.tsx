import { createRoot } from 'react-dom/client';
import App from './App';
import MascotStory from './MascotStory';
import './theme.css';

// #mascot is the component's story page (no key, no fetch); every other address is the app
createRoot(document.getElementById('root')!).render(location.hash.startsWith('#mascot') ? <MascotStory /> : <App />);
