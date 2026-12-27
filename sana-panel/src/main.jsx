import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.jsx';
import { AuthProvider } from './context/AuthContext.jsx';
import './index.css';
import { installPersianDigitsObserver } from './utils/persianDigits.js';
import { getAuthStorage } from './api/client.js';

// Apply the cached preference before React paints, avoiding a dark-theme flash
// for users whose saved preference is light.
try {
  const cachedUser = JSON.parse(getAuthStorage().getItem('sana_user') || 'null');
  document.documentElement.dataset.theme = cachedUser?.theme === 'light' ? 'light' : 'dark';
} catch {
  document.documentElement.dataset.theme = 'dark';
}

installPersianDigitsObserver(document.body);

// A tab can outlive a deployment and later request an old lazy-loaded Vite
// chunk. Reload once to obtain the active release; a short session guard
// prevents a persistent loading problem from causing an infinite reload loop.
const PRELOAD_RELOAD_KEY = 'sana:vite-preload-reload';
const PRELOAD_RELOAD_GUARD_MS = 30_000;

window.addEventListener('vite:preloadError', (event) => {
  let shouldReload = false;

  try {
    const lastReload = Number(sessionStorage.getItem(PRELOAD_RELOAD_KEY) || 0);
    if (!Number.isFinite(lastReload) || Date.now() - lastReload > PRELOAD_RELOAD_GUARD_MS) {
      sessionStorage.setItem(PRELOAD_RELOAD_KEY, String(Date.now()));
      shouldReload = true;
    }
  } catch {
    // If session storage is unavailable, let the normal error boundary handle it.
  }

  if (shouldReload) {
    event.preventDefault();
    window.location.reload();
  }
});

window.setTimeout(() => {
  try {
    sessionStorage.removeItem(PRELOAD_RELOAD_KEY);
  } catch {
    // Session storage may be unavailable in restricted browser contexts.
  }
}, PRELOAD_RELOAD_GUARD_MS);

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <AuthProvider>
      <App />
    </AuthProvider>
  </StrictMode>
);