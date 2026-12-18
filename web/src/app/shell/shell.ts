import { Component, DestroyRef, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  lucideActivity,
  lucideGauge,
  lucideLogOut,
  lucideMessageSquare,
  lucidePalette,
  lucidePlus,
  lucideShieldCheck,
  lucideX,
} from '@ng-icons/lucide';
import { filter } from 'rxjs';
import { ApiService } from '../core/api.service';
import { ApprovalsStore } from '../core/approvals.store';
import { ChatStore } from '../core/chat.store';
import { AvatarShape, ProfileStore } from '../core/profile.store';
import { AgentEditor } from '../shared/agent-editor';
import { AgentAvatar } from '../shared/agent-avatar';
import { BrandMark } from '../shared/brand';

interface NavItem {
  path: string;
  label: string;
  hint: string;
  shape: AvatarShape;
  color: string;
}

@Component({
  selector: 'app-shell',
  imports: [
    RouterLink,
    RouterLinkActive,
    RouterOutlet,
    NgIcon,
    BrandMark,
    AgentAvatar,
    AgentEditor,
  ],
  providers: [
    provideIcons({
      lucideActivity,
      lucideGauge,
      lucideLogOut,
      lucideMessageSquare,
      lucidePalette,
      lucidePlus,
      lucideShieldCheck,
      lucideX,
    }),
  ],
  templateUrl: './shell.html',
  host: { class: 'flex h-dvh flex-col gap-2 bg-[oklch(0.955_0_0)] p-2 md:flex-row dark:bg-black' },
})
export class Shell {
  private readonly api = inject(ApiService);
  protected readonly approvals = inject(ApprovalsStore);
  protected readonly profileStore = inject(ProfileStore);
  protected readonly profile = this.profileStore.profile;
  private readonly chat = inject(ChatStore);
  private readonly router = inject(Router);
  protected readonly nav: NavItem[] = [
    { path: '/chat', label: 'Chat', hint: 'Talk to Ellie', shape: 'petal', color: 'teal' },
    {
      path: '/approvals',
      label: 'Approvals',
      hint: 'Review what she asks',
      shape: 'shield',
      color: 'violet',
    },
    { path: '/audit', label: 'Activity', hint: 'What she has done', shape: 'star', color: 'lime' },
    {
      path: '/status',
      label: 'Status',
      hint: 'Is everything running',
      shape: 'cloud',
      color: 'orange',
    },
  ];
  protected newChat(): void {
    if (!this.chat.streaming()) {
      this.chat.newConversation();
    }
    void this.router.navigateByUrl('/chat');
  }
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
