import http from '../../../shared/api/http-client';
import { getSessionId } from '../../../shared/utils/session';
import type { IOutfit, OutfitResultsLayout } from '../types';

export interface IPresentation {
  layout: OutfitResultsLayout;
  experiment: boolean;
}

export interface IOutfitCollage {
  image: string | null;
  slots: Record<string, [left: number, top: number, right: number, bottom: number]>;
  pending: boolean;
}

export interface IFavoriteOutfit {
  outfit: IOutfit;
  generation_id: string;
  shoe_size: number | null;
  saved_at: string;
}

export async function getPresentation(): Promise<IPresentation> {
  const { data } = await http.get<IPresentation>('/api/v1/outfits/presentation');
  return data;
}

export async function getOutfitCollage(outfitId: string, signal: AbortSignal): Promise<IOutfitCollage> {
  const { data } = await http.post<IOutfitCollage>(`/api/v1/outfits/presentation/${outfitId}/images`,
    undefined, { signal, timeout: 10000 });
  return {
    ...data,
    image: data.image ? http.getUri({ url: `/api/v1/outfits/presentation/images/${data.image}` }) : null,
  };
}

export async function recordPresentationView(generationId: string): Promise<void> {
  await http.post('/api/v1/outfits/presentation/view', {
    generation_id: generationId, session_id: getSessionId(),
  });
}

export async function getFavoriteIds(): Promise<string[]> {
  const { data } = await http.get<string[]>('/api/v1/favorites/ids');
  return data;
}

export async function getFavorites(): Promise<IFavoriteOutfit[]> {
  const { data } = await http.get<IFavoriteOutfit[]>('/api/v1/favorites');
  return data;
}

export async function saveFavorite(id: string): Promise<void> {
  await http.put(`/api/v1/favorites/${id}`, { session_id: getSessionId() });
}

export async function removeFavorite(id: string): Promise<void> {
  await http.delete(`/api/v1/favorites/${id}`);
}
