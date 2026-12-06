import { useEffect, useState } from 'react';

export const bodyMeasurementKeys = ['height', 'chest', 'waist', 'hips'] as const;
export const measurementKeys = [...bodyMeasurementKeys, 'shoe_size', 'foot_length'] as const;
export type MeasurementKey = (typeof measurementKeys)[number];
export type MeasurementsDraft = Record<MeasurementKey, string>;
const STORAGE_KEY = 'stylelink-measurements-v1';
const emptyDraft = (): MeasurementsDraft => ({ height: '', chest: '', waist: '', hips: '', shoe_size: '', foot_length: '' });

export function readMeasurements(): MeasurementsDraft {
  const draft = emptyDraft();
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? 'null');
    if (stored && typeof stored === 'object') {
      for (const key of measurementKeys) {
        const value = (stored as Record<string, unknown>)[key];
        if (typeof value === 'string' && value.length <= 12) draft[key] = value;
      }
    }
  } catch {
    // A broken or inaccessible browser draft must not prevent filling the form.
  }
  return draft;
}

export function validateMeasurements(values: MeasurementsDraft) {
  const errors: Partial<Record<MeasurementKey, string>> = {};
  for (const key of bodyMeasurementKeys) {
    const value = values[key].trim().replace(',', '.');
    if (!value) errors[key] = 'Укажите параметр в сантиметрах.';
    else if (!/^\d+(?:\.\d+)?$/.test(value) || Number(value) <= 0 || Number(value) > 300) errors[key] = 'Введите число больше 0 и не больше 300 см.';
  }
  if (!values.shoe_size.trim() && !values.foot_length.trim()) {
    errors.shoe_size = 'Укажите размер обуви или длину стопы.';
    errors.foot_length = 'Укажите размер обуви или длину стопы.';
  }
  for (const key of ['shoe_size', 'foot_length'] as const) {
    const value = values[key].trim().replace(',', '.');
    if (value && (!/^\d+(?:\.\d+)?$/.test(value) || Number(value) <= 0 || Number(value) > (key === 'shoe_size' ? 70 : 50))) {
      errors[key] = key === 'shoe_size' ? 'Введите размер RU больше 0 и не больше 70.' : 'Введите длину стопы больше 0 и не больше 50 см.';
    }
  }
  return errors;
}

export function useMeasurementsDraft() {
  const [values, setValues] = useState<MeasurementsDraft>(readMeasurements);
  const [isSaved, setIsSaved] = useState(false);

  useEffect(() => {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(values));
      setIsSaved(true);
    } catch {
      setIsSaved(false);
    }
  }, [values]);

  const update = (key: MeasurementKey, value: string) => {
    setValues(current => ({ ...current, [key]: value }));
  };

  return { values, update, isSaved };
}
