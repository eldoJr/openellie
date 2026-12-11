import { parseBlocks, parseInline } from './rich-text';

describe('rich text', () => {
  it('splits paragraphs, lists, headings and code', () => {
    const blocks = parseBlocks(
      '# Plan\n\nFirst line\nsecond line\n\n- milk\n- **eggs**\n\n1. one\n2. two\n\n```py\nprint(1)\n```',
    );
    expect(blocks.map((b) => b.kind)).toEqual(['heading', 'p', 'ul', 'ol', 'code']);
    expect(blocks[1]).toEqual({
      kind: 'p',
      inlines: [{ kind: 'text', value: 'First line\nsecond line' }],
    });
    expect(blocks[4]).toEqual({ kind: 'code', lang: 'py', code: 'print(1)' });
  });

  it('shows an unclosed code block while a reply is still streaming', () => {
    expect(parseBlocks('Here:\n```\nline 1\nline 2')).toEqual([
      { kind: 'p', inlines: [{ kind: 'text', value: 'Here:' }] },
      { kind: 'code', lang: '', code: 'line 1\nline 2' },
    ]);
  });

  it('reads inline code and bold, and leaves markup-like text as text', () => {
    expect(parseInline('Run `ls` **now** <b>x</b>')).toEqual([
      { kind: 'text', value: 'Run ' },
      { kind: 'code', value: 'ls' },
      { kind: 'text', value: ' ' },
      { kind: 'bold', value: 'now' },
      { kind: 'text', value: ' <b>x</b>' },
    ]);
  });
});
