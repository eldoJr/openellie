import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { vi } from 'vitest';
import { ApiService } from '../core/api.service';
import { Login } from './login';

describe('Login', () => {
  function setup(result: 'ok' | 'invalid' | 'unreachable') {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiService, useValue: { signIn: vi.fn().mockResolvedValue(result) } },
      ],
    });
    const fixture = TestBed.createComponent(Login);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('has a labelled password field that is not saved by autofill', () => {
    const { el } = setup('ok');
    const input = el.querySelector<HTMLInputElement>('#token')!;
    expect(el.querySelector('label[for="token"]')?.textContent).toContain('Local API token');
    expect(input.type).toBe('password');
    expect(input.autocomplete).toBe('off');
  });

  it('toggles visibility with aria-pressed', async () => {
    const { fixture, el } = setup('ok');
    const toggle = el.querySelector<HTMLButtonElement>('button[aria-pressed]')!;
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    toggle.click();
    await fixture.whenStable();
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(el.querySelector<HTMLInputElement>('#token')!.type).toBe('text');
  });

  it('shows an alert for a rejected token and keeps the field for retry', async () => {
    const { fixture, el } = setup('invalid');
    const input = el.querySelector<HTMLInputElement>('#token')!;
    input.value = 'wrong';
    el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    await fixture.whenStable();
    expect(el.querySelector('#token-error')?.textContent).toContain('not accepted');
    expect(el.querySelector('#token-error')?.getAttribute('role')).toBe('alert');
    expect(input.getAttribute('aria-invalid')).toBe('true');
  });
});
