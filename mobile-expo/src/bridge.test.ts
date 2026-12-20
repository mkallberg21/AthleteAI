// node --test src/bridge.test.ts
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { authFromPage, pageForPush } from './bridge.ts';

const OURS = 'https://app.0ffdays.com/app/capture.html';
const say = (o: unknown) => JSON.stringify(o);

test('our page saying who is signed in is believed', () => {
  assert.deepEqual(authFromPage(say({ type: 'offdays-auth', token: 'T80700' }), OURS), { token: 'T80700' });
  assert.deepEqual(authFromPage(say({ type: 'offdays-auth', token: '0ff_abc-DEF_123456789' }), OURS), { token: '0ff_abc-DEF_123456789' });
});

test('signed out is a null token', () => {
  assert.deepEqual(authFromPage(say({ type: 'offdays-auth', token: null }), OURS), { token: null });
  assert.deepEqual(authFromPage(say({ type: 'offdays-auth' }), OURS), { token: null });
});

test('the same words from any other page are ignored', () => {
  const msg = say({ type: 'offdays-auth', token: 'T80700' });
  for (const page of ['https://evil.example/app/capture.html', 'http://app.0ffdays.com/app/capture.html',
    'https://www.youtube.com/embed/x', 'about:blank', '']) {
    assert.equal(authFromPage(msg, page), null, page);
  }
});

test('anything that is not a sign-in is ignored', () => {
  for (const bad of [
    'not json', '', '[]', 'null', '7', say({ type: 'something-else', token: 'T80700' }),
    say({ type: 'offdays-auth', token: 'has space' }), say({ type: 'offdays-auth', token: 'a/../b' }),
    say({ type: 'offdays-auth', token: 'abc' }), say({ type: 'offdays-auth', token: 12345 }),
    say({ type: 'offdays-auth', token: 'x'.repeat(200) }), say({ type: 'offdays-auth', token: { a: 1 } }),
    'x'.repeat(700),
  ]) {
    assert.equal(authFromPage(bad, OURS), null, bad.slice(0, 40));
  }
  assert.equal(authFromPage(undefined, OURS), null);
  assert.equal(authFromPage({ type: 'offdays-auth', token: 'T80700' }, OURS), null);
});

test('a tapped notification opens the page the alert names', () => {
  assert.equal(pageForPush('/app/capture.html'), 'https://app.0ffdays.com/app/capture.html');
  assert.equal(pageForPush('/app/parent.html?athlete=34'), 'https://app.0ffdays.com/app/parent.html?athlete=34');
});

test('and the home page for anything that is not one of ours', () => {
  const home = 'https://app.0ffdays.com/app/index.html';
  for (const bad of ['', null, undefined, 7, 'https://evil.example/', '//evil.example/app/x.html', '/app/../etc/passwd',
    '/app/sub/dir.html', '/other/capture.html', '/app/capture.html#frag', '/app/capture.html?x=<script>', 'javascript:alert(1)']) {
    assert.equal(pageForPush(bad), home, String(bad));
  }
});
