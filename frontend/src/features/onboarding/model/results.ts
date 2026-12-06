import type { IOutfit, IOutfitItem } from '../../outfit-generation/types';
import { MISSING_SOURCE } from './flow';

export interface ImageCrop { src: string; scale: number; x: number; y: number }
export interface Product {
  id: string;
  productId: string | null;
  name: string;
  price: number | null;
  marketplace: string | null;
  brand: string | null;
  url: string | null;
  image: string | null;
  crop?: ImageCrop;
  availableSizes: string[];
  recommendedSize: string | null;
  fit: IOutfitItem['fit'];
}
export interface Outfit {
  id: string;
  title: string;
  description: string | null;
  totalPrice: number | null;
  items: Product[];
  reference: boolean;
}

const atlas1 = '/images/landing-outfit.png';
const atlas2 = '/images/stylelink/632481c7fa73.png';
const atlas3 = '/images/stylelink/50106a1e4144.png';
const crop = (src: string, x = 0, y = 0, scale = 2): ImageCrop => ({ src, x, y, scale });

// These images are visual assets from the user's SVG, never catalog results.
const referenceCrops = [
  [crop(atlas1), crop(atlas1, -1), crop(atlas1, 0, -1), crop(atlas1, -1, -1)],
  [crop(atlas2, -1), crop(atlas3, .109375, 0, 1.5625), crop(atlas2, 0, -1), crop(atlas2, -1, -1)],
  [crop(atlas3, -.671875, 0, 1.5625), crop(atlas3, 0, -1.24), crop(atlas2, -1, -1), crop(atlas3, -1, -1.24)],
];

export function referenceOutfits(): Outfit[] {
  return referenceCrops.map((crops, outfitIndex) => ({
    id: `reference-${outfitIndex}`, title: MISSING_SOURCE, description: null, totalPrice: null, reference: true,
    items: crops.map((imageCrop, index) => ({ id: `reference-${outfitIndex}-${index}`, productId: null, name: MISSING_SOURCE, price: null, marketplace: null, brand: null, url: null, image: null, crop: imageCrop, availableSizes: [], recommendedSize: null, fit: null })),
  }));
}

const text = (value: unknown) => typeof value === 'string' && value.trim() ? value : null;
const numeric = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? value : null;

export function normalizeOutfits(value: unknown): Outfit[] {
  if (!Array.isArray(value)) throw new Error('missing_outfits_source');
  return value.map((outfit: IOutfit) => {
    if (!outfit || !text(outfit.id) || !Array.isArray(outfit.items)) throw new Error('invalid_outfit_source');
    return {
      id: outfit.id, title: text(outfit.title) ?? MISSING_SOURCE, totalPrice: numeric(outfit.total_price), description: text(outfit.ai_explanation), reference: false,
      items: outfit.items.map(item => ({
        id: item.id, productId: text(item.product_id), name: text(item.name) ?? MISSING_SOURCE, price: numeric(item.price), marketplace: text(item.marketplace), brand: text(item.brand),
        url: text(item.url), image: text(item.image), availableSizes: Array.isArray(item.available_sizes) ? item.available_sizes.filter(size => typeof size === 'string' && size.trim()) : [],
        recommendedSize: text(item.recommended_size), fit: item.fit && typeof item.fit === 'object' ? item.fit : null,
      })),
    };
  });
}
