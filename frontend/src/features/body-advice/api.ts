import http from '../../shared/api/http-client';

export type BodyShape = 'pear' | 'hourglass' | 'rectangle' | 'inverted_triangle' | 'oval' | 'trapezoid';
export interface BodyMeasurements {
  gender: 'female' | 'male';
  height: number;
  chest: number;
  waist: number;
  hips: number;
  shoe_size: number | null;
  foot_length: number | null;
}
export interface ShapeOption { id: BodyShape; name: string; image: string }
export interface BodyAdvice {
  shape: ShapeOption;
  suggested_shape: BodyShape;
  explanation: string;
  sections: { id: string; title: string; text: string }[];
  options: ShapeOption[];
  cycle_reset: boolean;
}
export async function getBodyAdvice(measurements: BodyMeasurements, shape?: BodyShape, seen: string[] = []): Promise<BodyAdvice> {
  const { data } = await http.post<BodyAdvice>('/api/v1/body-advice', { ...measurements, shape, seen });
  return data;
}
