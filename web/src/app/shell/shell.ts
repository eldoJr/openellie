import { Component, DestroyRef, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  lucideActivity,
  lucideGauge,
  lucideLogOut,
  lucideMessageSquare,
  lucideShieldCheck,
} from '@ng-icons/lucide';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { filter } from 'rxjs';
import { ApiService } from '../core/api.service';
import { ApprovalsStore } from '../core/approvals.store';
import { BrandMark } from '../shared/brand';

interface NavItem {
  path: string;
  label: string;
  icon: string;
}

@Component({
  selector: 'app-shell',
  imports: [RouterLink, RouterLinkActive, RouterOutlet, NgIcon, HlmButtonImports, BrandMark],
  providers: [
    provideIcons({
      lucideActivity,
      lucideGauge,
      lucideLogOut,
      lucideMessageSquare,
      lucideShieldCheck,
    }),
  ],
  templateUrl: './shell.html',
  host: { class: 'flex h-dvh flex-col md:flex-row' },
})
export class Shell {
  private readonly api = inject(ApiService);
  protected readonly approvals = inject(ApprovalsStore);
  protected readonly nav: NavItem[] = [
    { path: '/chat', label: 'Chat', icon: 'lucideMessageSquare' },
    { path: '/approvals', label: 'Approvals', icon: 'lucideShieldCheck' },
    { path: '/audit', label: 'Activity', icon: 'lucideActivity' },
    { path: '/status', label: 'Status', icon: 'lucideGauge' },
  ];

  constructor() {
    this.approvals.startPolling();
    inject(DestroyRef).onDestroy(() => this.approvals.stopPolling());
    // Single-page apps do not move focus on navigation, so keyboard and screen reader
    // users would stay on the old link. Move focus to the new page heading.
    inject(Router)
      .events.pipe(
        filter((e) => e instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => {
        setTimeout(() =>
          document.querySelector<HTMLElement>('main h1')?.focus({ preventScroll: true }),
        );
      });
  }

  /** The target must be focusable for the skip link to move focus, so aim at the heading. */
  protected skip(event: Event): void {
    event.preventDefault();
    document.querySelector<HTMLElement>('main h1')?.focus();
  }

  protected signOut(): void {
    this.approvals.stopPolling();
    this.api.signOut();
  }
}
