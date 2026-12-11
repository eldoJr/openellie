import { Component, inject } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter } from 'rxjs';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ApiService } from '../core/api.service';

@Component({
  selector: 'app-shell',
  imports: [RouterLink, RouterLinkActive, RouterOutlet],
  templateUrl: './shell.html',
})
export class Shell {
  private readonly api = inject(ApiService);

  constructor() {
    // Single-page apps do not move focus on navigation, so keyboard and screen reader
    // users would stay on the old link. Move focus to the new page heading.
    inject(Router)
      .events.pipe(
        filter((e) => e instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => {
        setTimeout(() => document.querySelector<HTMLElement>('main h1')?.focus());
      });
  }

  /** The target must be focusable for the skip link to move focus, so aim at the heading. */
  protected skip(event: Event): void {
    event.preventDefault();
    document.querySelector<HTMLElement>('main h1')?.focus();
  }

  protected signOut(): void {
    this.api.signOut();
  }
}
