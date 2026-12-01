const root = document.documentElement;
const storageKey = 'turnix-docs-theme';
const themes = new Set(['system', 'light', 'dark']);

try {
  const saved = localStorage.getItem(storageKey);
  if (themes.has(saved)) root.dataset.theme = saved;
} catch {
  // The system theme remains available when storage is disabled.
}

document.addEventListener('DOMContentLoaded', () => {
  const buttons = Array.from(document.querySelectorAll('button[data-theme-choice]'));

  function apply(theme) {
    root.dataset.theme = theme;
    for (const button of buttons) {
      button.setAttribute('aria-pressed', String(button.dataset.themeChoice === theme));
    }
  }

  apply(root.dataset.theme ?? 'system');
  for (const button of buttons) {
    button.addEventListener('click', () => {
      const theme = button.dataset.themeChoice;
      apply(theme);
      try {
        localStorage.setItem(storageKey, theme);
      } catch {
        // The current selection still applies to this page.
      }
    });
  }
});
