import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** The thin bar at the top of each page: title on the left, page actions on the right. */
@Component({
  selector: 'app-page-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class:
      'bg-background/80 sticky top-0 z-10 flex h-12 shrink-0 items-center gap-3 border-b px-4 backdrop-blur supports-[backdrop-filter]:bg-background/70',
  },
  template: `
    <div class="flex min-w-0 items-baseline gap-2">
      <h1 id="page-title" tabindex="-1" class="truncate text-sm font-medium">{{ title() }}</h1>
      @if (subtitle()) {
        <p class="text-muted-foreground hidden truncate text-xs sm:block">{{ subtitle() }}</p>
      }
    </div>
    <div class="ms-auto flex items-center gap-1.5"><ng-content /></div>
  `,
})
export class PageHeader {
  readonly title = input.required<string>();
  readonly subtitle = input('');
}
