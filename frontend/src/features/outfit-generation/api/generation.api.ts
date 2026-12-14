import { isAxiosError } from 'axios';
import http from '../../../shared/api/http-client';
import type { IGeneration, IGenerationForm, IGenerationsPage, IOutfit } from '../types';

export interface IGenerationUsage {
  used: number;
  limit: number;
  remaining: number;
  exhausted: boolean;
}

export async function getGenerationUsage(): Promise<IGenerationUsage> {
  const { data } = await http.get<IGenerationUsage>('/api/v1/generations/usage');
  return data;
}

export function isGenerationLimitError(error: unknown): boolean {
  return isAxiosError(error)
    && error.response?.status === 403
    && error.response?.data?.detail?.code === 'generation_limit_exhausted';
}

export function generationRequestError(error: unknown, fallback: string): string {
  if (!isAxiosError(error)) return fallback;
  const detail = error.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail.message === 'string') return detail.message;
  return fallback;
}

export async function createGeneration(values: IGenerationForm): Promise<IGeneration> {
  const { data } = await http.post<IGeneration>('/api/v1/generations', {
    ...values,
    prompt: values.prompt.trim() || null,
  });

  return data;
}

export async function getGenerations(
  page = 1,
  pageSize = 20,
): Promise<IGenerationsPage> {
  const { data } = await http.get<IGenerationsPage>(
    '/api/v1/generations',
    {
      params: {
        page,
        page_size: pageSize,
      },
    },
  );

  return data;
}

export async function getGeneration(id: string): Promise<IGeneration> {
  const { data } = await http.get<IGeneration>(`/api/v1/generations/${id}`);

  return data;
}

export async function getGenerationOutfits(id: string): Promise<IOutfit[]> {
  const { data } = await http.get<IOutfit[]>(`/api/v1/generations/${id}/outfits`);

  return data;
}


export async function searchCities(
  q: string,
  signal?: AbortSignal,
): Promise<string[]> {
  const { data } = await http.get<string[]>(
    '/api/v1/generations/cities',
    { params: { q }, signal },
  );
  return data;
}


export async function detectCity(): Promise<string | null> {
  const { data } = await http.get<{ city: string | null }>(
    '/api/v1/generations/detect-city',
  );
  return data.city;
}
