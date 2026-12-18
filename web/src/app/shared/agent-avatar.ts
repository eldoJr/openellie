import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { AvatarShape, Emotion, avatarTint } from '../core/profile.store';
const PATHS: Record<Exclude<AvatarShape, 'flower'>, string> = {
  star: 'M50 12l11 25 27 3-20 18 6 27-24-14-24 14 6-27-20-18 27-3z',
  heart: 'M50 84C20 62 12 44 12 32a20 20 0 0 1 38-8 20 20 0 0 1 38 8c0 12-8 30-38 52z',
  cloud: 'M28 80a18 18 0 0 1-3-35 26 26 0 0 1 50-6 20 20 0 0 1 3 41z',
  diamond: 'M50 10L90 50L50 90L10 50Z',
  shield: 'M50 10l34 12v26c0 22-15 36-34 42C31 84 16 70 16 48V22z',
  slender: 'M50 8c16 0 28 18 28 42S66 92 50 92 22 74 22 50 34 8 50 8z',
  pocket: 'M16 18h68v38a28 28 0 0 1-28 28H44a28 28 0 0 1-28-28z',
  petal: 'M18 50A32 32 0 0 1 50 18h32v32a32 32 0 0 1-32 32A32 32 0 0 1 18 50z',
};
const FLOWER = [
  [50, 26],
  [71, 38],
  [71, 62],
  [50, 74],
  [29, 62],
  [29, 38],
] as const;
/** Eyes sit a little lower on shapes whose visual centre is lower. */
const FACE_Y: Record<AvatarShape, number> = {
  star: 6,
  heart: -2,
  cloud: 8,
  diamond: 0,
  shield: -2,
  slender: 0,
  pocket: -4,
  petal: 0,
  flower: 0,
};
interface Stroke {
  d: string;
  w?: number;
  fill?: boolean;
  o?: number;
}
const L = 'M36 44v10';
const R = 'M64 44v10';
/** Every part of a face is a round-capped stroke, so a face is just a list of paths. */
const FACES: Record<Emotion, Stroke[]> = {
  neutral: [
    { d: L, w: 9 },
    { d: R, w: 9 },
  ],
  happy: [
    { d: 'M30 52q6-9 12 0', w: 5 },
    { d: 'M58 52q6-9 12 0', w: 5 },
  ],
  angry: [
    { d: 'M36 46v8', w: 9 },
    { d: 'M64 46v8', w: 9 },
    { d: 'M28 37l16 6', w: 4 },
    { d: 'M72 37l-16 6', w: 4 },
  ],
  thinking: [
    { d: 'M38 42v8', w: 9 },
    { d: 'M66 42v8', w: 9 },
    { d: 'M58 33q7-4 14-1', w: 4 },
  ],
  shocked: [
    { d: 'M36 44v14', w: 11 },
    { d: 'M64 44v14', w: 11 },
    { d: 'M50 70h.01', w: 7 },
  ],
  curious: [
    { d: 'M36 46v8', w: 8 },
    { d: 'M64 42v14', w: 11 },
    { d: 'M56 33q8-5 16 0', w: 4 },
  ],
  wink: [
    { d: 'M30 52q6-9 12 0', w: 5 },
    { d: R, w: 9 },
  ],
  sleepy: [
    { d: 'M30 50q6 6 12 0', w: 5 },
    { d: 'M58 50q6 6 12 0', w: 5 },
  ],
  sad: [
    { d: 'M36 47v8', w: 9 },
    { d: 'M64 47v8', w: 9 },
    { d: 'M28 41l16-5', w: 4 },
    { d: 'M72 41l-16-5', w: 4 },
    { d: 'M43 72q7-6 14 0', w: 4 },
  ],
  worried: [
    { d: 'M36 44v12', w: 9 },
    { d: 'M64 44v12', w: 9 },
    { d: 'M28 38l16-6', w: 4 },
    { d: 'M72 38l-16-6', w: 4 },
    { d: 'M44 72h12', w: 4 },
  ],
  skeptical: [
    { d: 'M30 50h12', w: 6 },
    { d: 'M58 50h12', w: 6 },
    { d: 'M28 41h14', w: 4 },
    { d: 'M58 37l14-4', w: 4 },
  ],
  focused: [
    { d: 'M36 46v6', w: 8 },
    { d: 'M64 46v6', w: 8 },
    { d: 'M28 39h16', w: 4 },
    { d: 'M56 39h16', w: 4 },
  ],
  excited: [
    { d: 'M28 54q8-14 16 0', w: 5 },
    { d: 'M56 54q8-14 16 0', w: 5 },
    { d: 'M42 66q8 14 16 0z', w: 3, fill: true },
  ],
  calm: [
    { d: 'M30 48q6 7 12 0', w: 5 },
    { d: 'M58 48q6 7 12 0', w: 5 },
    { d: 'M44 68q6 4 12 0', w: 3 },
  ],
  shy: [
    { d: 'M38 48v8', w: 9 },
    { d: 'M66 48v8', w: 9 },
    { d: 'M46 72q4 3 8 0', w: 3 },
  ],
  confused: [
    { d: 'M36 46v6', w: 7 },
    { d: 'M64 44v12', w: 10 },
    { d: 'M40 72q5-5 10 0t10 0', w: 3 },
  ],
};
/** A soft rounded shape with a face. Decorative: the name is always shown nearby. */
@Component({
  selector: 'app-agent-avatar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { 'aria-hidden': 'true', class: 'inline-flex shrink-0' },
  template: `
    <svg viewBox="0 0 100 100" [style.width.px]="size()" [style.height.px]="size()">
      <g [attr.fill]="tint()" [attr.stroke]="tint()" stroke-width="8" stroke-linejoin="round">
        @if (shape() === 'flower') {
          @for (c of flower; track $index) {
            <circle [attr.cx]="c[0]" [attr.cy]="c[1]" r="20" stroke="none" />
          }
          <circle cx="50" cy="50" r="24" stroke="none" />
        } @else {
          <path [attr.d]="path()" />
        }
      </g>
      <g
        [attr.transform]="'translate(0 ' + faceY() + ')'"
        stroke="#1f2b2e"
        stroke-opacity=".74"
        stroke-linecap="round"
        stroke-linejoin="round"
        fill="none"
      >
        @for (s of face(); track $index) {
          <path
            [attr.d]="s.d"
            [attr.stroke-width]="s.w ?? 5"
            [attr.fill]="s.fill ? '#1f2b2e' : 'none'"
          />
        }
        @if (emotion() === 'shy') {
          <circle cx="27" cy="62" r="5" fill="#ef6f8f" fill-opacity=".45" stroke="none" />
          <circle cx="73" cy="62" r="5" fill="#ef6f8f" fill-opacity=".45" stroke="none" />
        }
      </g>
    </svg>
  `,
})
export class AgentAvatar {
  readonly shape = input<AvatarShape>('petal');
  readonly color = input('teal');
  readonly emotion = input<Emotion>('neutral');
  readonly size = input(32);
  protected readonly flower = FLOWER;
  protected readonly tint = computed(() => avatarTint(this.color()));
  protected readonly path = computed(() => {
    const s = this.shape();
    return s === 'flower' ? '' : PATHS[s];
  });
  protected readonly faceY = computed(() => FACE_Y[this.shape()]);
  protected readonly face = computed(() => FACES[this.emotion()]);
}
