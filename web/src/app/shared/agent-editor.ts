import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import {
  AVATAR_COLORS,
  AVATAR_SHAPES,
  AvatarShape,
  EMOTIONS,
  Emotion,
  LANGUAGES,
  ProfileStore,
  SHAPE_LABELS,
  SPEEDS,
  VOICES,
} from '../core/profile.store';
import { AgentAvatar } from './agent-avatar';
import { AppIcon } from './icon';
/** Offsets (px) of a shape from the centre slot, by how many places it is from the selected one. */
const SLOTS: readonly (readonly [number, number])[] = [
  [0, 34],
  [70, 22],
  [132, -12.7],
  [179, -66],
  [205, -132],
];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/** The right-hand editor: emotion ring, shape carousel, colour, details and preferences. */
@Component({
  selector: 'app-agent-editor',
  imports: [AgentAvatar, AppIcon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex h-full min-h-0 flex-col' },
  template: `
    <header class="relative flex h-8 shrink-0 items-start justify-center pt-4">
      <h2 class="max-w-[220px] truncate text-[13px] font-medium">{{ p().name || 'Agent' }}</h2>
      <button
        type="button"
        class="bg-muted text-muted-foreground hover:text-foreground absolute end-0 top-3.5 inline-flex size-5 items-center justify-center rounded-full transition-colors focus-visible:ring-2 focus-visible:ring-blue-500"
        (click)="store.panelOpen.set(false)"
      >
        <svg width="10.8" height="10.8" viewBox="0 0 10.8 10.8" fill="none" aria-hidden="true">
          <path d="M2 2L8.8 8.8" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
          <path d="M8.8 2L2 8.8" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
        </svg>
        <span class="sr-only">Close the agent editor</span>
      </button>
    </header>
    <div
      class="min-h-0 flex-1 overflow-y-auto overscroll-contain pb-4 [scrollbar-width:none]"
      tabindex="0"
      aria-label="Agent appearance and details"
    >
      <div class="relative h-[360px] overflow-hidden">
        <div class="absolute start-1/2 top-[30px] z-10 -translate-x-1/2">
          <div
            role="group"
            aria-label="Agent emotion"
            class="relative size-[268px] rounded-full"
            (keydown)="ringKey($event)"
          >
            @for (e of emotions; track e; let i = $index) {
              <div
                class="absolute start-1/2 top-1/2 -ms-[17px] -mt-[17px] size-[34px]"
                [style.transform]="
                  'rotate(' + i * 22.5 + 'deg) translateY(-116px) rotate(' + -i * 22.5 + 'deg)'
                "
              >
                <button
                  type="button"
                  class="flex size-[34px] cursor-pointer items-center justify-center overflow-hidden rounded-full border-2 outline-none transition-[border-color,box-shadow] hover:ring-2 hover:ring-black/10 focus-visible:ring-2 focus-visible:ring-blue-500"
                  [class.border-transparent]="p().emotion !== e"
                  [class.border-neutral-500]="p().emotion === e"
                  [style.background-color]="tintBg()"
                  [attr.aria-pressed]="p().emotion === e"
                  [attr.aria-label]="emotionLabel(e)"
                  [attr.title]="emotionLabel(e)"
                  (click)="store.patch({ emotion: e })"
                >
                  <app-agent-avatar
                    [shape]="p().shape"
                    [color]="p().color"
                    [emotion]="e"
                    [size]="30"
                  />
                </button>
              </div>
            }
          </div>
        </div>
        <div class="pointer-events-none absolute start-1/2 top-[83px] -translate-x-1/2">
          <app-agent-avatar
            [shape]="p().shape"
            [color]="p().color"
            [emotion]="p().emotion"
            [size]="162"
          />
        </div>
        <div class="pointer-events-none absolute inset-x-0 bottom-0">
          <div
            role="listbox"
            aria-label="Avatar shape"
            tabindex="0"
            class="pointer-events-auto relative h-[126px] w-full overflow-hidden outline-none select-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-inset"
            style="mask-image: linear-gradient(to right, transparent, black 8%, black 92%, transparent); clip-path: polygon(0 0, 15% 0, 30% 36%, 50% 50%, 70% 36%, 85% 0, 100% 0, 100% 100%, 0 100%)"
            (keydown)="shapeKey($event)"
          >
            @for (s of shapes; track s; let i = $index) {
              <div
                class="absolute start-1/2 top-[35px] -ms-7 size-14 transition-transform duration-300"
                [style.transform]="slot(i)"
              >
                <button
                  type="button"
                  role="option"
                  tabindex="-1"
                  class="hover:bg-muted flex size-14 cursor-pointer items-center justify-center rounded-2xl outline-none transition-colors"
                  [class.bg-muted]="p().shape === s"
                  [class.ring-1]="p().shape === s"
                  [class.ring-black/10]="p().shape === s"
                  [attr.aria-selected]="p().shape === s"
                  [attr.aria-label]="shapeLabels[s] + ' shape'"
                  (click)="store.patch({ shape: s })"
                >
                  <app-agent-avatar
                    [shape]="s"
                    [color]="p().color"
                    [emotion]="'neutral'"
                    [size]="44"
                  />
                </button>
              </div>
            }
          </div>
        </div>
      </div>
      <div class="mt-[15px] flex justify-center">
        <div
          role="group"
          aria-label="Avatar colour"
          class="bg-background flex h-[38px] items-center gap-1 rounded-full border p-[5px] shadow-xs"
        >
          @for (c of colors; track c.key) {
            <button
              type="button"
              class="relative size-[26px] shrink-0 cursor-pointer overflow-hidden rounded-full transition-transform duration-150 hover:scale-110 focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2"
              [style.background]="
                'radial-gradient(closest-side circle at 50% 50%, ' +
                c.from +
                ' 0%, ' +
                c.to +
                ' 100%)'
              "
              [class.shadow-[inset_0_0_0_2px_rgb(0_0_0/0.30)]]="p().color === c.key"
              [attr.aria-pressed]="p().color === c.key"
              [attr.aria-label]="c.key + ' avatar'"
              [attr.title]="c.key"
              (click)="store.patch({ color: c.key })"
            >
              <span class="absolute inset-0 bg-linear-to-b from-white/0 to-white/30"></span>
              <span
                class="absolute top-0 left-[7.7%] h-[38.5%] w-[84.6%] rounded-[50%] bg-linear-to-b from-white/50 to-white/0 blur-[0.5px]"
              ></span>
              <span
                class="absolute top-[73.1%] -left-[23.1%] h-[53.8%] w-[138.5%] rounded-[50%] bg-linear-to-b from-white/0 to-white/50 blur-[0.5px]"
              ></span>
            </button>
          }
          <label
            class="relative size-[26px] shrink-0 cursor-pointer overflow-hidden rounded-full focus-within:ring-2 focus-within:ring-blue-500"
            style="background: conic-gradient(#ff5f5f, #ffd24d, #7bd957, #4dd0e1, #6b7bff, #c26bff, #ff5f5f)"
          >
            <input
              type="color"
              class="absolute inset-0 size-full cursor-pointer opacity-0"
              aria-label="Custom avatar colour"
              [value]="customColor()"
              (input)="store.patch({ color: val($event) })"
            />
          </label>
        </div>
      </div>
      <div class="bg-sidebar-accent/60 mt-[15px] overflow-hidden rounded-2xl ps-3 text-[13px]">
        <div class="grid h-[52px] grid-cols-[96px_minmax(0,1fr)] items-center border-b pe-2.5">
          <label for="ed-name">Name</label>
          <input
            id="ed-name"
            type="text"
            maxlength="48"
            placeholder="Michael Scott"
            class="bg-muted h-8 min-w-0 rounded-lg px-2.5 outline-none focus-visible:ring-2 focus-visible:ring-blue-500/40"
            [value]="p().name"
            (input)="store.patch({ name: val($event) })"
          />
        </div>
        <div class="grid h-[52px] grid-cols-[96px_minmax(0,1fr)] items-center border-b pe-2.5">
          <label for="ed-label">Label</label>
          <input
            id="ed-label"
            type="text"
            maxlength="60"
            placeholder="Manager, marketing, painter"
            class="bg-muted h-8 min-w-0 rounded-lg px-2.5 outline-none focus-visible:ring-2 focus-visible:ring-blue-500/40"
            [value]="p().label"
            (input)="store.patch({ label: val($event) })"
          />
        </div>
        <div class="grid h-[82px] grid-cols-[96px_minmax(0,1fr)] items-start py-2.5 pe-2.5">
          <label for="ed-desc" class="pt-1">Description</label>
          <textarea
            id="ed-desc"
            rows="2"
            maxlength="500"
            placeholder="Details for the agent"
            class="bg-muted h-[62px] min-w-0 resize-none rounded-lg px-2.5 py-2 outline-none focus-visible:ring-2 focus-visible:ring-blue-500/40"
            [value]="p().description"
            (input)="store.patch({ description: val($event) })"
          ></textarea>
        </div>
      </div>
      <div class="mt-4 flex flex-col gap-3 pb-3 text-[13px]">
        <div class="bg-sidebar-accent/60 flex flex-col rounded-2xl px-3">
          <div class="flex min-h-14 items-center justify-between gap-3 border-b py-3">
            <span class="flex items-center gap-2 font-medium">
              <app-icon name="globe" [size]="20" class="text-muted-foreground" />
              <label for="ed-lang">Language</label>
            </span>
            <span class="relative min-w-0">
              <select
                id="ed-lang"
                class="bg-background hover:bg-accent h-8 max-w-44 cursor-pointer appearance-none truncate rounded-lg border py-1 ps-2 pe-7 text-xs font-medium shadow-xs outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                (change)="store.patch({ language: val($event) })"
              >
                @for (l of languages; track l.value) {
                  <option [value]="l.value" [selected]="p().language === l.value">
                    {{ l.label }}
                  </option>
                }
              </select>
              <svg
                class="text-muted-foreground pointer-events-none absolute end-2 top-2.5 size-3.5"
                viewBox="0 0 16 16"
                fill="none"
                aria-hidden="true"
              >
                <path
                  d="M4 7L7.29289 10.2929C7.68342 10.6834 8.31658 10.6834 8.70711 10.2929L12 7"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                />
              </svg>
            </span>
          </div>
          <div class="flex items-center gap-3 py-3">
            <app-icon name="bell" [size]="20" class="text-muted-foreground" />
            <div class="flex min-w-0 flex-1 flex-col gap-1">
              <span class="font-medium">Notifications</span>
              <p class="text-muted-foreground text-xs">
                Show a notification when the reply is ready.
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="Notify when this agent finishes"
              class="relative h-4 w-7 shrink-0 cursor-pointer rounded-full transition-colors duration-200 focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2"
              [class.bg-blue-500]="p().notifications"
              [class.bg-neutral-300]="!p().notifications"
              [attr.aria-checked]="p().notifications"
              (click)="store.patch({ notifications: !p().notifications })"
            >
              <span
                class="absolute start-0.5 top-0.5 size-3 rounded-full bg-white shadow-xs transition-transform duration-200"
                [class.translate-x-3]="p().notifications"
              ></span>
            </button>
          </div>
        </div>
        <div class="bg-sidebar-accent/60 flex flex-col gap-3 rounded-2xl p-3 pt-2">
          <div class="flex items-center justify-between gap-3">
            <span class="flex items-center gap-2 font-medium">
              <app-icon name="volume" [size]="20" class="text-muted-foreground" />
              <label for="ed-voice">Voice</label>
            </span>
            <div class="flex min-w-0 items-center gap-1">
              <button
                type="button"
                class="text-muted-foreground hover:bg-muted hover:text-foreground inline-flex size-8 shrink-0 items-center justify-center rounded-lg transition-colors focus-visible:ring-2 focus-visible:ring-blue-500"
                [disabled]="p().voice === 'off'"
                (click)="preview()"
              >
                <app-icon name="play" [size]="18" />
                <span class="sr-only">Preview voice</span>
              </button>
              <span class="relative min-w-0 max-w-36">
                <select
                  id="ed-voice"
                  class="bg-background hover:bg-accent h-8 w-full cursor-pointer appearance-none truncate rounded-lg border py-1 ps-2 pe-7 text-xs font-medium shadow-xs outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                  (change)="store.patch({ voice: val($event) })"
                >
                  @for (v of voices; track v.value) {
                    <option [value]="v.value" [selected]="p().voice === v.value">
                      {{ v.label }}
                    </option>
                  }
                </select>
                <svg
                  class="text-muted-foreground pointer-events-none absolute end-2 top-2.5 size-3.5"
                  viewBox="0 0 16 16"
                  fill="none"
                  aria-hidden="true"
                >
                  <path
                    d="M4 7L7.29289 10.2929C7.68342 10.6834 8.31658 10.6834 8.70711 10.2929L12 7"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                  />
                </svg>
              </span>
            </div>
          </div>
          <div class="flex flex-col gap-2">
            <span class="text-muted-foreground text-xs" id="ed-speed">Playback speed</span>
            <div
              role="radiogroup"
              aria-labelledby="ed-speed"
              class="bg-muted relative flex w-full gap-0.5 rounded-lg p-1"
            >
              <span
                aria-hidden="true"
                class="bg-background pointer-events-none absolute top-1 bottom-1 rounded-md shadow-2xs transition-[left] duration-200"
                [style.width]="'calc((100% - 0.5rem - 1.5px) / 4)'"
                [style.left]="
                  'calc(0.25rem + ' + speedIndex() + ' * ((100% - 0.5rem - 1.5px) / 4 + 0.5px))'
                "
              ></span>
              @for (s of speeds; track s) {
                <button
                  type="button"
                  role="radio"
                  class="relative z-10 min-w-0 flex-1 cursor-pointer rounded-md px-1 py-1 text-center whitespace-nowrap outline-none transition-colors focus-visible:ring-2 focus-visible:ring-blue-500"
                  [class.font-medium]="p().speed === s"
                  [class.text-muted-foreground]="p().speed !== s"
                  [attr.aria-checked]="p().speed === s"
                  (click)="store.patch({ speed: s })"
                >
                  {{ s }}×
                </button>
              }
            </div>
          </div>
        </div>
      </div>
    </div>
  `,
})
export class AgentEditor {
  protected readonly store = inject(ProfileStore);
  protected readonly p = this.store.profile;
  protected readonly emotions = EMOTIONS;
  protected readonly shapes = AVATAR_SHAPES;
  protected readonly shapeLabels = SHAPE_LABELS;
  protected readonly colors = AVATAR_COLORS;
  protected readonly languages = LANGUAGES;
  protected readonly voices = VOICES;
  protected readonly speeds = SPEEDS;
  protected readonly speedIndex = computed(() => SPEEDS.indexOf(this.p().speed));
  protected readonly tintBg = computed(() => {
    const c = AVATAR_COLORS.find((x) => x.key === this.p().color);
    return c ? c.tint : 'hsl(181 49% 80%)';
  });
  protected readonly customColor = computed(() =>
    /^#[0-9a-f]{6}$/i.test(this.p().color) ? this.p().color : '#27b5a2',
  );
  protected emotionLabel(e: Emotion): string {
    return cap(e);
  }
  protected val(event: Event): string {
    return (event.target as HTMLInputElement).value;
  }
  /** Shapes wrap around, so each one sits at its shortest distance from the selected shape. */
  protected slot(index: number): string {
    const n = this.shapes.length;
    const sel = this.shapes.indexOf(this.p().shape);
    let d = (((index - sel) % n) + n) % n;
    if (d > n / 2) {
      d -= n;
    }
    const [x, y] = SLOTS[Math.min(Math.abs(d), SLOTS.length - 1)];
    return `translate(${d < 0 ? -x : x}px, ${y}px)`;
  }
  protected shapeKey(event: KeyboardEvent): void {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (step === 0) {
      return;
    }
    event.preventDefault();
    const n = this.shapes.length;
    const next = (this.shapes.indexOf(this.p().shape) + step + n) % n;
    this.store.patch({ shape: this.shapes[next] as AvatarShape });
  }
  protected ringKey(event: KeyboardEvent): void {
    const step =
      event.key === 'ArrowRight' || event.key === 'ArrowDown'
        ? 1
        : event.key === 'ArrowLeft' || event.key === 'ArrowUp'
          ? -1
          : 0;
    if (step === 0) {
      return;
    }
    event.preventDefault();
    const n = this.emotions.length;
    const next = (this.emotions.indexOf(this.p().emotion) + step + n) % n;
    this.store.patch({ emotion: this.emotions[next] });
  }
  /** Speaks a short line with the browser's own speech engine. Nothing leaves the Mac. */
  protected preview(): void {
    const synth = globalThis.speechSynthesis;
    if (!synth || this.p().voice === 'off') {
      return;
    }
    const line = new SpeechSynthesisUtterance(`Hello, I am ${this.p().name || 'your agent'}.`);
    const wanted = this.p().voice;
    const voice = synth
      .getVoices()
      .find((v) => v.name === wanted || v.name.startsWith(wanted + ' '));
    if (voice) {
      line.voice = voice;
    }
    line.rate = this.p().speed;
    synth.cancel();
    synth.speak(line);
  }
}
