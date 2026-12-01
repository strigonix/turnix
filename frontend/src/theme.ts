export type Theme = 'system' | 'light' | 'dark';

const key = 'turnix-theme';

/** Apply a saved theme before mounting the app. CSS follows the OS in system mode. */
export function loadTheme(): Theme {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(key);
  } catch {
    // Storage can be unavailable in restricted browsing contexts.
  }
  const theme = saved === 'light' || saved === 'dark' ? saved : 'system';
  applyTheme(theme);
  return theme;
}

/** Apply and remember a theme chosen in the header. */
export function saveTheme(theme: Theme): void {
  applyTheme(theme);
  try {
    localStorage.setItem(key, theme);
  } catch {
    // The current page still uses the chosen theme.
  }
}

function applyTheme(theme: Theme): void {
  if (theme === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}
