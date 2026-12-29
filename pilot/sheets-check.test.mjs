import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {isSheet,inspectShare} from './sheets/local.mjs';

test('active tab injection and a single reporting origin', () => {
  assert.ok(isSheet('https://docs.google.com/spreadsheets/u/1/d/sheet_1/edit#gid=1'));
  assert.ok(isSheet('https://docs.google.com/spreadsheets/d/foo-2/edit'));
  for (const url of ['https://docs.google.com.evil.org/spreadsheets/d/a','https://docs.google.com/document/d/a',
    'https://drive.google.com/', 'http://docs.google.com/spreadsheets/d/id', undefined]) assert.equal(isSheet(url),false);
  const manifest = JSON.parse(readFileSync(new URL('./sheets/manifest.json',import.meta.url)));
  assert.deepEqual(manifest.permissions,['activeTab','scripting','storage']);
  assert.deepEqual(manifest.host_permissions,['https://argus.nexityservices.com/*']);
  assert.deepEqual(manifest.content_scripts,[
    {matches:['https://argus.nexityservices.com/connect-sheets*'], js:['bridge.js']}
  ]);
  assert.deepEqual(manifest.background,{service_worker:'worker.js'});
});
test('wrong origin is refused before any listener is attached', () => {
  globalThis.location = new URL('https://example.org/spreadsheets/d/test');
  try { assert.equal(inspectShare('start'),'Open a Google Sheet first.'); }
  finally { delete globalThis.location; }
});
