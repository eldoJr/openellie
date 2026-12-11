import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** Ellie's mark: a small coral tile with a claw-like "e". Decorative; label it nearby. */
@Component({
  selector: 'app-brand-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    'aria-hidden': 'true',
    class:
      'bg-brand inline-flex shrink-0 items-center justify-center rounded-md text-white shadow-xs',
    '[style.width.px]': 'size()',
    '[style.height.px]': 'size()',
  },
  template: `
    <svg viewBox="0 0 24 24" [attr.width]="size() * 0.62" [attr.height]="size() * 0.62" fill="none">
      <path
        d="M18.5 12.5H6.2c.4 3 2.7 5 5.8 5 1.9 0 3.5-.7 4.6-2"
        stroke="currentColor"
        stroke-width="2.4"
        stroke-linecap="round"
      />
      <path
        d="M6.2 11.5C6.6 8.4 9 6.5 12 6.5s5.4 1.9 5.8 5"
        stroke="currentColor"
        stroke-width="2.4"
        stroke-linecap="round"
      />
    </svg>
  `,
})
export class BrandMark {
  readonly size = input(24);
}
