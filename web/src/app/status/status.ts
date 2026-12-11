import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  lucideBrain,
  lucideCpu,
  lucideRefreshCw,
  lucideSearch,
  lucideSend,
  lucideShieldCheck,
  lucideTerminal,
} from '@ng-icons/lucide';
import { HlmBadgeImports } from '@spartan-ng/helm/badge';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { HlmSkeletonImports } from '@spartan-ng/helm/skeleton';
import { ApiError, ApiService, BrainStatus } from '../core/api.service';
import { PageHeader } from '../shared/page-header';

interface Row {
  label: string;
  value: string;
  ok: boolean;
  icon: string;
  hint?: string;
  mono?: boolean;
}

@Component({
  selector: 'app-status',
  imports: [NgIcon, HlmBadgeImports, HlmButtonImports, HlmSkeletonImports, PageHeader],
  providers: [
    provideIcons({
      lucideBrain,
      lucideCpu,
      lucideRefreshCw,
      lucideSearch,
      lucideSend,
      lucideShieldCheck,
      lucideTerminal,
    }),
  ],
  templateUrl: './status.html',
  host: { class: 'flex min-h-0 flex-1 flex-col' },
})
export class Status implements OnInit {
  private readonly api = inject(ApiService);
  protected readonly status = signal<BrainStatus | null>(null);
  protected readonly error = signal('');
  protected readonly loading = signal(false);

  protected readonly rows = computed<Row[]>(() => {
    const s = this.status();
    if (!s) {
      return [];
    }
    return [
      { label: 'Brain', value: `Running, version ${s.version}`, ok: true, icon: 'lucideBrain' },
      {
        label: 'Model',
        value: s.model ?? 'No NVIDIA key',
        ok: s.model !== null,
        icon: 'lucideCpu',
        mono: s.model !== null,
        hint: s.model ? `Heavy: ${s.heavy_model}` : 'Run: openellie onboard',
      },
      {
        label: 'Telegram',
        value: s.telegram ? 'Bot connected' : 'Off',
        ok: s.telegram,
        icon: 'lucideSend',
        hint: s.telegram ? undefined : 'Run: openellie telegram',
      },
      {
        label: 'Approvals',
        value: s.pending_approvals === 0 ? 'Nothing waiting' : `${s.pending_approvals} waiting`,
        ok: true,
        icon: 'lucideShieldCheck',
      },
      {
        label: 'Web search',
        value: s.web_search ? 'SearXNG on this Mac' : 'Off',
        ok: s.web_search,
        icon: 'lucideSearch',
        hint: s.web_search ? undefined : 'Set search_url in config.toml',
      },
      {
        label: 'Code sandbox',
        value: s.code_sandbox ? 'Ready, always asks first' : 'Off',
        ok: s.code_sandbox,
        icon: 'lucideTerminal',
      },
    ];
  });

  ngOnInit(): Promise<void> {
    return this.refresh();
  }

  protected async refresh(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      this.status.set(await this.api.status());
    } catch (e) {
      this.status.set(null);
      this.error.set(e instanceof ApiError ? e.message : 'Could not read status.');
    } finally {
      this.loading.set(false);
    }
  }
}
