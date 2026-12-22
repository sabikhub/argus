import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {isSheet,inspectShare} from './sheets/local.mjs';

test('limited to the active Sheet and no persistent extension permissions', () => {
  assert.ok(isSheet('https://docs.google.com/spreadsheets/u/1/d/sheet_1/edit#gid=1'));
  assert.ok(isSheet('https://docs.google.com/spreadsheets/d/foo-2/edit'));
  for (const url of ['https://docs.google.com.evil.org/spreadsheets/d/a','https://docs.google.com/document/d/a',
    'https://drive.google.com/', 'http://docs.google.com/spreadsheets/d/id', undefined]) assert.equal(isSheet(url),false);
  const manifest = JSON.parse(readFileSync(new URL('./sheets/manifest.json',import.meta.url)));
  assert.deepEqual(manifest.permissions,['activeTab','scripting']);
  for(const key of ['background','content_scripts','host_permissions']) assert.equal(manifest[key],undefined);
});
test('wrong origin is refused before any listener is attached', () => {
  globalThis.location = new URL('https://example.org/spreadsheets/d/test');
  try { assert.equal(inspectShare('start'),'Open a Google Sheet first.'); }
  finally { delete globalThis.location; }
});
