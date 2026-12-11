import { ComponentFixture, TestBed } from '@angular/core/testing';
import { vi } from 'vitest';
import { ApiError, ApiService } from '../core/api.service';
import { Chat } from './chat';

/**
 * Wait until `check` passes, re-rendering between tries. A reply streams through several
 * async steps, so a fixed number of ticks is not enough on a slow or cold machine.
 */
async function until(fixture: ComponentFixture<unknown>, check: () => void, timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    await fixture.whenStable();
    fixture.detectChanges();
    try {
      check();
      return;
    } catch (error) {
      if (Date.now() > deadline) {
        throw error;
      }
      await new Promise((r) => setTimeout(r, 10));
    }
  }
}

function reply(...parts: string[]) {
  return async function* () {
    for (const p of parts) {
      yield p;
    }
  };
}

describe('Chat', () => {
  function setup(chat = reply('Hello')) {
    const api = {
      history: vi.fn().mockResolvedValue([]),
      chat: vi.fn().mockImplementation(chat),
      clearHistory: vi.fn().mockResolvedValue({}),
    };
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: api }] });
    const fixture = TestBed.createComponent(Chat);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const box = el.querySelector<HTMLTextAreaElement>('#message')!;
    const type = async (text: string) => {
      box.value = text;
      box.dispatchEvent(new Event('input'));
      await fixture.whenStable();
    };
    const enter = (init: KeyboardEventInit & { keyCode?: number } = {}) => {
      const e = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true, ...init });
      if (init.keyCode !== undefined) {
        Object.defineProperty(e, 'keyCode', { value: init.keyCode });
      }
      box.dispatchEvent(e);
      return e;
    };
    return { fixture, el, api, type, enter };
  }

  it('sends on Enter and streams the reply into the log', async () => {
    const { fixture, el, api, type, enter } = setup(reply('Hel', 'lo'));
    await type('hi there');
    enter();
    await until(fixture, () => {
      expect(el.querySelector('[role="status"]')?.textContent).toContain('Ellie replied');
    });
    expect(api.chat).toHaveBeenCalledWith('hi there', expect.anything());
    const texts = [...el.querySelectorAll('.messages .text')].map((n) => n.textContent);
    expect(texts).toEqual(['hi there', 'Hello']);
  });

  it('does not send while an input method is composing', async () => {
    const { fixture, api, type, enter } = setup();
    await type('こんにちは');
    const composing = enter({ isComposing: true });
    const safari = enter({ keyCode: 229 });
    await fixture.whenStable();
    expect(composing.defaultPrevented).toBe(true);
    expect(safari.defaultPrevented).toBe(true);
    expect(api.chat).not.toHaveBeenCalled();
  });

  it('keeps Shift+Enter for new lines', async () => {
    const { fixture, api, type, enter } = setup();
    await type('line one');
    const e = enter({ shiftKey: true });
    await fixture.whenStable();
    expect(e.defaultPrevented).toBe(false);
    expect(api.chat).not.toHaveBeenCalled();
  });

  it('shows model output as plain text, never as HTML', async () => {
    const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const { fixture, el, type, enter } = setup(reply(evil));
    await type('hi');
    enter();
    await until(fixture, () => {
      expect(el.querySelectorAll('.messages .text')[1]?.textContent).toBe(evil);
    });
    expect(el.querySelector('.messages img')).toBeNull();
    expect(el.querySelector('.messages script')).toBeNull();
  });

  it('shows an alert and removes the empty reply when the model fails', async () => {
    const failing = async function* (): AsyncGenerator<string> {
      yield* [];
      throw new ApiError('NVIDIA is busy', null);
    };
    const { fixture, el, type, enter } = setup(failing);
    await type('hi');
    enter();
    await until(fixture, () => {
      expect(el.querySelector('.error')?.textContent).toContain('NVIDIA is busy');
    });
    expect(el.querySelectorAll('.messages li').length).toBe(1);
  });
});
