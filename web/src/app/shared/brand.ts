import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/**
 * Ellie's mark. `logo.svg` is the full-bleed square from assets/logo, so the
 * rounded corners (22.37% of the side, like the iOS icon) are applied here.
 * Decorative; label it nearby.
 */
@Component({
  selector: 'app-brand-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    'aria-hidden': 'true',
    class: 'inline-flex shrink-0 overflow-hidden rounded-[22.37%] shadow-xs',
    '[style.width.px]': 'size()',
    '[style.height.px]': 'size()',
  },
  template: `<img
    src="logo.svg"
    alt=""
    class="size-full"
    draggable="false"
    [attr.width]="size()"
    [attr.height]="size()"
  />`,
})
export class BrandMark {
  readonly size = input(24);
}
