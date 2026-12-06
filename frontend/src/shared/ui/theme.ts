import type { ThemeConfig } from 'antd';

// Resolve at startup: keep design values in styles/theme.css.
export function createAppTheme(): ThemeConfig {
  const css = getComputedStyle(document.documentElement);
  const value = (name: string) => css.getPropertyValue(name).trim();
  const pixels = (name: string) => Number.parseFloat(value(name));

  return {
    token: {
      colorPrimary: value('--primary'),
      colorSuccess: value('--success'),
      colorWarning: value('--warning'),
      colorError: value('--danger'),
      colorText: value('--text'),
      colorTextSecondary: value('--muted'),
      colorBorder: value('--border'),
      colorBgContainer: value('--surface'),
      fontFamily: value('--font-body'),
      borderRadius: pixels('--radius-md'),
    },
  };
}
