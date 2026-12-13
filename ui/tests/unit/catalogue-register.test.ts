// Register and term slips in the catalogues (Fable review U1-067): German formal, Spanish usted, pt-BR one word per thing.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(spec, ctx, next) {
    try { return next(spec, ctx); } catch (e) {
      try { return next(spec + '.ts', ctx); } catch { throw e; }
    }
  },
});

const { ptBR } = await import('../../src/core/messages.ts');
const { de } = await import('../../src/core/messages-de.ts');
const { es } = await import('../../src/core/messages-es.ts');
const texts = (c: Record<string, string>) => Object.values(c);

test('German stays formal', () => assert.ok(!texts(de).some((t) => /\bGib\b/.test(t))));
test('Spanish stays usted', () => assert.ok(!texts(es).some((t) => /\b(Escribe|Encuentra|Define una en)\b|Comprueba que/.test(t))));
test('pt-BR says bobinas and cabeças, not carretéis and cabeçotes', () => assert.ok(!texts(ptBR).some((t) => /carret|cabeçote/i.test(t))));
