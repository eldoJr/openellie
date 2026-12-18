import { Injectable, effect, signal } from '@angular/core';
export type AvatarShape =
  'star' | 'heart' | 'cloud' | 'diamond' | 'shield' | 'slender' | 'pocket' | 'petal' | 'flower';
export const AVATAR_SHAPES: readonly AvatarShape[] = [
  'star',
  'heart',
  'cloud',
  'diamond',
  'shield',
  'slender',
  'pocket',
  'petal',
  'flower',
];
export const SHAPE_LABELS: Record<AvatarShape, string> = {
  star: 'Star',
  heart: 'Heart',
  cloud: 'Cloud',
  diamond: 'Diamond',
  shield: 'Shield',
  slender: 'Slender',
  pocket: 'Pocket',
  petal: 'Petal',
  flower: 'Flower',
};
export type Emotion =
  | 'neutral'
  | 'happy'
  | 'angry'
  | 'thinking'
  | 'shocked'
  | 'curious'
  | 'wink'
  | 'sleepy'
  | 'sad'
  | 'worried'
  | 'skeptical'
  | 'focused'
  | 'excited'
  | 'calm'
  | 'shy'
  | 'confused';
/** In the order they sit around the ring, clockwise from the top. */
export const EMOTIONS: readonly Emotion[] = [
  'neutral',
  'happy',
  'angry',
  'thinking',
  'shocked',
  'curious',
  'wink',
  'sleepy',
  'sad',
  'worried',
  'skeptical',
  'focused',
  'excited',
  'calm',
  'shy',
  'confused',
];
export interface AvatarColor {
  key: string;
  from: string;
  to: string;
  /** The soft fill the avatar itself uses. */
  tint: string;
}
export const AVATAR_COLORS: readonly AvatarColor[] = [
  { key: 'blue', from: '#437EF7', to: '#004DE9', tint: 'hsl(220 85% 85%)' },
  { key: 'teal', from: '#27b5a2', to: '#00957c', tint: 'hsl(181 49% 80%)' },
  { key: 'violet', from: '#8554F6', to: '#3E00CD', tint: 'hsl(262 80% 87%)' },
  { key: 'pink', from: '#E34798', to: '#D3006D', tint: 'hsl(335 75% 87%)' },
  { key: 'red', from: '#E74241', to: '#CF0100', tint: 'hsl(0 75% 86%)' },
  { key: 'orange', from: '#f47327', to: '#d83f00', tint: 'hsl(24 90% 84%)' },
  { key: 'cyan', from: '#1bb4ce', to: '#0093ad', tint: 'hsl(190 70% 80%)' },
  { key: 'lime', from: '#88c81c', to: '#6aa400', tint: 'hsl(80 65% 78%)' },
  { key: 'green', from: '#36c15c', to: '#009f13', tint: 'hsl(140 50% 78%)' },
];
/** A colour is a palette key, or a custom "#rrggbb" value. */
export function avatarTint(color: string): string {
  const hit = AVATAR_COLORS.find((c) => c.key === color);
  if (hit) {
    return hit.tint;
  }
  return /^#[0-9a-f]{6}$/i.test(color)
    ? `color-mix(in srgb, ${color} 35%, white)`
    : AVATAR_COLORS[1].tint;
}
export const LANGUAGES: readonly { value: string; label: string }[] = [
  { value: 'auto', label: 'Detect automatically' },
  { value: 'en', label: 'English' },
  { value: 'tr', label: 'Turkish' },
  { value: 'es', label: 'Spanish' },
  { value: 'fr', label: 'French' },
  { value: 'de', label: 'German' },
  { value: 'ja', label: 'Japanese' },
  { value: 'pt', label: 'Portuguese' },
];
export const VOICES: readonly { value: string; label: string }[] = [
  { value: 'off', label: 'Off' },
  { value: 'system', label: 'System voice' },
  ...['Daniel', 'Albert', 'Alice', 'Alva', 'Amélie', 'Amira', 'Anna', 'Bad News', 'Bahh'].map(
    (v) => ({ value: v, label: v }),
  ),
];
export const SPEEDS: readonly number[] = [0.75, 1, 1.25, 1.5];
export interface Profile {
  name: string;
  label: string;
  description: string;
  shape: AvatarShape;
  color: string;
  emotion: Emotion;
  language: string;
  notifications: boolean;
  voice: string;
  speed: number;
}
const KEY = 'openellie.profile.v2';
const DEFAULT: Profile = {
  name: 'Ellie',
  label: 'Assistant',
  description: 'Searches the web, works with files and asks before she acts.',
  shape: 'petal',
  color: 'teal',
  emotion: 'happy',
  language: 'auto',
  notifications: true,
  voice: 'system',
  speed: 1,
};
/** How Ellie looks in the UI. Kept in this browser only; it never leaves the Mac. */
@Injectable({ providedIn: 'root' })
export class ProfileStore {
  readonly profile = signal<Profile>(load());
  /** Whether the right-hand editor is shown (on wide screens). */
  readonly panelOpen = signal(true);
  constructor() {
    effect(() => {
      try {
        localStorage.setItem(KEY, JSON.stringify(this.profile()));
      } catch {
        // Storage can be blocked; the look then lasts for this session only.
      }
    });
  }
  patch(change: Partial<Profile>): void {
    this.profile.update((p) => ({ ...p, ...change }));
  }
}
function load(): Profile {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? 'null') as Partial<Profile> | null;
    if (raw && typeof raw === 'object') {
      const str = (v: unknown, d: string) => (typeof v === 'string' ? v : d);
      return {
        name: str(raw.name, DEFAULT.name),
        label: str(raw.label, DEFAULT.label),
        description: str(raw.description, DEFAULT.description),
        shape: AVATAR_SHAPES.includes(raw.shape as AvatarShape)
          ? (raw.shape as AvatarShape)
          : DEFAULT.shape,
        color: str(raw.color, DEFAULT.color),
        emotion: EMOTIONS.includes(raw.emotion as Emotion)
          ? (raw.emotion as Emotion)
          : DEFAULT.emotion,
        language: LANGUAGES.some((l) => l.value === raw.language)
          ? (raw.language as string)
          : DEFAULT.language,
        notifications:
          typeof raw.notifications === 'boolean' ? raw.notifications : DEFAULT.notifications,
        voice: VOICES.some((v) => v.value === raw.voice) ? (raw.voice as string) : DEFAULT.voice,
        speed: SPEEDS.includes(raw.speed as number) ? (raw.speed as number) : DEFAULT.speed,
      };
    }
  } catch {
    // Fall through to the default.
  }
  return DEFAULT;
}
