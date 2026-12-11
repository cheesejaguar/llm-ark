// Appearance preference (UI only; never anything sensitive in localStorage).
export type Theme = 'system' | 'light' | 'dark';

export function storedTheme(): Theme {
  try {
    const v = localStorage.getItem('llm-ark-theme');
    return v === 'light' || v === 'dark' ? v : 'system';
  } catch {
    return 'system';
  }
}

export function applyTheme(theme: Theme) {
  const root = document.documentElement;
  if (theme === 'system') root.removeAttribute('data-theme');
  else root.setAttribute('data-theme', theme);
  try {
    localStorage.setItem('llm-ark-theme', theme);
  } catch {
    /* private mode */
  }
}
