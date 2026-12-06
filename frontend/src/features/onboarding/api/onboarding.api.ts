import { isAxiosError } from 'axios';
import http from '../../../shared/api/http-client';
import { createGeneration, getGenerationUsage } from '../../outfit-generation/api/generation.api';
import { getProfile } from '../../profile/api/profile.api';
import { buildPrompt, hasMeasurements, MISSING_SOURCE, preferenceLocation, readMeasurements, readPreferences } from '../model/flow';

export function onboardingError(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'object' && detail?.code === 'generation_limit_exhausted') return 'Доступные подборы закончились.';
    const messages: Record<string, string> = {
      'Invalid email or password': 'Неверный email или пароль.',
      'Invalid verification code': 'Неверный код подтверждения.',
      'Verification code expired': 'Срок действия кода истёк. Запросите новый код.',
      'Verification code not found': 'Код не найден. Запросите новый код.',
      'Verification code already used': 'Код уже использован. Запросите новый код.',
      'Too many attempts': 'Слишком много попыток. Запросите новый код.',
      'User with this email already exists': 'Аккаунт уже существует. Войдите с вашим паролем.',
      'Email is not verified': 'Подтвердите email кодом из письма.',
    };
    if (typeof detail === 'string' && messages[detail]) return messages[detail];
    if (error.response?.status === 422) {
      if (Array.isArray(detail) && detail.some(issue => Array.isArray(issue?.loc) && issue.loc.includes('email'))) {
        return 'Укажите действующую электронную почту, на которую можно получить код подтверждения.';
      }
      return 'Проверьте введённые данные и попробуйте ещё раз.';
    }
    if (error.response?.status === 401) return 'Войдите в аккаунт, чтобы продолжить.';
    if (error.response?.status === 429) return 'Слишком много запросов. Подождите немного и попробуйте ещё раз.';
    if (!error.response) return 'Не удалось связаться с сервером. Проверьте соединение и попробуйте ещё раз.';
    if (error.response.status >= 500) return 'Сервис временно недоступен. Попробуйте ещё раз позже.';
    return 'Не удалось выполнить запрос. Попробуйте ещё раз.';
  }
  return MISSING_SOURCE;
}

export async function startOnboardingGeneration() {
  const measurements = readMeasurements();
  const preferences = readPreferences();
  const location = preferenceLocation(preferences);
  const prompt = buildPrompt(preferences);
  const budget = Number(preferences.budget.replace(/\s/g, '').replace(',', '.'));
  if (!hasMeasurements() || !preferences.request.trim() || !location.valid || !Number.isFinite(budget) || budget <= 0 || prompt.length > 500) {
    throw new Error('incomplete_onboarding_draft');
  }
  // Preserve existing fields not collected by the new four-measurement form.
  const profile = await getProfile();
  const body = {
    gender: profile?.gender ?? null,
    weight: profile?.weight ?? null,
    shoe_size: measurements.shoe_size.trim() ? Number(measurements.shoe_size.replace(',', '.')) : profile?.shoe_size ?? null,
    height: Number(measurements.height.replace(',', '.')),
    chest: Number(measurements.chest.replace(',', '.')),
    waist: Number(measurements.waist.replace(',', '.')),
    hips: Number(measurements.hips.replace(',', '.')),
  };
  await http.put('/api/v1/profile', body);
  const usage = await getGenerationUsage();
  if (usage.exhausted) throw new Error('generation_limit_exhausted');
  return createGeneration({ ...body, city: location.city, occasion: preferences.occasion || null, style: preferences.styles.length ? preferences.styles.join(', ') : null, season: location.season, budget, prompt });
}
