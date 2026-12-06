import { readMeasurements, validateMeasurements } from './useMeasurementsDraft';
export { readMeasurements } from './useMeasurementsDraft';
export const MISSING_SOURCE = 'ОтсутствуетИсточник';
export type Variant = 'A' | 'B';
const assignments = new Map<string, Variant>();

export function experimentVariant(experiment: 'entry' | 'results', override?: string | null, owner = 'browser'): Variant {
  if (override?.toUpperCase() === 'A' || override?.toUpperCase() === 'B') return override.toUpperCase() as Variant;
  const key = `stylelink-experiment-${experiment}-v1:${owner}`;
  const cached = assignments.get(key);
  if (cached) return cached;
  try {
    const stored = localStorage.getItem(key);
    if (stored === 'A' || stored === 'B') { assignments.set(key, stored); return stored; }
  } catch { /* Keep the assignment in memory if storage is unavailable. */ }
  const value: Variant = (crypto.getRandomValues(new Uint8Array(1))[0] & 1) === 0 ? 'A' : 'B';
  assignments.set(key, value);
  try { localStorage.setItem(key, value); } catch { /* Memory fallback above. */ }
  return value;
}

export const styleOptions = ['Кэжуал', 'Деловой', 'Смарт-кэжуал', 'Минимализм', 'Спортивный', 'Романтический'];
export const seasonOptions = [{ value: 'spring', label: 'Весна' }, { value: 'summer', label: 'Лето' }, { value: 'autumn', label: 'Осень' }, { value: 'winter', label: 'Зима' }];
export const emptyPreferences = { request: '', occasion: '', budget: '', location: '', city: '', season: '', include: '', fit: '', exclude: '' };
export type Preferences = typeof emptyPreferences & { styles: string[] };
export const PREFERENCES_KEY = 'stylelink-preferences-v1';

export function readPreferences(): Preferences {
  const result: Preferences = { ...emptyPreferences, styles: [] };
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(PREFERENCES_KEY) ?? 'null');
    if (value && typeof value === 'object') for (const key of Object.keys(emptyPreferences) as (keyof typeof emptyPreferences)[]) {
      const entry = (value as Record<string, unknown>)[key];
      if (typeof entry === 'string' && entry.length <= 1000) result[key] = entry;
    }
    if (value && typeof value === 'object' && 'styles' in value && Array.isArray(value.styles)) result.styles = [...new Set(value.styles.filter((style): style is string => typeof style === 'string' && styleOptions.includes(style)))];
    if (!result.city && result.location) {
      const [city, season] = result.location.split(/[·,]/).map(part => part.trim());
      result.city = city || '';
      result.season = ({ 'весна': 'spring', 'лето': 'summer', 'осень': 'autumn', 'зима': 'winter' } as Record<string, string>)[season?.toLowerCase()] || '';
    }
  } catch { /* Empty draft is usable without storage. */ }
  return result;
}

export function hasMeasurements() {
  return Object.keys(validateMeasurements(readMeasurements())).length === 0;
}

export function buildPrompt(preferences: Preferences) {
  const footLength = readMeasurements().foot_length;
  return [preferences.request, preferences.include && `Включить: ${preferences.include}`, preferences.fit && `Посадка: ${preferences.fit}`, preferences.exclude && `Исключить: ${preferences.exclude}`, footLength && `Длина стопы: ${footLength.replace(',', '.')} см`].filter(Boolean).join('\n');
}

export function preferenceLocation(preferences: Preferences) {
  const city = preferences.city.trim();
  const season = ({ spring: 'spring-autumn', autumn: 'spring-autumn', summer: 'summer', winter: 'winter' } as Record<string, string>)[preferences.season];
  return { city, season, valid: Boolean(city && city.length <= 150 && season) };
}

export function parseLocation(value: string) {
  const [city = '', rawSeason = '', ...rest] = value.split(/[·,]/).map(part => part.trim());
  const seasons: Record<string, string> = { 'зима': 'winter', 'лето': 'summer', 'весна': 'spring-autumn', 'осень': 'spring-autumn' };
  return { city, season: seasons[rawSeason.toLowerCase()] ?? rawSeason, valid: Boolean(city && city.length <= 150 && rawSeason && rest.length === 0) };
}

export function safeProductUrl(value?: string | null) {
  try { const url = new URL(value ?? ''); return ['http:', 'https:'].includes(url.protocol) ? url.href : null; } catch { return null; }
}

export function money(value?: number | null) {
  return typeof value === 'number' && Number.isFinite(value) ? `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 }).format(value)} ₽` : MISSING_SOURCE;
}
