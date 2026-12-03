// node --test src/links.test.ts   (Node 24 runs TypeScript directly)
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { HOME, isOurs, isTraining, pageForLink, verdict } from './links.ts';

test('a sign-in link from an email opens the same page with the code still on it', () => {
  const link = 'https://app.0ffdays.com/app/index.html?code=T80700';
  assert.equal(pageForLink(link), link);
});

test('a parent invite keeps its page and its code', () => {
  const link = 'https://app.0ffdays.com/app/parent.html?invite=ABCD-EFGH';
  assert.equal(pageForLink(link), link);
});

test("the app's own scheme signs in too", () => {
  assert.equal(pageForLink('offdays://open?code=T80700'), `${HOME}?code=T80700`);
  assert.equal(pageForLink('offdays://open'), HOME);
  assert.equal(pageForLink('offdays://app/parent.html?invite=X1'), 'https://app.0ffdays.com/app/parent.html?invite=X1');
});

test('a link that is not ours opens nothing', () => {
  for (const bad of [
    null, undefined, '', 'not a url',
    'https://evil.example/app/index.html?code=1',
    'https://app.0ffdays.com.evil.example/app/index.html',
    'http://app.0ffdays.com/app/index.html',
    'offdays://app/../../etc/passwd',
    'offdays://app/sub/dir.html',
    'offdays://elsewhere?code=1',
    'javascript:alert(1)',
  ]) {
    assert.equal(pageForLink(bad), null, String(bad));
  }
});

test('only our own site loads as the page', () => {
  assert.equal(verdict('https://app.0ffdays.com/app/capture.html', true), 'load');
  assert.equal(verdict('about:blank', true), 'load');
  assert.equal(verdict('https://www.youtube.com/watch?v=abc', true), 'outside');
  assert.equal(verdict('https://app.0ffdays.com.evil.example/', true), 'outside');
  assert.equal(verdict('mailto:mkallberg@k6-labs.com', true), 'outside');
  assert.equal(verdict('tel:+16155550100', true), 'outside');
});

test('nothing unsafe is followed', () => {
  for (const bad of ['http://app.0ffdays.com/app/index.html', 'javascript:alert(1)', 'file:///etc/passwd',
    'data:text/html,<script>1</script>', 'intent://x#Intent;end', 'not a url']) {
    assert.equal(verdict(bad, true), 'refuse', bad);
  }
});

test("a film clip's own player loads inside its frame", () => {
  assert.equal(verdict('https://www.youtube-nocookie.com/embed/abc', false), 'load');
  assert.equal(verdict('https://www.instagram.com/p/abc/embed', false), 'load');
});

test('the screen stays awake on the drill screen and nowhere else', () => {
  assert.equal(isTraining('https://app.0ffdays.com/app/capture.html'), true);
  assert.equal(isTraining('https://app.0ffdays.com/app/capture.html?drill=gen_squat#x'), true);
  assert.equal(isTraining('https://app.0ffdays.com/app/parent.html'), false);
  assert.equal(isTraining('https://evil.example/app/capture.html'), false);
  assert.equal(isTraining(''), false);
});

test('isOurs is exact about the host and the scheme', () => {
  assert.equal(isOurs('https://app.0ffdays.com/app/index.html'), true);
  assert.equal(isOurs('http://app.0ffdays.com/app/index.html'), false);
  assert.equal(isOurs('https://0ffdays.com/'), false);
});
