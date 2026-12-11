import { Component, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { lucideEye, lucideEyeOff, lucideKeyRound } from '@ng-icons/lucide';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { HlmInputImports } from '@spartan-ng/helm/input';
import { HlmLabelImports } from '@spartan-ng/helm/label';
import { HlmSpinnerImports } from '@spartan-ng/helm/spinner';
import { ApiService } from '../core/api.service';
import { BrandMark } from '../shared/brand';

@Component({
  selector: 'app-login',
  imports: [
    NgIcon,
    HlmButtonImports,
    HlmInputImports,
    HlmLabelImports,
    HlmSpinnerImports,
    BrandMark,
  ],
  providers: [provideIcons({ lucideEye, lucideEyeOff, lucideKeyRound })],
  templateUrl: './login.html',
})
export class Login {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);

  protected readonly revealed = signal(false);
  protected readonly checking = signal(false);
  protected readonly error = signal('');

  protected toggleReveal(): void {
    this.revealed.update((v) => !v);
  }

  protected async submit(event: Event, field: HTMLInputElement): Promise<void> {
    event.preventDefault();
    this.error.set('');
    this.checking.set(true);
    const result = await this.api.signIn(field.value);
    this.checking.set(false);
    if (result === 'ok') {
      field.value = '';
      await this.router.navigateByUrl('/chat');
    } else {
      this.error.set(
        result === 'invalid'
          ? 'That token was not accepted. Copy it again and retry.'
          : 'Cannot reach the brain. Is it running on this Mac?',
      );
      field.focus();
    }
  }
}
