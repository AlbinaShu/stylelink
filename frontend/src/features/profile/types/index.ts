export interface IUser {
  id: string;
  email: string;
  name?: string | null;
}

export interface IProfile {
  city?: string | null;
  id: string;
  user_id: string;
  gender: string;
  height: number;
  weight: number;
  shoe_size: number | null;
  chest: number;
  waist: number;
  hips: number;
}

export type IUpdateProfileRequest = Omit<IProfile, 'id' | 'user_id'>;
